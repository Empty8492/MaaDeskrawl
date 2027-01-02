from pathlib import Path
import unittest

import cv2
import numpy as np

from deskrawl.mapnav import analyze


_ASSETS = Path(__file__).resolve().parents[1] / "assets" / "map"


def _paste(frame, name, x, y):
    data = np.frombuffer((_ASSETS / f"{name}.png").read_bytes(), np.uint8)
    template = cv2.imdecode(data, cv2.IMREAD_COLOR)
    height, width = template.shape[:2]
    frame[y:y + height, x:x + width] = template


def _frame(shell=(-480, 21), *, detail=True, digit=True, go=True):
    frame = np.zeros((720, 980, 3), dtype=np.uint8)
    dx, dy = shell
    for name, x, y in (
        ("world_map", 900, 9), ("map_close", 1358, 28), ("map_corner", 532, 22),
        ("inferno_label", 647, 94), ("inferno_icon", 698, 43), ("realm_name", 1231, 577),
    ):
        _paste(frame, name, x + dx, y + dy)

    if detail:
        for name, x, y in (
            ("gray_crown_name", 763, 112), ("card_corner", 864, 103),
            ("special_drops", 775, 365),
        ):
            _paste(frame, name, x + dx, y + dy)
        if digit:
            _paste(frame, "stage_four", 845 + dx, 114 + dy)
        if go:
            _paste(frame, "go_label", 786 + dx, 448 + dy)
            _paste(frame, "go_corner", 697 + dx, 441 + dy)
    return frame


class MapNavigationTests(unittest.TestCase):
    def test_fractional_inferno_requires_both_registered_anchors(self):
        frame = _frame()
        for x, y, w, h, shift in [(218,64,45,18,.5),(167,115,30,16,.375)]:
            patch = frame[y:y+h,x:x+w]
            patch[:] = cv2.warpAffine(patch, np.float32([[1,0,-shift],[0,1,-shift]]),
                                      (w,h),borderMode=cv2.BORDER_REPLICATE)
        self.assertTrue(analyze(frame)["inferno"])
        coast = frame.copy()
        coast[64:69,218:263] = 125
        self.assertTrue(analyze(coast)["inferno"])
        coast[70:82,230:251] //= 2
        self.assertFalse(analyze(coast)["inferno"])
        for area in (np.s_[64:82,218:263], np.s_[115:131,167:197]):
            dim = frame.copy()
            dim[area] //= 2
            self.assertFalse(analyze(dim)["inferno"])
            moved = frame.copy()
            moved[area] = np.roll(moved[area], 3, axis=1)
            self.assertFalse(analyze(moved)["inferno"])

    def test_visually_confirmed_card_and_button_move_with_frame(self):
        frame = _frame(shell=(-456, 56))
        before = frame.copy()
        self.assertEqual(analyze(frame), {
            "map": True, "inferno": True, "snowtown": False, "gray4": True,
            "hover4": False, "hero4": False,
            "go": (354, 518), "node": None, "candidates": [], "pan": None,
        })
        np.testing.assert_array_equal(frame, before)

    def test_unconfirmed_difficulty_disqualifies_card(self):
        frame = _frame()
        frame[115:131, 167:197] = 0
        result = analyze(frame)
        self.assertTrue(result["map"])
        self.assertFalse(result["inferno"])
        self.assertFalse(result["gray4"])
        self.assertIsNone(result["go"])

    def test_wrong_number_and_suffix_disqualify_card(self):
        wrong = _frame(digit=False)
        cv2.putText(wrong, "5", (365, 152), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 180, 220), 2)
        suffix = _frame()
        _paste(suffix, "stage_four", 379, 135)
        prefix = _frame(digit=False)
        cv2.line(prefix, (365, 136), (365, 152), (0, 180, 220), 2)
        _paste(prefix, "stage_four", 374, 135)
        for stage in (wrong, suffix, prefix):
            with self.subTest():
                result = analyze(stage)
                self.assertTrue(result["inferno"])
                self.assertFalse(result["gray4"])
                self.assertIsNone(result["go"])

    def test_selected_card_behind_world_map_banner_requires_visible_digit_and_anchors(self):
        frame = _frame(detail=False)
        x, y = 565, 58
        for name, dx, dy in (("gray_crown_name", 0, 0), ("stage_four", 82, 2),
                             ("card_corner", 101, -9), ("detail_enemy", 3, 52),
                             ("special_drops", 12, 253), ("go_label", 23, 336),
                             ("go_corner", -66, 329)):
            _paste(frame, name, x + dx, y + dy)
        frame[y:y + 8, x:x + 96] = 0
        self.assertEqual(analyze(frame)["go"], (x + 47, y + 350))
        for dx, dy in ((82, 8), (3, 52), (101, -9), (12, 253)):
            missing = frame.copy()
            missing[y + dy:y + dy + 17, x + dx:x + dx + 39] = 0
            self.assertFalse(analyze(missing)["gray4"])
        _paste(frame, "stage_four", x + 97, y + 2)
        self.assertFalse(analyze(frame)["gray4"])

    def test_banner_over_corner_requires_remaining_trim_and_all_four_labels(self):
        frame = _frame(detail=False)
        x,y = 524,58
        for name,dx,dy in (("gray_crown_name",0,0), ("stage_four",82,2),
                           ("detail_enemy",3,52), ("special_drops",12,253),
                           ("go_label",23,336), ("go_corner",-66,329)):
            _paste(frame,name,x+dx,y+dy)
        frame[y:y+8,x-46:x+96]=0
        frame[y-9:y+2,x+134:x+160]=0
        frame[[y-9,y-5],x+134:x+160]=160
        self.assertEqual(analyze(frame)["go"],(x+47,y+350))
        for dx,dy in ((0,8),(82,8),(3,52),(12,253),(134,-9)):
            missing=frame.copy()
            missing[y+dy:y+dy+18,x+dx:x+dx+39]=0
            self.assertFalse(analyze(missing)["gray4"])

    def test_fractional_digit_still_requires_complete_card(self):
        from deskrawl import mapnav
        from unittest.mock import patch
        frame = _frame()
        _paste(frame,"detail_enemy",286,185)
        near = mapnav._near
        def no_integer_digit(gray,name,*args):
            return None if name=="stage_four" else near(gray,name,*args)
        with patch.object(mapnav,"_near",side_effect=no_integer_digit):
            self.assertEqual(analyze(frame)["go"], (330,483))
            for x,y in ((365,135),(286,185),(295,386)):
                missing=frame.copy()
                missing[y:y+22,x:x+38]=0
                self.assertIsNone(analyze(missing)["go"])

    def test_hover_scale_preserves_the_verified_go_position(self):
        frame = _frame(go=False)
        _paste(frame, "go_corner", 215, 461)
        label = cv2.imdecode(np.fromfile(_ASSETS / "go_label.png", dtype=np.uint8), 1)
        hover = cv2.resize(label, None, fx=1.04, fy=1.04, interpolation=cv2.INTER_CUBIC)
        h, w = hover.shape[:2]
        frame[468:468 + h, 305:305 + w] = hover
        self.assertEqual(analyze(frame)["go"], (330, 483))
        frame[461:474, 215:239] = 0
        self.assertIsNone(analyze(frame)["go"])

    def test_small_hover_keeps_center_and_needs_both_corners(self):
        from deskrawl import mapnav
        from unittest.mock import patch
        frame = _frame(go=False)
        label = cv2.imdecode(np.fromfile(_ASSETS / "go_label.png", dtype=np.uint8), 1)
        hover = cv2.resize(label, None, fx=1.02, fy=1.02, interpolation=cv2.INTER_CUBIC)
        h,w = hover.shape[:2]
        frame[468:468+h,306:306+w] = hover
        _paste(frame,"go_corner",215,461)
        corner = cv2.copyMakeBorder(frame[461:474,215:238],3,3,3,3,cv2.BORDER_REPLICATE)
        frame[458:477,212:241] = corner
        frame[458:477,419:448] = cv2.flip(corner,1)
        near = mapnav._near
        def without_unscaled_label(gray,name,*args):
            if name=="go_label":
                return None
            return near(gray,name,*args)
        with patch.object(mapnav,"_near",side_effect=without_unscaled_label):
            self.assertEqual(analyze(frame)["go"], (330,483))
            for x in (215,422):
                missing=frame.copy()
                missing[461:474,x:x+23]=0
                self.assertIsNone(analyze(missing)["go"])

    def test_button_evidence_is_required_separately(self):
        missing = _frame(go=False)
        disabled = _frame()
        label = disabled[469:497, 306:354]
        label[:] = cv2.cvtColor(cv2.cvtColor(label, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        for frame in (missing, disabled):
            with self.subTest():
                result = analyze(frame)
                self.assertTrue(result["gray4"])
                self.assertIsNone(result["go"])

    def test_enemy_label_confirms_details_when_header_trim_changes(self):
        frame = _frame()
        frame[124:135, 384:443] = 0
        _paste(frame, "detail_enemy", 286, 185)
        result = analyze(frame)
        self.assertTrue(result["gray4"])
        self.assertEqual(result["go"], (330, 483))

    def test_snowtown_requires_castle_and_centered_name(self):
        frame = _frame(detail=False)
        _paste(frame, "snowtown_name", 419, 367)
        self.assertFalse(analyze(frame)["snowtown"])
        _paste(frame, "snowtown_castle", 444, 209)
        self.assertTrue(analyze(frame)["snowtown"])

        moved = _frame(detail=False)
        _paste(moved, "snowtown_name", 459, 387)
        _paste(moved, "snowtown_castle", 484, 229)
        self.assertFalse(analyze(moved)["snowtown"])

    def test_terrain_pan_yields_candidates_without_certifying_a_node(self):
        frame = _frame(detail=False)
        _paste(frame, "terrain_shore", 502, 239)
        _paste(frame, "terrain_inlet", 787, 338)
        cv2.line(frame, (648, 318), (660, 318), (12, 200, 30), 3)
        result = analyze(frame)
        self.assertTrue(result["inferno"])
        self.assertFalse(result["gray4"])
        self.assertIsNone(result["go"])
        self.assertIsNone(result["node"])
        self.assertEqual(result["candidates"], [(655, 318)])

        frame[338:382, 787:837] = 0
        self.assertEqual(analyze(frame)["candidates"], [])

    def test_terrain_pan_identifies_confirmed_pin_with_or_without_avatar(self):
        frame = _frame(detail=False)
        _paste(frame, "terrain_shore", 502, 239)
        _paste(frame, "terrain_inlet", 787, 338)
        cv2.line(frame, (467, 295), (480, 295), (12, 200, 30), 3)
        self.assertEqual(analyze(frame)["node"], (474, 295))
        self.assertFalse(analyze(frame)["hero4"])

        _paste(frame, "hero_marker", 459, 290)
        with_avatar = analyze(frame)
        self.assertEqual(with_avatar["node"], (474, 295))
        self.assertTrue(with_avatar["hero4"])
        self.assertFalse(with_avatar["hover4"])
        self.assertIsNone(with_avatar["go"])

    def test_hover_exact_stage_requires_no_button_and_rejects_other_digit(self):
        frame = _frame(detail=False)
        for name, x, y in (
            ("hover_name", 431, 188), ("hover_four", 516, 188),
            ("hover_materials", 330, 233), ("hover_drops", 463, 232),
        ):
            _paste(frame, name, x, y)
        hover = analyze(frame)
        self.assertTrue(hover["hover4"])
        self.assertFalse(hover["gray4"])
        self.assertIsNone(hover["go"])

        frame[188:209, 516:530] = 0
        cv2.putText(frame, "7", (516, 207), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (220, 220, 220), 2)
        wrong_hover = analyze(frame)
        self.assertFalse(wrong_hover["hover4"])
        self.assertIsNone(wrong_hover["go"])

    def test_fractional_title_candidate_alone_cannot_confirm_travel(self):
        from deskrawl import mapnav
        from unittest.mock import patch
        frame = _frame(detail=False)
        x,y = 380,180
        for name,dx,dy in (("gray_crown_name",0,0),("stage_four",82,2),
                           ("detail_enemy",3,52),("special_drops",12,253)):
            _paste(frame,name,x+dx,y+dy)
        find=mapnav._find
        def fractional(gray, name, threshold, region=None):
            if name=="gray_crown_name" and threshold >= .91:
                return None
            return find(gray, name, threshold, region)
        with patch.object(mapnav,"_find",side_effect=fractional):
            self.assertTrue(analyze(frame)["gray4"])
            self.assertIsNone(analyze(frame)["go"])
            for dx,dy in ((82,2),(3,52),(12,253)):
                missing=frame.copy()
                missing[y+dy:y+dy+18,x+dx:x+dx+28]=0
                self.assertFalse(analyze(missing)["gray4"])

    def test_compact_hover_above_map_needs_both_headings_and_exact_number(self):
        frame = _frame(shell=(-480,90),detail=False)
        for name, x, y in (("hover_name",431,80),("hover_four",516,80),
                           ("hover_materials",366,125),("hover_drops",517,124)):
            _paste(frame,name,x,y)
        from deskrawl import mapnav
        from unittest.mock import patch
        with patch.object(mapnav,"_terrain_offset",return_value=(-481,-27)), \
                patch.object(mapnav,"_visible_check",return_value=True):
            self.assertTrue(analyze(frame)["hover4"])
            for x,y in ((366,125),(517,124),(516,80)):
                missing=frame.copy()
                missing[y:y+18,x:x+30]=0
                self.assertFalse(analyze(missing)["hover4"])

    def test_compact_hover_subpixel_registration_checks_all_four_anchors(self):
        from deskrawl import mapnav
        from unittest.mock import patch
        frame = _frame(shell=(-480,90),detail=False)
        anchors = (("hover_name",431,80),("hover_four",516,80),
                   ("hover_materials",366,125),("hover_drops",517,124))
        for name, x, y in anchors:
            _paste(frame,name,x,y)
        original = mapnav._near
        def fractional(gray, name, *args, **kwargs):
            return None if name == "hover_drops" else original(gray, name, *args, **kwargs)
        def check(im):
            return mapnav._hovering_gray4(im,cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),(350,65,600,160))
        with patch.object(mapnav,"_near",side_effect=fractional):
            self.assertTrue(check(frame))
            for name, x, y in anchors:
                missing=frame.copy()
                missing[y:y+18,x:x+28]=0
                self.assertFalse(check(missing),name)

    def test_realm_recovers_fractional_frame_only_with_both_anchors(self):
        from deskrawl import mapnav
        frame = _frame(detail=False)
        frame[30:62,420:539]=0
        for x,y,name in ((878,49,"map_close"),(52,43,"map_corner")):
            h,w = mapnav._template(name).shape
            area=frame[y:y+h,x:x+w]
            area[:] = cv2.warpAffine(area,np.float32([[1,0,.4],[0,1,-.4]]),(w,h),
                                     flags=cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)
        self.assertTrue(analyze(frame)["map"])
        for x,y in ((878,49),(52,43),(751,598)):
            blocked=frame.copy()
            blocked[y:y+45,x:x+149]=0
            self.assertFalse(analyze(blocked)["map"])

    def test_map_and_hover_are_recognized_with_hidden_world_map_title(self):
        frame = _frame(detail=False)
        frame[30:62, 420:539] = 0
        for name, x, y in (
            ("hover_name", 431, 76), ("hover_four", 516, 76),
            ("hover_materials", 330, 121), ("hover_drops", 463, 120),
        ):
            _paste(frame, name, x, y)
        observation = analyze(frame)
        self.assertTrue(observation["map"])
        self.assertTrue(observation["hover4"])
        self.assertIsNone(observation["go"])

        frame[49:72, 878:900] = 0
        self.assertFalse(analyze(frame)["map"])

    def test_pan_suggests_direction_when_the_known_pin_is_offscreen(self):
        frame = _frame(detail=False)
        _paste(frame, "terrain_ridge", 156, 325)
        _paste(frame, "terrain_inlet", 329, 287)
        observation = analyze(frame)
        self.assertEqual(observation["pan"], (1, 0))
        self.assertIsNone(observation["node"])
        self.assertIsNone(observation["go"])

    def test_invalid_frame_and_isolated_text_fail_closed(self):
        frame = _frame()
        frame[43:68, 52:78] = 0
        frame[49:72, 878:900] = 0
        for candidate in (frame, np.zeros((150, 250), dtype=np.uint8), np.empty((0, 0, 3), np.uint8)):
            with self.subTest():
                result = analyze(candidate)
                self.assertFalse(result["map"])
                self.assertFalse(result["gray4"])
                self.assertIsNone(result["go"])
