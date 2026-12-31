import tempfile
import time
import unittest
from itertools import count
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
        bursts=iter([[],[event("次元之剑"),event("普通宝箱（食尸鬼）","战斗")]])
        self.w.loot_log.fresh=lambda *args:next(bursts,[])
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
