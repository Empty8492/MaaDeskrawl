"""Synthetic UI samples. No local player captures or input."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from deskrawl import rift_vision as rift, vision


class ScaleTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((*vision.SHAPE, 3), np.uint8)

    def test_tier_requires_both_digits_and_the_purple_label(self):
        patch50 = self.frame[995:1015, 1627:1668]
        ref = rift.template("hud50")
        patch50[:] = cv2.GaussianBlur(ref, (3, 3), .42)
        self.assertTrue(rift.hud(self.frame))
        for start, end in ((6, 16), (17, 24), (25, 35)):
            with self.subTest(start=start):
                patch50[:] = ref
                patch50[:, start:end] = 0
                self.assertFalse(rift.hud(self.frame))
        patch50[:] = cv2.cvtColor(cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        self.assertFalse(rift.hud(self.frame))

    def test_dropdown_must_include_repeat_text_and_arrow(self):
        roi = self.frame[896:918, 201:320]
        ref = vision.template('repeat')
        roi[:] = cv2.GaussianBlur(ref, (3, 3), .8)
        self.assertFalse(vision.repeat(self.frame))
        with patch.object(vision, 'combat_log', return_value=True):
            self.assertTrue(vision.repeat(self.frame))
            roi[3:19, 4:51] = 0
            self.assertFalse(vision.repeat(self.frame))
            roi[:] = ref
            roi[3:19, 94:111] = 0
            self.assertFalse(vision.repeat(self.frame))
