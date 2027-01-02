"""Exercise map navigation from Aldenreach with synthetic, offline frames."""

import unittest

import cv2
import numpy as np

from deskrawl import mapnav


_SHELL = (-500, 20)


def _paste(frame, name, point):
    marker = mapnav._template(name, color=True)
    height, width = marker.shape[:2]
    x, y = point
    frame[y:y + height, x:x + width] = marker


def _world_map(points=(), *, inferno=True):
    frame = np.zeros((680, 930, 3), np.uint8)
    for name, point in (
        ("world_map", (900, 9)), ("map_corner", (532, 22)),
        ("map_close", (1358, 28)), ("inferno_icon", (698, 43)),
    ):
        _paste(frame, name, mapnav._shift(point, _SHELL))
    if inferno:
        _paste(frame, "inferno_label", mapnav._shift((647, 94), _SHELL))
    for point in points:
        cv2.circle(frame, point, 15, (145, 145, 145), -1)
    return frame


class MarketMapTest(unittest.TestCase):
    def test_colored_stage_ring_does_not_become_a_white_character(self):
        frame=_world_map(((409,289),(393,462),(183,598),(162,443)))
        label=frame[114:130,147:177]
        ref=cv2.cvtColor(label,cv2.COLOR_BGR2GRAY)
        pixels=np.argwhere(ref<90)[::8]
        label[pixels[:,0],pixels[:,1]]=(24,175,230)
        self.assertTrue(mapnav.analyze(frame)["inferno"])
        label[:,:15]=(24,175,230)
        self.assertFalse(mapnav.analyze(frame)["inferno"])

    def test_route_before_the_volcano_terrain_is_visible(self):
        for rings, direction in (
            (((422, 147), (569, 103), (278, 315), (260, 439)), (1, 1)),
            (((752, 387), (752, 230), (608, 554), (64, 222)), (1, 1)),
            (((409, 289), (393, 462), (183, 598), (162, 443)), (0, 1)),
        ):
            with self.subTest(direction=direction, rings=rings):
                info = mapnav.analyze(_world_map(rings))
                self.assertTrue(info["inferno"])
                self.assertFalse(info["snowtown"])
                self.assertEqual(info["pan"], direction)
                self.assertFalse(info["gray4"] or info["hover4"] or info["hero4"])
                self.assertIsNone(info["node"])
                self.assertIsNone(info["go"])
                self.assertEqual(info["candidates"], [])

    def test_drag_requires_one_registered_view_and_inferno(self):
        valid = ((422, 147), (569, 103), (278, 315))
        duplicate = tuple((x + 65, y + 85) for x, y in valid)
        for frame in (
            _world_map(valid[:2]),
            _world_map((*valid[:2], (298, 335))),
            _world_map(valid + duplicate),
            _world_map(valid, inferno=False),
        ):
            with self.subTest():
                self.assertIsNone(mapnav.analyze(frame)["pan"])

    def test_terrain_behind_inferno_label_still_requires_both_glyphs_and_skull(self):
        rings = ((409, 289), (393, 462), (183, 598), (162, 443))
        frame = _world_map(rings)
        label = np.s_[114:130, 147:177]
        reference = cv2.cvtColor(frame[label], cv2.COLOR_BGR2GRAY).astype(np.int16)
        terrain = np.where(np.arange(30) < 13, np.minimum(reference + 62, 153),
                           np.maximum(reference - 42, 8))
        rendered = np.where(reference >= 155, reference, terrain).astype(np.uint8)
        frame[label] = cv2.cvtColor(rendered, cv2.COLOR_GRAY2BGR)

        info = mapnav.analyze(frame)
        self.assertTrue(info["inferno"])
        self.assertEqual(info["pan"], (0, 1))
        self.assertIsNone(info["node"])
        self.assertIsNone(info["go"])

        for area in (np.s_[114:130, 147:162], np.s_[114:130, 162:177],
                     np.s_[69:81, 210:231]):
            with self.subTest(area=area):
                missing = frame.copy()
                missing[area] //= 2
                info = mapnav.analyze(missing)
                self.assertFalse(info["inferno"])
                self.assertIsNone(info["pan"])

    def test_existing_terrain_can_locate_the_pin_despite_market_marks(self):
        frame = _world_map(((422, 147), (569, 103), (278, 315)))
        _paste(frame, "terrain_shore", (502, 239))
        _paste(frame, "terrain_inlet", (787, 338))
        cv2.line(frame, (467, 295), (480, 295), (12, 200, 30), 3)

        info = mapnav.analyze(frame)
        self.assertEqual(info["node"], (474, 295))
        self.assertIsNone(info["pan"])
        self.assertFalse(info["gray4"] or info["hover4"])
        self.assertIsNone(info["go"])

    def test_snowtown_keeps_its_existing_shortcut(self):
        frame = _world_map(((422, 147), (569, 103), (278, 315)))
        _paste(frame, "snowtown_name", (399, 366))
        _paste(frame, "snowtown_castle", (424, 208))

        info = mapnav.analyze(frame)
        self.assertTrue(info["snowtown"])
        self.assertIsNone(info["pan"])
        self.assertIsNone(info["node"])
        self.assertIsNone(info["go"])
