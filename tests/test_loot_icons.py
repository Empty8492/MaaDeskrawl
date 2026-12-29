from __future__ import annotations

from base64 import b64decode
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import unittest

import cv2
import numpy as np

from deskrawl.itemcheck import point
from deskrawl.ledger import Ledger
from deskrawl.loot_icons import LootIcons


TRIP = "0123456789abcdef0123456789abcdef"


class LootIconsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "runtime"
        self.icons = LootIcons(self.data)

    def write_tile(self, key, slot, kind="-bag", merchant=False):
        x, y = point(slot)
        if merchant:
            frame = np.zeros((1068, 1920, 3), dtype=np.uint8)
            x, y = x + 735, y - 38
        else:
            frame = np.zeros((332, 494, 3), dtype=np.uint8)
            x, y = x - 462, y - 736
        frame[y-20:y+20, x-20:x+20] = (39, 87, 173)
        frame[y-10:y+10, x-9:x+9] = (187, 141, 44)
        path = self.data / "trips" / TRIP / f"{key}{kind}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(cv2.imencode(".png", frame)[1].tobytes())

    def pickup(self, batch, slots, items):
        key = f"{TRIP}-{batch}-5-{5 + len(slots)}"
        with closing(Ledger(self.data)) as db:
            db.event("pickup", {"slots": slots, "trip": TRIP}, key)
            db.loot([dict(item, count=1) for item in items], key)
        return key

    def test_single_slot_and_revision_share_the_original_icon(self):
        key = self.pickup(0, [6], [{"name": "钢刃战引"}])
        self.write_tile(key, 6)
        images = self.icons.for_names({"钢刃战引", "钢刃战弓", "其他物品"})
        self.assertEqual(set(images), {"钢刃战引"})
        url = images["钢刃战引"]
        self.assertTrue(url.startswith("data:image/webp;base64,"))
        content = np.frombuffer(b64decode(url.partition(",")[2]), dtype=np.uint8)
        self.assertEqual(cv2.imdecode(content, cv2.IMREAD_COLOR).shape, (40, 40, 3))
        review = self.data / "review" / "物品复核.csv"
        review.parent.mkdir()
        with review.open("w", encoding="utf-8-sig", newline="") as target:
            rows = csv.writer(target)
            rows.writerow(["批号", "首次入账原文", "画面复核", "校对状态"])
            rows.writerow([key, "钢刃战引", "钢刃战弓", "校对"])
        self.assertEqual(self.icons.for_names({"钢刃战引", "钢刃战弓"}), {"钢刃战弓": url})

    def test_mixed_pickups_need_slot_evidence(self):
        key = self.pickup(0, [6, 7], [{"name": "亚麻马裤"}, {"name": "铁鼻盔"}])
        self.write_tile(key, 7)
        names = {"亚麻马裤", "铁鼻盔"}
        self.assertEqual(self.icons.for_names(names), {})
        key = self.pickup(1, [6, 7], [{"name": "亚麻马裤", "slot": 8}, {"name": "铁鼻盔"}])
        self.write_tile(key, 7)
        self.assertEqual(set(self.icons.for_names(names)), {"亚麻马裤"})

    def test_verified_merchant_scene_and_receipt(self):
        key = f"{TRIP}-op-1"
        with closing(Ledger(self.data)) as db:
            db.event("merchant_sale", {"trip": TRIP, "name": "红木猎弓", "slot": 52,
                                       "gold": 352, "before": 400, "after": 752}, key)
            db.event("merchant_sale", {"trip": TRIP, "name": "黑钢头盔", "slot": 52,
                                       "gold": 334, "before": 400, "after": 500}, f"{TRIP}-op-2")
        self.write_tile(key, 51, kind="-grid", merchant=True)
        self.write_tile(f"{TRIP}-op-2", 51, kind="-grid", merchant=True)
        self.assertEqual(set(self.icons.for_names({"红木猎弓", "黑钢头盔"})), {"红木猎弓"})

    def test_missing_runtime_and_malformed_record_are_safe(self):
        self.assertEqual(self.icons.for_names({"亚麻马裤"}), {})
        self.assertFalse(self.data.exists())
        with closing(Ledger(self.data)) as db:
            db.event("pickup", {"trip": TRIP, "slots": [60]}, "../../missing")
            db.loot([{"name": "亚麻马裤", "count": 1}], "../../missing")
        self.assertEqual(self.icons.for_names({"亚麻马裤"}), {})
