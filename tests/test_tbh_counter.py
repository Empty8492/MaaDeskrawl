"""Synthetic TBH quantity badges on plain and bright pixel art."""
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl import tbh_harvest as harvest
from deskrawl.lootreader import LootReader


def badge(number, width):
    canvas = np.zeros((80, 80), np.uint8)
    cv2.putText(canvas, number, (5, 66), cv2.FONT_HERSHEY_SIMPLEX, 2.8, 255, 5, cv2.LINE_AA)
    x, y, w, h = cv2.boundingRect((canvas >= 24).astype(np.uint8))
    return cv2.resize(canvas[y:y + h, x:x + w], (width, 10), interpolation=cv2.INTER_AREA)


def pale_sprite():
    tile = np.full((45, 45, 3), 25, np.uint8)
    tile[36:38, 32:36] = 174
    tile[36:38, 36] = 220
    return tile


def faint_two():
    number = badge('2', 7)
    number[-2:] = np.minimum(number[-2:], 138)
    return number


def dim_twin_badge():
    tile = np.full((45, 45, 3), 25, np.uint8)
    leading = badge('1', 4)
    trailing = np.minimum(leading, 244)
    trailing.flat[int(leading.argmax())] = 255
    tile[30:40, 24:28] = leading[:, :, None]
    tile[30:40, 33:37] = trailing[:, :, None]
    return tile


class CounterReading(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = LootReader()

    def test_pale_sprite_without_badge_counts_as_one(self):
        reader = Mock()
        self.assertEqual(harvest.read_quantity(pale_sprite(), reader), 1)
        reader._ocr.assert_not_called()

    def test_faint_stroke_in_badge_is_recovered(self):
        before = pale_sprite()
        after = before.copy()
        after[30:40, 32:39] = faint_two()[:, :, None]
        self.assertEqual(harvest.read_quantity(after, self.reader), 2)
        self.assertEqual(harvest.inventory_changes(((True,), [before]), ((True,), [after]), self.reader),
                         [dict(slot=1, count=1, stacked=True)])

    def test_bright_art_next_to_badge_is_excluded(self):
        tile = np.full((45, 45, 3), 25, np.uint8)
        tile[26:38, 25:29] = 163
        tile[26:29, 25:29] = 175
        tile[30:40, 32:39] = badge('2', 7)[:, :, None]
        self.assertEqual(harvest.read_quantity(tile, self.reader), 2)

    def test_unreadable_bright_mark_stays_unknown(self):
        tile = pale_sprite()
        tile[36:38, 36] = 240
        reader = Mock()
        self.assertIsNone(harvest.read_quantity(tile, reader))
        reader._ocr.assert_not_called()

    def test_conflicting_rereads_stay_unknown(self):
        tile = pale_sprite()
        tile[30:40, 32:39] = faint_two()[:, :, None]
        reader = Mock()
        reader._ocr.side_effect = [[('7', .88), ('7', .92)], [('2', .99)] * 2 + [('7', .99)] * 2]
        self.assertIsNone(harvest.read_quantity(tile, reader))
        self.assertEqual([len(call.args[0]) for call in reader._ocr.call_args_list], [2, 4])

    def test_reread_does_not_drop_a_preceding_digit(self):
        tile = np.full((45, 45, 3), 25, np.uint8)
        tile[30:40, 26:30] = badge('1', 4)[:, :, None]
        tile[30:40, 32:39] = faint_two()[:, :, None]
        reader = Mock()
        reader._ocr.side_effect = [[('12', .83), ('12', .85)], [('2', .99)] * 4]
        self.assertIsNone(harvest.read_quantity(tile, reader))
        reader._ocr.assert_called_once()

    def test_wide_gap_after_narrow_one_preserves_the_whole_badge(self):
        tile = np.full((45, 45, 3), 25, np.uint8)
        tile[30:40, 24:28] = badge('1', 4)[:, :, None]
        for digit in ('0', '3'):
            with self.subTest(digit=digit):
                tile[30:40, 32:39] = badge(digit, 7)[:, :, None]
                self.assertEqual(harvest.read_quantity(tile, self.reader), int('1' + digit))

    def test_wide_gap_requires_agreement_on_the_whole_badge(self):
        tile = np.full((45, 45, 3), 25, np.uint8)
        tile[30:40, 24:28] = badge('1', 4)[:, :, None]
        tile[30:40, 32:39] = badge('3', 7)[:, :, None]
        reader = Mock()
        reader._ocr.side_effect = [[('1', .99)] * 2, [('13', .99)] * 2 + [('18', .99)] * 2, [('3', .99)] * 2]
        self.assertIsNone(harvest.read_quantity(tile, reader))
        self.assertEqual([len(call.args[0]) for call in reader._ocr.call_args_list], [2, 4])

    def test_pair_of_ones_keeps_five_pixel_gap(self):
        tile = np.full((45, 45, 3), 25, np.uint8)
        for x in (24, 33):
            tile[30:40, x:x+4] = badge('1', 4)[:, :, None]
        self.assertEqual(harvest.read_quantity(tile, self.reader), 11)
        reader = Mock()
        reader._ocr.side_effect = [[('1', .99)] * 2, [('17', .99)] * 4]
        self.assertIsNone(harvest.read_quantity(tile, reader))

    def test_dim_narrow_last_one_keeps_confirmed_nine_to_eleven_stack(self):
        before = np.full((45, 45, 3), 25, np.uint8)
        before[30:40, 32:39] = badge('9', 7)[:, :, None]
        after = dim_twin_badge()
        self.assertEqual(harvest.inventory_changes(((True,), [before]), ((True,), [after]), self.reader),
                         [dict(slot=1, count=2, stacked=True)])

    def test_dim_twin_disagreement_cannot_fall_back_to_the_last_one(self):
        for tail, full in (
            ([('1', .99), ('7', .99)], []),
            ([('1', .99)] * 2, [('11', .99)] * 2 + [('1', .99)] * 2),
        ):
            with self.subTest(tail=tail, full=full):
                reader = Mock()
                reader._ocr.side_effect = [[('1', .99)] * 2, tail] + ([full] if full else [])
                self.assertIsNone(harvest.read_quantity(dim_twin_badge(), reader))
                self.assertEqual([len(call.args[0]) for call in reader._ocr.call_args_list],
                                 [2, 2, 4] if full else [2, 2])
