"""Sealed deposits are distinct from opening a chest and from a whole-bag action."""
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deskrawl import bulk_sale, chest_job, daily_chests, merchant, stash, stash_policy
from deskrawl.chest_open import FREE_CHESTS
from deskrawl.device import Blocked
from deskrawl.itemcheck import Card


class SealedStorageTests(unittest.TestCase):
    def setUp(self):
        self.s = dict(stage='warehouse_chests', mode='gray4', returned=True, used=60,
                      baseline=list(range(17)), protected_baseline=list(range(17)),
                      new_slots={'21': 'trip-0-17-60'}, stash_plan={}, stash_pages={'3': 0})
        self.job = dict(daily=True, active=True, batch=1, step='bulk', town=True,
                        bulk_equipment=True, drops=dict(self.s['new_slots']), reviewed=[],
                        pending_boxes=[], offers={})
        self.s['chest_job'] = self.job
        self.w = Mock(target='gray4', state={})
        self.f = self.w.farm
        self.f.session = self.s
        self.f.mode = 'gray4'
        self.f.last_count = 60
        self.entry = dict(name="银色宝箱", quality="优秀宝箱", source_key=self.s['new_slots']['21'])

    def test_closed_bank_continues_only_after_a_known_receipt(self):
        job=chest_job
        self.job.update(sealed_only=True,step="bank",queue=[],reviewed=["8"])
        self.s.update(receipts=[{"after":{"bag":55,"page":8,"occupied":40}}],
                      stash_pages={"8":40},used=55)
        self.f.last_count=55
        with patch.object(job.town,"market_vault",return_value=(1255,940)), \
             patch.object(job.combat_recovery,"clear_town",return_value=True), \
             patch.object(job.town,"right_panel",return_value=False), \
             patch.object(merchant,"shop",return_value=False), \
             patch.object(merchant,"trade_menu",return_value=False), \
             patch.object(job,"pause"),patch.object(job,"move") as move:
            for key in ("pending_item","pending_deposit","pickup_intent","navigation_intent","stash_plan"):
                self.s[key]={"unknown":1}
                self.assertFalse(job._resume_closed_bank(self.w,None))
                self.s.pop(key)
            self.s["stash_pages"]["8"]=41
            self.assertFalse(job._resume_closed_bank(self.w,None))
            self.s["stash_pages"]["8"]=40
            self.assertTrue(job._resume_closed_bank(self.w,None))
            self.assertEqual(move.call_args.args[1],"town")
            self.job["reopened_at_count"]=1
            self.assertFalse(job._resume_closed_bank(self.w,None))
            self.assertEqual(self.job["reviewed"],["8"])
            self.f.dev.click.assert_not_called()

    def test_ground_refill_only_inspects_new_sources(self):
        self.job.update(store_offset=1,drops={"21":"trip-1-59-60","22":"trip-0-17-60"})
        self.s.update(id="trip",batch=1,new_slots=dict(self.job["drops"]),ground_checked=True,
                      merchant_checked=True,stash_reviewed=True,after=59,ground_receipts=1,
                      receipts=[dict(name="银色宝箱",quality="优秀宝箱",source_key="trip-0-17-60",
                                     source_slot=22,freed=1,destination=4,after={"bag":59})])
        self.assertEqual(chest_job._refilled_slots(self.s,self.job),{"21":"trip-1-59-60"})
        for k in ("pending_deposit","pending_item","pickup_intent","navigation_intent","bag_rearranged"):
            self.s[k]=True
            self.assertFalse(chest_job._refilled_slots(self.s,self.job))
            self.s.pop(k)
        self.s["receipts"][0]["source_slot"]=24
        self.assertFalse(chest_job._refilled_slots(self.s,self.job))

    def test_off_accepts_all_known_chest_grades_without_using_contents(self):
        for name, (grade, _) in FREE_CHESTS.items():
            with self.subTest(name=name), patch.object(daily_chests, 'enabled', return_value=False):
                reason = stash_policy.stash_category(name, grade)
                self.assertIsNotNone(reason)
                row = Card(name,grade,'保留',reason,'使用').row(21)
                self.assertEqual(merchant.plan_storage(self.s,{21: row})['21']['name'],name)
        for name in ('普通宝箱','银色宝箱','黄金宝箱','金色宝箱'):
            grade = FREE_CHESTS[name][0]
            with patch.object(daily_chests, 'enabled', return_value=False):
                row = Card(name,grade,'保留','普通免费宝箱 · 仅允许使用一次','使用',inside=3).row(21)
                self.assertIn('21',merchant.plan_storage(self.s,{21:row}))

    def test_on_keeps_previous_policy_and_off_still_rejects_unsafe_cards(self):
        for name, (grade, _) in FREE_CHESTS.items():
            with patch.object(daily_chests, 'enabled', return_value=True):
                reason = stash_policy.stash_category(name, grade)
                row = Card(name,grade,'保留',reason,'使用').row(21)
                self.assertEqual(bool(merchant.plan_storage(self.s,{21:row})),name=='神话宝箱')
        card = Card("银色宝箱","优秀宝箱","保留",stash_policy.SEALED_CHEST,"使用")
        with patch.object(daily_chests,'enabled',return_value=False):
            for change in (dict(quality='稀有宝箱'),dict(action='解除锁定'),dict(action='装备'),
                           dict(name='材料包'),dict(reason='锁定状态不明'),dict(decision='暂缓入库')):
                self.assertEqual(merchant.plan_storage(self.s,{21:dict(card.row(21),**change)}),{})
            self.assertEqual(merchant.plan_storage(self.s,{16:card.row(16)}),{})
            self.s['new_slots']['16']='mistaken'
            self.assertEqual(merchant.plan_storage(self.s,{16:card.row(16)}),{})

    def test_toggle_does_not_invalidate_an_existing_receipt_or_authorize_a_new_click(self):
        self.s['stash_plan']['21']=self.entry
        t=SimpleNamespace(s=self.s,app=self.f)
        with patch.object(daily_chests,'enabled',return_value=True):
            self.assertEqual(stash.planned(self.s,21,stash_policy.stash_category),self.entry)
            stash._one(t,None,{},21,self.entry)
        self.f.dev.ctrl.post_click.assert_not_called()
        self.assertNotIn('pending_deposit',self.s)

    def test_toggle_at_dispatch_cancels_only_unsubmitted_action(self):
        self.s['stash_plan']['21']=self.entry
        self.f.dev.owns.return_value=True
        t=SimpleNamespace(s=self.s,app=self.f)
        info={'bag':60,'page':3,'occupied':0}
        with patch.object(daily_chests,'enabled',return_value=False), \
                patch.object(daily_chests,'permit_click',return_value=nullcontext(True)), \
                patch.object(stash,'warehouse_grid',return_value=SimpleNamespace(count=0)), \
                patch.object(stash.vis,'scan_grid',return_value=SimpleNamespace(cells=[1]*60)), \
                patch.object(stash,'origin',return_value=True),patch.object(stash,'pause'), \
                patch.object(stash,'_present',return_value=True),patch.object(stash,'_tile'), \
                patch.object(stash,'_same_item',return_value=True),patch.object(stash,'_stash_card'):
            stash._one(t,None,info,21,self.entry)
        self.f.dev.ctrl.post_click.assert_not_called()
        self.assertNotIn('pending_deposit',self.s)

    def test_refused_preflight_only_permits_bag_to_bank_chest_inspection(self):
        with patch.object(merchant,'shop',return_value=True), \
                patch.object(bulk_sale,'run',side_effect=Blocked(bulk_sale.UNVERIFIED_BASELINE)), \
                patch.object(daily_chests,'enabled',return_value=False):
            chest_job._bulk(self.w)
        self.assertTrue(self.job['sealed_only'])
        self.assertEqual(self.job['step'],'after_bulk')
        self.job.update(step='bank',queue=[])
        with patch.object(stash,'deposit_sealed',return_value=True) as deposit, \
                patch.object(daily_chests,'enabled',return_value=False):
            chest_job._sealed_bank(self.w,'image',{'page':3})
            deposit.assert_called_once_with(self.f.stash,'image',{'page':3},21)
        self.assertNotIn('allow_store_all',self.job)
        self.f.dev.click.assert_not_called()
        self.assertEqual(self.job['reviewed'],['21'])

    def test_no_fallback_with_pending_transaction_or_auto_open_or_other_error(self):
        for setting, reason, pending in [(True,bulk_sale.UNVERIFIED_BASELINE,False),
                                        (False,bulk_sale.UNVERIFIED_BASELINE,True),
                                        (False,'未确认回执',False)]:
            self.s['pending_deposit']=pending
            with patch.object(merchant,'shop',return_value=True), \
                    patch.object(bulk_sale,'run',side_effect=Blocked(reason)), \
                    patch.object(daily_chests,'enabled',return_value=setting),self.assertRaises(Blocked):
                chest_job._bulk(self.w)
            self.assertNotIn('sealed_only',self.job)

    def test_no_probe_for_protected_slot_or_pending_transaction(self):
        t=SimpleNamespace(s=self.s,app=self.f)
        with patch.object(daily_chests,'enabled',return_value=False):
            self.s['new_slots']['16']='old'
            self.assertFalse(stash.deposit_sealed(t,None,{},16))
            self.s['pending_item']={'operation':'出售'}
            self.assertFalse(stash.deposit_sealed(t,None,{},21))
            self.f.dev.hover.assert_not_called()
            self.f.dev.ctrl.post_click.assert_not_called()

    def test_same_pickup_batch_can_have_several_distinct_completed_deposits(self):
        from deskrawl.combat_recovery import _unsubmitted_switch
        rows=[dict(name='银色宝箱',quality='优秀宝箱',source_slot=i,source_key='trip-0-17-20',
                   destination=i-17,freed=1) for i in (18,19)]
        self.s.update(id='trip',stash_reviewed=True,receipts=rows)
        self.job['store_offset']=2
        self.assertTrue(_unsubmitted_switch(self.w,bulk_sale.UNVERIFIED_BASELINE))
        for changes in (dict(freed=0),dict(destination=None),dict(source_slot=18),dict(name='武器'),
                        dict(source_key='foreign-0-17-20')):
            self.s['receipts']=[rows[0],dict(rows[1],**changes)]
            self.assertFalse(_unsubmitted_switch(self.w,bulk_sale.UNVERIFIED_BASELINE))
        self.s['receipts']=rows
        self.s['new_slots']['17']=rows[0]['source_key']
        self.assertFalse(_unsubmitted_switch(self.w,bulk_sale.UNVERIFIED_BASELINE))
