"""Run real job/ledger guards with simulated, non-interactive panels."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl.automation import normalized
from deskrawl.device import Blocked
from deskrawl.throne_jobs import Jobs
from deskrawl.throne_ledger import snapshot
from deskrawl.throne_panels import Panel
from deskrawl.throne_worker import ThroneWorker


class EquipmentTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dev = d = Mock(control=True, pid=109, hwnd=42)
        d.root.hwnd = 42
        d.guard.interrupted = False
        d.refresh.return_value = {}
        vision = Mock()
        vision.read.return_value = SimpleNamespace(level="简单 10-10")
        self.w = w = ThroneWorker(d, Mock(), folder=self.root, vision=vision)
        self.addCleanup(w.close)
        w.configure(normalized(dict(throne_mode="daily", throne_forge=True, throne_free=10)), "run")
        w.state.update(level="简单 10-10")
        w._detail.update(protect_trade=True)
        self.job = j = Jobs(w)
        j._cleanup = Mock()
        self.bag = Panel("items","equipment",1,dict(bag_used=180,capacity=180),{"smith":(62,705)})
        self.after = Panel("items","equipment",1,dict(bag_used=172,capacity=180),{})
        self.empty = Panel("forge","empty",1,{},{"fill":(250,452)})
        self.ready = Panel("forge","ready",1,dict(quality="普通",item_level=10,levels=[10]*9,
                            signature=list("abcdefghi")),{"combine":(460,548)})
        self.result = Panel("forge","empty",1,dict(result_quality="优秀",result_level=10),{})
        self.frames = [self.bag,self.empty,self.ready,self.result]
        j._read = Mock(side_effect=self.frames)
        j.last_frame = np.zeros((20,20,3),dtype="uint8")
        w.panels = Mock()
        w.panels.identify.side_effect = [self.bag,self.bag,self.after,self.after]
        d._view.return_value.frame.return_value = j.last_frame
        self.clicks = []
        def register(h,kind):
            j.created.append((h,kind))
            d.hwnd = h
            d.refresh.return_value = dict(j.created)
            return h
        j._show = Mock(side_effect=lambda key,kind:register(9,kind))
        j._new = Mock(side_effect=lambda kind:register(10,kind))
        j._sample = Mock(side_effect=lambda *a,**kw:self.frames[len(self.clicks)])
        def click(h,xy,verify,on_send=None):
            if not verify(j.last_frame):
                raise Blocked("按钮或材料变化")
            if on_send:
                on_send()
                self.assertEqual(w.ledger.pending_action()["operation"],"装备合成")
            self.clicks.append(xy)
        d.click.side_effect = click
        delay = patch("deskrawl.throne_jobs.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)

    def test_receipt_and_butler_delta(self):
        since = (datetime.now().astimezone()-timedelta(minutes=1)).isoformat()
        self.job.perform("整理")
        self.assertEqual(self.clicks,[(62,705),(250,452),(460,548)])
        self.assertIsNone(self.w.ledger.pending_action())
        self.assertEqual(self.w.state["bag_used"],172)
        self.assertEqual(self.w.ledger.forged_space(since,self.w.state["last_audit_at"]),8)
        self.assertEqual(self.w.ledger.forged_space(since,since),0)
        self.assertEqual(len(list(self.root.rglob("forge-*/*.png"))),4)
        self.w._detail["collection_cursor"] = dict(session="run",pid=109,day=datetime.now().date().isoformat(),
                                                  count=10,used=180,at=since)
        self.w.started = 0
        self.w.state["bag_used"] = 175
        self.w._collections(dict(collected_total=13))
        loot = snapshot(self.root)["loot"]
        self.assertEqual({x["kind"]:x["count"] for x in loot},{"合成消耗":9,"合成产物":1,"进包":3})
        self.assertTrue(all(x["verified"] for x in loot))

    def test_result_lost_no_retry_even_in_next_job(self):
        self.frames[3] = Blocked("无回执")
        with self.assertRaises(Blocked):
            self.job.perform("整理")
        self.assertIsNotNone(snapshot(self.root)["pending"])
        self.job._cleanup.assert_not_called()
        self.dev.refresh.return_value = {}
        self.dev.hwnd = 42
        again = Jobs(self.w)
        again._show = Mock()
        again.perform("整理")
        again._show.assert_not_called()
        self.assertEqual(self.clicks.count((460,548)),1)

    def test_inventory_does_not_release_eight(self):
        self.after.data.update(bag_used=171)
        self.w.panels.identify.side_effect = [self.bag,self.bag,self.after,Blocked("占用不符")]
        with self.assertRaises(Blocked):
            self.job.perform("整理")
        self.assertTrue(self.w.ledger.pending_action())
        self.assertEqual(self.clicks.count((460,548)),1)
        self.assertFalse(snapshot(self.root)["loot"])

    def test_changed_signature_blocks_submit(self):
        changed = Panel("forge","ready",1,{**self.ready.data,"signature":list("abcdefghj")},self.ready.buttons)
        self.job._sample.side_effect = [self.bag,self.empty,changed]
        with self.assertRaises(Blocked):
            self.job.perform("整理")
        self.assertEqual(self.clicks,[(62,705),(250,452)])
        self.assertIsNone(self.w.ledger.pending_action())

    def test_unverified_inputs(self):
        from deskrawl.throne_sort import _eligible
        self.assertTrue(_eligible(self.ready))
        for change in (dict(quality="稀有"),dict(quality="史诗"),dict(levels=[110]*9),dict(levels=[1]*8),
                       dict(signature=["a"]*8),dict(signature=["a"]*8+[""])):
            preview = Panel("forge","ready",1,{**self.ready.data,**change},self.ready.buttons)
            self.assertFalse(_eligible(preview))
        self.frames[2] = Blocked("未能核实九件材料")
        self.job.perform("整理")
        self.assertEqual(len(self.clicks),2)
        self.assertFalse(self.w.ledger.pending_action())

    def test_mixed_levels_preserve_each_count(self):
        self.ready.data.update(levels=[30,20,20,20,20,20,20,10,1],item_level=None)
        self.result.data.update(result_level=20)
        self.job.perform("整理")
        rows=snapshot(self.root)["loot"]
        self.assertEqual({row["item_level"]:row["count"] for row in rows if row["kind"]=="合成消耗"},
                         {1:1,10:1,20:6,30:1})
        self.assertEqual([row["item_level"] for row in rows if row["kind"]=="合成产物"],[20])

    def test_simultaneous_new_gear_needs_independent_counter_and_follower(self):
        self.bag.data.update(bag_used=172,carried=20)
        self.after.data.update(bag_used=180,carried=6)
        with patch("deskrawl.throne_sort._new_equipment",side_effect=[0,0,17,17]):
            self.job.perform("整理")
        self.assertIsNone(self.w.ledger.pending_action())
        self.assertEqual(self.clicks.count((460,548)),1)
        action=snapshot(self.root)["actions"][0]
        self.assertEqual(action["after"]["bag_used"],180)
        self.assertEqual(action["after"]["incoming"],16)
        self.assertEqual(action["after"]["freed"],8)
        self.assertNotIn("进包",[i["kind"] for i in snapshot(self.root)["loot"]])

    def test_no_explanation_from_changed_bag_alone(self):
        from deskrawl.throne_sort import _concurrent
        before=dict(bag_used=172,capacity=180,unread=0,carried=20)
        self.after.data.update(bag_used=180,carried=6)
        for badge in [None,0,15,16,18,20,True]:
            self.assertFalse(_concurrent(before,self.after,badge))
        for change in (dict(unread=None),dict(unread=1),dict(carried=6),dict(capacity=200)):
            self.assertFalse(_concurrent({**before,**change},self.after,17))
        self.after.data.update(carried=1)
        self.assertFalse(_concurrent(before,self.after,17))

    def test_disagreeing_new_badges_leave_transaction_pending(self):
        self.bag.data.update(bag_used=172,carried=20)
        self.after.data.update(bag_used=180,carried=6)
        self.w.panels.identify.side_effect=[self.bag,self.bag,self.after,self.after,Blocked("不一致")]
        with patch("deskrawl.throne_sort._new_equipment",side_effect=[0,0,17,16]),self.assertRaises(Blocked):
            self.job.perform("整理")
        self.assertTrue(self.w.ledger.pending_action())
        self.assertEqual(self.clicks.count((460,548)),1)

    def test_fresh_bag_overrides_previous_full(self):
        self.w.state.update(bag_used=180,capacity=180)
        self.bag.data.update(bag_used=169)
        self.job.perform("整理")
        self.assertFalse(self.clicks)

    def test_disabled_and_existing_panels_are_untouched(self):
        self.w.cfg["throne_forge"] = False
        self.job.perform("整理")
        self.w.cfg["throne_forge"] = True
        self.dev.refresh.return_value = {28:"items"}
        self.job.perform("整理")
        self.dev.refresh.return_value = {}
        self.w.mode = "observe"
        self.job.perform("整理")
        self.job._show.assert_not_called()
        self.assertFalse(self.clicks)

    def test_trade_protection_explicitly_off(self):
        self.w._detail["protect_trade"] = False
        with self.assertRaises(Blocked):
            self.job.perform("整理")
        self.job._show.assert_not_called()

    def test_plan_threshold_and_standalone(self):
        w = self.w
        w._has_battle, w._open = True, False
        w.cfg["throne_audit"] = True
        w._due["整理"] = 1
        w.state.update(bag_used=169,capacity=180)
        w._plan()
        self.assertNotEqual(w._task,"整理")
        w.state["bag_used"] = 170
        w._plan()
        self.assertEqual(w._task,"整理")
        w.state.pop("bag_used")
        w.cfg["throne_audit"] = False
        w._plan()
        self.assertEqual(w._task,"整理")
        w.cfg["throne_forge"] = False
        w._plan()
        self.assertIsNone(w._task)
