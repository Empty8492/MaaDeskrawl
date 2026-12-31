"""Replay warehouse-side chest identification and single-transfer receipts."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import chest_withdraw as cw, stash, vision as vis
from deskrawl.device import Blocked
from deskrawl.itemcheck import point
from deskrawl.lootreader import LootReader


def artwork(seed):
    return np.random.default_rng(seed).integers(60,220,(45,45,3),dtype=np.uint8)


def put(frame,pos,pixels):
    x,y=pos
    frame[y-22:y+23,x-22:x+23]=pixels


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.before=np.zeros((*vis.SHAPE,3),np.uint8)
        self.pos=(1009,733)
        self.dest=point(4)
        self.box=artwork(4)
        put(self.before,self.pos,self.box)
        put(self.before,point(0),artwork(41))
        put(self.before,(1056,733),artwork(40))
        self.after=self.before.copy()
        put(self.after,self.pos,0)
        put(self.after,self.dest,self.box)
        self.page=patch.object(cw,'_page',return_value=3).start()
        self.addCleanup(patch.stopall)

    def test_receipt_needs_one_source_one_destination_and_unchanged_other_items(self):
        r=cw.receipt(self.before,self.after,0)
        self.assertEqual((r['page'],r['slot'],r['bag_slot']),(3,0,4))
        self.assertEqual((r['before']['occupied'],r['after']['occupied']),(2,1))
        self.assertEqual((r['before']['bag'],r['after']['bag']),(1,2))
        for pos, replacement in ((self.dest,artwork(2)),(point(3),self.box),(point(0),artwork(31)),
                                 ((1056,733),0),((1056,733),artwork(99))):
            changed=self.after.copy()
            put(changed,pos,replacement)
            self.assertIsNone(cw.receipt(self.before,changed,0),pos)
        stack=self.after.copy()
        x,y=point(0)
        stack[y+7:y+18,x+10:x+18]=255
        self.assertIsNone(cw.receipt(self.before,stack,0))
        self.assertIsNone(cw.receipt(self.after,self.before,0))
        self.assertIsNone(cw.receipt(self.before,self.after,1))
        self.page.side_effect=(4,3)
        self.assertIsNone(cw.receipt(self.before,self.after,0))

    def test_candidates_prioritise_chest_art_without_excluding_unfamiliar_shapes(self):
        distinctive=self.before.copy()
        tile=self.box.copy()
        tile[4:33,8:37]=(185,28,159)
        put(distinctive,(1056,733),tile)
        with patch.object(cw.town_ui,'page',return_value=3):
            likely,other=cw.candidate_groups(distinctive)
            self.assertIn(1,likely)
            self.assertEqual(set(likely+other),{0,1})
            self.assertEqual(cw.candidates(distinctive),likely+other)

    def test_pending_or_stale_job_keeps_warehouse_untouched(self):
        ctx={'intent':{'kind':'withdraw'}}
        t=Mock(s={'chest_job':ctx})
        box={'name':'神话宝箱','quality':'稀有宝箱','inside':2}
        with self.assertRaises(Blocked):
            cw.withdraw(t,0,box,ctx)
        with self.assertRaises(Blocked):
            cw.withdraw(t,0,box,{})
        t.stable_bank.assert_not_called()
        t.dev.ctrl.post_click.assert_not_called()

    def test_intent_is_durable_before_single_right_click_even_if_receipt_is_missing(self):
        ctx={}
        info=dict(page=3,occupied=2,bag=1)
        dev=Mock()
        dev.owns.return_value=True
        events=[]
        box=dict(name='神话宝箱',quality='稀有宝箱',inside=2)
        app=SimpleNamespace(last_count=1,reader=Mock(),dev=dev,frame=lambda:self.before,
                            evidence_frame=lambda *args:None,persist=lambda:events.append(dict(ctx['intent'])))
        t=SimpleNamespace(app=app,dev=dev,s={'chest_job':ctx},stable_bank=lambda:(self.before,info))
        def dispatch(x,y,*,contact):
            self.assertEqual((x,y),self.pos)
            self.assertEqual(contact,1)
            self.assertEqual(events,[ctx['intent']])
            obj=Mock()
            obj.wait.return_value.succeeded=True
            return obj
        dev.ctrl.post_click.side_effect=dispatch
        with patch.object(cw.stash,'_quantity',return_value=1),patch.object(cw.stash,'_present',return_value=True), \
                patch.object(cw,'inspect_card',return_value=box),patch.object(cw,'pause'), \
                patch.object(cw,'reconcile',side_effect=Blocked('回执未可见')):
            with self.assertRaises(Blocked):cw.withdraw(t,0,box,ctx)
            self.assertEqual(ctx['intent']['kind'],'withdraw')
            self.assertEqual(ctx['intent']['slot'],0)
            with self.assertRaises(Blocked):cw.withdraw(t,0,box,ctx)
        self.assertEqual(dev.ctrl.post_click.call_count,1)


class WarehouseScreenTests(unittest.TestCase):
    def test_bright_footer_requires_full_width_and_dark_boundaries(self):
        frame=np.zeros((380,460,3),np.uint8)
        x,y=225,335
        b=y-32
        frame[b,x-173:x+174]=(103,107,128)
        self.assertIn((x-178,x+177,b),list(cw._chest_footers(frame,x,y)))
        for rr,cc in ((slice(b,b+1),slice(x-173,x-155)),(slice(b,b+1),slice(x+156,x+174)),
                      (slice(b+3,b+4),slice(x-32,x+32))):
            altered=frame.copy()
            altered[rr,cc]=0 if rr.start==b else (103,107,128)
            self.assertNotIn((x-178,x+177,b),list(cw._chest_footers(altered,x,y)))

    def test_four_bright_frame_mythic_chests_on_full_first_page(self):
        root=Path(__file__).resolve().parents[1]/'runtime'/'replays'/'chests'
        samples=[(root/f'box-check-1-{slot}.png',slot,n) for slot,n in ((35,3),(36,4),(37,4),(39,2))]
        if not all(path.is_file() for path,_,_ in samples):
            self.skipTest('需要本地仓页 1 的物品卡截图')
        reader=LootReader()
        for path,slot,count in samples:
            with self.subTest(slot=slot):
                frame=cv2.imdecode(np.fromfile(path,np.uint8),1)
                self.assertEqual(cw.inspect_card(frame,slot,reader),
                                 dict(name='神话宝箱',quality='稀有宝箱',inside=count))
                x,y=stash.warehouse_grid(frame).point(slot)
                frame[y-64:y-35,x-170:x-30]=0
                self.assertIsNone(cw.inspect_card(frame,slot,reader))

    def test_three_warehouse_chests_have_individually_verified_descriptions(self):
        root=Path(__file__).resolve().parents[1]/'runtime'/'replays'/'chests'
        paths=[root/f'warehouse-hover-{i}.png' for i in range(3)]
        if not all(p.is_file() for p in paths):
            self.skipTest('需要本地仓页 3 的物品卡截图')
        reader=LootReader()
        for i,path in enumerate(paths):
            frame=cv2.imdecode(np.fromfile(path,np.uint8),1)
            with self.subTest(slot=i):
                card=cw.inspect_card(frame,i,reader)
                self.assertEqual(card,dict(name='神话宝箱',quality='稀有宝箱',inside=(2,2,3)[i]))
                self.assertIsNone(cw.inspect_card(frame,(i+1)%3,reader))
                x,y=stash.warehouse_grid(frame).point(i)
                for l,r,t,b in ((x-170,x-45,y-89,y-64),(x-170,x-45,y-63,y-35),
                                (x-173,x-120,y-109,y-89),(x-97,x+53,y-139,y-114),
                                (x-98,x+158,y-205,y-177)):
                    changed=frame.copy()
                    changed[t:b,l:r]=0
                    self.assertIsNone(cw.inspect_card(changed,i,reader))


if __name__=='__main__':
    unittest.main()
