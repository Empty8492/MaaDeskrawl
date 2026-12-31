"""Warehouse chest operations use only the first verified withdrawal in the batch."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import chest_open as op, vision
from deskrawl.device import Blocked
from deskrawl.itemcheck import point
from deskrawl.lootreader import LootReader


MYTHIC = dict(name="神话宝箱", quality="稀有宝箱", inside=3, label="withdraw-1", bag_slot=10)


def grid_frame(tiles):
    frame = np.zeros((*vision.SHAPE,3),np.uint8)
    for slot,seed in tiles.items():
        x,y=point(slot)
        frame[y-20:y+21,x-20:x+21]=np.random.default_rng(seed).integers(55,230,(41,41,3),dtype=np.uint8)
    return frame


class UseWarehouseChest(TestCase):
    def test_catalog_checks_pair_and_integer_content_count(self):
        self.assertTrue(op.supports(MYTHIC))
        self.assertTrue(op.supports(dict(name="南瓜王宝箱 （噩梦）", quality="稀有 宝箱", inside=4)))
        for changes in (dict(name="符文钥匙"),dict(quality="神圣宝箱"),dict(inside=True),dict(inside=0),
                        dict(inside=10),dict(inside="2")):
            self.assertFalse(op.supports({**MYTHIC,**changes}))
        self.assertNotIn(MYTHIC["name"],op.itemcheck.CHESTS)

    def test_read_mythic_chest_and_changed_cards(self):
        root=Path(__file__).resolve().parents[1]/"runtime/replays/prior"
        paths=[root/f"review-1-{n}-bag.png" for n in (13,15,47)]
        if not all(path.is_file() for path in paths):raise SkipTest("缺本机已解锁神话宝箱物品卡")
        reader=LootReader()
        for path,count in zip(paths,(2,3,4)):
            frame=cv2.imdecode(np.fromfile(path,np.uint8),1)
            x,y=194,frame.shape[0]-19
            spec={**MYTHIC,"inside":count}
            self.assertTrue(op.inspect_at(frame,x,y,spec,reader))
            self.assertFalse(op.inspect_at(frame,x,y,{**spec,"inside":count+1},reader))
            for a,b,l,r in ((-62,-36,-150,-42),(-89,-58,-150,-86),(-112,-85,-174,-123),
                            (-180,-160,-96,167)):
                altered=frame.copy()
                altered[y+a:y+b,x+l:x+r]=0
                self.assertFalse(op.inspect_at(altered,x,y,spec,reader))
            altered=frame.copy()
            altered[y-102:y-96,x-131:x-124]=220
            self.assertFalse(op.inspect_at(altered,x,y,spec,reader))

    def test_first_unresolved_box_and_live_job_required(self):
        job=dict(pending_boxes=[MYTHIC])
        app=SimpleNamespace(session=dict(chest_job=job))
        op._valid_spec(app,10,MYTHIC,job)
        with self.assertRaises(Blocked):op._valid_spec(app,11,MYTHIC,job)
        with self.assertRaises(Blocked):op._valid_spec(app,10,{**MYTHIC,"label":"previous"},job)
        app.session["pending_deposit"]={"label":"pending"}
        with self.assertRaises(Blocked):op._valid_spec(app,10,MYTHIC,job)

    def test_replacement_and_new_slots_exclude_old_slots_and_stacks(self):
        before=grid_frame({0:74,10:2})
        after=grid_frame({0:74,10:3,11:4,12:5})
        cells={0:(True,2),10:(False,1),11:(False,1),12:(False,1)}
        with patch.object(op.desk_harvest,"changes",return_value=cells):
            slots,delta,count=op._result_slots(before,after,10,4,Mock())
            self.assertEqual((slots,delta,count),([10,11,12],cells,4))
            for bad in (grid_frame({0:74,10:2,11:4}),grid_frame({0:66,10:9,11:4}),
                        grid_frame({10:9,11:4})):
                with self.assertRaises(Blocked):op._result_slots(before,bad,10,4,Mock())

    def test_ambiguous_click_preserves_intent_and_cannot_replay(self):
        job=dict(pending_boxes=[MYTHIC])
        app=Mock(session={"chest_job":job},last_count=2)
        town=SimpleNamespace(app=app)
        bag=grid_frame({0:2,10:7})
        app.frame.return_value=bag
        grid=vision.scan_grid(bag,499,767)
        app.dev.ctrl.post_click.return_value.wait.return_value.succeeded=False
        with patch.object(op,"_load",return_value=bag),patch.object(op.town_ui,"storage",return_value=True), \
             patch.object(op,"_stable",return_value=(bag,bag,grid)),patch.object(op.vision,"near",return_value=False), \
             patch.object(op,"_context",return_value=True),patch.object(op.stash,"_present",return_value=True), \
             patch.object(op,"_card",return_value=True),patch.object(op,"pause"):
            with self.assertRaisesRegex(Blocked,"结果未知"):op.open_one(town,10,MYTHIC,job)
            self.assertEqual((job["intent"]["kind"],job["intent"]["bag_slot"]),("open",10))
            app.persist.assert_called_once()
            with self.assertRaises(Blocked):op.open_one(town,10,MYTHIC,job)
        app.dev.ctrl.post_click.assert_called_once_with(*point(10),contact=1)

    def test_insufficient_space_sends_no_input_and_leaves_no_intent(self):
        job=dict(pending_boxes=[MYTHIC])
        app=Mock(session={"chest_job":job}, last_count=58)
        town=SimpleNamespace(app=app)
        before=grid_frame(dict.fromkeys(range(58),3))
        grid=vision.scan_grid(before,499,767)
        with patch.object(op,"_load",return_value=before),patch.object(op.town_ui,"storage",return_value=True), \
             patch.object(op,"_stable",return_value=(before,before,grid)),patch.object(op.vision,"near",return_value=False):
            with self.assertRaisesRegex(Blocked,"空格"):op.open_one(town,10,MYTHIC,job)
        self.assertNotIn("intent",job)
        app.dev.ctrl.post_click.assert_not_called()

    def test_unknown_click_recovery_never_sends_or_repeats_input(self):
        before=grid_frame({0:4,10:2})
        after=grid_frame({0:4,10:8,11:7,13:6})
        job=dict(pending_boxes=[MYTHIC],intent=dict(kind="open",label="chest-open-test",spec=MYTHIC,
                 bag_slot=10,shifted=False,before_count=2))
        with tempfile.TemporaryDirectory() as folder:
            app=Mock(session={"chest_job":job},evidence=Path(folder))
            app.reader.read.return_value=[]
            app.frame.return_value=after
            result=dict(slot=11,count=1,name="头盔")
            cv2.imencode(".png",before)[1].tofile(app.evidence/"chest-open-test-before.png")
            cv2.imencode(".png",after)[1].tofile(app.evidence/"chest-open-test-after.png")
            with patch.object(op,"_stable",return_value=(after,after,vision.scan_grid(after,499,767))) as stable, \
                 patch.object(op.merchant,"grid",side_effect=lambda app,f:vision.scan_grid(f,499,767)), \
                 patch.object(op.desk_harvest,"changes",return_value={10:(False,1),11:(False,1),13:(False,1)}), \
                 patch.object(op.desk_harvest,"reconcile",return_value=[result]):
                receipt=op.recover_open(SimpleNamespace(app=app),job)
                self.assertEqual(receipt["loot_slots"],[10,11,13])
                self.assertEqual(receipt["after_count"],4)
                self.assertEqual(receipt["items"],[result])
                self.assertTrue((app.evidence/"chest-open-test-bag.png").exists())
                stable.assert_called_once_with(app,False,False)
            with self.assertRaises(Blocked):op.open_one(SimpleNamespace(app=app),10,MYTHIC,job)
            app.dev.ctrl.post_click.assert_not_called()
            app.dev.hover.assert_not_called()
            self.assertIn("intent",job)
