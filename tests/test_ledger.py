from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from deskrawl.ledger import Ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.data_dir = Path(temp_dir.name) / "账本"
        self.console = StringIO()
        redirect = redirect_stdout(self.console)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def test_event_evidence_and_keys_survive_restart(self):
        evidence = {
            "截图": ["背包.png", {"格": [2, 3], "已确认": True}],
            "数量": None,
            "金币": 0,
        }
        with closing(Ledger(self.data_dir)) as ledger:
            ledger.note("等待灰 4 战斗画面")
            self.assertTrue(ledger.event("观察", evidence, "帧-1"))
            self.assertTrue(ledger.event("观察", evidence))
            database_path = ledger.database_path
            log_path = ledger.log_path

        with closing(Ledger(self.data_dir)) as ledger:
            self.assertFalse(ledger.event("不同种类", {"金币": 99}, "帧-1"))
            self.assertTrue(ledger.event("观察", evidence))

        with closing(sqlite3.connect(database_path)) as db:
            rows = db.execute("SELECT kind, data FROM events ORDER BY id").fetchall()
        self.assertEqual([(kind, json.loads(data)) for kind, data in rows], [("观察", evidence)] * 3)
        log = log_path.read_text(encoding="utf-8")
        self.assertRegex(log, r"^\[\d{4}-\d{2}-\d{2}T.+\] 等待灰 4 战斗画面\n$")
        self.assertEqual(self.console.getvalue(), log)

    def test_only_reentered_trips_count_and_batches_are_assigned_once(self):
        pickups = [
            {"name": "烬心束带", "count": 1, "quality": "传奇", "slot": [2, 3]},
            {"name": "逐风护手", "count": 1, "quality": "传奇", "slot": [2, 4]},
            {"name": "逐风护手", "count": 1, "quality": "传奇", "slot": [2, 5]},
            {"name": None, "count": 1, "quality": None},
        ]
        stored = {
            "map": "炼狱 · 灰烬之冠 4",
            "returned": True,
            "reentered": False,
            "stored_items": 6,
            "stored_slots": 5,
            "stored_old_items": 2,
            "batches": [{"页": 1}, {"页": 2}],
            "duration": 1592,
            "evidence": {"存入后": ["仓库.png"]},
        }
        with closing(Ledger(self.data_dir)) as ledger:
            self.assertTrue(ledger.loot(pickups, "批-1"))
            self.assertFalse(ledger.loot(pickups, "批-1"))
            self.assertFalse(ledger.finish_trip(stored, "趟-1"))
            self.assertEqual(ledger.trips(), 0)

        stored["reentered"] = True
        with closing(Ledger(self.data_dir)) as ledger:
            self.assertFalse(ledger.loot(pickups, "批-1"))
            self.assertTrue(ledger.finish_trip(stored, "趟-1"))
            self.assertTrue(ledger.loot([{"name": "紫霄之弓", "count": None}], "批-2"))
            self.assertFalse(ledger.finish_trip(stored, "趟-1"))
            self.assertEqual(ledger.trips(), 1)

        second = {
            "returned": True,
            "reentered": True,
            "stored_items": None,
            "stored_slots": 10,
            "batches": 0,
        }
        with closing(Ledger(self.data_dir)) as ledger:
            self.assertTrue(ledger.finish_trip(second, "趟-2"))
            self.assertEqual(ledger.trips(), 2)
            log = ledger.log_path.read_text(encoding="utf-8")
            with closing(sqlite3.connect(ledger.database_path)) as db:
                reports = db.execute("SELECT summary, report FROM trips ORDER BY id").fetchall()
                batches = db.execute("SELECT items, trip_id FROM loot_batches ORDER BY id").fetchall()

        self.assertEqual(json.loads(reports[0][0]), stored)
        self.assertEqual(json.loads(batches[0][0]), pickups)
        self.assertEqual([trip_id for _, trip_id in batches], [1, 2])
        first_report, second_report = [report for _, report in reports]
        self.assertIn("共 4 件", first_report)
        self.assertIn("逐风护手 ×2（传奇）", first_report)
        self.assertIn("名称待核 ×1（品质待核）", first_report)
        self.assertIn("实际入库件数 6 件", first_report)
        self.assertIn("其中出发前旧物 2 件", first_report)
        self.assertIn("入库批次 2 批", first_report)
        self.assertNotIn("紫霄之弓", first_report)
        self.assertIn("紫霄之弓，数量待核", second_report)
        self.assertIn("腾出背包格 10 格", second_report)
        self.assertIn("实际入库件数 待核", second_report)
        self.assertIn("入库批次 0 批", second_report)
        self.assertNotIn("逐风护手", second_report)
        self.assertEqual(log.count("第 1 趟"), 1)
        self.assertEqual(log.count("第 2 趟"), 1)
        self.assertEqual(log.count("已进背包"), 2)

    def test_previous_overflow_items_do_not_migrate_to_next_complete_trip(self):
        with closing(Ledger(self.data_dir)) as ledger:
            ledger.event('pickup', {'trip': 'full'}, 'full-1')
            ledger.loot([dict(name='旧护腕', count=1)], 'full-1')
            ledger.event('stage', {'trip': 'full', 'stage': 'native'})
            ledger.event('pickup', {'trip': 'new'}, 'new-1')
            ledger.loot([dict(name='新项链', count=1)], 'new-1')
            self.assertTrue(ledger.finish_trip({'returned': True,'reentered': True}, 'new'))
            self.assertEqual(ledger.trips(), 1)
            with closing(sqlite3.connect(ledger.database_path)) as db:
                report = db.execute("SELECT report FROM trips").fetchone()[0]
                assigned = db.execute("SELECT trip_id FROM loot_batches ORDER BY id").fetchall()
            self.assertEqual(assigned, [(None,), (1,)])
            self.assertIn('新项链', report)
            self.assertNotIn('旧护腕', report)

    def test_unpublished_report_is_recovered_without_duplicate(self):
        complete = {"returned": True, "reentered": True, "stored_items": 0}
        with closing(Ledger(self.data_dir)) as ledger:
            ledger.note("开始")
            # Leave a file tail on disk while the SQLite publication transaction rolls back.
            with patch("deskrawl.ledger.os.fsync", side_effect=OSError("模拟日志写入中断")):
                with self.assertRaises(OSError):
                    ledger.finish_trip(complete, "趟-1")
            self.assertEqual(ledger.trips(), 1)
            self.assertNotIn("第 1 趟", self.console.getvalue())

        with closing(Ledger(self.data_dir)) as ledger:
            self.assertFalse(ledger.finish_trip(complete, "趟-1"))
            self.assertEqual(ledger.trips(), 1)
            original_log = ledger.log_path.read_text(encoding="utf-8")
            self.assertEqual(original_log.count("第 1 趟"), 1)
            self.assertEqual(original_log, self.console.getvalue())
            ledger.log_path.unlink()

        with closing(Ledger(self.data_dir)) as ledger:
            self.assertEqual(ledger.log_path.read_text(encoding="utf-8"), original_log)
            self.assertEqual(self.console.getvalue(), original_log)


if __name__ == "__main__":
    unittest.main()
