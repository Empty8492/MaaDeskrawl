import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import rift_vision as rv
from deskrawl.lootreader import LootReader
from deskrawl.rift_worker import DeskWorker

SAMPLES = Path(__file__).parent / "fixtures" / "rift"


def screen(name):
    f = np.zeros((1068, 1920, 3), np.uint8)
    x, y = (
        (670, 432)
        if name.startswith("clear")
        else (1618, 968)
        if name == "hud"
        else (682, 280)
    )
    path = SAMPLES / (name + ".png")
    if name.startswith("clear") and not path.exists():
        raise unittest.SkipTest("需要本机结算回放样本")
    region = cv2.imdecode(np.fromfile(path, np.uint8), 1)
    h, w = region.shape[:2]
    f[y : y + h, x : x + w] = region
    return f


class RiftV2(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patcher = patch("deskrawl.farm.DATA", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dev = Mock()
        self.emit = Mock()
        self.worker = DeskWorker(
            self.dev, self.emit, folder=self.root / "rift", ledger_dir=self.root
        )
        self.addCleanup(self.worker.close)
        self.hud = screen("hud")

    def test_independent_ledger_and_three_live_settlements(self):
        w = self.worker
        old = self.root / "session.json"
        old.write_text('{"stage":"deposit","checking_pages":true}')
        for i in range(3):
            w.observe(self.hud, "rift50")
            w.observe(screen("clear" + str(i)), "rift50")
            w.observe(screen("clear" + str(i)), "rift50")
        runs = [
            json.loads(row[0])
            for row in w.db._db.execute("select data from events where kind='run'")
        ]
        self.assertEqual([r["cumulative"] for r in runs], [23, 24, 25])
        self.assertTrue(all(r["map"] == rv.RIFT for r in runs))
        self.assertEqual(json.loads(old.read_text())["stage"], "deposit")
        self.assertEqual(w.priority(), 0)
        self.dev.key.assert_not_called()

    def test_rift_is_not_gray4_even_with_red_ground(self):
        self.worker.observe(self.hud, "rift50")
        f = self.worker.farm
        with patch("deskrawl.vision.lava", return_value=True):
            self.assertTrue(f.battlefield(self.hud))
            f.mode = "gray4"
            self.assertFalse(f.battlefield(self.hud))

    def test_no_midrun_return_and_single_key_after_spawn(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        f = w.farm
        f.stash.advance("wait_end")
        with (
            patch("deskrawl.rift_worker.roof", return_value=None),
            patch.object(w, "_dismiss_inventory", return_value=self.hud),
            patch.object(rv, "clock", return_value=899),
        ):
            w._return(self.hud)
            self.dev.key.assert_not_called()
            w.new_round = time.monotonic() - 0.5
            w._return(self.hud)
            w._return(self.hud)
            self.dev.key.assert_called_once_with("R")
            self.assertEqual(f.session["stage"], "wait_town")

    def test_late_hover_keeps_lease_for_verified_new_round(self):
        from deskrawl.device import Blocked
        w=self.worker
        w.observe(self.hud,"rift50")
        w.farm.session["stage"]="wait_end"
        self.dev.click.side_effect=Blocked("场景已变")
        with (patch.object(rv,"settlement_town",return_value=(847,866)),
              patch.object(w.farm,"frame",return_value=self.hud),
              patch("deskrawl.rift_worker.roof",return_value=None),
              patch.object(w,"_dismiss_inventory",return_value=self.hud),
              patch.object(rv,"clock",return_value=898)):
            w._return(screen("clear0"))
            w._return(self.hud)
        self.dev.key.assert_called_once_with("R")
        self.assertEqual(w.farm.session["stage"],"wait_town")

    def test_panel_disambiguates_price_level_and_next_button(self):
        frame = screen("entry")
        panel = rv.entry(frame)
        self.assertTrue(panel["cost"] and panel["selected"] and panel["go"])
        self.assertEqual(rv.list_bounds(frame, LootReader(), panel["origin"]), (46, 55))
        dx, dy = panel["origin"]
        frame[411 + dy : 436 + dy, 1197 + dx : 1223 + dx] = 0
        self.assertFalse(rv.entry(frame)["cost"])
        frame[46 + dy : 79 + dy, 1050 + dx : 1144 + dx] = 0
        self.assertFalse(rv.entry(frame)["selected"])
        self.assertIsNone(rv.entry(screen("clear0")))

    def test_monument_and_portal_are_separate_from_payment(self):
        from deskrawl.device import DATA
        def replay(name):
            p = DATA/'v2'/'probe'/(name+'.png')
            if not p.is_file():
                self.skipTest("本机实测截图未安装")
            return cv2.imdecode(np.fromfile(p,np.uint8),1)
        self.assertEqual(rv.statue(replay("statue-town-gate")), (1862,811))
        for name in ("monument", "menu-highlight"):
            menu = replay(name)
            self.assertIsNone(rv.active_portal(menu))
            self.assertEqual(rv.memorial_menu(menu),(1445,661))
            menu[675:700,1390:1490] = 0
            self.assertIsNone(rv.memorial_menu(menu))
        panel = rv.entry(replay("real-gate3"))
        self.assertEqual(rv.list_bounds(replay("real-gate3"),LootReader(),panel["origin"]),(43,52))
        self.assertEqual(panel["row"],(810,840))
        self.assertFalse(panel["selected"])
        self.assertTrue(panel["cost"] and panel["go"])
        for i in range(6):
            im = replay("portal-"+str(i))
            self.assertTrue(rv.active_portal(im))
            self.assertFalse(rv.portal_tip(im,(1409,924)))
        self.assertFalse(rv.active_portal(screen("entry")))

    def test_travel_block_redirects_only_once_without_repaying(self):
        from deskrawl.device import DATA
        path=DATA/"v2/probe/dr-walk50-78.png"
        if not path.is_file():
            self.skipTest("未安装对应实机样本")
        im=cv2.imdecode(np.fromfile(path,np.uint8),1)
        self.assertTrue(rv.travel_warning(im))
        self.assertFalse(rv.travel_warning(screen("hud")))
        w=self.worker
        w.observe(self.hud,"rift50")
        s=w.farm.session
        intent=dict(kind="穿过传送门",before=7834,when=time.time())
        s.update(stage="rift_gate",navigation_intent=intent,returned=True)
        w._gate(im)
        self.assertEqual(s["stage"],"ground")
        self.assertNotIn("navigation_intent",s)
        self.assertEqual(s["gate_recheck"],intent)
        s.update(stage="rift_gate",navigation_intent=intent,ground_checked=True)
        w._gate(im)
        self.assertEqual(s["stage"],"hold")
        self.dev.click.assert_not_called()
        self.dev.key.assert_not_called()

    def test_v2_town_does_not_spam_space(self):
        w = self.worker
        w.observe(self.hud,"rift50")
        f = w.farm
        with patch("deskrawl.rift_worker.roof",return_value=(625,920)):
            f.stash.do_recheck(np.zeros_like(self.hud))
        self.assertEqual(f.session["stage"],"map")
        self.dev.key.assert_not_called()

    def test_right_inventory_receipt_includes_stacked_gems(self):
        from deskrawl.device import DATA
        from deskrawl import merchant, right_bag, vision
        p=DATA/"trips"/"24f0db7a311f44a4978de88decff9330"
        def load(suffix):
            path=p/("pickup-535eabbdce9044afab9211542e8cf82b-"+suffix+".png")
            if not path.is_file():
                self.skipTest("未安装对应实机样本")
            return cv2.imdecode(np.fromfile(path,np.uint8),1)
        pre,post=load("before"),load("after")
        self.assertTrue(right_bag.visible(pre))
        self.assertFalse(right_bag.visible(screen("entry")))
        first,second=map(merchant.translated,[pre,post])
        self.assertEqual(right_bag.stack_increases(first,second,LootReader()),{"20":1,"52":1})
        self.assertEqual(vision.new_slots(vision.bag(first),vision.bag(second)),[31,32])

    def test_external_pause_and_ambiguous_actions(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        f = w.farm
        f.session.update(stage="hold", previous="sell", pending_item={"key": "held"})
        w.resume()
        self.assertEqual(f.session["stage"], "hold")
        self.assertEqual(w.priority(), 0)
        del f.session["pending_item"]
        w.resume()
        self.assertEqual(f.session["stage"], "sell")

    def test_fallback_is_sticky_and_threshold_three(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        w.fallback("资源不足")
        w.observe(self.hud, "rift50")
        self.assertEqual(w.target, "gray4")
        self.assertEqual(w.farm.session["stage"], "wait_end")
        w.farm.session.update(stage="loss")
        w.route.update(failures=3)
        w._hold("连续失败 3 次")
        self.assertEqual(w.priority(), 0)

    def test_entry_selects_once_and_confirms_arrival_without_foreground_billing(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        w.state["skulls"] = 3
        w.farm.session.update(stage="rift_gate", gate_balance=3, route_only=True)
        panel = screen("entry")
        click = []

        def send(pos, valid, commit):
            self.assertTrue(valid(panel))
            commit()
            click.append(pos)

        self.dev.click.side_effect = send
        w._gate(panel)
        w._gate(panel)
        self.assertEqual(click, [rv.entry(panel)["go"]])
        w._gate(self.hud)
        self.assertEqual(w.farm.session["stage"], "farm")
        self.assertEqual(w.route["skull_balance"], {"balance": 3, "clears": 0})
        self.assertEqual(w.state["skulls"], 3)
        self.assertEqual(w.emit.call_args.args, ("入场", "已核实 T50 新局"))
        self.assertEqual(w.priority(), 0)
        self.dev.key.assert_not_called()

    def test_skull_receipt_counts_unique_clears_between_stable_readings(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        w._record_skull_balance(100)
        clear_frame = self.hud.copy()

        def observe_balance(balance):
            w.last_obs = 0
            with patch.object(rv, "skulls", return_value=balance):
                w.observe(self.hud, "rift50")

        def settlement(reader, frame):
            return {"map": rv.RIFT, "duration": 87, "cumulative": clear_count}

        with (
            patch.object(rv, "win", side_effect=lambda frame: frame is clear_frame),
            patch.object(rv, "settlement", side_effect=settlement),
            patch("deskrawl.vision.role", return_value=True),
        ):
            observe_balance(100)
            observe_balance(100)
            self.assertEqual(w.route["skull_balance"], {"balance": 100, "clears": 0})
            for clear_count in (24, 25):
                w.observe(clear_frame, "rift50")
                w.observe(clear_frame, "rift50")
                observe_balance(100)
                observe_balance(100)
            self.assertEqual(w.route["skull_balance"], {"balance": 100, "clears": 2})
            observe_balance(94)
            observe_balance(None)
            observe_balance(94)
            self.assertEqual(w.route["skull_balance"], {"balance": 100, "clears": 2})
            observe_balance(94)
            observe_balance(94)

        receipt, = [call for call in w.emit.call_args_list if call.args[0] == "头骨余额"]
        self.assertEqual(
            receipt.kwargs,
            dict(mode="rift50", before=100, after=94, net_decrease=6, observed_clears=2),
        )
        self.assertEqual(w.route["skull_balance"], {"balance": 94, "clears": 0})
        self.assertEqual(
            json.loads(w.route_file.read_text(encoding="utf8"))["skull_balance"],
            w.route["skull_balance"],
        )

    def test_legacy_skull_pending_keeps_baseline_without_blocking_unreadable_pickup(self):
        self.worker.route_file.write_text('{"await_skull_receipt": 100}', encoding="utf8")
        w = DeskWorker(self.dev, self.emit, folder=self.worker.folder, ledger_dir=self.root)
        self.addCleanup(w.close)
        w.observe(self.hud, "rift50")
        self.assertNotIn("await_skull_receipt", w.route)
        self.assertEqual(w.route["skull_balance"], {"balance": 100, "clears": 0})
        self.assertEqual(w.priority(), 0)

        def pick():
            self.dev.key("SPACE")
            w.farm.last_pick = time.monotonic()

        with (
            patch.object(w.farm, "frame", return_value=self.hud),
            patch.object(w.farm, "step", side_effect=pick),
            patch.object(rv, "skulls", return_value=None),
        ):
            self.assertTrue(w.act(pickup=True))
        self.dev.key.assert_called_once_with("SPACE")
        self.assertEqual(w.route["skull_balance"], {"balance": 100, "clears": 0})
        self.emit.assert_not_called()

    def test_normal_pickup_reconciles_with_two_already_captured_bag_frames(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        w.route["skull_balance"] = {"balance": 100, "clears": 1}
        before, after = self.hud.copy(), self.hud.copy()

        def pick():
            self.dev.key("SPACE")
            w.farm.last_frame = before
            w.farm.last_pick = time.monotonic()

        with (
            patch.object(w.farm, "frame", side_effect=[self.hud, after]),
            patch.object(w.farm, "step", side_effect=pick),
            patch.object(rv, "skulls", return_value=96) as read_skulls,
        ):
            self.assertTrue(w.act(pickup=True))
        self.assertEqual(read_skulls.call_count, 2)
        self.dev.key.assert_called_once_with("SPACE")
        self.assertEqual(w.emit.call_args.kwargs["net_decrease"], 4)
        self.assertEqual(w.emit.call_args.kwargs["observed_clears"], 1)
        self.assertEqual(w.route["skull_balance"], {"balance": 96, "clears": 0})

    def test_right_pickup_reconciles_with_normalized_bag_frames(self):
        from deskrawl import merchant, right_bag

        w = self.worker
        w.observe(self.hud, "rift50")
        w.route["skull_balance"] = {"balance": 100, "clears": 1}
        shifted = np.zeros_like(self.hud)
        before, after = shifted.copy(), shifted.copy()

        def pick(farm, confirmed_at, pickup):
            self.assertTrue(pickup)
            self.dev.key("SPACE")
            farm.last_frame = after
            farm.last_pick = time.monotonic()

        def read_skulls(reader, frame):
            return 97 if frame is before or frame is after else None

        with (
            patch.object(w.farm, "frame", side_effect=[self.hud, shifted, self.hud]),
            patch.object(w.farm, "step"),
            patch.object(merchant, "shifted_bag", side_effect=lambda frame: frame is shifted),
            patch.object(merchant, "translated", return_value=before),
            patch.object(right_bag, "visible", return_value=True),
            patch.object(right_bag, "process", side_effect=pick),
            patch.object(rv, "skulls", side_effect=read_skulls),
        ):
            self.assertTrue(w.act(pickup=True))
        self.dev.key.assert_called_once_with("SPACE")
        self.assertEqual(w.emit.call_args.kwargs["net_decrease"], 3)
        self.assertEqual(w.route["skull_balance"], {"balance": 97, "clears": 0})

    def test_explicit_resume_after_full_warehouse(self):
        self.worker.observe(self.hud, "rift50")
        f = self.worker.farm
        old = f.session["id"]
        f.session.update(stage="native", no_space=True)
        f.passive = True
        f.persist()
        self.worker.resume()
        self.assertEqual(f.session["stage"], "farm")
        self.assertNotEqual(f.session["id"], old)
        self.assertIsNone(f.last_count)
        self.assertTrue(
            (self.worker.folder / ("warehouse-full-" + old + ".json")).exists()
        )

    def test_incomplete_rift_trip_does_not_claim_orphaned_gray_batch(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        d = w.db
        d.loot([{"name": "Old", "count": 1}], "legacy-orphan")
        d.event("pickup", {"trip": "new", "items": []}, "earned")
        d.loot([{"name": "New", "count": 1}], "earned")
        d.finish_trip({"map": rv.RIFT, "returned": True, "reentered": True}, "new")
        self.assertEqual(
            d._db.execute(
                "select trip_id from loot_batches where batch_key='legacy-orphan'"
            ).fetchone()[0],
            None,
        )
        self.assertEqual(
            d._db.execute(
                "select json_extract(data,'$.mode') from events where event_key='earned'"
            ).fetchone()[0],
            "rift50",
        )

    def test_warehouse_full_latches_fallback_and_native_only(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        f = w.farm
        f.session.update(no_space=True, route_only=True, stage="map")
        with patch("deskrawl.town.Town.do_map") as go:
            f.stash.do_map(self.hud)
            go.assert_called_once()
        w.arrived("gray4")
        self.assertEqual(w.farm.mode, "gray4")
        self.assertEqual(w.farm.session["stage"], "native")
        self.assertEqual(w.priority(), 0)

    def test_late_settlement_duration_appears_without_double_count(self):
        w = self.worker
        f = screen("clear0")
        w.observe(f, "rift50")
        chip = cv2.imdecode(np.fromfile(SAMPLES / "revealed-clock.png", np.uint8), 1)
        f[685:837, 626:795] = chip
        w.observe(f, "rift50")
        rows = w.db._db.execute("SELECT data FROM events WHERE kind='run'").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0][0])["duration"], 86)

    def test_first_clear_uses_total_and_late_timer_cannot_replace_it(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        rec = {"map": rv.RIFT, "cumulative": 1, "duration": None, "total_seconds": 83}
        with (
            patch.object(rv, "win", return_value=True),
            patch.object(rv, "settlement", return_value=rec.copy()),
            patch.object(rv, "clock", return_value=95),
        ):
            w.observe(self.hud, "rift50")
            w.observe(self.hud, "rift50")
        rows = w.db._db.execute("SELECT data FROM events WHERE kind='run'").fetchall()
        self.assertEqual(len(rows), 1)
        stored = json.loads(rows[0][0])
        self.assertEqual((stored["duration"], stored["total_seconds"]), (83, 83))
        self.assertEqual(stored["duration_source"], "首局结算总耗时")

    def test_occluded_total_needs_fresh_countdown_and_consecutive_settlement(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        w.route.update(last_count=1, last_total=83, win_wall=1000)
        w.clock, w.clock_at = 810, 198
        rec = {"map": rv.RIFT, "cumulative": 2, "duration": None,
               "total_seconds": None, "occluded_total": 173}
        with (
            patch.object(rv, "settlement", return_value=rec.copy()),
            patch.object(rv, "clock", return_value=None),
            patch("deskrawl.rift_worker.time.time", return_value=1092),
            patch("deskrawl.rift_worker.time.monotonic", return_value=201),
        ):
            w.clock_checked_at = 0
            w.observe(self.hud, "rift50")
            self.assertEqual(w.clock_at, 198)
            w._record_clear(self.hud)
        self.assertIsNone(w.state["last_duration"])
        self.assertIsNone(w.route["last_total"])

        w.route.update(last_count=1, last_total=83, win_wall=1000)
        skipped_count = dict(rec, cumulative=3)
        with (
            patch.object(rv, "settlement", return_value=skipped_count),
            patch("deskrawl.rift_worker.time.time", return_value=1092),
            patch("deskrawl.rift_worker.time.monotonic", return_value=199),
        ):
            w._record_clear(self.hud)
        self.assertIsNone(w.state["last_duration"])
        self.assertIsNone(w.route["last_total"])

        w.route.update(last_count=1, last_total=83, win_wall=1000)
        with (
            patch.object(rv, "settlement", return_value=rec.copy()),
            patch("deskrawl.rift_worker.time.time", return_value=1092),
            patch("deskrawl.rift_worker.time.monotonic", return_value=199),
        ):
            w._record_clear(self.hud)
        self.assertEqual(w.state["last_duration"], 90)
        self.assertEqual(w.route["last_total"], 173)

    @unittest.skipUnless((SAMPLES / "bag-healing.png").exists(), "需要本机背包回放样本")
    def test_healing_numbers_use_multiple_frames_and_independent_capacity(self):
        from deskrawl import vision

        reader = LootReader()
        noisy = cv2.imdecode(np.fromfile(SAMPLES / "bag-healing.png", np.uint8), 1)
        self.assertEqual(vision.counter(noisy, reader), 5)
        self.assertIsNone(vision.bag(noisy).count)
        clean = noisy.copy()
        # Replace the visual effect with the real pixels of an adjacent empty cell.
        clean[855:950, 868:950] = noisy[855:950, 674:756]
        self.assertEqual(vision.bag(clean).count, 5)
        packets = iter([noisy, clean, clean])
        result, grid = rv.stable_bag(
            noisy, lambda: next(packets), reader, lambda _: None, lambda _: True
        )
        self.assertTrue(np.array_equal(result, clean))
        self.assertEqual(grid.count, 5)
        _, grid = rv.stable_bag(
            noisy, lambda: noisy, reader, lambda _: None, lambda _: True
        )
        self.assertIsNone(grid)

    def test_rift_log_normalization_requires_exact_floor(self):
        from deskrawl.runreader import rift_duration

        self.assertEqual(rift_duration("神话裂隙（层级 50）通关，用时 1:23"), 83)
        self.assertIsNone(rift_duration("神话裂隙（层级 51）通关，用时 1:23"))
        self.assertIsNone(rift_duration("神话裂隙（层级 50）失败，用时 1:23"))

    def test_simulated_failure_only_clicks_visually_identified_free_or_town(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        for free in (True, False):
            label = "sim-free" if free else "sim-cost"
            img = cv2.imdecode(np.fromfile(SAMPLES / (label + ".png"), np.uint8), 1)
            frame = np.zeros_like(self.hud)
            frame[470:758, 650:1250] = img
            info = rv.death_dialog(frame, w.farm.reader)
            self.assertEqual(bool(info["free"]), free)
            w.farm.session.update(stage="loss")
            w.farm.session.pop("navigation_intent", None)
            expected = info["free" if free else "town"]

            def click_at(pos, valid, intent, expected=expected, frame=frame):
                self.assertEqual(pos, expected)
                self.assertTrue(valid(frame))
                intent()

            self.dev.click.side_effect = click_at
            w._failure(frame)
            self.assertEqual(w.target, "rift50" if free else "gray4")
            self.assertEqual(w.farm.session["stage"], "loss_sent")

    @unittest.skipUnless((SAMPLES / "bag-healing.png").exists(), "需要本机背包回放样本")
    def test_long_pickup_reads_each_new_slot_and_keeps_mythic_chest(self):
        from deskrawl import vision
        from deskrawl.farm import Farm

        w = self.worker
        w.observe(self.hud, "rift50")
        app = w.farm
        clean = cv2.imdecode(np.fromfile(SAMPLES / "bag-healing.png", np.uint8), 1)
        g = vision.bag(clean)
        added = list(range(5, 18))
        batch = [{"name": "神话宝箱", "count": 1, "quality": "黄色"} for _ in added]
        with (
            patch.object(app, "frame", return_value=clean),
            patch.object(app, "battlefield", return_value=True),
            patch.object(app.reader, "title", return_value="神话宝箱"),
            patch("deskrawl.stash_policy.read_stash_card", return_value=None),
            patch("deskrawl.stash._quantity", return_value=1),
            patch("deskrawl.farm.pause"),
            patch("deskrawl.farm.save"),
        ):
            self.dev.owns.return_value = True
            names = Farm.by_hover(app, g, added, batch)
        self.assertEqual([row["slot"] for row in names], [i + 1 for i in added])
        self.assertEqual(len(names), 13)
        from deskrawl.itemcheck import CHESTS

        self.assertNotIn("神话宝箱", CHESTS)
        self.assertTrue(all(row["evidence"].endswith(".png") for row in names))

    def test_interrupted_sale_never_resubmits_on_resume(self):
        w = self.worker
        w.observe(self.hud, "rift50")
        f = w.farm
        key = f.session["id"] + "-op-7"
        f.session.update(
            stage="hold",
            previous="sell",
            pending_item={"operation": "出售", "key": key},
        )
        w.resume()
        self.assertEqual(f.session["stage"], "reconcile")
        with patch.object(f, "frame", return_value=self.hud):
            self.assertFalse(w._act(False))
        self.assertEqual(f.session["stage"], "hold")
        self.assertIn("凭证", f.session["hold_reason"])
        self.dev.click.assert_not_called()
