"""Offline checks for the native batch route. No real input or game access."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import bulk_sale, chest_burst, chest_job, chest_route, chest_store, merchant
from deskrawl.device import Blocked
from deskrawl.lootreader import LootReader
from deskrawl.tbh_vision import Word


TRIP=Path(__file__).resolve().parents[1]/"runtime"/"replays"/"chests"


def sample(filename):
    p=TRIP/filename
    if not p.is_file():
        raise SkipTest("本机无仓库回放图")
    return cv2.imdecode(np.fromfile(p,np.uint8),1)


class PipelineTests(TestCase):
    def test_bulk_only_after_all_chests_are_finished_equipment_only(self):
        frame=sample(TRIP.name+"-op-51-grid.png")
        grid=merchant.grid(SimpleNamespace(reader=LootReader()),merchant.normalized(frame))
        ctx=dict(active=True,step="bulk",opened=3,bulk_equipment=True)
        session=dict(chest_job=ctx,mode="gray4",stage="warehouse_chests")
        self.assertTrue(bulk_sale.warehouse_batch(session,frame,grid.occupied))
        for updates in (dict(pending_boxes=[{}]),dict(intent={"kind":"burst"}),dict(step="open"),
                        dict(bulk_equipment=False),dict(active=False)):
            self.assertFalse(bulk_sale.warehouse_batch(dict(session,chest_job={**ctx,**updates}),frame,grid.occupied))
        bad=frame.copy()
        bad[986:999,773:786]=frame[971:984,773:786]
        self.assertFalse(bulk_sale.warehouse_batch(session,bad,grid.occupied))
        bad=frame.copy()
        bad[707:726,1242:1262]=0
        self.assertFalse(bulk_sale.warehouse_batch(session,bad,grid.occupied))
        self.assertFalse(bulk_sale.warehouse_batch(session,frame,grid.occupied[1:]))

    def test_burst_emits_all_clicks_before_any_result_or_ocr(self):
        calls=[]
        ctx=dict(active=True,pending_boxes=[{"bag_slot":9},{"bag_slot":17}])
        im=np.zeros((1068,1920,3),np.uint8)
        f=Mock(session={"chest_job":ctx})
        f.frame.return_value=im
        f.dev.ctrl.post_click.side_effect=lambda *a,**kw: calls.append("use") or Mock()
        with patch.object(chest_burst.vision,"combat_log",return_value=True),patch.object(
                chest_burst,"_snapshot",return_value=(im,im,SimpleNamespace(count=20))),patch.object(
                chest_burst,"_verify_sources",return_value=[9,17]),patch.object(
                chest_burst,"_target",return_value=True),patch.object(chest_burst,"pause"),patch.object(
                chest_burst.stash,"_present",return_value=True),patch.object(
                chest_burst.boxes,"_hovered_art",return_value=True),patch.object(
                chest_burst,"settle",side_effect=lambda *a:calls.append("read")):
            chest_burst.run(f,ctx)
            self.assertEqual(calls,["use","use","read"])
            self.assertEqual(ctx["intent"]["sent"],2)
            with self.assertRaises(Blocked):
                chest_burst.run(f,ctx)
        self.assertEqual(f.dev.ctrl.post_click.call_count,2)

    def test_log_only_no_old_banner_fallback(self):
        reader=Mock()
        rows=[dict(name="神话代币",count=2,color="橙色")]
        with patch("deskrawl.chest_log.read_batch",return_value=rows):
            self.assertEqual(chest_burst._history([None,None],reader,3),rows)
        reader.read.assert_not_called()

    def test_blacksmith_requires_unique_title_and_exit(self):
        npc=Word("铁匠雷克",900,784,.98)
        self.assertEqual(chest_route._smith([npc],(899,910)),npc.text)
        self.assertIsNone(chest_route._smith([Word("杂货商",899,790,.99)],(899,910)))
        option=Word("分解",857,803,.99)
        leave=Word("离开",857,834,.99)
        self.assertEqual(chest_route._menu([option,leave]),(857,803))
        for bad in ([option],[option,option,leave],[Word("分解所有普通",857,803,.99),leave],
                    [Word("兑换",857,803,.99),leave]):
            self.assertIsNone(chest_route._menu(bad))

    def test_legendary_cannot_include_a_protected_or_unresolved_slot(self):
        ctx=dict(offers={"7":{"quality":"传奇戒指"}},drops={"7":"source"})
        f=Mock(session=dict(chest_job=ctx,new_slots={"7":"source"}),last_count=7)
        bag=SimpleNamespace(occupied=[0,1,2,3,4,7,9],count=7)
        with patch.object(merchant,"grid",return_value=bag):
            self.assertFalse(chest_job._ready_for_salvage(f,None,False))
            ctx["inert"]=[9]
            self.assertTrue(chest_job._ready_for_salvage(f,None,False))
            f.session["new_slots"]["7"]="different"
            self.assertFalse(chest_job._ready_for_salvage(f,None,False))
        f.dev.click.assert_not_called()

    def test_store_direction_and_protection(self):
        frame=sample("warehouse-overview.png")
        self.assertEqual(chest_store.button(frame),(1124,1035))
        for x,y,w,h in ((1087,1022,75,26),(990,1021,79,29),(672,747,28,23),(506,745,18,20)):
            altered=frame.copy()
            altered[y:y+h,x:x+w]=0
            self.assertIsNone(chest_store.button(altered))

    def test_unverified_smith_does_not_strand_player_or_click_salvage(self):
        j=dict(id='job',active=True,offers={'7':{}},expected=[7])
        w=Mock(state={})
        w.farm.session=dict(stage=chest_job.STAGE,chest_job=j,stash_plan={})
        with patch.object(chest_route,'enter',side_effect=chest_route.SmithNotFound('没有核实到铁匠')),patch(
                'deskrawl.chest_salvage.run') as run:
            chest_job._salvage(w)
            run.assert_not_called()
        self.assertEqual(j["step"],"town")
        self.assertTrue(j["allow_store_all"])
        w.dev.click.assert_not_called()

    def test_stored_slots_match_real_warehouse_receipts_even_if_units_unknown(self):
        root=TRIP.parent/"prior"
        if not root.is_dir():
            raise SkipTest("本机没有已存归档")
        reader=LootReader()
        count=0
        for path in root.glob("stash-*-before.png"):
            other=path.with_name(path.name.replace("-before","-after"))
            if not other.is_file():
                continue
            a,b=[cv2.imdecode(np.fromfile(p,np.uint8),1) for p in (path,other)]
            slots=sorted(set(chest_store._grid(a).occupied)-set(chest_store._grid(b).occupied))
            page=chest_store.town.page(b)
            changes=[(tile,amount,page,i) for tile,amount,i in chest_store._changes(a,b,reader)]
            self.assertTrue(chest_store._match(a,slots,changes,reader))
            self.assertIsNone(chest_store._match(a,slots,[],reader))
            count+=1
        self.assertGreaterEqual(count,21)

    def test_settle_does_not_certify_unproven_slots(self):
        j=dict(expected=[9],drops={"9":"src"},offers={"9":{"name":"物品甲"}})
        w=Mock()
        w.farm.session={"chest_job":j}
        with self.assertRaises(Blocked):
            chest_job._salvage_receipt(w,dict(removed=[8]))
        w.farm.db.event.assert_not_called()

    def test_pending_batch_is_never_dispatched_again(self):
        w=Mock()
        for name,mod in (("salvage","chest_salvage"),("burst","chest_burst"),("store_all","chest_store")):
            w.farm.session={"chest_job":{"intent":{"kind":name}}}
            with patch("deskrawl."+mod+".settle",side_effect=Blocked("pending")),patch(
                    "deskrawl."+mod+".run") as run:
                with self.assertRaises(Blocked):
                    chest_job._pending(w)
                run.assert_not_called()
