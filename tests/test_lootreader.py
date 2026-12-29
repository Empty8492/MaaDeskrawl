import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl.lootreader import LootReader, _parse_pickup


PROBE = Path(__file__).resolve().parents[1] / "runtime" / "probe"


def banner(frame, top, *, spacing=7):
    frame[top, :180] = (30, 38, 47)
    frame[top + 1:top + 42, :180] = (38, 30, 30)
    for x in range(46, 132, spacing):
        frame[top + 16:top + 28, x:x + 3] = (190, 190, 190)


class PickupTests(unittest.TestCase):
    def test_parse_explicit_pickup(self):
        self.assertEqual(_parse_pickup(" 获得【紫 纹 护 手 × １２】 "), ("紫纹护手", 12))
        self.assertEqual(_parse_pickup("获得[铜戒]"), ("铜戒", 1))

    def test_reject_sale_and_incomplete_messages(self):
        for message in ("自动出售[铜戒 x2]", "出售[铜戒]", "出售获得[铜戒]", "获得[铜戒]已出售",
                        "获得铜戒", "获得[铜戒", "获得[铜戒 x0]", "获得[]"):
            with self.subTest(message=message):
                self.assertIsNone(_parse_pickup(message))

    def test_read_banners_filters_sale_and_reuses_unchanged_text(self):
        frame = np.zeros((1068, 1920, 3), dtype=np.uint8)
        banner(frame, 806)
        banner(frame, 856, spacing=8)
        reader = LootReader()
        self.assertEqual(reader.read(np.zeros_like(frame)), [])
        self.assertNotIn("_recognizer", reader.__dict__)
        recognizer = Mock(return_value=([("获得[铜戒 x2]", 0.99), ("出售[铜盔]", 0.99)], 0.0))
        reader._recognizer = recognizer
        expected = [{"name": "铜戒", "count": 2, "quality": "白色"}]
        self.assertEqual(reader.read(frame), expected)
        self.assertEqual(reader.read(frame), expected)
        recognizer.assert_called_once()


@unittest.skipUnless(importlib.util.find_spec("rapidocr_onnxruntime"), "RapidOCR is not installed")
class ScreenshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = LootReader()

    def frame(self, name):
        path = PROBE / f"{name}.png"
        if not path.is_file():
            self.skipTest(f"Local screenshot {name}.png is unavailable")
        # imdecode also handles Windows paths containing Chinese characters.
        frame = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(frame)
        return frame

    def test_pickup_and_before(self):
        self.assertEqual(self.reader.read(self.frame("first")), [])
        self.assertEqual(self.reader.read(self.frame("pickup")), [
            {"name": "抛光的蓝宝石菱形", "count": 2, "quality": "白色"},
            {"name": "抛光的钻石菱形", "count": 2, "quality": "白色"},
            {"name": "抛光的祖母绿菱形", "count": 2, "quality": "白色"},
            {"name": "涌动心智吊坠", "count": 1, "quality": "橙色"},
            {"name": "银色宝箱", "count": 1, "quality": "蓝色"},
        ])

    def test_another_pickup(self):
        self.assertEqual(self.reader.read(self.frame("collect2")), [
            {"name": "屠龙戒", "count": 1, "quality": "橙色"},
        ])

    def test_comparison_and_stale_tooltip(self):
        frame = self.frame("tip4")
        self.assertEqual(self.reader.title(frame, (871, 766)), "涌动心智吊坠")
        self.assertIsNone(self.reader.title(frame, (918, 766)))

    def test_material_tooltip(self):
        self.assertEqual(self.reader.title(self.frame("tip6"), (730, 766)), "抛光的蓝宝石菱形")
        self.assertIsNone(self.reader.title(self.frame("first"), (730, 766)))


if __name__ == "__main__":
    unittest.main()
