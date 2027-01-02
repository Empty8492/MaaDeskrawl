"""Offline checks for changing the recipe of a verified empty TBH cube."""
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import automation, tbh_cube as cube, tbh_vision as vision
from deskrawl.device import Blocked
from deskrawl.tbh_worker import TBHWorker


def stamp(frame, name, center):
    glyph = vision.template(name)
    height, width = glyph.shape[:2]
    x, y = center[0] - width // 2, center[1] - height // 2
    frame[y:y + height, x:x + width] = glyph


class SynthesisSwitchTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.dev = Mock()
        self.w = TBHWorker(self.dev, Mock(), root / 'tbh')
        self.w.persist(stage='corrode')
        automation.save_settings(root, {'tbh_auto_corrode': True})
        self.title = (200, 24)
        self.arrow = (205, 79)
        self.corrosion = (149, 177)
        self.closed = np.zeros((360, 400, 3), np.uint8)
        stamp(self.closed, 'cube-title', self.title)
        stamp(self.closed, 'cube-empty', (200, 236))
        self.closed[162:311, 168:184] = (25, 100, 190)
        self.closed[162:311, 216:232] = (25, 100, 190)
        self.menu = self.closed.copy()
        self.menu[98:311, 44:219] = (30, 35, 95)
        self.header = [vision.Word('合成', 132, 79, .99)]
        self.rows = [vision.Word(text, 149, y, .99) for text, y in
                     [('合成', 112), ('炼金术', 145), ('腐蚀', 177), ('制作', 209)]]
        self.menu_words = self.header + self.rows
        self.w.text.words = Mock(side_effect=self.words)
        self.dev.frame.return_value = self.closed

    def words(self, frame, region=None):
        words = self.menu_words if frame is self.menu else self.header
        if region is None:
            return words
        left, top, right, bottom = region
        return [word for word in words if left <= word.x < right and top <= word.y < bottom]

    def test_empty_slot_interiors_allow_a_delayed_menu_in_the_same_turn(self):
        self.assertIsNone(vision.locate(self.closed, 'cube-empty'))
        self.dev.frame.side_effect = [self.closed, self.closed, self.menu]
        changed = self.menu.copy()
        changed[190:205, 239:254] = 80
        self.assertFalse(cube.synthesis_slots_empty(changed, self.title, menu_open=True))

        def click(point, guard):
            if point == self.arrow:
                self.assertTrue(guard(self.closed))
                self.assertFalse(guard(self.menu))
            else:
                self.assertEqual(point, self.corrosion)
                self.assertTrue(guard(self.menu))
                self.assertFalse(guard(self.closed))
                self.assertFalse(guard(changed))

        self.dev.click.side_effect = click
        self.assertFalse(self.w.act(pickup=True))
        self.assertEqual([call.args[0] for call in self.dev.click.call_args_list],
                         [self.arrow, self.corrosion])
        self.assertIsNone(self.w.s.get('pending'))
        self.dev.key.assert_not_called()

    def test_every_slot_is_checked_before_opening_and_existing_menu_cannot_select(self):
        for row in range(3):
            for col in range(3):
                with self.subTest(row=row, col=col):
                    loaded = self.closed.copy()
                    x, y = 128 + col * 48 + 20, 162 + row * 48 + 20
                    loaded[y:y + 8, x:x + 8] = 60
                    self.assertFalse(cube.synthesis_slots_empty(loaded, self.title))
        self.dev.frame.return_value = self.menu
        self.assertFalse(self.w.act())
        self.assertEqual(self.w.s['reason'], '切换魔方配方前未确认九格为空')
        self.dev.click.assert_not_called()

    def test_wrong_menu_row_cannot_select(self):
        self.menu_words = self.header + [word for word in self.rows if word.text != '腐蚀']
        self.menu_words.append(vision.Word('腐蚀', 149, 189, .99))
        self.dev.frame.side_effect = [self.closed, self.menu]
        clock = Mock(monotonic=Mock(side_effect=[0, 2]))
        with patch.object(cube, 'time', clock):
            with self.assertRaisesRegex(Blocked, '未核实合成下拉菜单'):
                self.w.act()
        self.dev.click.assert_called_once()
        self.assertEqual(self.dev.click.call_args.args[0], self.arrow)

    def test_legacy_template_controls_still_accept_a_visible_empty_grid(self):
        stamp(self.closed, 'cube-empty', (200, 236))
        stamp(self.closed, 'cube-recipe-menu', self.arrow)
        self.header = [vision.Word('炼金术', 132, 79, .99)]
        self.assertFalse(self.w.act())
        self.dev.click.assert_called_once()
        point, guard = self.dev.click.call_args.args
        self.assertEqual(point, self.arrow)
        self.assertTrue(guard(self.closed))
        self.assertFalse(guard(self.menu))
