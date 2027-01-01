import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl.lootreader import LootReader
from deskrawl.runreader import RunReader, _duration


PROBE = Path(__file__).resolve().parents[1] / "runtime" / "probe"
COMPLETION = "灰烬之冠：4 通关，用时 0:55.14"


def log_frame(labels):
    frame = np.zeros((1068, 1920, 3), dtype=np.uint8)
    frame[427:652, 150:454] = (28, 34, 42)
    frame[428, 150:454] = (157, 161, 173)
    frame[653, 150:454] = (140, 144, 155)
    frame[445:455, 300:332] = (206, 211, 216)
    for row, label in enumerate(labels):
        y = 478 + 24 * row
        frame[y:y + 18, 155:454] = (79, 112, 141)
        frame[y + 3:y + 15, 158:218] = (210, 210, 210)
        frame[y + 3:y + 15, 224 + label:227 + label] = (210, 210, 210)
    return frame


class RunReaderTests(unittest.TestCase):
    def test_gray_scroll_with_antialiasing_does_not_duplicate_or_rewind(self):
        ocr=Mock(return_value=[("灰炬之冠：4通关，用时0:55.38",.94)])
        reader=RunReader(Mock(_ocr=ocr))
        old=log_frame([1,2,3,4,5,6,7])
        new=log_frame([2,3,4,5,6,7,8])
        for i in range(6):
            new[483+24*i,170:192] -= 9
        self.assertEqual(reader.update(old),[])
        self.assertEqual([r["duration"] for r in reader.update(new)],[55.38])
        for frame in (new,old,new):
            self.assertEqual(reader.update(frame),[])
        ocr.assert_called_once()
        self.assertIsNone(_duration("灰炬之冠：3通关，用时0:55.38"))

    def test_several_rows_can_scroll_together_before_a_clear(self):
        ocr=Mock(return_value=[("出售物品",.99), ("出售物品",.99), (COMPLETION,.99)])
        reader=RunReader(Mock(_ocr=ocr))
        old=log_frame([1,2,3,4,5,6,7])
        new=log_frame([4,5,6,7,8,9,10])
        for i in range(4):
            y=478+24*i
            row=new[y:y+18,155:452]
            row[:]=cv2.addWeighted(row,.82,np.roll(row,-1,axis=0),.18,0)
        self.assertEqual(reader.update(old),[])
        self.assertEqual([r["duration"] for r in reader.update(new)],[55.14])
        self.assertEqual(reader.update(old),[])
        self.assertEqual(reader.update(new),[])
        ocr.assert_called_once()

    def test_time_requires_the_complete_target_entry(self):
        self.assertEqual(_duration(COMPLETION), 55.14)
        self.assertEqual(_duration("灰烟之冠：４ 通关，用时 ２：０１．０３"), 121.03)
        for text in ("灰烬之冠:3通关,用时0:55.14", "灰烬之冠:4用时0:55.14",
                     "灰烬之冠:4通关,用时0:65.14", "灰烬之冠:4通关,用时0:55.1",
                     "出售[灰烬之冠:4通关,用时0:55.14]"):
            with self.subTest(text=text):
                self.assertIsNone(_duration(text))

    def test_new_row_with_same_time_is_a_separate_event(self):
        ocr = Mock(return_value=[("出售[铜戒]获得100金币", 0.99), (COMPLETION, 0.99)])
        reader = RunReader(Mock(_ocr=ocr))
        old = log_frame([1, 2, 3, 4, 5, 6, 7])
        newer = log_frame([3, 4, 5, 6, 7, 8, 7])
        newest = log_frame([5, 6, 7, 8, 7, 9, 7])
        expected = [{"duration": 55.14, "result": "通关", "map": "炼狱 · 灰烬之冠 4",
                     "exp": None, "gold": None, "loot": "—", "wave": "—"}]

        self.assertTrue(reader.visible(old))
        self.assertEqual(reader.update(old), [])
        ocr.assert_not_called()
        self.assertEqual(reader.update(newer), expected)
        self.assertEqual(reader.update(newer), [])
        self.assertEqual(reader.update(old), [])
        self.assertEqual(reader.update(newer), [])
        self.assertEqual(reader.update(newest), expected)
        self.assertEqual(ocr.call_count, 2)

    def test_hidden_and_insufficient_overlap_establish_new_baselines(self):
        ocr = Mock(return_value=[(COMPLETION, 0.99)])
        reader = RunReader(Mock(_ocr=ocr))
        old = log_frame([1, 2, 3, 4, 5, 6, 7])
        distant = log_frame([7, 8, 9, 10, 11, 12, 13])
        self.assertEqual(reader.update(old), [])
        self.assertEqual(reader.update(distant), [])
        self.assertEqual(reader.update(np.zeros_like(old)), [])
        self.assertEqual(reader.update(old), [])
        ocr.assert_not_called()
        self.assertEqual(reader.update(log_frame([2, 3, 4, 5, 6, 7, 8]))[0]["duration"], 55.14)

    def test_visible_empty_log_can_receive_its_first_row(self):
        ocr = Mock(return_value=[(COMPLETION, 0.99)])
        reader = RunReader(Mock(_ocr=ocr))
        self.assertTrue(reader.visible(log_frame([])))
        self.assertEqual(reader.update(log_frame([])), [])
        self.assertEqual(reader.update(log_frame([1]))[0]["duration"], 55.14)


@unittest.skipUnless(importlib.util.find_spec("rapidocr_onnxruntime"), "RapidOCR is not installed")
class CombatLogScreenshotTests(unittest.TestCase):
    def frame(self, name):
        path = PROBE / f"{name}.png"
        if not path.is_file():
            self.skipTest(f"Local screenshot {name}.png is unavailable")
        frame = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(frame)
        return frame

    def test_actual_combat_log_sequence_with_inventory(self):
        reader = RunReader(LootReader())
        self.assertFalse(reader.visible(self.frame("pickup")))
        for name in ("combatpanel", "combatbag", "during013929"):
            frame = self.frame(name)
            self.assertTrue(reader.visible(frame))
            self.assertEqual(reader.update(frame), [])
        results = []
        for name in ("during013935", "during013941", "logpick", "during013948", "during014006", "during014031"):
            results.extend(reader.update(self.frame(name)))
        self.assertEqual([run["duration"] for run in results], [57.31, 55.16])


if __name__ == "__main__":
    unittest.main()
