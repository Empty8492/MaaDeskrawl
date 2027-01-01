"""Log-first scheduled pickups keep physical slot evidence separate from names."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import desk_harvest as harvest, vision
from deskrawl.farm import Farm
from deskrawl.lootreader import LootReader


def event(name,count,color="黄色"):
    return dict(name=name,count=count,color=color)


class DailyLogReceipts(TestCase):
    def combine(self,delta,logged,secondary=(),complete=True):
        image=np.zeros((1068,1920,3),np.uint8)
        audit={}
        def read(frames,reader,report):
            report.update(complete=complete)
            return logged
        with patch("deskrawl.chest_log.read_batch",side_effect=read), \
             patch.object(harvest,"changes",return_value=delta), \
             patch.object(vision,"counter",return_value=0),patch.object(harvest,"reconcile",return_value=secondary), \
             patch.object(harvest,"known_type",return_value="装备"):
            return harvest.reconcile_log(image,image,Mock(),[image,image],raw_before=image,observed=image,
                                         evidence="last.png",audit=audit),audit

    def test_five_row_scroll_needs_all_five_independent_icons(self):
        names=["草药","蓝宝石","宝箱","宝箱","红宝石"]
        tail=[event(name,1) for name in names]
        delta={i:(i==0,1 if name=="宝箱" else None) for i,name in enumerate(names)}
        icons=[dict(item,slot=i+1,recognition="获得提示及格位图标") for i,item in enumerate(tail)]
        def combine(matched):
            blank=np.zeros((1068,1920,3),np.uint8)
            audit={}
            def missed(frames,reader,report):
                report.update(baseline=True,gaps=2,complete=False)
                return []
            with patch("deskrawl.chest_log.read_batch",side_effect=missed), \
                 patch("deskrawl.chest_log.pickup_tail",return_value=tail), \
                 patch.object(harvest,"changes",return_value=delta), \
                 patch.object(vision,"counter",return_value=0), \
                 patch.object(harvest,"reconcile",return_value=matched):
                rows=harvest.reconcile_log(blank,blank,Mock(),[blank]*3,raw_before=blank,
                                           observed=blank,evidence="new.png",audit=audit)
                return rows,audit
        values,audit=combine(icons[::-1])
        self.assertEqual([(r["slot"],r["name"],r["count"]) for r in values],
                         [(i+1,name,1) for i,name in enumerate(names)])
        self.assertTrue(values[0]["stacked"])
        self.assertTrue(audit["complete"])
        self.assertEqual(audit["named_units"],5)
        self.assertIsNone(audit["observed_slots"]["1"]["count"])
        icons[0]["count"]=tail[0]["count"]=2
        self.assertFalse(combine(icons)[1]["complete"])
        delta[0]=(True,2)
        stacked,verified=combine(icons)
        self.assertTrue(verified["complete"])
        self.assertEqual(sum(r["count"] for r in stacked),6)
        delta[0]=(True,None)
        icons[0]["count"]=tail[0]["count"]=1
        for bad in (icons[1:], [dict(icons[0],slot=2)]+icons[1:],
                    [dict(icons[0],name="旧宝箱")]+icons[1:], [dict(icons[0],count=2)]+icons[1:]):
            rows,report=combine(bad)
            self.assertFalse(report["complete"])
            self.assertTrue(all(r["name"]==harvest.UNKNOWN for r in rows))

    def test_identical_log_names_and_stack_do_not_run_twice(self):
        rows,audit=self.combine({13:(True,3),15:(False,1)},[event("黄宝石",1),event("黄宝石",3)])
        self.assertEqual([(r["name"],r["count"],r["slot"],r["stacked"]) for r in rows],
                         [("黄宝石",3,14,True),("黄宝石",1,16,False)])
        self.assertEqual(audit["quantity_gap"],0)

    def test_unknown_log_gap_keeps_only_uncredited_difference(self):
        rows,audit=self.combine({0:(False,1),1:(False,1),4:(True,3)},
                                [event("报出的戒指",1),event("报出的腿甲",1)],complete=False)
        self.assertEqual([(r["name"],r["count"],r["slot"]) for r in rows],
                         [("报出的戒指",1,None),("报出的腿甲",1,None),(harvest.UNKNOWN,3,None)])
        self.assertFalse(audit["complete"])
        self.assertFalse(any(r["bag_slot_verified"] for r in rows))

    def test_old_toast_does_not_supply_new_name_or_replace_log_count(self):
        secondary=[dict(name="旧装备",slot=1,color="黄色",recognition="获得提示及格位图标"),
                   dict(name="新装备",slot=2,color="黄色",recognition="获得提示及格位图标")]
        rows,_=self.combine({0:(False,1),1:(False,1)},[event("新装备",1),event("新物品",1)],secondary)
        self.assertEqual([(r["name"],r["slot"]) for r in rows],[("新装备",2),("新物品",None)])
        self.assertEqual(sum(r["count"]for r in rows),2)
        contested,_=self.combine({},[event("新物品",1)])
        self.assertEqual(contested[0]["name"],"新物品")
        self.assertFalse(contested[0]["bag_slot_verified"])
        self.assertFalse(contested[0]["verified"])

    def test_missing_log_does_not_assign_names_to_slots(self):
        rows,_=self.combine({2:(False,1),7:(True,4)},[],complete=False)
        self.assertEqual([(r["slot"],r["count"],r["name"])for r in rows],
                         [(3,1,harvest.UNKNOWN),(8,4,harvest.UNKNOWN)])

    def test_real_stack_receipt_roundtrips_without_hovering(self):
        folder=Path(__file__).resolve().parents[1]/"runtime/replays/chests"
        files=list(folder.glob("pickup-d8c2af3*-before.png"))
        if not files:self.skipTest("缺少本机灰4堆叠拾取回放")
        first=files[0]
        a,b=[cv2.imdecode(np.fromfile(p,np.uint8),1) for p in
             (first,first.with_name(first.name.replace("-before","-after")))]
        reader=LootReader()
        with TemporaryDirectory() as tmp,patch("deskrawl.farm.DATA",Path(tmp)):
            farm=Farm(Mock(),Mock())
            farm.reader=reader
            farm.hover_harvest_detail=Mock(side_effect=AssertionError("日常日志记账不悬停"))
            f0,f1=harvest.normalized(a),harvest.normalized(b)
            rows=farm.harvest_rows(f0,f1,raw_before=a,observed=b,log_frames=[a,b,b],label="log-test")
            self.assertEqual([(r["name"],r["count"],r["slot"],r["stacked"])for r in rows],
                             [("抛光的钻石菱形",2,9,True),("抛光的红宝石菱形",1,14,True)])
            self.assertTrue((farm.evidence/"log-test-log.json").is_file())
            replay=harvest.replay_pickup(farm.evidence/"log-test-before.png",farm.evidence/"log-test-after.png",reader)
            self.assertEqual(rows,replay)
            farm.hover_harvest_detail.assert_not_called()
