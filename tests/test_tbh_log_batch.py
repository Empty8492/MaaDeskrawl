import tempfile
import time
import unittest
from datetime import datetime
from itertools import chain, count, repeat
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl.tbh_actions import recover
from deskrawl.tbh_log import TBHLog
from deskrawl.tbh_log_batch import acquisition, reconcile
from deskrawl.tbh_worker import TBHWorker


def event(name,channel="系统"):
    return dict(channel=channel,kind="获得",detail=name,loot=name)


class FreshMessages(unittest.TestCase):
    def test_deduplicates_tail_and_rebaselines_after_hiding_or_missing_overlap(self):
        log=TBHLog()
        def sample(t,*names):
            with patch.object(log,"_decoded",return_value=([event(n) for n in names],bool(names))):
                return [e['loot'] for e in log.fresh(None,t)]
        self.assertEqual(sample(1,'铁锭','银锭'),[])
        self.assertEqual(sample(1.2,'银锭','银锭'),['银锭'])
        self.assertEqual(sample(1.4,'银锭','银锭'),[])
        self.assertEqual(sample(1.6,'旧装备','旧武器'),[])
        self.assertEqual(sample(1.8),[])
        self.assertEqual(sample(2,'头盔'),[])
        self.assertEqual(sample(2.2,'靴子'),['靴子'])
        self.assertEqual(sample(8,'旧日志'),[])

    def test_filters_chests_bad_text_and_reads_explicit_grade_and_count(self):
        self.assertIsNone(acquisition(event("关卡宝箱（食尸鬼）","战斗")))
        self.assertIsNone(acquisition(event("普通宝箱 (恶魔军团长) ×2")))
        self.assertIsNone(acquisition(event("普通宝箱(混沌的地狱", "战斗")))
        self.assertEqual(acquisition(event("宝箱钥匙"))["name"],"宝箱钥匙")
        self.assertIsNone(acquisition(event("金币？")))
        self.assertEqual(acquisition(event("【稀有】灵魂石碎片 ×3")),
                         dict(name="灵魂石碎片",quality="稀有",count=3,channel="系统"))
        self.assertIsNone(acquisition(dict(kind="提示",detail="获得了旧物品")))

    def test_records_acquisition_keeps_timestamp_for_receipt_evidence(self):
        self.assertEqual(acquisition(dict(event("暴风之杖"), records_time="20:15")),
                         dict(name="暴风之杖", quality="待核", count=None, channel="系统", records_time="20:15"))

    def test_opening_captures_only_new_system_gains_and_persists_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            w=TBHWorker(Mock(),Mock(),Path(d)/"tbh")
            w.s['pending']=dict(operation="开箱",log_capture=True,sent_at=time.time(),log_rows=[])
            w.evidence=Mock(return_value="日志截图")
            w.loot_log.fresh=Mock(return_value=[event("次元之剑"),event("旧饰品","战斗"),
                                                 event("关卡宝箱（精英）","战斗")])
            frame=np.zeros((1115,100,3),np.uint8)
            w.capture_loot(frame,force=True)
            pending=w.s['pending']
            self.assertEqual([(r["name"],r["evidence"]) for r in pending["log_rows"]],[("次元之剑","日志截图")])
            pending['sent_at']-=60
            w.capture_loot(frame,force=True)
            self.assertEqual(len(w.s['pending']['log_rows']),1)
            self.assertEqual(w.dev.method_calls,[])

    def test_pending_records_checkpoint_survives_restart_without_replaying_history(self):
        frame = np.zeros((1115, 1212, 3), np.uint8)
        old = [dict(event("次元盾"), records_time="19:20"),
               dict(kind="通关", channel="战斗", records_time="19:25", detail="折磨瘟疫之地 20",
                    level="折磨瘟疫之地 20", anchor_only=True)]
        new = dict(event("星尘锭"), records_time="19:26")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tbh"
            worker = TBHWorker(Mock(), Mock(), path)
            worker.evidence = Mock(return_value="evidence/before.png")
            worker.loot_log.harvest_view = Mock(return_value=(old, True, True))
            checkpoint = worker.capture_loot(frame, force=True)
            worker.persist(pending=dict(operation="开箱", log_capture=True, sent_at=time.time()-12,
                                        log_checkpoint=checkpoint, log_before=checkpoint["evidence"], log_rows=[]))

            resumed = TBHWorker(Mock(), Mock(), path)
            resumed.evidence = Mock(return_value="evidence/after.png")
            resumed.loot_log.harvest_view = Mock(return_value=(old + [new], True, True))
            resumed.capture_loot(frame, force=True, receipt=True)
            resumed.capture_loot(frame, force=True, receipt=True)
            pending = resumed.s["pending"]
            self.assertEqual([(row["name"], row["log_before"], row["evidence"]) for row in pending["log_rows"]],
                             [("星尘锭", "evidence/before.png", "evidence/after.png")])
            self.assertEqual(pending["log_after"], "evidence/after.png")
            resumed.dev.key.assert_not_called()

    def test_live_receipt_after_slow_scan_keeps_new_system_rows_once(self):
        frame = np.zeros((1115, 1212, 3), np.uint8)
        sent_at = datetime(2027, 1, 1, 23, 59, 50).timestamp()
        old = [dict(event("次元盾"), records_time="23:58"),
               dict(event("青铜护手"), records_time="23:59")]
        new = dict(event("次元手套"), records_time="00:00")
        battle = dict(event("关卡宝箱（食尸鬼）", "战斗"), records_time="00:00")
        keys, _ = TBHLog.harvest_window((old, True, True), None)
        with tempfile.TemporaryDirectory() as directory:
            worker = TBHWorker(Mock(), Mock(), Path(directory) / "tbh")
            worker.evidence = Mock(return_value="evidence/after.png")
            worker.s["pending"] = dict(operation="开箱", log_capture=True, sent_at=sent_at, log_rows=[],
                                           log_checkpoint=dict(keys=keys, evidence="evidence/before.png"))
            worker.loot_log.harvest_view = Mock(return_value=(old + [new, new.copy(), battle], True, True))
            with patch("deskrawl.tbh_worker.time.time", return_value=sent_at + 65):
                worker.capture_loot(frame, force=True, receipt=True)
                worker.loot_log.harvest_view.assert_not_called()
                worker.capture_loot(frame, force=True, final_receipt=True)
                worker.capture_loot(frame, force=True, final_receipt=True)
            self.assertEqual([(row["name"], row["log_before"]) for row in worker.s["pending"]["log_rows"]],
                             [("次元手套", "evidence/before.png")] * 2)
            worker.evidence.assert_called_once()
            self.assertEqual(worker.dev.method_calls, [])

    def test_late_receipt_leaves_incomplete_unanchored_or_out_of_window_logs_pending(self):
        frame = np.zeros((1115, 1212, 3), np.uint8)
        sent_at = datetime(2027, 1, 1, 22, 53, 45).timestamp()
        old = [dict(event("次元盾"), records_time="22:52"),
               dict(event("青铜护手"), records_time="22:53")]
        new = dict(event("次元手套"), records_time="22:54")
        late = dict(event("雷鸣石"), records_time="22:55")
        keys, _ = TBHLog.harvest_window((old, True, True), None)
        checkpoint = dict(keys=keys, evidence="evidence/before.png")
        cases = [
            ("遮挡", (old + [new], False, True), {}),
            ("只有战斗浮字", (old + [new], True, False), {}),
            ("只有一条旧记录重叠", (old[-1:] + [new], True, True), {}),
            ("没有旧锚点", (old + [new], True, True), {"log_checkpoint": None}),
            ("发键未确认", (old + [new], True, True), {"sent_at": None}),
            ("混有窗口外的系统获得", (old + [new, late], True, True), {}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            worker = TBHWorker(Mock(), Mock(), Path(directory) / "tbh")
            worker.evidence = Mock()
            with patch("deskrawl.tbh_worker.time.time", return_value=sent_at + 119):
                for label, view, override in cases:
                    with self.subTest(label):
                        pending = dict(operation="开箱", log_capture=True, sent_at=sent_at, log_rows=[],
                                       log_checkpoint=checkpoint)
                        pending.update(override)
                        worker.s["pending"] = pending
                        worker.loot_log.harvest_view = Mock(return_value=view)
                        worker.capture_loot(frame, force=True, final_receipt=True)
                        self.assertIs(worker.s["pending"], pending)
                        self.assertEqual(pending["log_rows"], [])
            worker.evidence.assert_not_called()
            self.assertEqual(worker.dev.method_calls, [])


class Receipts(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w=TBHWorker(Mock(),Mock(),Path(self.tmp.name)/"tbh")
        self.w.evidence=Mock(return_value="物品证据")
        self.a=np.random.default_rng(6).integers(32,210,(45,45,3),dtype=np.uint8)
        self.b=np.random.default_rng(8).integers(32,210,(45,45,3),dtype=np.uint8)
        self.pre=((False,False),[self.a,self.b])
        self.post=((True,True),[self.a,self.b])

    def test_keeps_native_names_and_missing_quantities_without_double_count(self):
        deltas=[dict(slot=1,count=3,stacked=True),dict(slot=2,count=1,stacked=False)]
        with patch("deskrawl.tbh_log_batch.inventory_changes",return_value=deltas), \
                patch("deskrawl.tbh_log_batch._references",return_value={}), \
                patch("deskrawl.tbh_harvest.inspect_rows",side_effect=AssertionError("不应移动鼠标查卡")):
            rows,_=reconcile(self.w,self.pre,self.post,'post',[acquisition(event("矿石"))])
        self.assertEqual([(r["name"],r["count"],r["slot"]) for r in rows],
                         [("矿石",1,None),("名称待核",3,None)])
        self.assertEqual(self.w.dev.method_calls,[])

    def test_one_name_and_unique_visual_slot_confirm_actual_stack_increment(self):
        deltas=[dict(slot=1,count=7,stacked=True),dict(slot=2,count=1,stacked=False)]
        with patch("deskrawl.tbh_log_batch.inventory_changes",return_value=deltas), \
                patch("deskrawl.tbh_log_batch._references",return_value={("银锭","稀有","材料"):[self.a]}):
            rows,_=reconcile(self.w,self.pre,self.post,'post',[acquisition(event("银锭"))])
        self.assertEqual([(r["name"],r["quality"],r["count"]) for r in rows],
                         [("银锭","稀有",7),("名称待核","待核",1)])
        self.assertTrue(rows[0]["stacked"])
        self.assertEqual(self.w.dev.method_calls,[])

    def test_log_visible_without_whole_bag_delta_keeps_name_and_missing_quantity(self):
        rows,deltas=reconcile(self.w,None,self.post,'post',[acquisition(event("永恒铠甲"))])
        self.assertEqual(deltas,[])
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]["name"],rows[0]["count"],rows[0]["verified"]),("永恒铠甲",None,False))

    def test_two_same_name_records_reconcile_against_one_bag_delta(self):
        item = acquisition(dict(event("暴风之杖"), records_time="20:15"))
        deltas = [dict(slot=1, count=2, stacked=True)]
        with patch("deskrawl.tbh_log_batch.inventory_changes", return_value=deltas):
            rows, _ = reconcile(self.w, self.pre, self.post, "post", [item, item.copy()])
        self.assertEqual([(r["name"], r["count"]) for r in rows], [("暴风之杖", 2)])

    def test_identical_art_with_two_known_qualities_does_not_guess_grade(self):
        deltas=[dict(slot=1,count=3,stacked=True)]
        with patch("deskrawl.tbh_log_batch.inventory_changes",return_value=deltas), \
                patch("deskrawl.tbh_log_batch._references",return_value={("银锭","稀有","材料"):[self.a],
                                                                        ("银锭","超凡","材料"):[self.a]}):
            rows,_=reconcile(self.w,self.pre,self.post,'post',[acquisition(event("银锭"))])
        self.assertEqual([(r["name"],r["quality"],r["count"]) for r in rows],[("银锭","待核",3)])

    def test_known_conflicting_name_on_same_icon_keeps_unseen_stack_anonymous(self):
        deltas=[dict(slot=1,count=6,stacked=True),dict(slot=2,count=2,stacked=True)]
        refs={("银锭","稀有","材料"):[self.a],("铁锭","稀有","材料"):[self.a]}
        with patch("deskrawl.tbh_log_batch.inventory_changes",return_value=deltas), \
                patch("deskrawl.tbh_log_batch._references",return_value=refs):
            rows,_=reconcile(self.w,self.pre,self.post,'post',[acquisition(event("银锭"))])
        self.assertEqual([(r["name"],r["count"],r["slot"]) for r in rows],
                         [("银锭",1,None),("名称待核",7,None)])

    def test_conflicting_names_on_single_changed_slot_remain_unassigned(self):
        deltas = [dict(slot=1, count=7, stacked=True)]
        refs = {("银锭", "稀有", "材料"): [self.a], ("铁锭", "稀有", "材料"): [self.a]}
        with patch("deskrawl.tbh_log_batch.inventory_changes", return_value=deltas), \
                patch("deskrawl.tbh_log_batch._references", return_value=refs):
            rows, _ = reconcile(self.w, self.pre, self.post, "post", [acquisition(event("银锭"))])
        self.assertEqual([(r["name"], r["count"], r["slot"]) for r in rows],
                         [("银锭", 1, None), ("名称待核", 6, None)])

    def test_explicit_quantity_conflict_keeps_name_and_stack_delta_pending(self):
        deltas = [dict(slot=1, count=7, stacked=True)]
        with patch("deskrawl.tbh_log_batch.inventory_changes", return_value=deltas):
            for printed in (1, 8):
                with self.subTest(printed=printed):
                    item = acquisition(event(f"【稀有】银锭 ×{printed}"))
                    rows, saved_deltas = reconcile(self.w, self.pre, self.post, "post", [item])
                    self.assertEqual([(r["name"], r["count"], r["slot"], r["verified"]) for r in rows],
                                     [("银锭", None, None, False), ("名称待核", 7, 1, False)])
                    self.assertEqual(saved_deltas, deltas)

    def test_excess_logged_quantity_is_kept_when_the_slot_matches_two_names(self):
        deltas = [dict(slot=1, count=7, stacked=True)]
        refs = {("银锭", "稀有", "材料"): [self.a], ("铁锭", "稀有", "材料"): [self.a]}
        with patch("deskrawl.tbh_log_batch.inventory_changes", return_value=deltas), \
                patch("deskrawl.tbh_log_batch._references", return_value=refs):
            rows, _ = reconcile(self.w, self.pre, self.post, "post", [acquisition(event("银锭 ×8"))])
        self.assertEqual([(r["name"], r["count"], r["slot"]) for r in rows],
                         [("银锭", None, None), ("名称待核", 7, 1)])

    def test_occluded_baseline_uses_only_logged_drops_and_rescans_without_space(self):
        rows=[acquisition(dict(event(name),quality=grade,records_time="20:27")) for name,grade in
              [("次元权杖","稀有"),("次元权杖","稀有"),("次元斧","传奇"),("银锭","稀有")]]
        pending=dict(operation="开箱",sent_at=time.time()-20,log_capture=True,
                     log_rows=rows,bag_snapshot="before",baseline_occluded=True)
        self.w.s["pending"]=pending
        self.w.scan_items=Mock(return_value=('after',self.post))
        self.w.reveal_log=Mock()
        self.w.evidence=Mock(return_value="evidence/receipt.png")
        with patch("deskrawl.tbh_log_batch.inventory_changes",side_effect=AssertionError("遮挡时不得做差")):
            self.assertTrue(recover(self.w,pending,np.zeros((1115,100,3),np.uint8)))
        rec=self.w.s["last_receipt"]
        self.assertEqual([(i["name"],i["quality"],i["count"]) for i in rec["loot_items"]],
                         [("次元权杖","稀有",2),("次元斧","传奇",1),("银锭","稀有",None)])
        self.assertIsNone(rec["before"])
        self.assertIsNone(rec["count"])
        self.assertIsNone(self.w.s["pending"])
        self.w.dev.key.assert_not_called()

    def test_recovery_uses_persisted_log_and_does_not_replay_space(self):
        pending=dict(operation="开箱",log_capture=True,sent_at=time.time()-200,bag_snapshot='before',
                     log_rows=[acquisition(event("永恒头盔"))])
        self.w.s["pending"]=pending
        self.w.scan_items=Mock(return_value=('after',self.post))
        self.w.reconcile_loot=Mock()
        with patch("deskrawl.tbh_harvest.load_snapshot",return_value=self.pre), \
                patch("deskrawl.tbh_harvest.inventory_changes",return_value=[dict(slot=1,count=1)]):
            self.assertTrue(recover(self.w,pending,np.zeros((1115,100,3),np.uint8)))
        self.w.reconcile_loot.assert_called_once_with(self.pre,self.post,'before','after',logged=pending['log_rows'])
        self.w.dev.key.assert_not_called()

    def test_normal_pickup_uses_log_evidence_sends_one_space_and_never_hovers_an_item(self):
        frame=np.zeros((1115,1212,3),np.uint8)
        self.w.dev.frame.return_value=frame
        self.w.scan_items=Mock(side_effect=[("pre",self.pre),("post",self.post)])
        bursts=iter([[event("次元之剑"),event("普通宝箱（食尸鬼）","战斗")]])
        self.w.loot_log.fresh=lambda *args:next(bursts,[]) if self.w.dev.key.called else []
        deltas=[dict(slot=1,count=1,stacked=False),dict(slot=2,count=1,stacked=False)]
        with patch("deskrawl.tbh_worker.visible_chests",return_value=("蓝色宝箱",)), \
                patch("deskrawl.tbh_worker.V.battle",return_value=True), \
                patch("deskrawl.tbh_worker.time.sleep"),patch("deskrawl.tbh_worker.time.monotonic",side_effect=count(0,.5)), \
                patch("deskrawl.tbh_log_batch.inventory_changes",return_value=deltas), \
                patch("deskrawl.tbh_harvest.inspect_rows",side_effect=AssertionError("不应逐件悬停")):
            self.assertTrue(self.w.pickup())
        self.assertEqual(self.w.s["last_receipt"]["operation"],"开箱")
        self.assertEqual(self.w.s["last_receipt"]["observed_labels"],["次元之剑"])
        self.assertEqual(sum(r["count"] for r in self.w.s["last_receipt"]["loot_items"]),2)
        self.assertIsNone(self.w.s["pending"])
        self.w.dev.key.assert_called_once_with("SPACE")
        self.w.dev.hover.assert_not_called()

    def test_only_explicit_rejection_before_space_can_drop_unsent_intent(self):
        from deskrawl.device import Blocked
        frame=np.zeros((1115,1212,3),np.uint8)
        self.w.dev.frame.return_value=frame
        self.w.scan_items=Mock(return_value=("pre",self.pre))
        self.w.loot_log.harvest_view=Mock(return_value=([],False,False))
        for rejected in (True,False):
            interruption=Blocked("让出键鼠")
            if rejected:
                interruption.key_not_dispatched=True
            self.w.dev.key.side_effect=interruption
            with patch("deskrawl.tbh_worker.visible_chests",return_value=("蓝色宝箱",)), patch("deskrawl.tbh_worker.V.battle",return_value=True):
                with self.assertRaises(Blocked):
                    self.w.pickup()
            self.assertEqual(self.w.s["pending"] is None,rejected)
            self.w.dev.key.assert_called_once_with("SPACE")
            self.w.dev.key.reset_mock()

    def test_manual_takeover_after_space_persists_delivery_without_more_input(self):
        from deskrawl.device import Blocked
        frame=np.zeros((1115,1212,3),np.uint8)
        self.w.dev.frame.return_value=frame
        self.w.scan_items=Mock(return_value=("pre",self.pre))
        self.w.loot_log.harvest_view=Mock(return_value=([],False,False))
        interruption=Blocked('接管')
        interruption.key_down_at=123.4
        self.w.dev.key.side_effect=interruption
        with patch("deskrawl.tbh_worker.visible_chests",return_value=("蓝色宝箱",)), \
             patch("deskrawl.tbh_worker.V.battle",return_value=True):
            with self.assertRaises(Blocked):
                self.w.pickup()
        self.assertEqual(self.w.s['pending']['sent_at'],123.4)
        self.assertEqual(self.w.state['pickup_sent_at'],123.4)
        self.assertEqual(self.w.s['pending']['bag_snapshot'],'pre')
        self.w.dev.key.assert_called_once_with('SPACE')
        self.w.scan_items.assert_called_once()

    def test_single_covered_frame_without_loot_does_not_complete_opening(self):
        frame = np.zeros((1115, 1212, 3), np.uint8)
        covered = frame.copy()
        self.w.dev.frame.return_value = frame
        self.w.scan_items = Mock(side_effect=[("pre", self.pre), ("post", self.pre)])
        self.w.loot_log.harvest_view = Mock(return_value=([], False, False))

        def cover_one_frame(_):
            self.w.dev.frame.side_effect = chain((covered,), repeat(frame))

        def chests(image):
            return () if image is covered else ("蓝色宝箱",)

        self.w.dev.key.side_effect = cover_one_frame
        with patch("deskrawl.tbh_worker.visible_chests", side_effect=chests), \
                patch("deskrawl.tbh_worker.V.battle", return_value=True), \
                patch("deskrawl.tbh_worker.time.sleep"), \
                patch("deskrawl.tbh_worker.time.monotonic", side_effect=count(0, .5)):
            self.assertFalse(self.w.pickup())

        self.assertTrue(self.w.hold)
        self.assertEqual(self.w.s["pending"]["operation"], "开箱")
        self.assertIsNotNone(self.w.s["pending"]["sent_at"])
        self.assertIsNone(self.w.s.get("last_receipt"))
        self.w.dev.key.assert_called_once_with("SPACE")

    def test_stack_increment_alone_still_confirms_opening(self):
        frame = np.zeros((1115, 1212, 3), np.uint8)
        self.w.dev.frame.return_value = frame
        old, new = self.a.copy(), self.a.copy()
        old[34, 37, 0], new[34, 37, 0] = 4, 5
        self.w.scan_items = Mock(side_effect=[("pre", ((True, False), [old, self.b])),
                                             ("post", ((True, False), [new, self.b]))])
        self.w.free_limit = 0
        self.w.loot_log.harvest_view = Mock(return_value=([], False, False))

        with patch("deskrawl.tbh_worker.visible_chests", return_value=("蓝色宝箱",)), \
                patch("deskrawl.tbh_worker.V.battle", return_value=True), \
                patch("deskrawl.tbh_worker.time.sleep"), \
                patch("deskrawl.tbh_worker.time.monotonic", side_effect=count(0, .5)), \
                patch("deskrawl.tbh_harvest.read_quantity", side_effect=lambda tile, _: int(tile[34, 37, 0])):
            self.assertTrue(self.w.pickup())

        receipt = self.w.s["last_receipt"]
        self.assertEqual(receipt["count"], 0)
        self.assertEqual(receipt["inventory_deltas"], [dict(slot=1, count=1, stacked=True)])
        self.w.dev.key.assert_called_once_with("SPACE")

    def test_obscured_final_records_frame_defers_opening(self):
        before = np.zeros((1115, 1212, 3), np.uint8)
        covered = before.copy()
        history = [dict(event("次元盾"), records_time="20:15"), dict(event("青铜锭"), records_time="20:16")]
        self.w.dev.frame.side_effect = chain((before, before), repeat(covered))
        self.w.scan_items = Mock(return_value=("pre", self.pre))
        self.w.loot_log.harvest_view = Mock(side_effect=lambda frame: (history, True, True) if frame is before
                                            else (history[-1:], False, True))

        with patch("deskrawl.tbh_worker.records_panel", return_value=(425, 304, 787, 899)), \
                patch("deskrawl.tbh_worker.visible_chests", return_value=("蓝色宝箱",)), \
                patch("deskrawl.tbh_worker.V.battle", return_value=True), \
                patch("deskrawl.tbh_worker.time.sleep"), \
                patch("deskrawl.tbh_worker.time.monotonic", side_effect=count(0, .5)):
            self.assertFalse(self.w.pickup())

        self.assertFalse(self.w.hold)
        self.assertIsNone(self.w.s.get("pending"))
        self.assertEqual(len(self.w.s["log_checkpoint"]["keys"]), 2)
        self.w.dev.key.assert_not_called()

    def test_gain_while_scanning_is_not_closed_against_a_stale_bag(self):
        frame = np.zeros((1115, 1212, 3), np.uint8)
        self.w.dev.frame.return_value = frame
        self.w.persist(previous_harvest="initial", harvest_session=self.w.harvest_session)
        initial = ((True, False), [self.a, self.b])
        fresh = ((True, False), [self.a.copy(), self.b])
        self.w.scan_items = Mock(side_effect=[("stale", initial), ("fresh", fresh)])
        self.w.free_limit = 0
        self.w.reveal_log = Mock(return_value=frame)
        def gain(*args, **kwargs):
            self.w.persist(native_log_rows=[acquisition(event("银锭"))])
        self.w.capture_loot = Mock(side_effect=gain)
        with patch("deskrawl.tbh_worker.V.battle", return_value=True), \
                patch("deskrawl.tbh_worker.visible_chests", return_value=()), \
                patch("deskrawl.tbh_harvest.load_snapshot", return_value=initial), \
                patch("deskrawl.tbh_log_batch.inventory_changes",
                      return_value=[dict(slot=1, count=1, stacked=True)]):
            self.assertFalse(self.w.pickup())
            self.assertEqual(self.w.s["previous_harvest"], "initial")
            self.w.emit.assert_not_called()
            self.w.capture_loot.side_effect = None
            self.assertTrue(self.w.pickup())
        self.w.emit.assert_called_once()
        self.assertEqual(self.w.emit.call_args.kwargs["identified"], {"银锭": 1})
        self.assertEqual(self.w.s["previous_harvest"], "fresh")
        self.assertEqual(self.w.s["native_log_rows"], [])
        self.w.dev.key.assert_not_called()

    def test_last_frame_native_loot_is_reconciled_once_before_next_opening(self):
        before = np.zeros((1115, 1212, 3), np.uint8)
        latest, after = before.copy(), before.copy()
        history = [dict(event("次元盾"), records_time="20:15"), dict(event("青铜锭"), records_time="20:16")]
        native = dict(event("银锭"), records_time="20:17")
        opened = dict(event("暴风之杖"), records_time="20:17")
        logs = {id(before): history, id(latest): history + [native], id(after): history + [native, opened]}

        def log_view(frame):
            return logs[id(frame)], True, True

        tiles = [self.a, self.b, self.a]
        pre = ((False, False, False), tiles)
        self.w.dev.frame.return_value = before
        self.w.scan_items = Mock(return_value=("pre", pre))
        self.w.loot_log.harvest_view = Mock(side_effect=log_view)
        native_check = self.w.check_native_loot

        def observe_before_key(path, pack):
            native_check(path, pack)
            self.w.dev.frame.return_value = latest

        with patch.object(self.w, "check_native_loot", side_effect=observe_before_key), \
                patch("deskrawl.tbh_worker.visible_chests", return_value=("蓝色宝箱",)), \
                patch("deskrawl.tbh_worker.V.battle", return_value=True), \
                patch("deskrawl.tbh_worker.time.sleep"), \
                patch("deskrawl.tbh_worker.time.monotonic", side_effect=count(0, .5)):
            self.assertFalse(self.w.pickup())

        self.w.dev.key.assert_not_called()
        self.assertIsNone(self.w.s.get("pending"))
        self.assertEqual([row["name"] for row in self.w.s["native_log_rows"]], ["银锭"])

        resumed = TBHWorker(Mock(), Mock(), self.w.path)
        resumed.evidence = self.w.evidence
        resumed.loot_log.harvest_view = Mock(side_effect=log_view)
        resumed.dev.frame.return_value = latest
        resumed.dev.key.side_effect = lambda _: setattr(resumed.dev.frame, "return_value", after)
        mid = ((True, False, False), tiles)
        post = ((True, True, False), tiles)
        resumed.scan_items = Mock(side_effect=[("native", mid), ("post", post)])
        resumed.free_limit = 0

        def inventory_delta(pre, post, _):
            return [dict(slot=slot, count=1, stacked=False) for slot in range(sum(pre[0]) + 1, sum(post[0]) + 1)]

        with patch("deskrawl.tbh_harvest.load_snapshot", return_value=pre), \
                patch("deskrawl.tbh_log_batch.inventory_changes", side_effect=inventory_delta), \
                patch("deskrawl.tbh_worker.visible_chests", return_value=("蓝色宝箱",)), \
                patch("deskrawl.tbh_worker.V.battle", return_value=True), \
                patch("deskrawl.tbh_worker.time.sleep"), \
                patch("deskrawl.tbh_worker.time.monotonic", side_effect=count(0, .5)):
            self.assertTrue(resumed.pickup())
            resumed.capture_loot(after, force=True)

        self.assertEqual([(call.args[0], call.kwargs["observed_labels"]) for call in resumed.emit.call_args_list],
                         [("进包", ["银锭"]), ("开箱", ["暴风之杖"])])
        self.assertEqual(resumed.s["native_log_rows"], [])
        self.assertIsNone(resumed.s["pending"])
        resumed.dev.key.assert_called_once_with("SPACE")

    def test_real_receipts_use_full_records_after_hero_overlay_and_worker_restart(self):
        runtime = Path(__file__).resolve().parents[1] / "runtime" / "v2"
        captures = runtime.parent / "replays" / "tbh"
        paths = (captures / "t-log1.png", captures / "second-before.png",
                 captures / "t-poll2.png", captures / "t-log2.png")
        if not all(path.is_file() for path in paths):
            self.skipTest("本机没有 TBH 19:20、19:26 的四张回放")
        original, before, covered, after = [cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
                                            for path in paths]
        self.w.evidence = Mock(return_value="evidence/旧日志.png")
        self.w.capture_loot(original, force=True)
        self.w.persist(previous_harvest="older", harvest_session=self.w.harvest_session)

        worker = TBHWorker(Mock(), Mock(), self.w.path)
        self.assertEqual(worker.s["log_checkpoint"], self.w.s["log_checkpoint"])
        worker.dev.frame.return_value = before
        worker.dev.key.side_effect = lambda _: setattr(worker.dev.frame, "return_value", covered)
        worker.evidence = Mock(side_effect=lambda label, _: f"evidence/{label}-{worker.evidence.call_count}.png")

        def collapse(point, guard):
            self.assertEqual(point, (818, 1003))
            self.assertTrue(guard(covered))
            self.assertFalse(guard(after))
            worker.dev.frame.return_value = after

        worker.dev.click.side_effect = collapse

        def bag(used):
            return (True,) * used + (False,) * (30-used), [self.a] * 30

        worker.scan_items = Mock(side_effect=[("pre", bag(6)), ("post", bag(9))])

        def delta(previous, current, _):
            return [dict(slot=i, count=1, stacked=False)
                    for i in range(sum(previous[0])+1, sum(current[0])+1)]

        with patch("deskrawl.tbh_harvest.load_snapshot", return_value=bag(5)), \
                patch("deskrawl.tbh_log_batch.inventory_changes", side_effect=delta), \
                patch("deskrawl.tbh_worker.time.sleep"), \
                patch("deskrawl.tbh_worker.time.monotonic", side_effect=count(0, .5)):
            self.assertTrue(worker.pickup())
            worker.capture_loot(after, force=True)

        native, opened = (call.kwargs for call in worker.emit.call_args_list)
        self.assertEqual((native["before"], native["after"], native["observed_labels"]), (5, 6, ["次元盾"]))
        self.assertEqual((opened["before"], opened["after"], opened["observed_labels"]),
                         (6, 9, ["永恒头盔", "次元之剑", "星尘锭"]))
        self.assertEqual([(item["name"], item["quality"]) for item in opened["loot_items"]],
                         [("永恒头盔", "罕见"), ("次元之剑", "罕见"), ("星尘锭", "传奇")])
        self.assertTrue(opened["log_before"] and opened["log_after"])
        self.assertTrue(all(row["log_before"] == opened["log_before"] for row in opened["log_rows"]))
        self.assertEqual(worker.s["native_log_rows"], [])
        self.assertIsNone(worker.s["pending"])
        worker.dev.key.assert_called_once_with("SPACE")
        worker.dev.click.assert_called_once()


if __name__=='__main__':
    unittest.main()
