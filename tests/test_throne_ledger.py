import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from deskrawl.throne_ledger import Ledger, snapshot


def at(clock, day=1):
    return f"2027-01-{day:02d}T{clock}+08:00"


def result(kind, clock, seconds, level="简单 8-10", **fields):
    return dict(kind=kind, time=clock, level=level, seconds=seconds, **fields)


class ThroneLedgerTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.ledger = self.open_ledger()

    def open_ledger(self, session="original"):
        return self.enterContext(closing(Ledger(self.folder, session)))

    def test_failure_banner_requires_two_frames_and_a_fresh_adjacent_retreat(self):
        loss = result("战败", "21:49", 113.70)
        self.ledger.observe_level("简单 8-9", at("21:49:00"))
        for receipt, current in [
            (None, "简单 8-9"),
            ({**loss, "seconds": None}, "简单 8-9"),
            (loss, None),
            (loss, "简单 8-10"),
            (loss, "简单 8-8"),
            (loss, "普通 8-9"),
        ]:
            self.ledger.observe_banner(None)
            for _ in range(2):
                self.assertEqual(self.ledger.observe_banner(receipt, current, at("21:49:01")), [])
        self.assertEqual(snapshot(self.folder)["losses"], 0)

        self.ledger.observe_banner(None)
        self.assertEqual(self.ledger.observe_banner(loss, "简单 8-9", at("21:49:02")), [])
        entered = self.ledger.observe_banner(loss, "简单 8-9", at("21:49:03"))
        self.assertEqual([(row["kind"], row["seconds"]) for row in entered], [("战败", 113.70)])
        self.assertEqual(self.ledger.observe_banner(loss, "简单 8-9", at("21:49:04")), [])
        self.assertEqual(snapshot(self.folder)["losses"], 1)

    def test_cross_chapter_banner_then_log_keeps_one_win(self):
        clear = result("通关", "22:01", 184.06)
        self.assertEqual(self.ledger.observe_banner(clear, "简单 9-1", at("22:01:01")), [])
        entered = self.ledger.observe_banner(clear, "简单 9-1", at("22:01:02"))
        self.assertEqual(len(entered), 1)
        self.assertEqual(self.ledger.observe_logs([{**clear, "gold": 384}], at("22:01:20")), [])

        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["baseline_wins"]), (1, 0))
        self.assertEqual(book["best_clear"], "简单 8-10")
        self.assertEqual(book["average_seconds"], 184.06)
        self.assertEqual(book["runs"][0]["when"], at("22:01:02"))
        self.assertEqual((book["runs"][0]["source"], book["runs"][0]["gold"]), ("横幅与战报日志", 384))

    def test_log_then_failure_banner_refines_duration_and_keeps_attribution(self):
        clear = result("通关", "21:47", 170.61, "简单 8-9")
        self.ledger.observe_logs([clear], at("21:47:05"))
        death = dict(kind="阵亡", time="21:48", hero="狂战士", skill="深渊灾变")
        failure = result("战败", "21:49", None)
        entries = self.ledger.observe_logs([failure, death, clear], at("21:49:05"))
        self.assertEqual([row["kind"] for row in entries], ["战败"])
        self.assertEqual(entries[0]["first_death"]["hero"], "狂战士")

        loss = {**failure, "seconds": 113.70}
        self.ledger.observe_banner(loss, "简单 8-9", at("21:49:06"))
        self.assertEqual(self.ledger.observe_banner(loss, "简单 8-9", at("21:49:07")), [])
        book = snapshot(self.folder)
        self.assertEqual((book["losses"], len(book["runs"])), (1, 2))
        latest = book["runs"][0]
        self.assertEqual((latest["source"], latest["seconds"]), ("横幅与战报日志", 113.70))
        self.assertEqual(latest["when"], at("21:49:05"))

    def test_banner_then_log_keeps_one_win_and_holds_conflicting_gold(self):
        banner = result("通关", "00:01", 186.15, "简单 9-5", gold=535)
        self.ledger.observe_banner(banner, "简单 9-6", at("00:01:29", day=2))
        first, = self.ledger.observe_banner(banner, "简单 9-6", at("00:01:30", day=2))
        detail = {**banner, "gold": 246}
        self.assertEqual(self.ledger.observe_logs([detail], at("00:09:31", day=2)), [])
        book = snapshot(self.folder)
        row, = book["runs"]
        self.assertEqual((book["wins"], book["baseline_wins"], row["id"]), (1, 0, first["id"]))
        self.assertEqual(row["source"], "横幅与战报日志")
        self.assertIsNone(row["gold"])
        self.assertTrue(row["gold_conflict"])
        self.assertEqual(row["gold_sources"], {"战场横幅": 535, "战报日志": 246})
        self.assertIsNone(self.ledger._db.execute("SELECT gold FROM runs WHERE id=?", (row["id"],)).fetchone()[0])

    def test_log_first_joins_the_same_banner_across_midnight_and_survives_reopen(self):
        detail = result("通关", "23:59", 186.15, "简单 9-5", gold=246)
        self.ledger.observe_logs([detail], at("23:59:59"))
        original, = snapshot(self.folder)["runs"]
        banner = {**detail, "gold": 535}
        self.ledger.observe_banner(banner, "简单 9-6", at("00:00:12", day=2))
        self.assertEqual(self.ledger.observe_banner(banner, "简单 9-6", at("00:00:13", day=2)), [])

        resumed = self.open_ledger()
        resumed.observe_banner(banner, "简单 9-6", at("00:00:18", day=2))
        self.assertEqual(resumed.observe_banner(banner, "简单 9-6", at("00:00:19", day=2)), [])
        row, = snapshot(self.folder)["runs"]
        self.assertEqual((row["id"], row["time"], row["source"]), (original["id"], "23:59", "横幅与战报日志"))
        self.assertIsNone(row["gold"])
        self.assertEqual(row["gold_sources"], {"战场横幅": 535, "战报日志": 246})

    def test_log_refinement_does_not_override_an_existing_banner_amount(self):
        banner = result("通关", "00:01", 186.15, "简单 9-5", gold=535)
        self.ledger.observe_banner(banner, "简单 9-6", at("00:01:29", day=2))
        self.ledger.observe_banner(banner, "简单 9-6", at("00:01:30", day=2))
        detail = result("通关", "00:01", 186.15, "简单 9-5")
        self.ledger.observe_logs([detail], at("00:02:20", day=2))
        self.assertEqual(snapshot(self.folder)["runs"][0]["gold"], 535)

        for second in ("21", "22"):
            self.assertEqual(self.ledger.observe_logs([{**detail, "gold": 246}], at(f"00:02:{second}", day=2)), [])
        row, = snapshot(self.folder)["runs"]
        self.assertTrue(row["gold_conflict"])
        self.assertIsNone(row["gold"])
        self.assertEqual(row["gold_sources"]["战报日志"], 246)
        self.assertEqual(row["gold_sources"]["战场横幅"], 535)

    def test_other_durations_and_a_new_days_equal_duration_remain_separate(self):
        banner = result("通关", "00:01", 186.15, "简单 9-5", gold=535)
        self.ledger.observe_banner(banner, "简单 9-6", at("00:01:29"))
        self.ledger.observe_banner(banner, "简单 9-6", at("00:01:30"))
        self.ledger.observe_logs([{**banner, "seconds": 171.20, "gold": 500}], at("00:01:45"))
        self.ledger.observe_logs([{**banner, "gold": 246}], at("00:01:45", day=2))
        rows = snapshot(self.folder)["runs"]
        self.assertEqual(len(rows), 3)
        self.assertCountEqual([(row["seconds"], row["gold"]) for row in rows],
                            [(186.15, 535), (171.20, 500), (186.15, 246)])
        self.assertNotIn("横幅与战报日志", {row["source"] for row in rows})

    def test_short_two_source_candidate_stays_in_review_without_assigning_two_wins(self):
        banner = result("通关", "00:01", 20.15, "简单 9-5", gold=535)
        self.ledger.observe_banner(banner, "简单 9-6", at("00:01:02"))
        first, = self.ledger.observe_banner(banner, "简单 9-6", at("00:01:03"))
        self.assertEqual(self.ledger.observe_logs([{**banner, "gold": 246}], at("00:01:56")), [])
        book = snapshot(self.folder)
        row, = book["runs"]
        self.assertEqual((row["id"], row["source"]), (first["id"], "战场横幅"))
        self.assertIsNone(row["gold"])
        review, = book["settlement_review"]
        self.assertEqual(review["candidate_runs"], [first["id"]])
        self.assertEqual((review["source"], review["gold"]), ("战报日志", 246))

    def test_competing_short_runs_do_not_get_linked_by_their_gold_amounts(self):
        first = result("通关", "00:01", 20.15, "简单 9-5", gold=246)
        second = {**first, "gold": 535}
        self.ledger.observe_logs([second, first], at("00:01:40"))
        before = snapshot(self.folder)
        self.assertEqual(before["baseline_wins"], 2)

        self.ledger.observe_banner(second, "简单 9-6", at("00:01:42"))
        self.assertEqual(self.ledger.observe_banner(second, "简单 9-6", at("00:01:43")), [])
        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["baseline_wins"]), (0, 2))
        self.assertEqual({row["source"] for row in book["runs"]}, {"战报日志"})
        review, = book["settlement_review"]
        self.assertCountEqual(review["candidate_runs"], [row["id"] for row in before["runs"]])
        self.assertEqual((review["source"], review["gold"]), ("战场横幅", 535))

    def test_reconnect_reuses_same_minute_occurrences_and_refines_fields(self):
        older = result("战败", "21:48", 113.70)
        self.ledger.observe_logs([older, older], at("21:48:29"))
        newer = result("通关", "21:49", 170.61, "简单 8-9")
        self.assertEqual(len(self.ledger.observe_logs([newer, older, older], at("21:49:15"))), 1)

        reopened = self.open_ledger("resumed")
        while_offline = result("战败", "21:51", 141.78)
        history = [while_offline, {**newer, "gold": 515}, older, older]
        self.assertEqual(reopened.observe_logs(history, at("21:51:54")), [])
        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["losses"], book["baseline_losses"]), (1, 0, 3))
        self.assertEqual(len(book["runs"]), 4)
        self.assertEqual(next(row for row in book["runs"] if row["kind"] == "通关")["gold"], 515)

        arrived = result("通关", "21:53", 173.21, "简单 8-9")
        rows = reopened.observe_logs([arrived, *history], at("21:53:23"))
        self.assertEqual([row["session"] for row in rows], ["resumed"])
        self.assertEqual(reopened.observe_logs([arrived, *history], at("21:53:24")), [])
        self.assertEqual(snapshot(self.folder)["wins"], 2)

    def test_midnight_rebuilds_the_cursor_without_rebooking_yesterdays_rows(self):
        old = result("通关", "23:58", 170.61, "简单 8-9")
        last_night = result("战败", "23:59", 113.70)
        after_midnight = result("通关", "00:00", 171.24, "简单 8-9")
        self.ledger.observe_logs([old], at("23:58:35"))
        self.ledger.observe_logs([last_night, old], at("23:59:37"))
        self.assertEqual(self.ledger.observe_logs([after_midnight, last_night, old], at("00:00:38", day=2)), [])
        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["losses"], book["baseline_wins"]), (0, 1, 2))
        self.assertEqual([row["time"] for row in book["runs"]], ["00:00", "23:59", "23:58"])
        self.assertEqual(book["runs"][1]["when"], at("23:59:37"))

        latest = result("战败", "00:02", 141.78)
        entered = self.ledger.observe_logs([latest, after_midnight, last_night, old], at("00:02:42", day=2))
        self.assertEqual([row["seconds"] for row in entered], [141.78])
        self.assertEqual(snapshot(self.folder)["losses"], 2)

    def test_reordered_first_frame_after_midnight_cannot_backdate_a_known_run(self):
        older = result("通关", "23:50", 170.61, "简单 8-9")
        newer = result("战败", "23:56", 113.70)
        self.ledger.observe_logs([newer, older], at("23:57:00"))
        old_book = snapshot(self.folder)
        resumed = self.open_ledger("resumed")
        self.assertEqual(resumed.observe_logs([older, newer], at("00:00:05", day=2)), [])
        self.assertEqual(snapshot(self.folder)["runs"], old_book["runs"])

        first = result("通关", "00:01", 171.24, "简单 8-9")
        self.assertEqual(resumed.observe_logs([first, newer, older], at("00:01:12", day=2)), [])
        next_loss = result("战败", "00:02", 141.78)
        rows = resumed.observe_logs([next_loss, first, newer, older], at("00:02:22", day=2))
        self.assertEqual([row["seconds"] for row in rows], [141.78])
        book = snapshot(self.folder)
        self.assertEqual((book["losses"], book["baseline_losses"], len(book["runs"])), (1, 1, 4))

    def test_old_log_view_is_not_redated_when_its_clocks_recur_the_next_day(self):
        older = result("通关", "23:50", 170.61, "简单 8-9")
        newer = result("战败", "23:56", 113.70)
        view = [newer, older]
        self.ledger.observe_logs(view, at("23:57:00"))
        original = snapshot(self.folder)["runs"]
        self.ledger.observe_logs(view, at("00:01:00", day=2))
        self.assertEqual(self.ledger.observe_logs(view, at("23:53:00", day=2)), [])
        self.assertEqual(snapshot(self.folder)["runs"], original)

        current = result("通关", "23:58", 184.06)
        rows = self.ledger.observe_logs([current, *view], at("23:58:10", day=2))
        self.assertEqual([row["seconds"] for row in rows], [184.06])
        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["baseline_wins"], book["baseline_losses"]), (1, 1, 1))

    def test_no_overlap_retains_gap_rows_as_baseline_then_resumes_live_accounting(self):
        old = result("通关", "21:30", 170.61, "简单 8-9")
        self.ledger.observe_logs([old], at("21:30:44"))
        gap = [result("战败", "21:48", 113.70), result("通关", "21:46", 173.21, "简单 8-9")]
        self.assertEqual(self.ledger.observe_logs(gap, at("21:48:40")), [])
        self.assertEqual(self.ledger.observe_logs(gap, at("21:48:41")), [])
        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["losses"], len(book["runs"])), (0, 0, 3))

        arrived = result("通关", "21:50", 184.06)
        rows = self.ledger.observe_logs([arrived, *gap], at("21:50:07"))
        self.assertEqual([row["seconds"] for row in rows], [184.06])
        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["baseline_wins"], book["baseline_losses"]), (1, 2, 1))

    def test_banner_at_midnight_merges_into_the_first_log_baseline(self):
        older = result("通关", "23:57", 173.21, "简单 8-9")
        self.ledger.observe_logs([older], at("23:57:30"))
        clear = result("通关", "00:00", 184.06)
        self.ledger.observe_banner(clear, "简单 9-1", at("00:00:03", day=2))
        self.assertEqual(len(self.ledger.observe_banner(clear, "简单 9-1", at("00:00:04", day=2))), 1)
        self.assertEqual(self.ledger.observe_logs([{**clear, "gold": 384}, older], at("00:00:25", day=2)), [])
        book = snapshot(self.folder)
        self.assertEqual((book["wins"], book["baseline_wins"], len(book["runs"])), (1, 1, 2))
        self.assertEqual((book["runs"][0]["source"], book["runs"][0]["gold"]), ("横幅与战报日志", 384))

    def test_reordered_log_or_cleared_view_cannot_book_an_old_row_as_live(self):
        older = result("通关", "21:47", 170.61, "简单 8-9")
        newer = result("战败", "21:49", 113.70)
        self.ledger.observe_logs([newer, older], at("21:49:05"))
        self.assertEqual(self.ledger.observe_logs([older, newer], at("21:49:06")), [])
        self.assertEqual(len(snapshot(self.folder)["runs"]), 2)

        self.ledger.observe_logs([], at("21:49:10"))
        new = result("通关", "21:50", 169.95, "简单 8-9")
        self.assertEqual(self.ledger.observe_logs([new, newer, older], at("21:50:01")), [])
        self.assertEqual((snapshot(self.folder)["wins"], snapshot(self.folder)["baseline_wins"]), (0, 2))

    def test_stack_delta_and_log_share_a_receipt_in_either_arrival_order(self):
        older = result("战败", "21:47", 113.70)
        scroll = "初级技能卷轴"
        book = "小经验书"
        self.ledger.observe_logs([older], at("21:47:15"))
        self.ledger.observe_inventory(materials={scroll: 63, book: 2}, observed_at=at("21:48:00"))
        first = dict(kind="获得", time="21:49", name=scroll, count=1)
        self.ledger.observe_logs([first, older], at("21:49:05"))
        inventory = self.ledger.observe_inventory(
            materials={scroll: 64, book: 2}, bag_used=2, capacity=48, observed_at=at("21:49:50"),
        )
        self.assertEqual(inventory, [])

        delta, = self.ledger.observe_inventory(materials={book: 9}, observed_at=at("21:52:30"))
        second = dict(kind="获得", time="21:52", name=book, count=7)
        self.assertEqual(self.ledger.observe_logs([second, first, older], at("21:52:45")), [])
        receipts = snapshot(self.folder)["loot"]
        self.assertEqual([(row["name"], row["count"]) for row in receipts], [(book, 7), (scroll, 1)])
        self.assertEqual(receipts[0]["id"], delta["id"])
        self.assertTrue(all(row["confirmed_in_bag"] and row["verified"] for row in receipts))

    def test_inventory_counter_reset_does_not_turn_slots_into_drop_receipts(self):
        self.ledger.observe_inventory({"优秀": 10}, bag_used=32, capacity=80, observed_at=at("21:38:01"))
        self.ledger.observe_inventory({"优秀": 12}, bag_used=34, capacity=80, observed_at=at("21:39:01"))
        book = snapshot(self.folder)
        self.assertEqual(book["inventory"]["equipment_delta"], {"优秀": 2})
        self.assertEqual(book["loot"], [])
        self.ledger.observe_inventory({"优秀": 1}, bag_used=28, capacity=80, observed_at=at("21:41:01"))
        book = snapshot(self.folder)
        self.assertEqual(book["inventory"]["equipment_delta"], {})
        self.assertEqual(book["inventory"]["free"], 52)
        self.assertEqual(book["loot"], [])

    def test_unresolved_action_survives_session_and_is_charged_once_on_its_own_day(self):
        action = self.ledger.begin_action("育蛋", {"ready": 1}, cost=3, daily_limit=3, observed_at=at("23:59:50"))
        self.assertTrue(action)
        resumed = self.open_ledger("resumed")
        self.assertEqual(resumed.pending_action()["id"], action)
        self.assertIsNone(resumed.begin_action("育蛋", {"ready": 1}, observed_at=at("00:00:01", day=2)))

        evidence = {"new_pet": "赤沙毒蝎", "actual_cost": 2}
        loot = [dict(name="赤沙毒蝎", count=1, quality="稀有", item_level=10)]
        finished = resumed.finish_action(action, evidence, loot=loot, observed_at=at("00:00:05", day=2))
        self.assertEqual(finished["outcome"], "confirmed")
        self.assertEqual(resumed.finish_action(action, evidence, loot=loot), finished)
        self.assertIsNone(resumed.pending_action())
        self.assertEqual((resumed.budget_spent("2027-01-01"), resumed.budget_spent("2027-01-02")), (2, 0))
        row, = snapshot(self.folder)["loot"]
        self.assertEqual((row["name"], row["item_level"]), ("赤沙毒蝎", 10))

    def test_stale_pre_intent_evidence_cannot_clear_a_pending_action(self):
        action = self.ledger.begin_action("育蛋", {"ready": 1}, cost=3, observed_at=at("00:00:02", day=2))
        resumed = self.open_ledger("resumed")
        evidence = {"new_pet": "赤沙毒蝎", "actual_cost": 2}
        loot = [dict(name="赤沙毒蝎", count=1)]
        with self.assertRaisesRegex(ValueError, "早于"):
            resumed.finish_action(action, evidence, loot=loot, observed_at=at("23:59:59"))
        self.assertEqual(resumed.pending_action()["id"], action)
        self.assertIsNone(resumed.begin_action("育蛋", {"ready": 1}, observed_at=at("00:00:03", day=2)))
        self.assertEqual(snapshot(self.folder)["loot"], [])

        finished = resumed.finish_action(action, evidence, loot=loot, observed_at=at("00:00:05", day=2))
        self.assertEqual(finished["outcome"], "confirmed")
        self.assertEqual(resumed.budget_spent("2027-01-02"), 2)
        self.assertEqual(len(snapshot(self.folder)["loot"]), 1)

    def test_lower_stage_refarming_does_not_reset_three_failures_on_the_target(self):
        history = [result("通关", "21:47", 170.61, "简单 8-9")]
        self.ledger.observe_logs(history, at("21:47:35"))
        for minute, seconds in (("49", 113.70), ("52", 141.78), ("55", 130.27)):
            history.insert(0, result("战败", f"21:{minute}", seconds))
            self.ledger.observe_logs(history, at(f"21:{minute}:38"))
            refarm = str(int(minute) + 1)
            history.insert(0, result("通关", f"21:{refarm}", 173.21, "简单 8-9"))
            self.ledger.observe_logs(history, at(f"21:{refarm}:40"))
        stall = snapshot(self.folder)["stall"]
        self.assertEqual((stall["level"], stall["count"]), ("简单 8-10", 3))

        history.insert(0, result("通关", "22:01", 184.06))
        self.ledger.observe_logs(history, at("22:01:05"))
        self.assertIsNone(snapshot(self.folder)["stall"])

    def test_snapshot_of_missing_ledger_is_read_only(self):
        missing = self.folder / "missing"
        book = snapshot(missing)
        self.assertEqual((book["wins"], book["losses"], book["runs"], book["loot"]), (0, 0, [], []))
        self.assertIsNone(book["last_result_at"])
        self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()
