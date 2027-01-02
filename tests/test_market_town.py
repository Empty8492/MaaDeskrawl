"""Non-winter market alignment and full-bag return. No user captures needed."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import combat_recovery as cr, town, merchant


def market():
    im=np.zeros((1068,1920,3),np.uint8)
    im[795:889,924:1058]=(110,78,105)
    im[797:886,1084:1218]=(127,115,94)
    im[805:882,1253:1438]=(61,81,98)
    im[808:882,1480:1641]=(61,81,98)
    im[975:1018,1130:1460]=(75,95,105)
    for x in (1357,1378,1400,1422):
        im[922:944,x:x+3]=170
    return im


class OpenMarket(TestCase):
    def test_vault_offset_still_checks_anchor_and_tooltip(self):
        f=Mock(session={})
        job=town.Town(f)
        im=market()
        x,y=town.market_vault(im)
        f.frame.return_value=im
        job.wait_state=Mock()
        with patch.object(town,"pause"),patch.object(town,"chest_hover",return_value=True) as tip:
            job.do_town(im)
            pos,verify=f.dev.click.call_args.args
            self.assertEqual(pos,(x+18,y-9))
            self.assertTrue(verify(im))
            self.assertFalse(verify(np.roll(im,17,axis=1)))
            tip.return_value=False
            self.assertFalse(verify(im))

    def test_tooltip_only_moves_mouse_and_never_implies_difficulty(self):
        dev=Mock()
        im=market()
        with patch.object(town,"pause"),patch.object(town.vis,"locate",return_value=(.94,(591,370))), \
             patch("deskrawl.mapnav._hovering_gray4",return_value=True):
            self.assertTrue(town.uncover_difficulty(dev,im,{"map":True,"inferno":False}))
            self.assertFalse(town.uncover_difficulty(dev,im,{"map":False,"inferno":False}))
            self.assertFalse(town.uncover_difficulty(dev,im,{"map":True,"inferno":True}))
            dev.hover.assert_called_once_with((959,390))
            dev.click.assert_not_called()

    def test_corner_adjustment_needs_relocated_pin(self):
        app=Mock(session={"pans":4})
        job=town.Town(app)
        job.wait_state=Mock()
        corner=dict(map=True,inferno=True,gray4=False,node=(592,468))
        self.assertFalse(town.corner_pin({**corner,"node":(888,684)}))
        with patch.object(town,"pause"),patch.object(town.vis,"near",return_value=False), \
             patch.object(town,"analyze",return_value=corner):
            job.do_map(market())
            job.do_map(market())
        app.dev.ctrl.post_swipe.assert_called_once_with(1028,642,1348,858,620)
        app.dev.click.assert_not_called()

    def test_eastern_approach_avoids_neighbour_pin_and_rechecks_terrain(self):
        dev=Mock()
        app=Mock(session={},dev=dev)
        job=town.Town(app)
        job.wait_state=Mock()
        missing=dict(map=True,inferno=True,gray4=False,node=None,pan=None)
        corner=dict(missing,node=(809,451))
        with patch.object(town,"pause"),patch.object(town.vis,"near",return_value=False), \
             patch.object(town.vis,"locate",return_value=(.84,(1022,544))), \
             patch.object(town,"analyze",side_effect=[missing,corner,corner,missing]):
            job.do_map(market())
        self.assertEqual(dev.hover.call_args_list[0].args[0],(959,390))
        dev.ctrl.post_swipe.assert_called_once_with(1028,725,1348,941,620)
        dev.click.assert_not_called()

    def test_other_map_tooltip_only_allows_moving_away(self):
        from deskrawl.mapnav import _template
        g=np.zeros((1068,1920),dtype=np.uint8)
        for key,l in (("hover_materials",681),("hover_drops",832)):
            ref=_template(key)
            h,w=ref.shape
            g[458:458+h,l:l+w]=ref
        self.assertTrue(town._map_tooltip(g))
        g[:,832:]=0
        self.assertFalse(town._map_tooltip(g))

    def test_new_menu_rechecks_title_trade_and_exit_at_one_position(self):
        im=market()
        x=town.market_vault(im)[0]-539
        im[800:813,x-21:x+21]=(49,153,215)
        reader=Mock()
        labels=[("老奶奶",.99),("交易",.99),("离开",.99)]
        reader._ocr.return_value=labels
        with patch.object(merchant.vis,"near",return_value=True):
            self.assertTrue(merchant._market_trade_verified(im,(x,832),reader))
            for i in range(3):
                reader._ocr.return_value=labels[:i]+[("未知",.999)]+labels[i+1:]
                self.assertFalse(merchant._market_trade_verified(im,(x,832),reader))
            reader._ocr.return_value=[]
            self.assertFalse(merchant._market_trade_verified(im,(x,832),reader))
            self.assertFalse(merchant._market_trade_verified(im,(642,830),reader))

    def test_only_unsubmitted_grocer_job_can_resume_once(self):
        from deskrawl.rift_worker import SessionTown
        f=Mock(last_count=60)
        f.owner.target="gray4"
        im=market()
        f.frame.return_value=im
        j=dict(daily=True,active=False,step="bulk",detail="未确认杂货商人悬停名称",
               drops={"1":"abc"},id="original")
        f.session=dict(id="trip",mode="gray4",used=60,stage="map",new_slots=j["drops"].copy(),bag_blocked=True,
                       route_only=True,returned=True,chest_job=j)
        job=SessionTown(f)
        with patch("deskrawl.rift_worker.pause"),patch.object(cr,"clear_town",return_value=True):
            for k in ("pending_deposit","pending_item","merchant_checked","bulk_checked"):
                f.session[k]=True
                self.assertFalse(job._resume_market_arrival(im))
                f.session.pop(k)
            self.assertTrue(job._resume_market_arrival(im))
            self.assertEqual(f.session["stage"],"warehouse_chests")
            self.assertEqual(j["id"],"original")
            self.assertFalse(job._resume_market_arrival(im))
        f.dev.click.assert_not_called()
        f.dev.key.assert_not_called()

    def test_grocer_requires_both_lines_at_correct_market_stall(self):
        im=market()
        x,y=town.market_vault(im)
        point=(x-535,y-10)
        l,t=point
        im[t-78:t-63,l-27:l+20]=220
        im[t-55:t-39,l-31:l+25]=(32,120,180)
        reader=Mock()
        for name,role,ok in (("老奶奶","杂货商人",True),("老奶奶","铁匠",False),("陌生人","杂货商人",False)):
            reader._ocr.return_value=[(name,.999),(role,.999)]
            self.assertEqual(merchant._grocer_hover(im,point,reader),ok)
        im[806:881,1150:1439]=0
        self.assertFalse(merchant._grocer_hover(im,point,reader))

    def test_independent_anchors(self):
        p=town.roof(market())
        self.assertIsNotNone(p)
        self.assertLessEqual(abs(p[0]-1382),3)
        for y,x in ((830,990),(830,1150),(830,1340),(830,1560),(994,1270),(932,1380)):
            im=market()
            im[y-45:y+45,x-80:x+80]=0
            self.assertIsNone(town.roof(im))
        moved=np.roll(market(),-275,axis=1)
        self.assertEqual(town.roof(moved),(p[0]-275,p[1]))

    def test_full_return_resumes_sort_only_when_verified(self):
        for change in ({},{"pending_deposit":{"id":"sent"}},{"pending_item":{"id":"sent"}},
                       {"returned":True},{"route_only":True},{"merchant_checked":True},
                       {"bulk_checked":["old"]},{"new_slots":{}}):
            w=Mock(target="gray4")
            f=w.farm
            f.mode="gray4"
            f.last_count=60
            f.session=dict(stage="recover_gray",mode="gray4",recovery_from="return",
                           recovery_reason="回城读条或场景不明",previous="return",returns=1,
                           used=60,new_slots={"1":"original"},recovery_closed=[])
            f.session.update(change)
            im=market()
            f.frame.return_value=im
            with patch.object(cr,"pause"),patch.object(cr,"clear_town",return_value=True):
                cr.step(w,im)
            if not change:
                f.stash.advance.assert_called_once_with("sell",returned=True)
                self.assertEqual(f.session["new_slots"],{"1":"original"})
            else:
                self.assertNotIn("sell",[c.args[0] for c in f.stash.advance.call_args_list])
            w.dev.key.assert_not_called()
            w.dev.click.assert_not_called()
