"""Exercise the read-only forge gates with synthetic registered clients."""
import json
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl.throne_forge import _badge, read_forge, smith_icon


_ORIGINS = tuple((x, y) for y in (97, 167, 237) for x in (254, 324, 394))
_COLORS = {
    "普通": ((133, 146, 154), (56, 64, 73)),
    "优秀": ((76, 168, 77), (45, 86, 54)),
    "稀有": ((240, 156, 74), (118, 85, 54)),
    "史诗": ((172, 84, 124), (115, 62, 95)),
}
_ODDS = {"普通": ("优秀", "95%", "稀有", "5%"), "优秀": ("稀有", "96%", "史诗", "4%")}


def _close(frame, x, y, color=(221, 240, 248)):
    cv2.line(frame, (x - 6, y - 6), (x + 6, y + 6), color, 2)
    cv2.line(frame, (x + 6, y - 6), (x - 6, y + 6), color, 2)


def _tile(cell, quality):
    size = len(cell)
    rail, background = _COLORS[quality]
    cell[2:-2, 2:-2] = background
    cv2.rectangle(cell, (2, 2), (size - 3, size - 3), rail, 1)


def _material(frame, index, quality=None, level=10):
    x, y = _ORIGINS[index]
    cell = frame[y:y + 65, x:x + 65]
    cell[:] = (29, 26, 28)
    if quality is None:
        cell[2:-2, 2:-2] = (40, 58, 82)
        cell[27:38, 31:34] = (76, 94, 115)
        cell[31:34, 26:39] = (76, 94, 115)
    else:
        _tile(cell, quality)
        cv2.ellipse(cell, (29, 27 + index % 5), (15, 15), 0, 0, 360, (101, 112, 151), -1)
        cv2.putText(cell, str(level), (53 if level < 10 else 45, 63),
                    cv2.FONT_HERSHEY_SIMPLEX, .36, (221, 240, 248), 1)


def _bow(cell):
    green = (88, 171, 51)
    for x, y0, y1 in ((18, 43, 51), (19, 42, 52), (20, 43, 53), (21, 45, 53), (22, 48, 55)):
        cell[y0:y1, x] = green
    cell[13:22, 31:35] = green
    cell[6:13, 43:51] = (174, 179, 183)
    cell[55:59, 21:31] = (174, 179, 183)


def _axe(cell):
    cell[50:57, 4:9] = (24, 31, 37)
    for y0, y1, x0, x1 in ((49, 55, 8, 12), (54, 59, 11, 15), (12, 23, 29, 37), (22, 31, 41, 52)):
        cell[y0:y1, x0:x1] = (174, 179, 183)
    cell[43:50, 16:22] = (58, 88, 131)
    cell[35:43, 23:32] = (58, 88, 131)


def _forge(quality=None, result=None, *, levels=(10,) * 9, result_level=10):
    frame = np.full((616, 553, 3), (37, 42, 51), dtype=np.uint8)
    _close(frame, 531, 21)
    frame[84:109, 105:151] = (46, 56, 165)
    frame[443:462, 198:216] = (146, 196, 221)
    frame[525:570, 410:429] = (46, 56, 165)
    frame[523:572, 198:382] = (29, 33, 42)
    cv2.fillConvexPoly(frame, np.array([(346, 307), (366, 307), (356, 317)]), (146, 174, 191))
    for i, level in enumerate(levels):
        _material(frame, i, quality, level)

    output = frame[321:404, 315:398]
    if quality:
        first, _, second, _ = _ODDS[quality]
        low, high = min(levels), max(levels)
        info = 375 if low == high else 386
        frame[410:424, info:info + 16] = (221, 231, 248)
        frame[414:421, info + 7:info + 9] = (37, 42, 51)
        _tile(output, first)
        cv2.polylines(output, [np.array([(35, 30), (39, 27), (46, 29), (47, 34),
                                        (41, 39), (39, 45)])], False, (220, 231, 248), 4)
        cv2.circle(output, (40, 54), 4, (220, 231, 248), -1)
        frame[530:539, 206:215] = _COLORS[first][1]
        frame[555:564, 206:215] = _COLORS[second][1]
    else:
        frame[547:549, 282:296] = (146, 174, 191)
        if result:
            _tile(output, result)
            cv2.circle(output, (39, 39), 21, (177, 188, 196), -1)
            cv2.putText(output, str(result_level), (70 if result_level < 10 else 62, 81),
                        cv2.FONT_HERSHEY_SIMPLEX, .36, (221, 240, 248), 1)
        else:
            output[2:-2, 2:-2] = (40, 58, 82)
    return frame


def _reader(*reads, title="铁匠铺", tab="装备升阶", mode="9合1"):
    reader = Mock()
    reader._ocr.side_effect = [tuple((text, .99) if isinstance(text, str) else text for text in row)
                               for row in ((title, tab, mode), *reads)]
    return reader


def _preview_reader(quality, *, labels=None, levels=("10",) * 9):
    if labels is None:
        labels = ("合成", "装等10", *_ODDS[quality])
    return _reader(levels, labels)


class ForgeTests(unittest.TestCase):
    def test_anchored_empty_forge_and_hovered_fill(self):
        frame = _forge()
        frame[443:462, 198:216] = (158, 202, 224)
        panel = read_forge(frame, _reader(("一键放入", "概率详情")))
        self.assertEqual((panel.kind, panel.page, panel.scale), ("forge", "empty", 1))
        self.assertEqual(panel.point("fill"), (250, 452))
        self.assertEqual(set(panel.buttons), {"close", "fill"})
        self.assertEqual(panel.data, {})

    def test_modes_and_missing_fill_stay_read_only(self):
        frame = _forge()
        for reader in (_reader(mode="3合1"), _reader(tab="材料转化"), _reader(("一键存入", "概率详情"))):
            with self.subTest(reader=reader):
                panel = read_forge(frame, reader)
                self.assertEqual(panel.page, "other")
                self.assertEqual(set(panel.buttons), {"close"})
        self.assertIsNone(read_forge(frame, _reader(title="装备")))
        self.assertIsNone(read_forge(frame[:500], _reader()))

    def test_empty_forge_can_report_a_visible_result(self):
        for quality, level in (("优秀", 1), ("稀有", 17), ("史诗", 30)):
            with self.subTest(quality=quality, level=level):
                reader = _reader(("一键放入", "概率详情"), (str(level),))
                panel = read_forge(_forge(result=quality, result_level=level), reader)
                self.assertEqual(panel.page, "empty")
                self.assertEqual(panel.data, {"result_quality": quality, "result_level": level})
                self.assertEqual(set(panel.buttons), {"close", "fill"})

    def test_fading_notice_allows_a_verified_result_without_a_fill_target(self):
        x, y = _ORIGINS[6]
        frame = _forge(result="稀有", result_level=20)
        frame[y + 8:y + 17, x + 8:x + 57] = (52, 68, 89)
        panel = read_forge(frame, _reader(("一键放入", "概率详情"), ("20",)))
        self.assertEqual(panel.page, "empty")
        self.assertEqual(panel.data, {"result_quality": "稀有", "result_level": 20})
        self.assertEqual(set(panel.buttons), {"close"})

        # The same bottom row cannot enable filling on a fresh forge page.
        frame[321:404, 315:398] = _forge()[321:404, 315:398]
        panel = read_forge(frame, _reader(("一键放入", "概率详情")))
        self.assertEqual(panel.page, "other")
        self.assertEqual(set(panel.buttons), {"close"})

    def test_notice_coverage_cannot_substitute_for_material_slot_evidence(self):
        for slot, top, color in ((0, 8, (52, 68, 89)), (6, 8, (128, 139, 149)), (6, 29, (52, 68, 89))):
            with self.subTest(slot=slot, top=top, color=color):
                frame = _forge(result="稀有", result_level=20)
                x, y = _ORIGINS[slot]
                frame[y + top:y + top + 9, x + 8:x + 57] = color
                panel = read_forge(frame, _reader())
                self.assertEqual(panel.page, "other")
                self.assertEqual(set(panel.buttons), {"close"})

    def test_unconfirmed_or_out_of_range_result_does_not_enable_fill(self):
        frame = _forge(result="优秀")
        for level in ("0", "31", "110", "01", ("1", .85)):
            with self.subTest(level=level):
                panel = read_forge(frame, _reader(("一键放入", "概率详情"), (level,)))
                self.assertEqual(panel.page, "other")
                self.assertEqual(set(panel.buttons), {"close"})

    def test_two_validated_quality_paths_require_nine_items_and_keep_ordered_signature(self):
        for quality in ("普通", "优秀"):
            with self.subTest(quality=quality):
                frame = _forge(quality)
                panel = read_forge(frame, _preview_reader(quality))
                self.assertEqual(panel.page, "ready")
                self.assertEqual(set(panel.buttons), {"close", "combine"})
                self.assertEqual(panel.point("combine"), (460, 548))
                self.assertEqual((panel.data["quality"], panel.data["item_level"]), (quality, 10))
                self.assertEqual(panel.data["levels"], [10] * 9)
                signature = panel.data["signature"]
                self.assertEqual(signature, json.loads(json.dumps(signature)))
                self.assertEqual(len(signature), 9)
                frame[145:393, 28:168] = (41, 57, 91)
                frame[525:570, 410:429] = (67, 76, 174)
                hovered = read_forge(frame, _preview_reader(quality))
                self.assertEqual(hovered.data["signature"], signature)
                x, y = _ORIGINS[2]
                cv2.circle(frame, (x + 33, y + 33), 12, (210, 210, 210), -1)
                changed = read_forge(frame, _preview_reader(quality)).data["signature"]
                self.assertEqual([i for i, item in enumerate(changed) if item != signature[i]], [2])

    def test_both_qualities_allow_supported_mixed_levels_with_exact_bounds(self):
        levels = (30, 20, 20, 20, 20, 20, 20, 10, 1)
        readings = tuple(map(str, levels))
        for quality in ("普通", "优秀"):
            frame = _forge(quality, levels=levels)
            for preview in ("装等1 ～ 30", "装等1〜30", "装等10", "装等10~30", "装等1~20", "装等30~1"):
                with self.subTest(quality=quality, preview=preview):
                    labels = ("合成", preview, *_ODDS[quality])
                    panel = read_forge(frame, _preview_reader(quality, labels=labels, levels=readings))
                    if preview in ("装等1 ～ 30", "装等1〜30"):
                        self.assertEqual(panel.page, "ready")
                        self.assertIsNone(panel.data["item_level"])
                        self.assertEqual(panel.data["levels"], list(levels))
                    else:
                        self.assertEqual(panel.page, "other")
                        self.assertEqual(set(panel.buttons), {"close"})

    def test_all_same_supported_levels_keep_scalar_item_level(self):
        for level in (1, 10, 20, 30):
            with self.subTest(level=level):
                levels = (level,) * 9
                frame = _forge("普通", levels=levels)
                labels = ("合成", f"装等{level}", *_ODDS["普通"])
                panel = read_forge(frame, _preview_reader("普通", labels=labels, levels=tuple(map(str, levels))))
                self.assertEqual(panel.page, "ready")
                self.assertEqual(panel.data["item_level"], level)
                self.assertEqual(panel.data["levels"], list(levels))

    def test_unanchored_preview_range_cannot_be_read_as_a_partial_line(self):
        frame = _forge("普通", levels=(10, 20, 30, 1, 10, 20, 30, 10, 10))
        frame[410:424, 386:402] = (37, 42, 51)
        panel = read_forge(frame, _reader())
        self.assertEqual(panel.page, "other")
        self.assertEqual(set(panel.buttons), {"close"})

    def test_mixed_higher_partial_or_obscured_cells_never_enable_combine(self):
        for replacement in (None, "优秀", "稀有", "史诗", "occluded"):
            with self.subTest(replacement=replacement):
                frame = _forge("普通")
                if replacement == "occluded":
                    frame[180:270, 340:440] = 18
                else:
                    _material(frame, 4, replacement)
                panel = read_forge(frame, _reader())
                self.assertEqual(panel.page, "other")
                self.assertEqual(set(panel.buttons), {"close"})

    def test_colored_and_dark_corner_marks_disable_combine(self):
        for (x, y), color in (((7, 48), (30, 48, 191)), ((5, 49), (45, 178, 55)),
                              ((52, 7), (33, 117, 186)), ((52, 6), (24, 25, 25))):
            with self.subTest(color=color):
                frame = _forge("优秀")
                ox, oy = _ORIGINS[5]
                frame[oy + y:oy + y + 9, ox + x:ox + x + 10] = color
                panel = read_forge(frame, _reader())
                self.assertEqual(set(panel.buttons), {"close"})

    def test_a_sword_grip_does_not_make_the_corner_checks_optional(self):
        frame = _forge("普通")
        x, y = _ORIGINS[2]
        cell = frame[y:y + 65, x:x + 65]
        grip = np.array([(16, 43), (19, 46), (15, 51), (12, 51), (12, 47)])
        cv2.fillConvexPoly(cell, grip, (52, 121, 224))
        self.assertEqual(read_forge(frame, _reader()).page, "other")

        cv2.line(cell, (23, 38), (53, 9), (174, 179, 183), 8)
        panel = read_forge(frame, _preview_reader("普通"))
        self.assertEqual(panel.page, "ready")

        cell[51:59, 7:19] = (30, 48, 191)
        panel = read_forge(frame, _reader())
        self.assertEqual(set(panel.buttons), {"close"})

    def test_bow_limb_and_axe_grip_require_clean_corner_and_complete_art(self):
        for draw, support in ((_bow, (55, 59, 21, 31)), (_axe, (12, 23, 29, 37))):
            x, y = _ORIGINS[1]
            frame = _forge("优秀")
            draw(frame[y:y + 65, x:x + 65])
            with self.subTest(art=draw.__name__):
                panel = read_forge(frame, _preview_reader("优秀"))
                self.assertEqual(panel.page, "ready")

                h0, h1, w0, w1 = support
                partial = frame.copy()
                partial[y + h0:y + h1, x + w0:x + w1] = _COLORS["优秀"][1]
                self.assertEqual(set(read_forge(partial, _reader()).buttons), {"close"})

                for (xp, yp), color in (((6, 49), (35, 55, 192)), ((6, 49), (48, 174, 56)),
                                        ((4, 54), (17, 18, 22)), ((52, 7), (34, 116, 188))):
                    with self.subTest(mark=color):
                        marked = frame.copy()
                        marked[y + yp:y + yp + 9, x + xp:x + xp + 9] = color
                        self.assertEqual(set(read_forge(marked, _reader()).buttons), {"close"})

    def test_red_stone_must_extend_into_art_with_a_clear_outer_corner(self):
        frame = _forge("优秀")
        x, y = _ORIGINS[0]
        cell = frame[y:y + 65, x:x + 65]
        stone = np.zeros((65, 65), dtype=np.uint8)
        outline = np.array([(22, 12), (43, 12), (46, 14), (48, 23), (46, 25), (25, 25), (22, 20)])
        cv2.fillConvexPoly(stone, outline, 1)
        bezel = cv2.dilate(stone, np.ones((5, 5), np.uint8)) != 0
        cell[bezel] = (40, 165, 228)
        cell[stone != 0] = (24, 26, 198)
        cell[45:55, 13:44] = (174, 179, 183)
        self.assertEqual(read_forge(frame, _preview_reader("优秀")).page, "ready")

        broken = frame.copy()
        broken[y + 10:y + 29, x + 43:x + 45] = _COLORS["优秀"][1]
        self.assertEqual(set(read_forge(broken, _reader()).buttons), {"close"})

        for color in ((35, 55, 192), (48, 174, 56), (17, 18, 22), (34, 116, 188)):
            with self.subTest(mark=color):
                marked = frame.copy()
                marked[y + 7:y + 16, x + 51:x + 60] = color
                self.assertEqual(set(read_forge(marked, _reader()).buttons), {"close"})

    def test_bad_ocr_or_preview_cannot_authorize_combine(self):
        frame = _forge("普通")
        cases = (dict(labels=("合成", "装等10", "优秀", "96%", "稀有", "4%")),
                 dict(labels=("合成", "装等20", *_ODDS["普通"])),
                 dict(levels=("10",) * 8 + ("110",)),
                 dict(levels=("10",) * 8 + ("11",)),
                 dict(levels=("10",) * 8 + ("40",)),
                 dict(levels=("10",) * 8 + (("10", .85),)))
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                panel = read_forge(frame, _preview_reader("普通", **kwargs))
                self.assertEqual(panel.page, "other")
                self.assertEqual(set(panel.buttons), {"close"})

        output = frame[321:404, 315:398]
        _tile(output, "稀有")
        self.assertEqual(set(read_forge(frame, _reader()).buttons), {"close"})

    def test_scale_is_applied_to_verified_targets(self):
        frame = cv2.resize(_forge(), (664, 739), interpolation=cv2.INTER_CUBIC)
        panel = read_forge(frame, _reader(("一键放入", "概率详情")))
        self.assertEqual(panel.point("fill"), (300, 543))

        preview = _forge("普通")
        reference = read_forge(preview, _preview_reader("普通"))
        scaled = cv2.resize(preview, (664, 739), interpolation=cv2.INTER_CUBIC)
        panel = read_forge(scaled, _preview_reader("普通"))
        self.assertEqual(panel.point("combine"), (552, 658))
        self.assertEqual(panel.data["signature"], reference.data["signature"])

    def test_single_digit_crop_keeps_preceding_digits_when_present(self):
        for size in (65, 83):
            cell = np.full((size, size, 3), (26, 32, 42), dtype=np.uint8)
            cell[-12:-2, -8:-3] = (221, 240, 248)
            self.assertEqual(_badge(cell).shape[1], 33)
            cell[-12:-2, -17:-12] = (221, 240, 248)
            self.assertEqual(_badge(cell).shape[1], 72)

    def test_narrow_badge_plate_excludes_art_but_keeps_baseline_digits(self):
        for size in (65, 83):
            with self.subTest(size=size):
                pale = (221, 240, 248)
                cell = np.full((size, size, 3), (45, 86, 54), dtype=np.uint8)
                cell[-13:-1, -13:] = (26, 32, 42)
                cell[-11:-1, -8:-3] = pale
                cell[-12:-8, -25:-15] = pale
                self.assertEqual(_badge(cell).shape[1], 33)

                prefix = cell.copy()
                prefix[-11:-1, -17:-13] = pale
                self.assertEqual(_badge(prefix).shape[1], 72)

                cell[-13:-1, -21:-13] = (26, 32, 42)
                self.assertEqual(_badge(cell).shape[1], 72)


class InventorySmithIconTests(unittest.TestCase):
    def test_requires_the_anvil_shape_inside_the_inventory_controls(self):
        frame = np.full((751, 509, 3), (29, 26, 28), dtype=np.uint8)
        _close(frame, 487, 21)
        frame[685:724, 22:103] = (163, 207, 226)
        frame[685:724, 119:139] = (163, 207, 226)
        self.assertIsNone(smith_icon(frame))

        steel = (144, 128, 113)
        frame[690:704, 59:72] = steel
        frame[704:712, 47:79] = steel
        frame[713:722, 53:71] = steel
        frame[689:698, 70:77] = (51, 132, 224)
        self.assertEqual(smith_icon(frame), (62, 705))
        frame[688:699, 68:80] = (163, 207, 226)
        self.assertIsNone(smith_icon(frame))


if __name__ == "__main__":
    unittest.main()
