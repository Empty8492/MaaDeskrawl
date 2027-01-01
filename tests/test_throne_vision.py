"""Offline battle-window recognition tests with no input device or screenshots."""

import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl.throne_vision import BattleVision


def battle_frame(*, map_button=True, follower=True):
    frame = np.zeros((213, 765, 3), dtype=np.uint8)
    frame[23:55, 7:758] = (182, 217, 235)
    frame[55:58, 7:758] = (128, 176, 205)
    frame[59:210, 7:758] = (110, 120, 98)
    left = 61 if map_button else 20
    frame[28:50, left:left + 46] = (143, 111, 79)
    frame[28:50, left + 47:left + 106] = (20, 154, 227)
    cv2.putText(frame, "8-7", (left + 55, 47), cv2.FONT_HERSHEY_SIMPLEX, .6, (29, 26, 28), 2)
    if follower:
        frame[120:136, 178:220] = (26, 36, 51)
        cv2.putText(frame, "0/20", (183, 132), cv2.FONT_HERSHEY_SIMPLEX, .37, (218, 235, 242), 1)
    return frame


def add_sign(frame, *, left=290, first_clear=False):
    top = 84
    frame[top:top + 66, left:left + 225] = (29, 26, 28)
    frame[top + 3:top + 6, left + 3:left + 222] = (45, 63, 90)
    frame[top + 8:top + 11, left + 8:left + 217] = (152, 182, 200)
    frame[top + 11:top + 59, left + 8:left + 217] = (182, 217, 235)
    for x in (left + 14, left + 211):
        cv2.circle(frame, (x, top + 14), 3, (46, 56, 165), -1)
    if first_clear:
        frame[top - 7:top + 17, left + 126:left + 238] = (232, 104, 169)
        frame[top - 5:top + 15, left + 128:left + 236] = (31, 21, 24)


def add_defeat_marker(frame):
    for x in (329, 357, 385, 413):
        frame[120:147, x:x + 25] = (83, 98, 255)


class BattleVisionTests(unittest.TestCase):
    def setUp(self):
        self.reader = Mock()
        self.vision = BattleVision(self.reader)

    def test_reads_shifted_header_and_visible_follower(self):
        self.reader._ocr.return_value = [("简单", .99), ("8-7", .99), ("0/20", .99)]
        for map_button in (True, False):
            with self.subTest(map_button=map_button):
                read = self.vision.read(battle_frame(map_button=map_button))
                self.assertEqual((read.level, read.difficulty, read.chapter, read.stage),
                                 ("简单 8-7", "简单", 8, 7))
                self.assertEqual((read.follower, read.follower_capacity), (0, 20))
                self.assertIsNone(read.banner)
                self.assertEqual(len(self.reader._ocr.call_args.args[0]), 3)

    def test_uniform_scaling_keeps_calibrated_geometry(self):
        self.reader._ocr.return_value = [("困难", .99), ("１０－１０", .99)]
        frame = cv2.resize(battle_frame(follower=False), None, fx=1.5, fy=1.5,
                           interpolation=cv2.INTER_NEAREST)
        result = self.vision.read(frame)
        self.assertEqual(result.level, "困难 10-10")
        self.assertIsNone(result.follower)

    def test_rejects_obscured_toolbar_and_unrelated_windows_before_ocr(self):
        obscured = battle_frame()
        obscured[22:58, :] = 0
        transparent = np.dstack((battle_frame(), np.zeros((213, 765), dtype=np.uint8)))
        for frame in (None, obscured, transparent, np.zeros((605, 695, 3), dtype=np.uint8)):
            self.assertIsNone(self.vision.read(frame))
        self.reader._ocr.assert_not_called()

    def test_middle_notification_does_not_hide_the_stage_badge(self):
        self.reader._ocr.return_value = [("简单", .99), ("8-7", .99)]
        frame = battle_frame(follower=False)
        frame[27:57, 238:526] = (35, 35, 35)
        result = self.vision.read(frame)
        self.assertEqual(result.level, "简单 8-7")
        self.assertFalse(result.partial)

    def test_inventory_overlap_preserves_battle_reading_below_verified_footer(self):
        frame = battle_frame()
        counter = frame[120:136, 178:220].copy()
        frame[120:136, 178:220] = (110, 120, 98)
        add_sign(frame, left=23)
        frame[134:150, 239:281] = counter
        frame[:111, 251:] = (90, 115, 144)
        frame[102:106, 251:] = (38, 58, 90)
        frame[106:109, 251:] = (23, 36, 58)
        frame[109:111, 251:] = (29, 26, 28)
        frame[76:92, 400:442] = counter
        self.reader._ocr.return_value = [("简单", .99), ("8-7", .99), ("0/20", .99)]
        result = self.vision.read(frame)
        self.assertTrue(result.partial)
        self.assertEqual((result.level, result.follower, result.follower_capacity), ("简单 8-7", 0, 20))
        self.assertIsNone(result.banner)
        self.assertFalse(result.banner_visible)
        self.assertIsNone(result.first_clear)
        self.assertEqual(len(self.reader._ocr.call_args.args[0]), 3)

    def test_unknown_overlap_only_accepts_a_counter_in_the_left_field(self):
        frame = battle_frame()
        counter = frame[120:136, 178:220].copy()
        frame[120:136, 178:220] = (110, 120, 98)
        frame[120:136, 123:165] = counter
        frame[120:136, 300:342] = counter
        frame[:108, 251:] = (80, 90, 100)
        self.reader._ocr.return_value = [("简单", .99), ("8-7", .99), ("4/20", .99)]
        result = self.vision.read(frame)
        self.assertTrue(result.partial)
        self.assertEqual(result.follower, 4)
        self.assertEqual(len(self.reader._ocr.call_args.args[0]), 3)

    def test_partial_frame_requires_a_verified_stage_even_with_a_counter(self):
        frame = battle_frame()
        frame[120:136, 123:165] = frame[120:136, 178:220]
        frame[:111, 251:] = (80, 90, 100)
        self.reader._ocr.return_value = [("?", .99), ("8-7", .99), ("4/20", .99)]
        self.assertIsNone(self.vision.read(frame))

    def test_unreadable_level_does_not_erase_valid_follower(self):
        self.reader._ocr.return_value = [("简单", .99), ("8-17", .99), ("13/20", .99)]
        result = self.vision.read(battle_frame())
        self.assertIsNone(result.level)
        self.assertEqual((result.follower, result.follower_capacity), (13, 20))

    def test_low_confidence_and_impossible_counts_are_unknown(self):
        self.reader._ocr.return_value = [("简单", .93), ("8-7", .99), ("21/20", .99)]
        self.assertIsNone(self.vision.read(battle_frame()))

    def test_different_follower_candidates_leave_the_count_unknown(self):
        frame = battle_frame()
        frame[120:136, 124:166] = frame[120:136, 178:220]
        self.reader._ocr.return_value = [
            ("简单", .99), ("8-7", .99), ("0/20", .99), ("3/20", .99),
        ]
        result = self.vision.read(frame)
        self.assertEqual(result.level, "简单 8-7")
        self.assertIsNone(result.follower)

    def test_visible_result_has_its_own_stage_and_exact_duration(self):
        self.reader._ocr.return_value = [
            ("简单", .99), ("8-7", .99), ("8-6 通关", .99), ("2:38.28", .99), ("+1,234", .99),
        ]
        frame = battle_frame(follower=False)
        add_sign(frame, left=53)
        result = self.vision.read(frame)
        self.assertEqual(result.level, "简单 8-7")
        self.assertEqual(result.banner, {"kind": "通关", "level": "简单 8-6",
                                         "seconds": 158.28, "gold": 1234})

    def test_failure_does_not_assign_an_unrelated_clock_or_coin(self):
        self.reader._ocr.return_value = [
            ("简单", .99), ("8-8", .99), ("8-9 战败", .99), ("2:75.51", .99), ("+142", .65),
        ]
        frame = battle_frame(follower=False)
        add_sign(frame)
        self.assertEqual(self.vision.read(frame).banner, {"kind": "战败", "level": "简单 8-9"})

    def test_terminal_defeat_alert_reads_the_current_stage_without_metrics(self):
        self.reader._ocr.return_value = [("简单", .99), ("9-3", .99), ("战斗失败", .99)]
        frame = battle_frame(follower=False)
        add_defeat_marker(frame)
        result = self.vision.read(frame)
        self.assertTrue(result.banner_visible)
        self.assertEqual(result.banner_level, "简单 9-3")
        self.assertEqual(result.banner, {"kind": "战败", "level": "简单 9-3", "detail": "战斗失败"})

    def test_large_red_non_result_text_is_not_a_defeat(self):
        self.reader._ocr.return_value = [("简单", .99), ("9-3", .99), ("烈焰灼烧", .99)]
        frame = battle_frame(follower=False)
        add_defeat_marker(frame)
        self.assertIsNone(self.vision.read(frame).banner)

    def test_terminal_defeat_alert_is_not_read_in_partial_mode(self):
        self.reader._ocr.return_value = [("简单", .99), ("9-3", .99)]
        frame = battle_frame(follower=False)
        frame[:111, 251:] = (80, 90, 100)
        add_defeat_marker(frame)
        result = self.vision.read(frame)
        self.assertTrue(result.partial)
        self.assertIsNone(result.banner)
        self.assertEqual(len(self.reader._ocr.call_args.args[0]), 2)

    def test_first_clear_is_a_separate_notice(self):
        self.reader._ocr.return_value = [
            ("简单", .99), ("8-10", .99), ("8-10 通关", .99), ("3:04.06", .99), ("+384", .99),
            ("首通 · 史诗蛋", .99),
        ]
        frame = battle_frame(follower=False)
        add_sign(frame, first_clear=True)
        result = self.vision.read(frame)
        self.assertEqual(result.first_clear, {"level": "简单 8-10", "reward": "史诗蛋"})
        self.assertNotIn("reward", result.banner)

    def test_partly_obscured_sign_keeps_only_its_readable_stage(self):
        self.reader._ocr.return_value = [
            ("简单", .99), ("8-7", .99), ("8-6", .97), ("2:38.28", .99), ("+234", .99),
        ]
        frame = battle_frame(follower=False)
        add_sign(frame)
        result = self.vision.read(frame)
        self.assertTrue(result.banner_visible)
        self.assertEqual(result.banner_level, "简单 8-6")
        self.assertIsNone(result.banner)

    def test_weaker_complete_title_requires_an_adjacent_stage(self):
        frame = battle_frame(follower=False)
        add_sign(frame)
        self.reader._ocr.return_value = [
            ("简单", .99), ("8-7", .99), ("8-6通关", .83), ("", 0), ("", 0),
        ]
        self.assertEqual(self.vision.read(frame).banner, {"kind": "通关", "level": "简单 8-6"})
        self.reader._ocr.return_value[2] = ("8-5通关", .83)
        self.assertIsNone(self.vision.read(frame).banner)

    def test_result_like_text_without_a_sign_is_never_read_as_a_banner(self):
        self.reader._ocr.return_value = [("简单", .99), ("8-7", .99)]
        frame = battle_frame(follower=False)
        frame[100:120, 320:450] = (182, 217, 235)
        self.assertIsNone(self.vision.read(frame).banner)
        self.assertEqual(len(self.reader._ocr.call_args.args[0]), 2)


if __name__ == "__main__":
    unittest.main()
