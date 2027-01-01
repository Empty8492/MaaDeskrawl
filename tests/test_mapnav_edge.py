"""Synthetic selected map cards with the World Map banner over the title."""

import unittest

import cv2
import numpy as np

from deskrawl import mapnav


def _paste(frame, name, point):
    x, y = point
    glyph = mapnav._template(name, color=True)
    height, width = glyph.shape[:2]
    frame[y:y + height, x:x + width] = glyph


def _selected_card(offset=(-455, 35)):
    frame = np.zeros((720, 1000, 3), dtype=np.uint8)
    dx, dy = offset
    x, y = 529 + 506 + dx, 21 + 16 + dy
    for name, ox, oy in (
        ("gray_crown_name", 0, 0), ("stage_four", 82, 2),
        ("detail_enemy", 3, 52), ("special_drops", 12, 253),
        ("go_label", 23, 336), ("go_corner", -66, 329),
    ):
        _paste(frame, name, (x + ox, y + oy))
    frame[y:y + 8, x:x + 96] = 0
    frame[[y - 9, y - 5], x + 134:x + 160] = 160
    for name, ox, oy in (
        ("world_map", 900, 9), ("map_close", 1358, 28), ("map_corner", 532, 22),
        ("inferno_icon", 698, 43), ("inferno_label", 647, 94),
    ):
        _paste(frame, name, (ox + dx, oy + dy))
    return frame, (x, y)


class MapBannerEdgeTest(unittest.TestCase):
    def test_translated_card_ignores_only_the_registered_banner_lettering(self):
        for offset in ((-455, 35), (-419, 66)):
            with self.subTest(offset=offset):
                frame, (x, y) = _selected_card(offset)
                self.assertTrue(mapnav._extra_title_text(frame, (x, y), (x + 82, y + 2), False))
                observation = mapnav.analyze(frame)
                self.assertTrue(observation["inferno"])
                self.assertTrue(observation["gray4"])
                self.assertFalse(observation["hover4"])
                self.assertEqual(observation["go"], (x + 47, y + 350))

    def test_extra_digits_are_rejected_in_the_prefix_gap_and_suffix(self):
        for where in ("prefix", "gap", "suffix"):
            with self.subTest(where=where):
                frame, (x, y) = _selected_card()
                if where == "gap":
                    cv2.line(frame, (x + 79, y + 8), (x + 79, y + 20), (0, 160, 230), 1)
                else:
                    _paste(frame, "stage_four", (x - 30 if where == "prefix" else x + 97, y + 2))
                observation = mapnav.analyze(frame)
                self.assertTrue(observation["inferno"])
                self.assertFalse(observation["gray4"])
                self.assertIsNone(observation["go"])

    def test_requires_the_visible_name_digit_detail_trim_and_inferno(self):
        frame, (x, y) = _selected_card()
        for area in (
            np.s_[y + 8:y + 23, x:x + 74], np.s_[y + 8:y + 23, x + 82:x + 95],
            np.s_[y + 52:y + 71, x + 3:x + 36], np.s_[y + 253:y + 273, x + 12:x + 80],
            np.s_[y - 9:y + 2, x + 134:x + 160],
            np.s_[129:145, 192:222],  # Inferno label at the fixture's default offset.
        ):
            with self.subTest(area=area):
                changed = frame.copy()
                changed[area] = 0
                observation = mapnav.analyze(changed)
                self.assertFalse(observation["gray4"])
                self.assertIsNone(observation["go"])

    def test_recognized_card_requires_an_active_button(self):
        frame, (x, y) = _selected_card()
        label = frame[y + 336:y + 364, x + 23:x + 71]
        label[:] = cv2.cvtColor(cv2.cvtColor(label, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        observation = mapnav.analyze(frame)
        self.assertTrue(observation["gray4"])
        self.assertIsNone(observation["go"])
