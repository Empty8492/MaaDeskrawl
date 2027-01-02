"""Replay the single/continuous toggle with synthetic frames and no game input."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import automation, tbh_cube as cube, tbh_vision as vision
from deskrawl.device import Blocked
from deskrawl.tbh_worker import TBHWorker


def stamp(frame, name, center):
    image = vision.template(name)
    height, width = image.shape[:2]
    left, top = center[0] - width // 2, center[1] - height // 2
    frame[top:top + height, left:left + width] = image


class CubeRestartTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.dev = Mock()
        self.worker = TBHWorker(self.dev, Mock(), self.root / 'tbh')
        self.worker.evidence = Mock(return_value='mock-hold')
        self.worker.persist(stage='corrode')
        automation.save_settings(self.root, {'tbh_auto_corrode': True})
        self.enterContext(patch.object(cube.time, 'sleep'))

        self.title = (330, 55)
        x, y = self.title
        self.scope = vision.offset(self.title, (-81, 380))
        self.single = np.zeros((650, 630, 3), dtype=np.uint8)
        stamp(self.single, 'cube-title', self.title)
        stamp(self.single, 'cube-corrosion-mode', vision.offset(self.title, (-91, 55)))
        stamp(self.single, 'cube-empty', vision.offset(self.title, (0, 212)))
        stamp(self.single, 'cube-warehouse-neutral', self.scope)
        self.single[y + 322:y + 344, x - 142:x - 109] = (20, 25, 75)
        self.single[y + 324:y + 342, x - 142:x - 116] = (170, 187, 209)
        self.single[y + 371:y + 389, x + 37:x + 54] = (180, 197, 210)
        self.knob = (x + 45, y + 380)

        self.continuous = self.single.copy()
        stamp(self.continuous, 'cube-auto-on', vision.offset(self.title, (84, 380)))
        chip = self.continuous[y + 322:y + 344, x - 142:x - 109]
        chip[chip[:, :, 0] == 20] = (35, 35, 35)
        self.worker.text.words = Mock(return_value=[vision.Word('单次', x + 102, y + 380, .99)])
        self.worker.click_tpl = Mock()
        self.mode = self.single
        self.with_tooltip = True
        self.hover = None
        self.dev.hover.side_effect = self._hover_at
        self.dev.frame.side_effect = self._frame

    def _hover_at(self, point):
        self.hover = point

    def _frame(self):
        if self.hover == self.scope and self.with_tooltip:
            im = self.mode.copy()
            stamp(im, 'cube-not-warehouse-tip', (470, 533))
            return im
        return self.mode.copy()

    def test_verified_single_click_leaves_filters_and_uses_next_turn_for_fill(self):
        def send(point, verify):
            self.assertEqual(point, self.knob)
            self.assertTrue(verify(self.single))
            self.assertFalse(verify(self.continuous))
            self.assertTrue(self.worker.s[cube._SWITCH])
            self.assertIsNone(self.worker.s.get('pending'))
            self.mode = self.continuous

        self.dev.click.side_effect = send
        self.assertFalse(cube.run(self.worker, self.single))
        self.dev.click.assert_called_once()
        self.worker.click_tpl.assert_not_called()
        self.assertIsNone(self.worker.s.get(cube._SWITCH))
        self.assertFalse(self.worker.hold)

        self.assertFalse(cube.run(self.worker, self.continuous))
        self.dev.click.assert_called_once()
        self.assertEqual(self.worker.click_tpl.call_args.args[0], 'cube-auto-fill')

    def test_no_switch_with_loaded_slots_or_unresolved_records(self):
        loaded = self.single.copy()
        x, y = self.title
        loaded[y + 151:y + 171, x - 60:x - 40] = 220
        self.mode = loaded
        cube.run(self.worker, loaded)
        self.assertTrue(self.worker.hold)

        self.mode = self.single
        for fields in ({'fill_sent': True}, {'pending': {'operation': '腐蚀'}},
                       {'review_cards': [{'name': '待核'}]}, {'native_log_rows': [{'name': '待核'}]},
                       {'result_next_stage': 'deposit'}, {'harvest_outbox': {'kind': '待写入'}}):
            with self.subTest(fields=fields):
                self.worker.persist(**{'stage': 'corrode', 'fill_sent': False, 'pending': None,
                    'review_cards': [], 'native_log_rows': [], 'result_next_stage': None,
                    'harvest_outbox': None, **fields})
                cube.run(self.worker, self.single)
                self.assertTrue(self.worker.hold)
        self.dev.click.assert_not_called()
        self.worker.click_tpl.assert_not_called()

    def test_disabled_option_uncertain_scope_and_other_toggle_are_rejected(self):
        automation.save_settings(self.root, {'tbh_auto_corrode': False})
        cube.run(self.worker, self.single)
        self.assertIsNone(self.worker.s.get(cube._SWITCH))
        automation.save_settings(self.root, {'tbh_auto_corrode': True})
        self.with_tooltip = False
        cube.run(self.worker, self.single)
        self.assertTrue(self.worker.hold)

        self.worker.persist(stage='corrode')
        self.with_tooltip = True
        x, y = self.title
        self.single[y + 371:y + 389, x + 37:x + 54] = 0
        cube.run(self.worker, self.single)
        self.assertTrue(self.worker.hold)
        self.dev.click.assert_not_called()

    def test_ambiguous_send_is_durable_and_cannot_be_replayed(self):
        self.dev.click.side_effect = Blocked('点击结果不明')
        cube.run(self.worker, self.single)
        self.assertTrue(self.worker.hold)
        checkpoint = TBHWorker(self.dev, Mock(), self.worker.path)
        checkpoint.evidence = Mock(return_value='mock-hold')
        checkpoint.text = self.worker.text
        checkpoint.persist(stage='corrode')
        self.assertTrue(checkpoint.s[cube._SWITCH])
        cube.run(checkpoint, self.single)
        self.assertTrue(checkpoint.hold)
        self.dev.click.assert_called_once()
        self.worker.click_tpl.assert_not_called()

    def test_changed_filter_after_click_keeps_the_field_and_holds(self):
        x, y = self.title
        self.continuous[y + 324, x - 141] = 0

        def send(_point, verify):
            self.assertTrue(verify(self.single))
            self.mode = self.continuous

        self.dev.click.side_effect = send
        cube.run(self.worker, self.single)
        self.assertTrue(self.worker.hold)
        self.assertTrue(self.worker.s[cube._SWITCH])
        self.dev.click.assert_called_once()
        self.worker.click_tpl.assert_not_called()


if __name__ == '__main__':
    main()
