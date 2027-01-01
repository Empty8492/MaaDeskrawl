"""Offline close-control tests for the calibrated Throne panels."""

import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl.throne_panels import CLOSE, SIZES, Panels, _close_mark


def hero_frame():
    width, height = SIZES["heroes"]
    frame = np.empty((height, width, 3), dtype=np.uint8)
    frame[:] = (29, 26, 28)
    return frame


def mark(frame, segments, color):
    x, y = CLOSE["heroes"]
    for start, end in segments:
        cv2.line(frame, (x + start[0], y + start[1]), (x + end[0], y + end[1]), color, 2)


X_STROKES = (((-6, -6), (6, 6)), ((-6, 6), (6, -6)))


class CloseMarkTests(unittest.TestCase):
    def test_same_cross_in_normal_and_hover_colors(self):
        for color in ((221, 240, 248), (72, 198, 240), (245, 155, 72)):
            with self.subTest(color=color):
                frame = hero_frame()
                mark(frame, X_STROKES, color)
                self.assertTrue(_close_mark(frame, CLOSE["heroes"]))

    def test_single_slash_plus_and_disconnected_highlights_are_rejected(self):
        for strokes in (X_STROKES[:1], (((-6, 0), (6, 0)), ((0, -6), (0, 6))),
                        (((-6, -6), (-4, -4)), ((6, 6), (4, 4)),
                         ((-6, 6), (-4, 4)), ((6, -6), (4, -4)), ((0, 0), (0, 0)))):
            with self.subTest(strokes=strokes):
                frame = hero_frame()
                mark(frame, strokes, (72, 198, 240))
                self.assertFalse(_close_mark(frame, CLOSE["heroes"]))

    def test_solid_highlight_is_not_an_x(self):
        frame = hero_frame()
        x, y = CLOSE["heroes"]
        frame[y-7:y+8, x-7:x+8] = (72, 198, 240)
        self.assertFalse(_close_mark(frame, (x, y)))

    def test_colored_background_leaves_a_white_x_valid(self):
        frame = hero_frame()
        x, y = CLOSE["heroes"]
        frame[y-7:y+8, x-7:x+8] = (72, 198, 240)
        mark(frame, X_STROKES, (221, 240, 248))
        self.assertTrue(_close_mark(frame, (x, y)))

    def test_hover_does_not_bypass_the_panel_title(self):
        frame = hero_frame()
        mark(frame, X_STROKES, (72, 198, 240))
        reader = Mock()
        panels = Panels(reader)
        reader._ocr.return_value = [("宠物", .99), ("其他", .99), ("狂战士", .99),
                                    ("Lv.13/30", .99), ("7714", .99)]
        self.assertIsNone(panels.identify(frame))
        reader._ocr.return_value[0] = ("英雄", .99)
        found = panels.identify(frame)
        self.assertEqual(found.kind, "heroes")
        self.assertEqual(found.point("close"), CLOSE["heroes"])


if __name__ == "__main__":
    unittest.main()
