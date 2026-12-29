"""Visual TBH harvest receipts. Input devices are never opened here."""
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl.lootreader import LootReader
from deskrawl.tbh_worker import TBHWorker
from deskrawl import tbh_harvest as h

ROOT=Path(__file__).resolve().parents[1]


def receipt(prefix):
    try:return next((ROOT/"runtime/v2/tbh/evidence").glob(prefix+"-开箱-*.png"))
    except StopIteration:raise SkipTest("缺本机回放样本")


class ItemEvidence(TestCase):
    def test_card_grade_is_bound_to_original_slot(self):
        f=cv2.imdecode(np.fromfile(ROOT/"tests/fixtures/tbh_v2/hover-equip.png",np.uint8),1)
        rr=LootReader()
        result,_=h.read_card(f,(322,291),f[275:308,306:339],rr)
        self.assertEqual(result,dict(name="次元铠甲",quality="稀有",kind="装备"))
        self.assertIsNone(h.read_card(f,(322,291),np.zeros((33,33,3),np.uint8),rr))
        altered=f.copy()
        altered[54:78,90:198]=0
        self.assertEqual(h.read_card(altered,(322,291),altered[275:308,306:339],rr)[0]["quality"],"待核")

    def test_suffix_does_not_count_as_another_sword(self):
        rows=h.legacy_rows(dict(kind="开箱",count=4,identified={"永恒之剑":1,"之剑":1,"次元铠甲":1}))
        self.assertEqual([r["name"] for r in rows],["永恒之剑","名称待核","次元铠甲","名称待核"])
        self.assertEqual(rows[1]["raw_name"],"之剑")
        self.assertIsNone(rows[1]["count"])

    def test_pale_soul_stone_and_bronze_stack_in_same_real_opening(self):
        root=ROOT/'runtime/v2/tbh'
        files=sorted((root/'evidence').glob('*-背包全格.png'))
        seq=[i for i,p in enumerate(files) if p.name.startswith('1798510940857951400-')]
        if not seq or seq[0]+1>=len(files):raise SkipTest('缺少天界灵魂石与青铜锭同轮样本')
        base=seq[0]
        pre,post=[h.load_snapshot(root,str(p.relative_to(root))) for p in files[base:base+2]]
        reader=LootReader()
        rows=h.inventory_changes(pre,post,reader)
        self.assertEqual([(row['slot'],row['count'],row['stacked']) for row in rows],
                         [(28,1,True),(50,1,False),(51,1,False),(52,1,False),(53,1,False)])
        self.assertEqual(h.read_quantity(post[1][51],reader),1)
        self.assertEqual(h.read_quantity(post[1][27],reader),2)

    def test_same_slot_four_to_five(self):
        rows=h.replay_visible(receipt('1798505906519929300'),receipt('1798506533439424900'),LootReader())
        self.assertEqual([(r['slot'],r['count'],r['stacked'],r['before'],r['after']) for r in rows],
                         [(11,1,True,4,5)])

    def test_stack_only_key_receipt_does_not_require_disappearing_chest(self):
        with TemporaryDirectory() as tmp:
            dev,emit=Mock(),Mock()
            w=TBHWorker(dev,emit,Path(tmp)/"tbh")
            before=receipt('1798506516134405600')
            after=receipt('1798506533439424900')
            def pack(path):
                frame=cv2.imdecode(np.fromfile(path,np.uint8),1)
                cells,tiles=h.visible_snapshot(frame)
                return frame,(cells+(False,)*83,tiles+[np.zeros((45,45,3),np.uint8)]*83)
            img,pre=pack(before)
            post_img,post=pack(after)
            dev.frame.return_value=post_img
            dev.front.return_value=True
            dev.owns.return_value=False
            w.log.update=Mock(return_value=[])
            with patch.object(w,"scan_items",side_effect=[("pre",pre),("post",post)]),patch(
                    "deskrawl.tbh_worker.visible_chests",return_value=["蓝色宝箱"]),patch(
                    "deskrawl.tbh_worker.time.sleep"):
                self.assertTrue(w.pickup())
            self.assertFalse(w.hold)
            dev.key.assert_called_once_with("SPACE")
            rec=w.s["last_receipt"]
            self.assertEqual(rec["count"],0)
            row,=rec["loot_items"]
            self.assertEqual((row["slot"],row["count"],row["stacked"]),(11,1,True))

    def test_marked_icon_and_coloured_header_from_calibration(self):
        root=ROOT/"runtime/v2/tbh/review/1798509506"
        found=list((root/"evidence").glob("*背包全格*.png"))
        if not found:raise SkipTest("缺少实机悬停回放")
        tiles=h.load_snapshot(root,str(found[0].relative_to(root)))[1]
        reader=LootReader()
        for slot,step,name,grade in [(16,46,"永恒之弓","稀有"),(21,86,"次元斧","罕见"),
                                     (26,134,"丰饶灵魂石-折磨","天界"),(31,174,"暗影之弓","稀有"),
                                     (33,190,"永恒之弓","不朽"),(37,224,"次元弩","稀有")]:
            p=next((root/"held").glob(f"sample-{step}-*.png"))
            im=cv2.imdecode(np.fromfile(p,np.uint8),1)
            xy=tuple(map(int,p.stem.split("-")[2:]))
            info,_=h.read_card(im,xy,tiles[slot-1][6:39,6:39],reader)
            self.assertEqual((info["name"],info["quality"]),(name,grade))

    def test_transcendent_axe_with_lower_left_socket_marks(self):
        root=ROOT/"runtime/v2/tbh/review/1798510088/evidence"
        cards=list(root.glob("*-hover-2.png"))
        if not cards:raise SkipTest("缺少实机超凡斧样本")
        frame=cv2.imdecode(np.fromfile(cards[0],np.uint8),1)
        tile=cv2.imdecode(np.fromfile(next(root.glob("*-tile-2.png")),np.uint8),1)
        info,_=h.read_card(frame,(506,591),tile[6:39,6:39],LootReader())
        self.assertEqual(info,dict(name="次元斧",quality="超凡",kind="装备"))

    def test_new_items(self):
        rows=h.replay_visible(receipt('1798505264193515000'),receipt('1798505278861467700'),LootReader())
        self.assertEqual([(r["slot"],r["count"]) for r in rows if not r["stacked"]],[(17,1),(18,1),(19,1)])

    def test_sort_and_stack_transfer(self):
        im=cv2.imdecode(np.fromfile(receipt('1798505906519929300'),np.uint8),1)
        _,tiles=h.visible_snapshot(im)
        a,b=tiles[8].copy(),tiles[9].copy()
        rr=LootReader()
        self.assertEqual(h.inventory_changes(((True,True,False),[a,b,b]),
                                              ((True,False,True),[a,b,b]),rr),[])
        im=cv2.imdecode(np.fromfile(receipt('1798506533439424900'),np.uint8),1)
        new=h.visible_snapshot(im)[1][10]
        self.assertEqual(h.inventory_changes(((True,False),[tiles[10],b]),((False,True),[b,new]),rr),
                         [dict(slot=2,count=1,stacked=False)])

    def test_snapshot_and_new_session(self):
        with TemporaryDirectory() as tmp:
            w=TBHWorker(Mock(),Mock(),Path(tmp)/'tbh')
            cells=(True,)+(False,)*103
            tiles=[np.zeros((45,45,3),np.uint8) for _ in cells]
            path=h.save_snapshot(w,cells,tiles)
            old,pixels=h.load_snapshot(w.path,path)
            self.assertEqual(old,cells)
            self.assertTrue(all(np.array_equal(a,b) for a,b in zip(pixels,tiles)))
            w.s.update(previous_harvest=path,harvest_session=["previous","token"])
            with patch.object(w,"reconcile_loot") as reconcile:
                w.check_native_loot(path,(old,pixels))
            reconcile.assert_not_called()

    def test_outbox_recovers_after_publication_crash(self):
        with TemporaryDirectory() as tmp:
            d=Path(tmp)
            w=TBHWorker(Mock(),Mock(),d/'tbh')
            e=dict(kind="开箱",detail="新物品",loot_key="test-receipt",loot_items=[])
            with sqlite3.connect(d/'events.sqlite3') as db:
                db.execute("create table events(id integer primary key,payload text)")
                db.execute("insert into events(payload) values(?)",(json.dumps(e),))
            db.close()
            w.persist(harvest_outbox=e)
            w.flush_harvest()
            self.assertIsNone(w.s.get("harvest_outbox"))
            w.emit.assert_not_called()
