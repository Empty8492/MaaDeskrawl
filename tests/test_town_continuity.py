"""Regression for the pre-click stall at 06:36:51. No live input."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from deskrawl import stash, town, rift_worker as rw, right_bag
from deskrawl.device import DATA
from deskrawl.lootreader import LootReader


TRIP = '24f0db7a311f44a4978de88decff9330'


def capture(name):
    path=DATA/'trips'/TRIP/(name+'.png')
    if not path.is_file():
        raise SkipTest('缺实机样本 ' + name)
    return cv2.imdecode(np.fromfile(path,np.uint8),1)


class HoverRegression(TestCase):
    def test_charged_ring_and_neighbours(self):
        before,detail,final=map(capture,['stash-1-before','stash-1-detail','paused-bank'])
        entry=dict(name='充能指环',quality='远古传奇戒指')
        reader=LootReader()
        self.assertEqual(town.highlighted_page(final),8)
        card=stash._stash_card(detail,32,entry,reader,8)
        self.assertIsNotNone(card)
        self.assertEqual(card,stash._stash_card(final,32,entry,reader,8))
        pos=stash.point(32)
        ring,hover=(stash._tile(im,pos) for im in [before,final])
        self.assertTrue(stash._same_item(ring,hover,hover=True))
        self.assertFalse(stash._same_item(ring,hover))
        for i in range(60):
            if i!=32:
                self.assertFalse(stash._same_item(stash._tile(before,stash.point(i)),hover,hover=True),i)


class ContinueCombat(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        guard=patch("deskrawl.farm.DATA",self.path)
        guard.start()
        self.addCleanup(guard.stop)
        self.dev=Mock()
        self.dev.frame.return_value=np.zeros((1068,1920,3),np.uint8)
        self.emit=Mock()
        self.w=rw.DeskWorker(self.dev,self.emit,folder=self.path/"v2",ledger_dir=self.path)
        self.addCleanup(self.w.close)
        self.w.target=self.w.configured='rift50'
        self.w._open('rift50')
        self.f=self.w.farm
        self.frame=np.zeros((1068,1920,3),np.uint8)

    def test_replay_ring_passes_all_preclick_checks_only_once(self):
        before,detail,final=map(capture,['stash-1-before','stash-1-detail','paused-bank'])
        f=self.f
        f.evidence=DATA/'trips'/TRIP
        entry=dict(name="充能指环",quality="远古传奇戒指",source_key=TRIP+"-0-57-59")
        s=f.session
        s.update(id=TRIP,stage="bank",used=60,returned=True,merchant_checked=True,
                 stash_plan={"32":entry},new_slots={"32":entry["source_key"]},
                 right_sources=[entry["source_key"]])
        f.last_count=60
        info=dict(page=8,occupied=32,bag=60)
        self.dev.ctrl.post_click.return_value.wait.return_value.succeeded=True
        with patch.object(f,"evidence_frame"),patch.object(f,"frame",side_effect=[detail,final,final]),patch(
                "deskrawl.stash.pause"),patch("deskrawl.stash._present",return_value=True),patch(
                "deskrawl.stash.confirm_deposit") as confirm:
            stash._one(f.stash,before,info,32,entry)
            confirm.assert_called_once()
            self.assertEqual(s["pending_deposit"]["slot"],33)
            with self.assertRaises(rw.Blocked):
                stash._one(f.stash,before,info,32,entry)
        self.dev.ctrl.post_click.assert_called_once_with(592,906,contact=1)

    def test_changed_hover_skips_one_item_and_never_clicks(self):
        before,detail=map(capture,['stash-1-before','stash-1-detail'])
        f=self.f
        entry=dict(name="充能指环",quality="远古传奇戒指",source_key="batch")
        s=f.session
        s.update(stage="bank",used=60,new_slots={"32":"batch"},
                 stash_plan={"32":entry,"33":{"name":"next"}})
        f.last_count=60
        with patch.object(f,"evidence_frame"),patch.object(f,"frame",side_effect=[detail,before]),patch(
                "deskrawl.stash.pause"),patch("deskrawl.stash.origin",return_value=True),patch(
                "deskrawl.stash._present",return_value=True):
            stash._one(f.stash,before,dict(page=8,occupied=32,bag=60),32,entry)
        self.assertEqual(s["stage"],"bank")
        self.assertEqual(list(s["stash_plan"]),["33"])
        self.assertNotIn("pending_deposit",s)
        self.dev.ctrl.post_click.assert_not_called()

    def test_unconfirmed_item_never_holds_whole_town_loop(self):
        s=self.f.session
        s.update(stage="bank",used=60,returned=True,merchant_checked=True,stash_plan={},
                 stash_pages={str(i):0 for i in range(1,9)})
        self.f.last_count=60
        bank=self.f.stash
        with patch("deskrawl.town.storage",return_value=True),patch.object(
                bank,"stable_bank",return_value=(self.frame,dict(page=8,occupied=0,bag=60))),patch(
                "deskrawl.town.pause"):
            stash.run_bank(bank,self.frame)
        self.assertEqual(s["stage"],"recheck")
        self.assertTrue(s["bag_blocked"])
        self.assertFalse(s.get("no_space"))
        self.dev.key.assert_called_once_with("ESC")
        with patch.object(town.Town,"do_map") as go:
            bank.do_map(self.frame)
            go.assert_called_once()
        self.assertEqual(self.w.target,"gray4")
        self.assertFalse(self.f.passive)

    def test_full_manual_baseline_stays_on_gray4(self):
        self.w._open("gray4")
        self.w.target="gray4"
        f=self.w.farm
        f.last_count=60
        f.session.update(stage="full",baseline=list(range(60)),used=60)
        f.trusted=True
        with patch.object(f,"battlefield",return_value=True):
            f.stash.do_full(self.frame)
        self.assertTrue(f.passive)
        self.assertEqual(f.session["stage"],"native")
        self.dev.key.assert_not_called()
        self.assertFalse(f.session.get("no_space"))

    def test_manual_gray_keeps_old_evidence_and_starts_clean(self):
        s=self.f.session
        s.update(stage='hold',previous='bank',returned=True,used=60,new_slots={'32':'old'},
                 hold_reason='单件入库前目标发生变化')
        old=s['id']
        with patch("deskrawl.rift_worker.vis.lava",return_value=True),patch(
                "deskrawl.rift_worker.pause"),patch("deskrawl.mapnav.analyze",
                return_value=dict(map=True,hero4=True,inferno=True)):
            self.w.observe(self.frame,"gray4")
            self.w._act(False)
        self.assertTrue((self.w.folder/("manual-recovery-"+old+".json")).is_file())
        self.assertEqual(self.w.farm.mode,"gray4")
        self.assertEqual(self.w.farm.session["stage"],"farm")
        self.assertNotIn("new_slots",self.w.farm.session)
        self.assertIsNone(self.w.farm.last_count)
        self.assertEqual([c.args[0] for c in self.dev.key.call_args_list],["M","M"])
        self.dev.click.assert_not_called()

    def test_right_bag_full_gray_moves_to_return_without_reopening_inventory(self):
        self.w._open("gray4")
        f=self.w.farm
        f.last_count=60
        f.trusted=True
        f.session.update(stage="full",new_slots={"31":"ok"})
        with patch.object(f,"battlefield",return_value=True):
            f.stash.gray_full_verified(self.frame)
        self.assertEqual(f.session["stage"],"return")
        self.assertEqual(f.session["returns"],0)
        self.dev.key.assert_not_called()

    def test_four_demonstration_views_include_a_single_left_click_on_portal(self):
        from deskrawl import rift_vision as rv
        from deskrawl.device import Device
        def put(frame,name,x,y):
            path=Path(__file__).parent/"fixtures"/"rift"/(name+".png")
            crop=cv2.imdecode(np.fromfile(path,np.uint8),1)
            frame[y:y+crop.shape[0],x:x+crop.shape[1]]=crop
        def city():
            frame=self.frame.copy()
            put(frame,"town-roof",442,772)
            return frame
        statue=city()
        statue[761:827,1497:1631]=rv.template("statue-turn")
        menu=city()
        put(menu,"demonstration-menu",1388,625)
        panel=self.frame.copy()
        put(panel,"demonstration-tier",653,433)
        door=city()
        put(door,"demonstration-portal",1309,760)
        hud=self.frame.copy()
        put(hud,"hud",1618,968)
        self.assertEqual(rv.active_portal(door),(1409,924))
        self.assertTrue(rv.portal_tip(door,(1409,924)))
        self.assertFalse(rv.portal_tip(panel,(1409,924)))
        self.assertTrue(town.roof(statue))
        w=self.w
        s=w.farm.session
        s.update(stage="rift_gate",gate_balance=90,route_only=True)
        self.dev.owns.return_value=True
        self.dev.click.side_effect=lambda *a:Device.click(self.dev,*a)
        def step(im):
            self.dev.frame.return_value=im
            w._gate(im)
        with patch("deskrawl.rift_worker.pause"),patch("deskrawl.device.time.sleep"):
            step(statue)
            s["navigation_intent"]["when"]-=2
            step(menu)
            step(panel)
            step(panel)
            self.assertEqual(s["navigation_intent"]["kind"],"进入50")
            self.assertEqual(self.dev.ctrl.post_click.call_count,3)
            s["navigation_intent"]["when"]-=2
            step(door)
            self.assertEqual(s["navigation_intent"]["kind"],"穿过传送门")
            step(door)
            step(panel)
            self.assertEqual(self.dev.ctrl.post_click.call_count,4)
            click=self.dev.ctrl.post_click.call_args
            self.assertEqual(click.args,(1409,924))
            self.assertEqual(click.kwargs.get("contact",0),0)
            self.assertEqual(s["stage"],"rift_gate")
            step(hud)
        self.assertEqual(s["stage"],"farm")
        self.assertEqual(w.route["await_skull_receipt"],90)

    def test_scheduler_interruption_waits_for_end_and_skips_merchant(self):
        from deskrawl import scheduler
        stream=scheduler.Stream(Mock(),"deskrawl")
        stream.worker=self.w
        stream.dev=self.dev
        stream.failed=3
        stream.after_blocked("三次导航受阻")
        s=self.f.session
        self.assertEqual(s["stage"],"recover_gray")
        self.assertFalse(stream.hold)
        with patch("deskrawl.rift_vision.hud",return_value=True),patch(
                "deskrawl.rift_vision.clock",return_value=811):
            self.w._act(False)
        self.assertEqual((s["stage"],self.w.target),("wait_end","gray4"))
        self.assertTrue(s["route_only"])
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_safe_city_skips_broken_gate_and_does_not_repay(self):
        f=self.f
        f.session.update(stage="rift_gate",returned=True,
                         navigation_intent={"kind":"进入50","when":1,"before":6})
        self.assertTrue(self.w.recover_interruption("选层无响应"))
        with patch("deskrawl.combat_recovery.pause"),patch(
                "deskrawl.combat_recovery.clear_town",return_value=True):
            self.w._act(False)
        self.assertEqual(f.session["stage"],"map")
        self.assertEqual(self.w.target,"gray4")
        self.assertNotIn("navigation_intent",f.session)
        self.assertEqual(f.session["interrupted_navigation"]["kind"],"进入50")
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_town_watchdog_requires_fresh_confirmation_before_routing(self):
        self.w.farm.session["stage"]="farm"
        with patch("deskrawl.combat_recovery.clear_town",return_value=True):
            self.w.observe(self.frame,"rift50")
            self.assertFalse(self.w.stranded)
            self.w.town_since-=6
            self.w.observe(self.frame,"rift50")
            self.assertTrue(self.w.stranded)
            self.w._act(False)
            self.assertEqual(self.w.farm.session["stage"],"recover_gray")
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_no_recovery_across_unsettled_item_intents(self):
        s=self.f.session
        for op in ["pending_deposit","pending_item","pickup_intent"]:
            s.update(stage="bank")
            s[op]={"label":"uncertain"}
            self.assertFalse(self.w.recover_interruption("未获得回执"))
            self.assertEqual(s["stage"],"bank")
            del s[op]
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_recovery_refuses_in_flight_transaction(self):
        s=self.f.session
        s.update(stage='hold',previous='bank',returned=True,hold_reason='单件入库前目标发生变化')
        with patch("deskrawl.rift_worker.vis.lava",return_value=True):
            for key in ['pending_deposit','pending_item','pickup_intent','navigation_intent']:
                s[key]={'label':'unknown'}
                self.w.observe(self.frame,'gray4')
                self.assertEqual(s["stage"],"hold")
                del s[key]
            self.w.observe(self.frame,'gray4')
            self.assertEqual(s["stage"],"verify_manual")
            self.dev.key.assert_not_called()
