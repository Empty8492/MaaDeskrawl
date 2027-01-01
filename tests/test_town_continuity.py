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


    def test_gold_hover_checks_only_exact_art_and_does_not_count_as_receipt(self):
        folder=DATA/'replays'/'prior'
        paths=[folder/p for p in ('stash-3-before.png','stash-unverified-33.png')]
        if not all(p.is_file() for p in paths):
            self.skipTest('需要本机金条悬停实机截图')
        before,detail=(cv2.imdecode(np.fromfile(p,np.uint8),1) for p in paths)
        hover=stash._tile(detail,stash.point(32))
        self.assertEqual([i for i in range(60)
                          if stash._same_item(stash._tile(before,stash.point(i)),hover,hover=True)],[32])
        self.assertFalse(stash._same_item(stash._tile(before,stash.point(32)),hover))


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

    def test_gray_pickup_closes_residual_bag_only_before_fresh_battle_check(self):
        self.w.target=self.w.configured='gray4'
        self.w._open("gray4")
        f=self.w.farm
        panel,field=self.frame,self.frame.copy()
        with patch.object(rw,"pause"), patch.object(f,"frame") as frames, \
             patch.object(right_bag,"present",side_effect=lambda im: im is panel), \
             patch.object(right_bag,"visible",side_effect=lambda im: im is panel), \
             patch.object(f,"battlefield",side_effect=lambda im: im is field), \
             patch.object(f,"step") as step, patch.object(right_bag,"process") as collect:
            frames.side_effect=[panel,field]
            self.assertFalse(self.w.act(pickup=True))
            self.dev.key.assert_not_called()
            frames.side_effect=[panel,panel,panel]
            self.assertFalse(self.w.act(pickup=True))
            self.dev.key.assert_called_once_with("I")
            step.assert_not_called()
            collect.assert_not_called()
            self.dev.key.reset_mock()
            frames.side_effect=[panel,panel,field,panel]
            self.w.act(pickup=True)
            self.dev.key.assert_called_once_with("I")
            step.assert_called_once()
            collect.assert_called_once()
            self.assertTrue(collect.call_args.args[-1])

    def test_ground_warning_never_drops_items_or_repeats_pickup(self):
        t=self.f.stash
        s=self.f.session
        self.w.target='gray4'
        s.update(stage='arrival',returned=True)
        with patch('deskrawl.rift_worker.rv.travel_warning',return_value=True), patch.object(
                t,'_selected_gray_map',return_value=True), patch.object(self.f,'frame',return_value=self.frame):
            self.assertTrue(t.travel_interrupted(self.frame))
            self.assertEqual(s['stage'],'ground')
            self.dev.key.assert_not_called()
            s.pop('gate_recheck')
            s.update(stage='arrival',ground_checked=True)
            self.assertTrue(t.travel_interrupted(self.frame))
            self.assertEqual(s['stage'],'hold')
            self.dev.key.assert_called_once_with('M')
            self.dev.click.assert_not_called()
            self.assertTrue(self.w.can_rejoin_gray())
            s['pending_item']={'label':'unknown'}
            self.assertFalse(self.w.can_rejoin_gray())

    def test_another_ground_pickup_requires_new_verified_space_and_a_warning(self):
        self.w.target="gray4"
        self.f.last_count=56
        s=self.f.session
        receipt={"destination":8,"freed":1,"after":{"bag":56}}
        t=self.f.stash
        with patch("deskrawl.rift_worker.rv.travel_warning",return_value=True),patch.object(
                t,"_selected_gray_map",return_value=True),patch.object(self.f,"frame",return_value=self.frame):
            for newer,expected in (([], "hold"),([{"freed":1}],"hold"),([receipt],"ground")):
                s.update(stage="arrival",returned=True,ground_checked=True,ground_receipts=1,
                         receipts=[receipt]+newer)
                self.assertTrue(t.travel_interrupted(self.frame))
                self.assertEqual(s["stage"],expected)
            self.assertNotIn("ground_checked",s)
            self.assertNotIn("ground_receipts",s)
            self.dev.click.assert_not_called()
            self.assertTrue(all(call.args==("M",) for call in self.dev.key.call_args_list))

    def test_map_upper_edge_and_unsubmitted_storage_resume(self):
        from deskrawl.mapnav import analyze
        base=DATA/'v2/probe'
        paths=[base/name for name in ('recent-map-hold.png','post-sell-safe-0.png','post-sell-safe-1.png')]
        if not all(p.is_file()for p in paths):self.skipTest('需要本机地图和城镇样本')
        world,a,b=[cv2.imdecode(np.fromfile(p,np.uint8),1) for p in paths]
        self.assertTrue(analyze(world)['hover4'])
        wrong=world.copy()
        wrong[372:395,1179:1193]=0
        self.assertFalse(analyze(wrong)['hover4'])
        self.f.last_count=60
        s=self.f.session
        s.update(stage='map',recovery_from='map',bag_blocked=True,route_only=True,
                 returned=True,merchant_checked=True,new_slots={'14':'source'},
                 stash_plan={'14':dict(name='势不可挡护手',quality='远古传奇手套',source_key='source')})
        with patch.object(self.f,'frame',side_effect=[a,b]),patch('deskrawl.rift_worker.pause'):
            for key in ('pending_item','pending_deposit','navigation_intent','receipts','stash_reviewed','no_space'):
                s[key]=True
                self.assertFalse(self.f.stash._resume_unopened_storage(world))
                s.pop(key)
            self.dev.key.assert_not_called()
            self.assertTrue(self.f.stash._resume_unopened_storage(world))
            self.assertEqual(s['stage'],'town')
            self.assertTrue(s['storage_rechecked'])
            self.dev.key.assert_called_once_with("M")
            self.dev.click.assert_not_called()

    def test_shop_exit_anchor_cannot_click_or_retry_bulk_sale(self):
        paths=[DATA/'v2/probe'/f'post-sell-safe-{i}.png' for i in (0,1)]
        if not all(p.is_file() for p in paths):self.skipTest('缺少商店关窗双帧样本')
        a,b=(cv2.imdecode(np.fromfile(p,np.uint8),1) for p in paths)
        self.assertEqual(town.roof(a),(1090,922))
        self.assertEqual(town.roof(a),town.roof(b))
        no_chest=a.copy()
        no_chest[859:937,1047:1124]=0
        self.assertIsNone(town.roof(no_chest))
        self.f.last_count=60
        s=self.f.session
        s.update(stage='recover_gray',returned=True,recovery_from='sell',bulk_checked=['0.0'],
                 bulk_skipped=['0.0'],recovery_reason='尚未确认回城后的背包位置',
                 new_slots={'15':'source'},protected_baseline=[0,1])
        with patch.object(self.f,'frame',return_value=b),patch('deskrawl.combat_recovery.pause'):
            rw.recovery.step(self.w,a)
            self.assertEqual(s['stage'],'sell')
            self.assertEqual(s['new_slots'],{'15':'source'})
            self.assertEqual(s['protected_baseline'],[0,1])
            self.assertEqual(s['bulk_checked'],['0.0'])
            self.assertTrue(s['shop_anchor_resumed'])
            self.dev.key.assert_not_called()
            self.dev.click.assert_not_called()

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

    def test_gray_full_waits_out_hud_flash_after_closing_log(self):
        self.w._open("gray4")
        f=self.w.farm
        f.last_count=60
        f.trusted=True
        f.session.update(stage="full",new_slots={"31":"ok"})
        clear=self.frame.copy()
        with patch.object(rw,"pause"), patch.object(f,"frame",side_effect=[self.frame,clear]), \
                patch.object(f,"battlefield",side_effect=lambda im: im is clear):
            f.stash.gray_full_verified(self.frame)
        self.assertEqual(f.session["stage"],"return")
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_gray_full_never_advances_if_field_still_covered(self):
        self.w._open("gray4")
        f=self.w.farm
        f.trusted=True
        f.last_count=60
        f.session.update(stage="full",new_slots={"31":"ok"})
        with patch.object(rw,"pause"), patch.object(f,"frame",return_value=self.frame), \
                patch.object(f,"battlefield",return_value=True), patch.object(rw.vis,"overlay",return_value=True):
            with self.assertRaisesRegex(rw.Blocked,"等待灰 4 满包"):
                f.stash.gray_full_verified(self.frame)
        self.assertEqual(f.session["stage"],"full")
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_repeated_full_check_map_recovery_is_not_a_receipt(self):
        self.w.target=self.w.configured="gray4"
        self.w._open("gray4")
        f=self.w.farm
        f.last_count=60
        s=f.session
        s.update(stage="full",used=60,new_slots={"17":"known"},protected_baseline=list(range(17)))
        self.assertTrue(self.w.recover_interruption("等待灰 4 右侧背包和重复关卡"))
        with patch.object(rw.vis,"lava",return_value=True):
            rw.recovery.step(self.w,self.frame)
        self.assertEqual(s["stage"],"arrival")
        self.w.arrived("gray4")
        self.assertEqual(s["stage"],"native")
        self.assertEqual(s["protected_baseline"],list(range(17)))
        self.assertEqual(s["new_slots"],{"17":"known"})
        self.assertEqual(f.last_count,60)
        self.assertTrue(f.passive)
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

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
        self.assertEqual(w.route["skull_balance"], {"balance": 90, "clears": 0})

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

    def test_gray_log_is_opened_only_once_without_pickup(self):
        self.w.target=self.f.mode="gray4"
        self.w.gray_log_pending=True
        self.f.trusted=True
        self.f.session.update(stage="farm")
        self.w.last_observed=self.frame
        with patch.object(rw.vis,"lava",return_value=True),patch.object(
                rw.vis,"combat_log",return_value=False),patch.object(
                rw.vis,"overlay",return_value=False),patch.object(
                rw.vis,"role",return_value=False),patch("deskrawl.rift_worker.pause"):
            self.assertEqual(self.w.priority(),1)
            self.w._act(False)
            self.assertEqual(self.w.priority(),0)
            self.w._act(False)
        self.dev.key.assert_called_once_with("C")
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
