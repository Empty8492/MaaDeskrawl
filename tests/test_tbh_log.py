"""Replay TBH's visible event stack without capturing or sending game input."""

from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from deskrawl.tbh_log import TBHLog, _chest_templates, _read_event, visible_chests


ROOT = Path(__file__).resolve().parents[1] / "runtime"


def _sample(name):
    path = ROOT / "observer" / "samples" / f"tbh-{name}.png"
    if not path.exists():
        raise unittest.SkipTest("本机没有 TBH 实机样本")
    crop = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    return np.pad(crop, ((760, 0), (0, 0), (0, 0)))


class TBHLogTests(unittest.TestCase):
    def test_parses_screen_labels_and_preserves_visible_variants(self):
        event = _read_event("[战斗] 通关了折磨 瘟疫之地２０ （７８秒）", 0.98, "战斗")
        self.assertEqual(event["level"], "折磨瘟疫之地 20")
        self.assertEqual(event["duration"], 78)
        self.assertEqual(_read_event("[战斗]获得了关卡宝箱 (食尸鬼)", 0.96, "战斗"),
                         {"kind": "获得", "detail": "关卡宝箱（食尸鬼）", "loot": "关卡宝箱（食尸鬼）"})
        self.assertEqual(_read_event("[系统] 背包空间不足", 0.97, "系统")["kind"], "背包已满")
        self.assertIsNone(_read_event("[系统]获得了永恒护甲", 0.87, "系统"))
        self.assertIsNone(_read_event("[系统]获得了永恒护甲", 0.97, "战斗"))
        self.assertIsNone(_read_event("[战斗]通关了折磨瘟疫之地 20", 0.98, "战斗"))
        self.assertIsNone(_read_event("[战斗]通关了折磨！瘟疫之地 20（77秒）", 0.96, "战斗"))
        self.assertIsNone(_read_event("[系统]获得了空灵!折磨", 0.98, "系统"))
        self.assertEqual(_read_event("[系统]获得了空灵魂石-折磨", 0.98, "系统")["loot"],
                         "空灵魂石-折磨")

    def test_same_name_and_partial_occlusion_preserve_sequence(self):
        reader = TBHLog()
        fake_frame = np.zeros((300, 300, 3), dtype=np.uint8)
        mask = np.zeros((20, 64), dtype=np.uint8)
        with patch("deskrawl.tbh_log._log_rows") as rows, patch.object(reader._reader, "_ocr") as ocr:
            def sample(*names):
                rows.return_value = [("系统", mask) for _ in names]
                ocr.return_value = [(f"[系统]获得了{name}", 0.97) for name in names]
                return [entry["loot"] for entry in reader.update(fake_frame)]

            self.assertEqual(sample("甲胄", "次元权杖"), ["甲胄", "次元权杖"])
            self.assertEqual(sample("甲胄", "次元权杖"), [])
            self.assertEqual(sample("次元权杖"), [])
            self.assertEqual(sample(), [])
            self.assertEqual(sample("次元权杖", "次元权杖"), ["次元权杖"])
            self.assertEqual(sample("次元权杖", "次元权杖", "次元权杖"), ["次元权杖"])
            self.assertEqual(sample("次元权杖", "次元权杖", "次元权杖"), [])
            self.assertEqual(sample("次元权杖", "冰霜长矛"), ["冰霜长矛"])

    def test_empty_frame_skips_ocr(self):
        reader = TBHLog()
        self.assertEqual(reader.update(np.zeros((1115, 1212, 3), dtype=np.uint8)), [])
        self.assertNotIn("_recognizer", reader._reader.__dict__)

    def test_real_log_scroll_and_same_frame(self):
        reader = TBHLog()
        first = _sample("081008")
        events = reader.update(first)
        self.assertEqual([row.get("loot") for row in events[:2]], ["永恒护甲", "次元权杖"])
        self.assertEqual(events[2]["duration"], 77)
        self.assertEqual(reader.update(_sample("081018")), [])
        next_frame = _sample("081020")
        events = reader.update(next_frame)
        self.assertEqual([entry["kind"] for entry in events], ["通关", "获得"])
        self.assertEqual(events[0]["duration"], 78)
        self.assertEqual(events[1]["loot"], "关卡宝箱（食尸鬼）")
        self.assertEqual(reader.update(next_frame), [])
        self.assertEqual(reader.update(_sample("081026"))[0]["loot"], "普通宝箱（恶魔军团长）")

    def test_chest_cards_in_real_screens(self):
        self.assertEqual(visible_chests(_sample("081019")), ())
        self.assertEqual(visible_chests(_sample("081020")), ("蓝色宝箱",))
        self.assertEqual(visible_chests(_sample("081026")), ("蓝色宝箱", "棕色宝箱"))
        self.assertEqual(visible_chests(_sample("081345")), ("蓝色宝箱", "棕色宝箱"))

    def test_chest_types_ignore_blank_cards_and_same_color_duplicates(self):
        brown = next(image for label, image in _chest_templates() if label == "棕色宝箱")
        frame = np.zeros((1115, 1212, 3), dtype=np.uint8)
        h, w = brown.shape[:2]
        frame[900:900 + h, 300:300 + w] = 250
        self.assertEqual(visible_chests(frame), ())
        frame[900:900 + h, 300:300 + w] = brown
        frame[900:900 + h, 800:800 + w] = brown
        self.assertEqual(visible_chests(frame), ("棕色宝箱",))


if __name__ == "__main__":
    unittest.main()
