from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from deskrawl.dashboard import (
    Dashboard, History, NamedTotal, filter_items, read_history, read_observer_events, read_sale_transactions,
    read_status, request_stop,
)
from deskrawl.ledger import Ledger


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name) / "灰4 #账本"

    def test_open_before_data_exists_does_not_create_runtime_files(self):
        self.assertEqual(read_history(self.data_dir), History())
        self.assertIsNone(read_status(self.data_dir))
        self.assertFalse(self.data_dir.exists())

    def test_status_reads_utf8_and_tolerates_an_interrupted_update(self):
        self.data_dir.mkdir()
        path = self.data_dir / "status.json"
        status = {"pid": 12, "phase": "战斗中", "bag_used": 0, "capacity": 60, "detail": "等待拾取"}
        path.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8-sig")
        self.assertEqual(read_status(self.data_dir), status)
        path.write_text('{"phase":', encoding="utf-8")
        self.assertIsNone(read_status(self.data_dir))

    def test_reads_three_history_views_and_preserves_unknown_and_zero(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            ledger.event("input", {"画面": "游戏前台"})
            ledger.event("run", {"map": "炼狱 · 灰烬之冠 4", "result": "通关", "duration": 0,
                                 "gold": 0, "exp": None, "loot": "传奇 ×0"}, "局-1")
            ledger.loot([{"name": "烬心束带", "count": 1, "quality": "传奇"}], "批-1")
            ledger.finish_trip({"map": "炼狱 · 灰烬之冠 4", "returned": True, "reentered": True,
                                "stored_slots": 10, "stored_items": None}, "趟-1")

        before = {file.name: file.read_bytes() for file in self.data_dir.iterdir()}
        history = read_history(self.data_dir)
        self.assertEqual(history.count, 1)
        self.assertEqual(len(history.pickups), 1)
        self.assertIn("烬心束带 ×1", history.pickups[0][1])
        self.assertEqual(len(history.runs), 1)
        self.assertEqual(history.runs[0][1:], ("炼狱 · 灰烬之冠 4", "通关", "—", "0 秒", "—", "0", "传奇 ×0"))
        self.assertIn("实际入库件数 待核", history.trips[0][1])
        self.assertIs(read_history(self.data_dir, history), history)
        self.assertEqual({file.name: file.read_bytes() for file in self.data_dir.iterdir()}, before)

    def test_sees_new_run_with_writer_still_open(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            first = read_history(self.data_dir)
            ledger.event("run", {"result": "中途回城"}, "局-2")
            current = read_history(self.data_dir, first)
        self.assertIsNot(current, first)
        self.assertEqual(current.runs[0][1:], ("—", "中途回城", "—", "—", "—", "—", "—"))

    def test_stop_creates_only_an_idempotent_marker(self):
        self.data_dir.mkdir()
        request_stop(self.data_dir)
        request_stop(self.data_dir)
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["STOP"])
        self.assertEqual((self.data_dir / "STOP").read_bytes(), b"")

    def test_observer_reads_recent_tbh_events_and_tolerates_partial_write(self):
        self.data_dir.mkdir()
        path = self.data_dir / "events.jsonl"
        entries = [
            {"when": f"08:30:{i:02d}", "game": "TaskBarHero", "kind": "通关", "detail": f"第 {i} 局"}
            for i in range(90)
        ]
        entries.append({"when": "08:32:04", "game": "Deskrawl", "kind": "入包", "detail": "灰 4"})
        lines = "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries)
        path.write_text("画面原文" * 15000 + "\n" + lines + '\n{"game":"TaskBarHero","detail":',
                        encoding="utf-8")
        events = read_observer_events(path, "TaskBarHero")
        self.assertEqual(len(events), 80)
        self.assertEqual(events[0].detail, "第 89 局")
        self.assertEqual(events[-1].detail, "第 10 局")
        grey = read_observer_events(path, "Deskrawl")
        self.assertEqual([event.detail for event in grey], ["灰 4"])

    def test_observer_stop_uses_its_own_run_directory_and_ignores_stale_status(self):
        def view_without_window():
            dashboard = Dashboard.__new__(Dashboard)
            dashboard.data_dir = self.data_dir
            dashboard.observer_dir = self.data_dir / "observer"
            dashboard.observer_dir.mkdir(parents=True)
            dashboard.observer_stop_pending = None
            dashboard._show_observation = lambda: None
            return dashboard

        dashboard = view_without_window()
        now = datetime.now().astimezone()
        old = (now - timedelta(seconds=60)).isoformat()
        dashboard.observation = {"pid": 101, "started_at": old, "updated_at": old, "phase": "运行中"}
        dashboard._stop_observer()
        self.assertFalse((dashboard.observer_dir / "STOP").exists())
        dashboard.observation["updated_at"] = now.isoformat()
        dashboard._stop_observer()
        self.assertTrue((dashboard.observer_dir / "STOP").exists())
        self.assertFalse((self.data_dir / "STOP").exists())

    def test_handoff_hint_tracks_manual_pause_and_independent_observer_stop(self):
        dashboard = Dashboard.__new__(Dashboard)
        dashboard.data_dir = self.data_dir
        dashboard.observer_dir = self.data_dir / "observer"
        dashboard.observer_dir.mkdir(parents=True)
        dashboard.observer_stop_pending = None
        dashboard.stopped_instance = None
        now = datetime.now().astimezone().isoformat()
        dashboard.status = {"pid": 1, "started_at": now, "stage": "farm", "phase": "自动战斗"}
        dashboard.observation = {"pid": 2, "started_at": now, "updated_at": now, "phase": "观察中",
                                 "foreground": "TaskBarHero"}
        instance, observer = dashboard._instance(), dashboard._observer_instance()
        (dashboard.observer_dir / "no-focus").touch()
        (dashboard.observer_dir / "return-after-chest").touch()
        self.assertIn("空闲满 50 秒", dashboard._grey_control_hint(instance, observer))
        dashboard.observation["foreground"] = "其他"
        self.assertIn("其他应用在前台", dashboard._grey_control_hint(instance, observer))

        (self.data_dir / "PAUSE").touch()
        self.assertIn("手动暂停", dashboard._grey_control_hint(instance, observer))
        (self.data_dir / "PAUSE").unlink()
        (dashboard.observer_dir / "STOP").touch()
        self.assertIn("没有实时窗口观察", dashboard._grey_control_hint(instance, observer))
        self.assertIsNotNone(dashboard._instance())
        dashboard.observation["phase"] = "观察已停止"
        self.assertIsNone(dashboard._observer_instance())
        self.assertIn("手动切回灰 4", dashboard._grey_control_hint(instance, dashboard._observer_instance()))

    def test_sale_preview_counts_storage_blockers_and_filters_without_merging_unknown_rows(self):
        dashboard = Dashboard.__new__(Dashboard)
        dashboard.sale_filter = Mock()
        dashboard.sale_phase = Mock()
        dashboard.sale_counts = Mock()
        dashboard.sale_details = Mock()
        dashboard.sale_blockers = Mock()
        dashboard.sale_items = Mock()
        dashboard._write_rows = Mock()
        dashboard.sale_preview = {
            "phase": "售前复核", "blocker_count": 2, "items": [
                {"slot": 1, "page": "背包", "name": "不能核实售价", "decision": "暂缓入库", "reason": "价格不可见"},
                {"slot": 2, "page": "背包", "name": "正在核对特征", "decision": "待核", "blocker": True},
                {"slot": 3, "page": "背包", "name": "漏写名称", "decision": "待核"},
                {"slot": 4, "page": "背包", "name": "高品质装备", "decision": "保留"},
            ]
        }
        dashboard.sale_filter.get.return_value = "入库阻挡"
        dashboard._show_sale()
        self.assertIn("2 格需先处理", dashboard.sale_blockers.configure.call_args.kwargs["text"])
        self.assertIn("暂缓入库 1", dashboard.sale_counts.configure.call_args.kwargs["text"])
        self.assertIn("待核 2", dashboard.sale_counts.configure.call_args.kwargs["text"])
        self.assertEqual([row[1] for row in dashboard._write_rows.call_args.args[1]], ["1", "2"])
        dashboard.sale_filter.get.return_value = "待核"
        dashboard._show_sale()
        self.assertEqual([row[1] for row in dashboard._write_rows.call_args.args[1]], ["2", "3"])

        dashboard.sale_preview = {"phase": "核验完成", "blocker_count": 0, "items": []}
        dashboard._show_sale()
        dashboard.sale_blockers.configure.assert_called_with(text="入库阻挡 0 格")

    def test_observer_masks_garbled_tbh_loot_in_display_only(self):
        self.data_dir.mkdir()
        path = self.data_dir / "events.jsonl"
        garbled = {"when": "2026-12-28T08:20:48+08:00", "game": "TaskBarHero",
                   "kind": "获得", "detail": "关卡宝箱（尸!）", "loot": "关卡宝箱（尸!）"}
        valid = dict(garbled, detail="普通宝箱（花藤）", loot="普通宝箱（花藤）")
        reminder = dict(garbled, kind="提醒", detail="请检查角色状态！")
        raw = "\n".join(json.dumps(item, ensure_ascii=False) for item in (garbled, valid, reminder))
        path.write_text(raw, encoding="utf-8")
        display = read_observer_events(path, "TaskBarHero")
        self.assertEqual([event.detail for event in display], ["请检查角色状态！", "普通宝箱（花藤）", "名称待核"])
        self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_sale_transactions_keep_game_toasts_and_shop_receipts_distinct(self):
        self.data_dir.mkdir()
        observer = self.data_dir / "events.jsonl"
        store = self.data_dir / "transactions.jsonl"
        native = {"when": "2026-12-28T08:20:48+08:00", "game": "Deskrawl", "kind": "原生出售",
                  "name": "铁肩板", "quality": "蓝色", "gold": 270}
        noise = [dict(native, kind="获得"), dict(native, game="TaskBarHero"),
                 dict(native, kind="初见 · 原生出售")]
        observer.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in [native, *noise]),
                            encoding="utf-8")
        shop = {"when": "2026-12-28T00:21:05Z", "kind": "商店出售", "name": "铁肩板", "quality": "优秀",
                "gold": 0, "slot": 7, "trip": "gray4-trip-2"}
        unknown_gold = dict(shop, when="2026-12-28T00:21:10Z", gold=None)
        store.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in [shop, unknown_gold])
                         + '\n{"kind":"商店出售"', encoding="utf-8")
        rows = read_sale_transactions(observer, store)
        self.assertEqual([(row.kind, row.gold, row.quality) for row in rows],
                         [("商店出售", None, "优秀"), ("商店出售", 0, "优秀"), ("原生出售", 270, "蓝色")])
        self.assertEqual((rows[0].name, rows[0].slot, rows[0].trip), ("铁肩板", "7", "gray4-trip-2"))
        self.assertEqual(read_sale_transactions(observer, self.data_dir / "unwritten.jsonl"), (rows[2],))

    def test_bulk_receipt_shows_one_total_and_counts_pieces_separately(self):
        self.data_dir.mkdir()
        store = self.data_dir / "transactions.jsonl"
        single = {"when": "2026-12-28T00:21:02Z", "kind": "商店出售", "name": "无尽法力腰带",
                  "quality": "普通传奇", "gold": 400, "slot": 7, "trip": "灰4"}
        bulk = {"when": "2026-12-28T00:21:04Z", "kind": "商店批量出售",
                "name": "普通／优秀／稀有装备 ×3", "quality": "普通至稀有",
                "gold": 935, "count": 3, "slots": [4, 1, 2], "trip": "灰4"}
        store.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in (single, bulk)), encoding="utf-8")
        transactions = read_sale_transactions(self.data_dir / "events.jsonl", store)
        self.assertEqual([(row.kind, row.count, row.gold, row.slot) for row in transactions],
                         [("商店批量出售", 3, 935, "1、2、4"), ("商店出售", 1, 400, "7")])

        dashboard = Dashboard.__new__(Dashboard)
        dashboard.transaction_source = Mock()
        dashboard.transaction_source.get.return_value = "商店批量出售"
        dashboard.transactions = transactions
        dashboard.sale_transactions = Mock()
        dashboard.shop_sale_total = Mock()
        dashboard._write_rows = Mock()
        dashboard._show_sale_transactions()
        rows = dashboard._write_rows.call_args.args[1]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][4:6], ("3", "935"))
        self.assertIn("2 笔 · 4 件 · 已核实金币 1,335", dashboard.shop_sale_total.configure.call_args.kwargs["text"])

        malformed = dict(bulk, slots=[1, 1, 4])
        store.write_text(json.dumps(malformed, ensure_ascii=False), encoding="utf-8")
        unmatched = read_sale_transactions(self.data_dir / "events.jsonl", store)[0]
        self.assertIsNone(unmatched.count)
        self.assertEqual(unmatched.gold, 935)

    def test_item_search_color_and_trip_status_follow_visible_evidence(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            ledger.loot([
                {"name": "烬心束带", "count": 2, "quality": "橙色"},
                {"name": "名称待核", "count": 3, "quality": "新增占格"},
            ], "批-1")
            before_return = read_history(self.data_dir)
            self.assertIsNone(before_return.items[0].trip_id)
            self.assertEqual(before_return.items[0].status, "已进包")
            ledger.finish_trip({"returned": True, "reentered": True, "stored_slots": 5, "stored_items": None,
                                "receipts": [{"freed": 5, "increase": 3}]}, "趟-1")
            after_return = read_history(self.data_dir, before_return)

            ledger.loot([
                {"name": "紫霄之弓", "count": None, "quality": "传奇"},
                {"name": "风帽", "count": 1, "quality": "蓝色"},
            ], "批-2")
            ledger.finish_trip({"returned": True, "reentered": True, "stored_slots": 4, "stored_items": None,
                                "batches": 2}, "趟-2")
        history = read_history(self.data_dir)

        belt, unnamed = after_return.items
        self.assertEqual((belt.trip_id, belt.color, belt.count, belt.status), (1, "橙色", 2, "本趟完成收存"))
        self.assertEqual((unnamed.trip_id, unnamed.color, unnamed.count, unnamed.occupied_slots, unnamed.status),
                         (1, None, None, 3, "待核"))
        self.assertEqual(unnamed.quantity_label, "数量未知（新增 3 格）")
        self.assertEqual(filter_items(history.items, " 烬心 "), (belt,))
        self.assertEqual(filter_items(history.items, "名称待核"), (unnamed,))
        self.assertEqual([row.name for row in filter_items(history.items, "数量未知")], ["紫霄之弓", None])
        bow, hood = history.items[:2]
        self.assertEqual((bow.color, bow.status), (None, "待核"))
        self.assertEqual((hood.trip_id, hood.status), (2, "已进包"))

    def test_statistics_keep_candidate_slots_and_timed_clears_separate(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            ledger.loot([
                {"name": "逐风护手", "count": 1, "quality": "紫色"},
                {"name": None, "count": 1, "quality": None},
            ], "批-1")
            ledger.loot([
                {"name": "逐风护手", "count": 2, "quality": "绿色"},
                {"name": "逐风护手", "count": None, "quality": "紫色"},
                {"name": "名称待核", "count": 4, "quality": "新增占格"},
                {"name": "风帽", "count": None, "quality": None},
            ], "批-2")
            for result, duration in [("通关", 10.5), ("通关", 20.5), ("通关", 0), ("通关", None), ("死亡", 1)]:
                ledger.event("run", {"result": result, "duration": duration})
            ledger.event("status", {"result": "通关", "duration": 1})

        stats = read_history(self.data_dir).stats
        self.assertEqual((stats.batches, stats.candidates, stats.known_count), (2, 6, 4))
        self.assertEqual((stats.unnamed_records, stats.unknown_quantities, stats.occupied_slots), (2, 3, 4))
        self.assertEqual(stats.named_totals, (NamedTotal("逐风护手", 3, 1), NamedTotal("风帽", None, 1)))
        self.assertEqual((stats.runs, stats.clears, stats.timed_clears, stats.average, stats.fastest),
                         (5, 4, 2, 15.5, 10.5))

    def test_completed_chest_and_merchant_sale_update_original_item_rows(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            def pickup(key, slots, items, **data):
                ledger.event("pickup", {"trip": "灰4-6", "slots": slots, **data}, key)
                ledger.loot(items, key)

            pickup("第一批", [5, 10], [{"name": "抛光的黄玉菱形", "count": 2}, {"name": "银色宝箱", "count": 1}])
            pickup("未知批", [12], [{"name": "名称待核", "quality": "新增占格", "count": 1}])
            pickup("其他同名批", [14], [{"name": "红木猎弓", "count": 1}])
            pickup("箱内物品", [10], [{"name": "岩浆裂纹长裤", "count": 1}], source="银色宝箱")
            before = read_history(self.data_dir)
            self.assertEqual([item.name for item in filter_items(before.items, "已开箱")], ["银色宝箱"])
            ledger.event("merchant_sale", {"trip": "灰4-6", "slot": 11, "name": "岩浆裂纹长裤", "gold": 334})
            ledger.event("merchant_sale", {"trip": "灰4-6", "slot": 13, "name": "红木猎弓", "gold": 355})
            history = read_history(self.data_dir, before)

        self.assertEqual((history.stats.batches, history.stats.candidates), (4, 5))
        self.assertEqual(history.stats.known_count, 6)
        sold = filter_items(history.items, "商店售出")
        self.assertEqual([item.name for item in sold], ["岩浆裂纹长裤", "红木猎弓"])
        self.assertEqual([item.status for item in filter_items(history.items, "红木猎弓")], ["已进包", "商店售出"])
        self.assertEqual(len(filter_items(history.items, "银色宝箱")), 1)

    def test_explicit_box_source_handles_content_landing_in_another_slot(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            chest = {"name": "银色宝箱", "count": 1}
            ledger.event("pickup", {"trip": "第一趟", "slots": [6]}, "来源箱")
            ledger.loot([chest], "来源箱")
            ledger.event("pickup", {"trip": "第二趟", "slots": [6]}, "别趟同名箱")
            ledger.loot([chest], "别趟同名箱")
            ledger.event("pickup", {"trip": "第一趟", "slots": [2], "source": "银色宝箱",
                                    "source_key": "来源箱", "source_slot": 7}, "开箱")
            ledger.loot([{"name": "旧护肩", "count": 1}], "开箱")
            ledger.event("merchant_sale", {"trip": "第一趟", "slot": 3, "name": "旧护肩", "gold": 200,
                                           "source_key": "来源箱"}, "错绑的成交")
            history = read_history(self.data_dir)
            self.assertEqual([item.status for item in filter_items(history.items, "银色宝箱")], ["已进包", "已开箱"])
            self.assertFalse(filter_items(history.items, "商店售出"))
            ledger.event("merchant_sale", {"trip": "第一趟", "slot": 3, "name": "旧护肩", "gold": 200,
                                           "source_key": "开箱"}, "核实的成交")
            self.assertEqual([item.name for item in filter_items(read_history(self.data_dir, history).items,
                                                                "商店售出")], ["旧护肩"])

    def test_ambiguous_same_batch_and_already_stored_items_are_left_unassigned(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            gloves = {"name": "手套", "count": 1}
            ledger.event("pickup", {"trip": "甲", "slots": [2, 3]}, "同批同名")
            ledger.loot([gloves, gloves], "同批同名")
            ledger.event("merchant_sale", {"trip": "甲", "slot": 3, "name": "手套", "gold": 1})
            ledger.event("pickup", {"trip": "乙", "slots": [2]}, "已经存入")
            ledger.loot([gloves], "已经存入")
            ledger.event("store", {}, "乙store-1")
            ledger.event("merchant_sale", {"trip": "乙", "slot": 3, "name": "手套", "gold": 1,
                                           "source_key": "已经存入"})
        self.assertFalse(filter_items(read_history(self.data_dir).items, "商店售出"))

    def test_bulk_uses_only_cleared_grid_slots_and_exact_source_batches(self):
        trip = "批量试刷"
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            def pickup(key, slots, items):
                ledger.event("pickup", {"trip": trip, "slots": slots}, key)
                ledger.loot(items, key)

            pickup("装备同批", [5, 6, 7], [
                {"name": "铁肩板", "slot": 6, "count": 1},
                {"name": "留仓装备", "slot": 8, "count": 1},
                {"name": "来源待核护甲", "count": 1},
            ])
            pickup("全部清空", [8, 9], [{"name": "破旧铁扣腰带", "count": 1}, {"name": "简易木弓", "count": 1}])
            pickup("替换同名", [11], [{"name": "铁肩板", "count": 1}])
            pickup("当前未知", [11], [{"name": "待核护肩", "count": 1}])
            before = read_history(self.data_dir)
            ledger.event("merchant_bulk", {"trip": trip, "gold": 1244, "count": 5, "slots": [6, 7, 9, 10, 12],
                                           "source_keys": {"6": "装备同批", "7": "装备同批", "9": "全部清空",
                                                           "10": "全部清空", "12": "替换同名"}}, "批量成交")
            history = read_history(self.data_dir, before)
            self.assertEqual(history.stats.batches, before.stats.batches)
            self.assertEqual(history.stats.candidates, before.stats.candidates)
            self.assertEqual({row.name for row in filter_items(history.items, "商店售出")},
                             {"破旧铁扣腰带", "简易木弓", "铁肩板"})
            self.assertEqual([row.status for row in filter_items(history.items, "铁肩板")],
                             ["已进包", "商店售出"])
            for name in ("留仓装备", "来源待核护甲", "待核护肩"):
                self.assertEqual(filter_items(history.items, name)[0].status, "已进包")

            ledger.event("merchant_bulk", {"trip": trip, "gold": 414, "count": 2, "slots": [8, 8],
                                           "source_keys": {"8": "装备同批"}}, "重复格位")
            self.assertEqual(filter_items(read_history(self.data_dir).items, "留仓装备")[0].status, "已进包")

    def test_warehouse_full_keeps_partial_report_separate_from_completed_count(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            ledger.loot([{"name": "风帽", "count": 1}], "已完成-0-5-6")
            ledger.finish_trip({"returned": True, "reentered": True}, "已完成")
            ledger.event("stage", {"stage": "native", "trip": "已完成"})
            ledger.loot([{"name": "烬心束带", "count": 1, "quality": "橙色"}], "仓满趟-0-5-6")
            ledger.loot([{"name": "另一趟物品", "count": 1}], "另一趟-0-5-6")
            ledger.event("store", {"after": {"bag": 46}, "pages_before": {"1": 43, "2": 44},
                                   "pages_after": {"1": 50, "2": 50}}, "仓满趟store-1")
            before = read_history(self.data_dir)
            self.assertEqual(len(before.trips), 1)
            # A state transition may occur without a new pickup, run, or completed trip.
            ledger.event("stage", {"stage": "native", "trip": "仓满趟"})
            ledger.event("stage", {"stage": "native", "trip": "仓满趟"})
            history = read_history(self.data_dir, before)

        self.assertEqual(history.count, 1)
        self.assertEqual(len(history.trips), 2)
        report = next(report for _, report in history.trips if "本趟未完成收存" in report)
        self.assertIn("最后确认的背包占用 46/60 格", report)
        self.assertIn("核对仓页净增 13 格", report)
        self.assertIn("烬心束带 ×1", report)
        self.assertNotIn("风帽", report)
        self.assertNotIn("另一趟物品", report)
        item = next(item for item in history.items if item.name == "烬心束带")
        self.assertEqual(item.status, "已进包")
        self.assertEqual(filter_items(history.items, "仓满收尾"), (item,))
        self.assertEqual(filter_items(history.items, "橙色"), (item,))

    def test_warehouse_already_full_uses_last_confirmed_bag_snapshot(self):
        with redirect_stdout(StringIO()), closing(Ledger(self.data_dir)) as ledger:
            ledger.event("stage", {"stage": "native", "trip": "满仓"})
        (self.data_dir / "session.json").write_text(
            json.dumps({"id": "满仓", "stage": "native", "after": 60}), encoding="utf-8"
        )
        report = read_history(self.data_dir).trips[0][1]
        self.assertIn("最后确认的背包占用 60/60 格", report)
        self.assertIn("核对仓页净增 0 格", report)


if __name__ == "__main__":
    unittest.main()
