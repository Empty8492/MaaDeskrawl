import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

from deskrawl import automation, tbh_cube as cube
from deskrawl import tbh_vision as vision
from deskrawl.device import Blocked
from deskrawl.tbh_worker import TBHWorker


def stamp(frame, name, center):
    image = vision.template(name)
    height, width = image.shape[:2]
    x, y = center[0] - width // 2, center[1] - height // 2
    frame[y:y + height, x:x + width] = image


class ResultRecovery(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'tbh'
        self.dev = Mock()
        self.events = Mock()
        self.worker = TBHWorker(self.dev, self.events, self.path)
        self.worker.persist(stage='corrode', pending=None, fill_sent=False,
                            last_receipt={'operation': '开箱', 'count': 3})
        self.worker.text.words = Mock(return_value=[])
        self.blank = np.zeros((470, 400, 3), np.uint8)
        self.result = self.blank.copy()
        self.ready = self.blank.copy()
        for frame in (self.result, self.ready):
            stamp(frame, 'cube-title', (200, 24))
        stamp(self.result, 'cube-result-title', (200, 72))
        stamp(self.result, 'cube-result-label', (200, 197))
        self.confirm = (270, 393)
        stamp(self.result, 'cube-result-confirm', self.confirm)
        stamp(self.ready, 'cube-corrosion-mode', (109, 79))
        stamp(self.ready, 'cube-convert', (291, 356))

    def test_existing_result_closes_to_scan_and_keeps_receipt(self):
        def click(point, guard):
            self.assertEqual(point, self.confirm)
            self.assertTrue(guard(self.result))
            self.assertFalse(guard(self.ready))
            checkpoint = TBHWorker(self.dev, self.events, self.path)
            self.assertEqual(checkpoint.s['result_next_stage'], 'scan')

        self.dev.click.side_effect = click
        self.worker.persist(stage='hold', reason='切换魔方配方前未确认九格为空')
        self.worker.resume()
        self.dev.frame.side_effect = [self.result, self.ready]
        self.worker.act(pickup=True)
        self.dev.frame.side_effect = None
        self.dev.frame.return_value = self.ready
        self.dev.click.assert_called_once()
        self.dev.key.assert_not_called()
        self.events.assert_not_called()
        self.assertEqual(self.worker.s['last_receipt'], {'operation': '开箱', 'count': 3})
        self.assertEqual(self.worker.s['stage'], 'scan')
        self.assertIsNone(self.worker.s['pending'])
        self.assertFalse(self.worker.s['fill_sent'])

        for enabled, occupied, target in ((False, 90, 'deposit'), (True, 90, 'corrode'), (True, 89, 'idle')):
            with self.subTest(enabled=enabled, occupied=occupied):
                automation.save_settings(self.path.parent, {'tbh_auto_corrode':enabled})
                self.worker.persist(stage='scan')
                cells = (True,) * occupied + (False,) * (104 - occupied)
                self.worker.scan_items = Mock(return_value=('new', (cells, [])))
                self.worker.check_native_loot = Mock()
                self.worker.act()
                self.worker.scan_items.assert_called_once()
                self.assertEqual(self.worker.s['stage'], target)
                self.dev.click.assert_called_once()

    def test_left_button_never_substitutes_for_missing_right_confirm(self):
        self.result[370:415, 232:310] = 0
        stamp(self.result, 'cube-result-confirm', (130, 393))
        with self.assertRaisesRegex(Blocked, '右侧确认'):
            cube.recover_result(self.worker, self.result)
        self.dev.click.assert_not_called()
        self.assertEqual(self.worker.s['stage'], 'close_result')

    def test_failed_click_and_unrecognizable_frame_keep_checkpoint_for_restart(self):
        for post_click in (self.result, self.blank):
            with self.subTest(visible=post_click is self.result):
                self.dev.frame.return_value = post_click
                with self.assertRaisesRegex(Blocked, '结果已关闭'):
                    cube.recover_result(self.worker, self.result)
                self.assertEqual(self.worker.s['stage'], 'close_result')
                self.assertEqual(self.worker.s['result_next_stage'], 'scan')
        reopened = TBHWorker(self.dev, self.events, self.path)
        self.dev.click.reset_mock()
        self.dev.frame.return_value = self.ready
        reopened.act(pickup=True)
        self.assertEqual(reopened.s['stage'], 'scan')
        self.dev.click.assert_not_called()
        self.events.assert_not_called()

    def test_result_with_fill_or_pending_preserves_operation(self):
        for fields in ({'fill_sent': True}, {'fill_sent': False, 'pending': {'operation': '存仓'}}):
            with self.subTest(fields=fields):
                self.worker.persist(stage='corrode', **fields)
                cube.recover_result(self.worker, self.result)
                self.assertEqual(self.worker.s['stage'], 'hold')
                for key, value in fields.items():
                    self.assertEqual(self.worker.s[key], value)
        self.dev.click.assert_not_called()

    def test_newly_settled_batch_closes_to_deposit_once(self):
        self.worker.intent('腐蚀', self.ready)
        self.dev.frame.return_value = self.result
        with self.assertRaisesRegex(Blocked, '结果已关闭'):
            cube.settle(self.worker, self.result, self.worker.s['pending'])
        self.assertIsNone(self.worker.s['pending'])
        self.assertEqual(self.worker.s['result_next_stage'], 'deposit')
        self.assertEqual(self.worker.s['last_receipt']['operation'], '腐蚀')
        reopened = TBHWorker(self.dev, self.events, self.path)
        cube.close_result(reopened, self.ready)
        self.assertEqual(reopened.s['stage'], 'deposit')
        self.events.assert_called_once()
        self.dev.click.assert_called_once()

    def test_legacy_close_checkpoint_requires_corrosion_receipt_for_deposit(self):
        for operation, stage in (('腐蚀', 'deposit'), ('开箱', 'scan')):
            with self.subTest(operation=operation):
                self.worker.persist(stage='close_result', last_receipt={'operation': operation})
                cube.close_result(self.worker, self.ready)
                self.assertEqual(self.worker.s['stage'], stage)
        self.dev.click.assert_not_called()
        self.events.assert_not_called()
