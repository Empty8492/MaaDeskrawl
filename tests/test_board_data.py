import csv
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from deskrawl import board_data
from deskrawl.board_data import BoardData
from deskrawl.ledger import Ledger


class BoardDataTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "双游戏 #看板"
        self.board = BoardData(self.data)
        self.now = datetime.now().astimezone()

    def write_json(self, name, data):
        destination = self.data / name
        destination.parent.mkdir(exist_ok=True, parents=True)
        destination.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def append(self, name, *events):
        destination = self.data / name
        destination.parent.mkdir(exist_ok=True, parents=True)
        with destination.open("ab") as file:
            for event in events:
                file.write((json.dumps({"when": self.now.isoformat(), **event}, ensure_ascii=False) + "\n").encode())

    def test_empty_snapshot_does_not_create_runtime(self):
        data = self.board.snapshot()
        self.assertFalse(self.data.exists())
        self.assertFalse(data["status"]["active"])
        self.assertTrue(data["observer"]["stale"])
        self.assertEqual(data["preview"]["items"], [])
        self.assertEqual(data["runs"], [])
        self.assertEqual(data["stats"]["completed_trips"], 0)
        self.assertIsNone(data["stats"]["native_gold"])
        json.dumps(data, allow_nan=False)

    def test_staleness_independent_stop_and_private_handles(self):
        now = self.now.isoformat()
        self.write_json("status.json", dict(updated_at=now, pid=12, bag_used=0, stage="farm", phase="已暂停"))
        self.write_json("observer/status.json", dict(
            updated_at=now, pid=476, phase="观察中", tbh=dict(
                hwnd=45933, updated_at=now, bag=None, loot="坏!值", detail="最近 坏!值"),
            deskrawl=dict(hwnd=13, updated_at=now, bag="0/60")))
        (self.data / "PAUSE").touch()
        (self.data / "observer" / "STOP").touch()
        (self.data / "observer" / "return-after-chest").touch()
        data = self.board.snapshot()
        self.assertTrue(data["flags"]["paused"])
        self.assertTrue(data["flags"]["auto_return"])
        self.assertTrue(data["status"]["active"])
        self.assertEqual(data["status"]["bag_used"], 0)
        self.assertFalse(data["observer"]["active"])
        self.assertTrue(data["observer"]["tbh"]["stale"])
        self.assertIsNone(data["observer"]["tbh"]["bag"])
        self.assertIn("名称待核", data["observer"]["tbh"]["detail"])
        for obj in [data["status"], data["observer"], data["observer"]["tbh"], data["observer"]["deskrawl"]]:
            self.assertNotIn("pid", obj)
            self.assertNotIn("hwnd", obj)
        (self.data / "observer" / "STOP").unlink()
        self.assertTrue(self.board.snapshot()["observer"]["active"])
        past = self.now - timedelta(minutes=2)
        self.write_json("status.json", dict(pid=12, updated_at=past.isoformat(), phase="战斗中"))
        self.assertTrue(self.board.snapshot()["status"]["stale"])
        self.assertFalse(self.board.snapshot()["status"]["active"])

    def test_full_history_applies_dispositions_corrections_and_cache_invalidation(self):
        key = "aaa-0-5-6"
        with redirect_stdout(StringIO()), closing(Ledger(self.data)) as db:
            db.event("pickup", {"trip": "aaa", "slots": [5]}, key)
            db.loot([{"name": "战引", "count": 1, "quality": "蓝色"}], key)
            db.event("merchant_sale", {"trip": "aaa", "source_key": key, "slot": 6, "name": "战弓", "gold": 350})
            db.event("run", {"result": "通关", "duration": 18.52, "gold": 0, "exp": None, "wave": "—"})
            db.finish_trip({"returned": True, "reentered": True, "stored_slots": 2}, "aaa")
        with patch.object(board_data, "_read_ledger", wraps=board_data._read_ledger) as reader:
            data = self.board.snapshot()
            self.assertEqual(data["items"][0]["name"], "战引")
            self.assertEqual(data["items"][0]["trip_label"], "第 1 趟")
            self.assertEqual(self.board.snapshot()["trips"], data["trips"])
            self.assertEqual(reader.call_count, 1)
            review = self.data / "review"
            review.mkdir()
            with (review / "校对.csv").open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["批号", "校对状态", "首次入账原文", "画面复核"])
                writer.writerow([key, "校对", "战引", "战弓"])
            updated = self.board.snapshot()
            self.assertEqual(reader.call_count, 2)
        self.assertEqual(updated["items"][0]["status"], "商店售出")
        self.assertIn("战弓", updated["trips"][0]["report"])
        self.assertEqual(updated["stats"]["average"], 18.52)
        self.assertEqual(updated["stats"]["known_count"], 1)
        self.assertEqual(updated["runs"][0]["gold"], 0)
        self.assertIsNone(updated["runs"][0]["wave"])
        for table in ("items", "pickups", "trips", "runs"):
            self.assertIsNotNone(datetime.fromisoformat(updated[table][0]["when"]).tzinfo)
        with closing(sqlite3.connect(self.data / "ledger.sqlite3")) as db:
            self.assertEqual(json.loads(db.execute("SELECT items FROM loot_batches").fetchone()[0])[0]["name"], "战引")

    def test_journals_preserve_complete_history_select_sale_source_and_retry_fragments(self):
        path = "observer/events.jsonl"
        self.append(path, *[{"kind": "获得", "game": "TaskBarHero", "detail": "普通宝箱", "loot": "普通宝箱"}
                            for _ in range(300)])
        self.append(path, {"kind": "初见 · 通关", "game": "TaskBarHero", "detail": "第一局", "snapshot": True},
                    {"kind": "获得", "game": "TaskBarHero", "detail": "宝!箱", "loot": "宝!箱"},
                    {"kind": "原生出售", "game": "Deskrawl", "name": "银弓", "gold": 325},
                    {"kind": "原生出售", "game": "TaskBarHero", "name": "不应出现", "gold": 990})
        self.append("sale/transactions.jsonl", {"kind": "商店批量出售", "name": "装备 ×2", "count": 2,
                                                 "gold": 636, "slots": [9, 12]})
        data = self.board.snapshot()
        self.assertEqual(len(data["tbh"]), 302)
        self.assertEqual(data["tbh"][0]["detail"], "名称待核")
        self.assertIs(data["tbh"][1]["snapshot"], True)
        self.assertEqual(len(data["sales"]), 2)
        bulk, = [row for row in data["sales"] if row["kind"] == "商店批量出售"]
        self.assertEqual((bulk["gold"], bulk["count"], bulk["slot"]), (636, 2, "9、12"))
        self.assertEqual((data["stats"]["native_gold"], data["stats"]["shop_gold"]), (325, 636))
        tail = json.dumps(dict(when=self.now.isoformat(), kind="提醒", game="TaskBarHero", detail="满包"))
        with (self.data / path).open("ab") as file:
            file.write(tail[:22].encode())
        self.assertEqual(self.board.snapshot()["tbh"], data["tbh"])
        with (self.data / path).open("ab") as file:
            file.write((tail[22:] + "\n").encode())
        self.assertEqual(len(self.board.snapshot()["tbh"]), 303)
        (self.data / path).write_text(tail + "\n", encoding="utf-8")
        self.assertEqual(len(self.board.snapshot()["tbh"]), 1)
        self.assertEqual(len(self.board.snapshot()["sales"]), 1)

    def test_partial_storage_is_distinct_from_a_completed_trip(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data)) as db:
            db.event("stage", {"trip": "test", "stage": "native"})
        self.write_json("session.json", {"id":"test", "stage":"native", "after":42})
        data = self.board.snapshot()
        self.assertEqual(data["stats"]["completed_trips"], 0)
        self.assertIs(data["trips"][0]["partial"], True)
        self.assertIn("42/60", data["trips"][0]["report"])

    def test_invalid_state_file_is_reported_and_nonfinite_values_remain_unknown(self):
        self.write_json("status.json", dict(updated_at=self.now.isoformat(), bag_used=float("nan")))
        self.write_json("sale/preview.json", dict(phase="白名单逐件入库", items=[dict(
            page="背包", slot=7, blocker=True, decision="暂缓入库", price=float("inf"))]))
        (self.data / "observer").mkdir()
        (self.data / "observer" / "status.json").write_text("{", encoding="utf-8")
        data = self.board.snapshot()
        self.assertIn("观测状态暂时无法读取", data["warnings"])
        self.assertIsNone(data["status"]["bag_used"])
        self.assertIsNone(data["preview"]["items"][0]["price"])
        json.dumps(data, allow_nan=False)
