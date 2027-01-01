"""Offline regressions for mixed, stack-only and named equipment receipts."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import desk_harvest as h, vision
from deskrawl.farm import Farm
from deskrawl.itemcheck import point
from deskrawl.ledger import Ledger
from deskrawl.lootreader import LootReader


RUNTIME=Path(__file__).resolve().parents[1]/"runtime"
TRIP=RUNTIME/"trips"/"7fb82169c5e940068a8be0da666418c0"


def picture(path):
    if not path.is_file():
        raise SkipTest("未安装本机拾取样本 "+str(path.name))
    return cv2.imdecode(np.fromfile(path,np.uint8),1)


def pair(key):
    paths=[]
    for suffix in ["before","after"]:
        files=list(TRIP.glob(f"pickup-{key}*-{suffix}.png"))
        if not files:
            raise SkipTest("未安装本机拾取样本 "+key)
        paths.append(files[0])
    return paths


class DeskHarvest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader=LootReader()

    def test_gold_glow_crossing_white_threshold_is_not_a_stack(self):
        original=np.zeros((1068,1920,3),np.uint8)
        lit=original.copy()
        xy=point(0)
        h._tile(original,xy)[25:41,25:44]=150
        h._tile(lit,xy)[25:41,25:44]=(140,233,228)
        grid=Mock(count=1,cells=[True],occupied=[0])
        with patch.object(vision,'scan_grid',return_value=grid):
            self.assertEqual(h.changes(original,lit,self.reader),{})
            self.assertEqual(h.changes(lit,original,self.reader),{})
            # Partial white strokes remain unresolved even during the glow.
            h._tile(lit,xy)[32:36,36:39]=250
            with patch.object(h,'quantity',side_effect=[1,None]):
                self.assertEqual(h.changes(original,lit,self.reader),{0:(True,None)})
            with patch.object(h,'quantity',side_effect=[1,3]):
                self.assertEqual(h.changes(original,lit,self.reader),{0:(True,2)})

    def test_boot_border_cannot_stand_in_for_a_stack_digit(self):
        blue=np.full((16,19,3),(110,74,61),np.uint8)
        blue[-2:]=(158,115,98)
        gold=blue.copy()
        gold[:]=(109,87,69)
        gold[-2:]=(147,146,133)
        self.assertTrue(h._gold_glow_only(blue,gold))
        self.assertTrue(h._gold_glow_only(gold,blue))
        for value in (132,248):
            marked=gold.copy()
            marked[6:11,11:14]=value
            self.assertFalse(h._gold_glow_only(blue,marked))

    def test_transparent_tint_must_preserve_the_art_and_vertical_fade(self):
        base=np.full((16,19,3),85,np.uint8)
        base[:,::2,0]=166
        base[-1,::2,1:]=119
        delta=np.zeros_like(base,dtype=np.int16)
        ramp=np.maximum(np.arange(16)-1,0)[:,None]
        delta[:,:,0]=-(ramp//2)
        delta[:,:,1]=3*ramp
        delta[:,:,2]=2*ramp
        lit=(base+delta).astype(np.uint8)
        self.assertTrue(h._gold_glow_only(base,lit))
        self.assertTrue(h._gold_glow_only(lit,base))
        changed_art=delta.copy()
        changed_art[6:10,9:12,0]=-40
        reversed_fade=delta.copy()
        reversed_fade[2:]=delta[:1:-1]
        for altered in (np.roll(delta,6,axis=0),changed_art,reversed_fade):
            self.assertFalse(h._gold_glow_only(base,(base+altered).astype(np.uint8)))
        lit[5:11,12:14]=248
        self.assertFalse(h._gold_glow_only(base,lit))

    def test_new_gear_mixed_with_stacked_gems(self):
        rows=h.replay_pickup(*pair("5a5e"),self.reader)
        self.assertEqual([(r["slot"],r["name"],r["count"]) for r in rows],[
            (9,"抛光的钻石菱形",1),(10,"抛光的蓝宝石菱形",1),(13,"神话宝箱",1),
            (14,"抛光的红宝石菱形",1),(15,"势不可挡护手",1)])
        self.assertEqual([r['stacked'] for r in rows],[True,True,False,False,False])
        self.assertEqual(rows[-1]["color"],"橙色")
        self.assertEqual(rows[-1]["quality"],h.RARITY_UNKNOWN)
        self.assertEqual(rows[-1]["kind"],"装备")
        self.assertTrue(all(r["verified"] for r in rows))

    def test_same_name_in_multiple_new_slots_and_quantity_two(self):
        rows=h.replay_pickup(*pair("4e7f"),self.reader)
        self.assertEqual([(r["slot"],r["name"],r['count']) for r in rows],[
            (10,'抛光的蓝宝石菱形',1),(11,'抛光的紫水晶菱形',2),
            (16,'神话宝箱',1),(17,'神话宝箱',1),(18,'神话宝箱',1)])
        self.assertEqual(sum(row['count'] for row in rows),6)

    def test_stack_only_batch_stays_idempotent_without_assigning_new_sales_origins(self):
        raw0,raw1=map(picture,pair("5a5e"))
        before,after=map(h.normalized,(raw0,raw1))
        after=after.copy()
        for slot in [8,12,13,14]:
            x,y=point(slot)
            after[y-22:y+23,x-22:x+23]=before[y-22:y+23,x-22:x+23]
        after[1020:1068,460:955]=before[1020:1068,460:955]
        self.assertEqual(vision.counter(after,self.reader),12)
        rows=h.reconcile(before,after,self.reader,raw_before=raw0,observed=raw1)
        self.assertEqual([(r["name"],r["stacked"],r['count'])for r in rows],[("抛光的蓝宝石菱形",True,1)])
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            db=Ledger(root)
            try:
                with patch("deskrawl.farm.DATA",root),patch("builtins.print"):
                    farm=Farm(Mock(),db)
                    farm.session["pickup_intent"]={"label":"pickup-test","before":12}
                    key=farm.add_batch(12,12,rows,after,[],prior=before,accounted=True)
                    self.assertEqual(key,farm.add_batch(12,12,rows,after,[],prior=before,accounted=True))
                self.assertFalse(farm.session.get("new_slots"))
                self.assertEqual(db._db.execute("SELECT COUNT(*) FROM loot_batches").fetchone()[0],1)
                e=json.loads(db._db.execute("select data from events where kind='pickup'").fetchone()[0])
                self.assertEqual(e['stack_increases'],{"10":1})
            finally:
                db.close()

    def test_opened_chest_replacing_its_own_cell_is_a_new_item(self):
        trip='1adbecf30fa647669b8da345ff117e4f'
        folder=RUNTIME/"trips"/trip
        banner=picture(folder/(trip+"-op-1-after.png"))
        clear=picture(folder/(trip+"-op-1-result.png"))
        before=clear.copy()
        # Old v1 stored the hovered chest overlay only. Recreate the
        # unobscured pre-click tile from the same trip's actual pickup.
        crop=picture(folder/(trip+"-0-12-13-bag.png"))
        x,y=point(10)
        before[y-23:y+23,x-23:x+23]=crop[y-736-23:y-736+23,x-462-23:x-462+23]
        rows=h.reconcile(before,clear,self.reader,observed=banner,replacement=10)
        self.assertEqual([(r['name'],r["slot"],r["count"],r["stacked"]) for r in rows],
                         [("岩浆裂纹长裤",11,1,False)])
        self.assertFalse(rows[0]["quality_verified"])

    def test_opened_chest_merging_loot_into_an_old_stack_frees_a_cell(self):
        pre,post=map(picture,pair("5a5e"))
        before=h.normalized(pre).copy()
        after=h.normalized(post).copy()
        for slot in [8,12,13,14]:
            x,y=point(slot)
            after[y-22:y+23,x-22:x+23]=before[y-22:y+23,x-22:x+23]
        x,y=point(11)
        # Mask the consumed chest with a genuinely empty tile.
        ex,ey=point(12)
        after[y-22:y+23,x-22:x+23]=before[ey-22:ey+23,ex-22:ex+23]
        counter=lambda im,reader:vision.scan_grid(im,499,767).count
        with patch("deskrawl.vision.counter",side_effect=counter):
            self.assertEqual(vision.bag(after).count,11)
            rows=h.reconcile(before,after,self.reader,raw_before=pre,observed=post,replacement=11)
        self.assertEqual([(r['name'],r["slot"],r["count"],r["stacked"]) for r in rows],
                         [("抛光的蓝宝石菱形",10,1,True)])

    def test_overlay_and_stale_toast_do_not_create_loot(self):
        self.assertEqual(h.replay_pickup(*pair("0885"),self.reader),[])
        raw=picture(pair("5a5e")[1])
        before=h.normalized(raw)
        self.assertFalse(h.reconcile(before,before,self.reader,raw_before=raw,observed=raw))

    def test_pickup_baseline_is_the_post_action_frame(self):
        raw0,raw1=map(picture,pair("5a5e"))
        before,after=map(h.normalized,(raw0,raw1))
        with TemporaryDirectory() as tmp,patch("deskrawl.farm.DATA",Path(tmp)),patch("deskrawl.farm.pause"):
            farm=Farm(Mock(),Mock())
            g0,g1=map(vision.bag,(before,after))
            farm.frame=Mock(side_effect=[before,after,after,after])
            farm.battlefield=Mock(return_value=True)
            farm.read_bag=Mock(side_effect=[(before,g0),(after,g1)])
            farm.record_harvest=Mock(return_value=[])
            farm.reader=self.reader
            farm.pickup(before,g0,12)
            self.assertIs(farm.last_frame,after)
            self.assertEqual(farm.last_grid.cells,g1.cells)
            farm.dev.key.assert_called_once_with('SPACE')

    def test_delayed_detail_requires_a_matching_current_slot_and_does_not_change_quantity(self):
        from deskrawl import itemcheck
        pre,post=map(picture,pair("5a5e"))
        view=h.normalized(post)
        with TemporaryDirectory() as tmp,patch("deskrawl.farm.DATA",Path(tmp)),patch("builtins.print"):
            db=Ledger(Path(tmp))
            try:
                f=Farm(Mock(),db)
                f.reader=self.reader
                f.frame=Mock(return_value=view)
                rows=h.reconcile(h.normalized(pre),view,self.reader,raw_before=pre,observed=post)
                key=f.add_batch(12,15,rows,view,[12,13,14],prior=h.normalized(pre),accounted=True)
                self.assertEqual(f.session["new_slots"]["14"],key)
                f.hover_harvest_detail=Mock(return_value=("势不可挡护手","远古传奇","装备","远古传奇手套","proof.png"))
                self.assertIsNone(f.refine_held(key,3,"势不可挡护手"))
                f.refine_pending_held()
                stored=json.loads(db._db.execute("SELECT items FROM loot_batches WHERE batch_key=?",(key,)).fetchone()[0])
                glove=next(v for v in stored if v["slot"]==15)
                self.assertEqual((glove["name"],glove["quality"],glove["count"]),("势不可挡护手","远古传奇",1))
                f.hover_harvest_detail.assert_called_once()
                f.refine_pending_held()
                f.hover_harvest_detail.assert_called_once()
            finally:
                db.close()

    def test_transparent_bag_checks_ownership_after_hover(self):
        after=picture(pair("dcbd")[1])
        proof=picture(TRIP/(TRIP.name+"-0-24-26-inspect-26.png"))
        with TemporaryDirectory() as tmp,patch("deskrawl.farm.DATA",Path(tmp)),patch("deskrawl.farm.pause"):
            dev=Mock()
            app=Farm(dev,Mock())
            app.reader=self.reader
            app.frame=Mock(side_effect=[after,proof])
            dev.owns.side_effect=lambda pos:dev.hover.called and pos==point(25)
            identity=app.hover_harvest_detail(25,"唤风者之靴",after,shifted=False,label="transparent")
            self.assertEqual(identity[:3],("唤风者之靴","远古传奇","装备"))
            dev.click.assert_not_called()
            dev.key.assert_not_called()
            dev.owns.side_effect=lambda pos:False
            app.frame=Mock(side_effect=[after,proof])
            self.assertIsNone(app.hover_harvest_detail(25,"唤风者之靴",after,shifted=False,label="other"))

    def test_reads_actual_equipment_variant_from_anchored_card(self):
        p=RUNTIME/"trips"/"24f0db7a311f44a4978de88decff9330"/"stash-1-detail.png"
        im=picture(p)
        self.assertEqual(h.card_identity(im,32,self.reader),("充能指环","远古传奇","装备","远古传奇戒指"))
        self.assertIsNone(h.card_identity(im,33,self.reader))
