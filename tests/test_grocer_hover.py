"""Offline grocer recognition using the existing glyphs on synthetic scenery."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import merchant, vision
from deskrawl.device import Blocked
from deskrawl.lootreader import LootReader


POINT = (170, 180)
OLD_SEARCH = (54, 37, 275, 172)


def synthetic_hover():
    frame = np.zeros((270, 370, 3), dtype=np.uint8)
    label = vision.template('grocer')
    rows, cols = np.indices(label.shape[:2])
    blue, green, red = label.astype(np.int16).transpose(2, 0, 1)
    white = (rows < 20) & (label.min(axis=2) >= 112) & (np.ptp(label, axis=2) <= 38)
    orange = (rows >= 24) & (red >= 80) & (red - green >= 15) & (green - blue >= 10)

    sign = frame[99:139, 119:215]
    sign[:] = (0, 21, 9)
    sign[:, :, 0] = np.where((rows // 3 + cols // 4) % 2, 250, 50)
    sign[white | orange] = label[white | orange]
    return frame


class GrocerHoverTest(TestCase):
    def test_existing_template_still_works_without_ocr(self):
        frame = np.zeros((270, 370, 3), dtype=np.uint8)
        frame[99:139, 119:215] = vision.template('grocer')
        reader = Mock()
        self.assertTrue(merchant._grocer_hover(frame, POINT, reader))
        reader._ocr.assert_not_called()

    def test_reads_both_colored_lines_against_different_scenery(self):
        frame = synthetic_hover()
        self.assertLessEqual(vision.locate(frame, 'grocer', OLD_SEARCH)[0], .83)
        self.assertTrue(merchant._grocer_hover(frame, POINT, LootReader()))

    def test_requires_complete_text_and_independent_confidence(self):
        frame = synthetic_hover()
        for name, name_score, role, role_score in (
            ('商人英格丽', .99, '杂货商人', .99),
            ('商人英格丽德', .99, '杂货商', .99),
            ('商人英格丽德', .97, '杂货商人', .99),
            ('商人英格丽德', .99, '杂货商人', .97),
        ):
            with self.subTest(name=name, name_score=name_score, role=role, role_score=role_score):
                reader = Mock()
                reader._ocr.return_value = [(name, name_score), (role, role_score)]
                self.assertFalse(merchant._grocer_hover(frame, POINT, reader))
                reader._ocr.assert_called_once()

    def test_rejects_red_role_and_displaced_labels_before_ocr(self):
        frame = synthetic_hover()
        red_role = frame.copy()
        red_role[121:143, 130:203, 1] = red_role[121:143, 130:203, 0]
        reader = Mock()
        self.assertFalse(merchant._grocer_hover(red_role, POINT, reader))
        self.assertFalse(merchant._grocer_hover(frame, (170, 205), reader))
        reader._ocr.assert_not_called()

    def test_enter_shop_rechecks_labels_in_the_click_guard(self):
        hovered = synthetic_hover()
        changed = hovered.copy()
        changed[121:143, 130:203] = 0
        reader = Mock()
        reader._ocr.return_value = [('商人英格丽德', .99), ('杂货商人', .99)]
        dev = Mock()
        app = SimpleNamespace(dev=dev, reader=reader, frame=Mock(side_effect=[changed, hovered]))

        def check_click(point, verify):
            self.assertEqual(point, POINT)
            self.assertFalse(verify(changed))
            raise Blocked('候选画面已改变')

        dev.click.side_effect = check_click
        with patch('deskrawl.town.roof', return_value=(615, 174)), \
                patch.object(merchant, 'shop', return_value=False), \
                patch.object(merchant, 'trade_menu', return_value=False), \
                patch.object(merchant, 'pause'), self.assertRaisesRegex(Blocked, '候选画面已改变'):
            merchant.enter_shop(app)
        dev.hover.assert_called_once_with(POINT)
        dev.click.assert_called_once()
