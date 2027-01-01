"""Offline close-control tests for the calibrated Throne panels."""

import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl.throne_panels import CLOSE, SIZES, Panels, _close_mark, _active_rows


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


class HeroRosterTests(unittest.TestCase):
    def setUp(self):
        self.reader = Mock()
        self.panels = Panels(self.reader)
        self.frame = hero_frame()
        mark(self.frame, X_STROKES, (221, 240, 248))
        self.frame[700:717,390:401] = (55, 210, 240)

    def replies(self, *middle):
        lines = [("英雄", "英雄·技能", "圣光祭司", "Lv.13/30", "16252"), *middle,
                 ("圣光束缚", "Lv.12", "82"), ("圣光鼓舞", "Lv.12", "82")]
        self.reader._ocr.side_effect = [[(s, .99) for s in row] for row in lines]

    def test_yellow_above_hint_exposes_scroll_evidence_without_clicks(self):
        self.frame[59:77,38:195] = (55, 210, 240)
        for count in (1, 2, 4):
            with self.subTest(count=count):
                self.replies((f"上方 {count} 位",))
                panel = self.panels.identify(self.frame)
                self.assertEqual(panel.page, "skills")
                self.assertEqual(panel.data["roster_above"], count)
                self.assertEqual(panel.data["roster"], [])
                self.assertEqual(set(panel.buttons), {"close"})

    def test_red_roster_notice_is_not_an_unlock_or_skill_target(self):
        self.frame[59:77,38:195] = (53,57,229)
        self.replies(("上方4位",))
        panel=self.panels.identify(self.frame)
        self.assertEqual(panel.data["roster_above"],4)
        self.assertEqual(set(panel.buttons),{"close"})

    def test_hint_crop_avoids_the_overlapping_hero_name(self):
        self.frame[59:77,38:195] = (55, 210, 240)
        self.frame[73:76,96:148] = (25, 33, 43)
        self.replies(("上方1位",))
        panel = self.panels.identify(self.frame)
        hint = self.reader._ocr.call_args_list[1].args[0][0]
        self.assertEqual(hint.shape, (36, 156))
        self.assertTrue(np.all(hint > 150))
        self.assertEqual(panel.data["roster_above"], 1)
        self.assertEqual(set(panel.buttons), {"close"})

    def test_unverified_hint_does_not_enable_scroll_or_skill_targets(self):
        self.replies()
        panel = self.panels.identify(self.frame)
        self.assertNotIn("roster_above", panel.data)
        self.assertEqual(set(panel.buttons), {"close"})

        self.frame[59:77,38:195] = (55, 210, 240)
        self.replies(("上方20位",))
        panel = self.panels.identify(self.frame)
        self.assertNotIn("roster_above", panel.data)
        self.assertEqual(set(panel.buttons), {"close"})

    def test_only_four_numbered_active_heroes_unlock_targets(self):
        self.frame[57:70,25:38] = (55, 210, 240)
        for i in (1, 2, 3):
            self.frame[57+i*79:70+i*79,25:38] = (221, 240, 248)
        names = ("狂战士", "赤焰法师", "圣光祭司", "暗夜游侠")
        self.replies(("1", "2", "3", "4"), names)
        panel = self.panels.identify(self.frame)
        self.assertEqual(panel.data["roster"], list(names))
        self.assertIn("hero/圣光祭司", panel.buttons)
        self.assertIn("skill/圣光祭司/圣光束缚", panel.buttons)

        self.replies(("3", "4", "1", "2"))
        panel = self.panels.identify(self.frame)
        self.assertEqual(panel.data["roster"], [])
        self.assertEqual(set(panel.buttons), {"close"})

        self.replies(("1", "2", "3", "4"), ("狂战士", "赤焰法师", "圣光祭司", "圣光祭司"))
        panel = self.panels.identify(self.frame)
        self.assertEqual(panel.data["roster"], [])
        self.assertEqual(set(panel.buttons), {"close"})


class CloseMarkTests(unittest.TestCase):
    def test_four_character_hero_excludes_information_glyph(self):
        panels=Panels(Mock())
        frame=hero_frame()
        mark(frame,X_STROKES,(221,240,248))
        panels.read=Mock(side_effect=[
            ["英雄","英雄·技能","圣光祭司日","Lv.14/30","12,685"],
            ["圣光祭司","圣光祭"],
            ["圣光束缚","Lv.12","82"],["圣光鼓舞","Lv.12","82"]])
        p=panels.identify(frame)
        self.assertEqual(p.data["hero"],"圣光祭司")
        self.assertEqual(p.data["roster"],[])
        self.assertEqual(set(p.buttons),{"close"})

    def test_bench_selection_cannot_supply_the_four_team_indices(self):
        frame = hero_frame()
        frame[59:77,38:195] = (55,210,240)
        self.assertFalse(_active_rows(frame))
        frame = hero_frame()
        frame[57:70,25:38] = (55,210,240)
        for i in (1,2,3):
            frame[57+i*79:70+i*79,25:38] = (221,240,248)
        self.assertTrue(_active_rows(frame))
        frame[54+79:73+79,22:41] = 0
        self.assertFalse(_active_rows(frame))

    def test_narrow_history_count_requires_blank_margins(self):
        reader = Panels(Mock())
        a = np.full((695,605,3),230,np.uint8)
        for extra, value in ((False,"5"),(False,"18"),(True,"18")):
            if extra:
                a[123,210] = 0
            reader.read=Mock(side_effect=[["星辉管家","收取保护","收取保护"],["","",""],
                                          ["自动收取","",""],[value],[]])
            p = Mock(buttons={},data={})
            self.assertTrue(reader._butler(a,p))
            self.assertEqual(p.page,"history")
            self.assertEqual(p.data.get("collected_total"),None if extra else int(value))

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
