"""Offline game/merchant/warehouse boundaries. All preferences use a temporary folder."""
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import automation, chest_burst, chest_job, daily_chests, farm, itemcheck
from deskrawl import merchant, rift_worker
from deskrawl.device import Blocked


class AutomaticChestTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = directory / 'v2'
        self.stack.enter_context(patch.object(automation, 'ROOT', self.root))
        for module in (daily_chests, chest_burst, chest_job, merchant):
            self.stack.enter_context(patch.object(module, 'DATA', directory))
        self.f = Mock(mode='gray4', session=dict(id='trip', stage='farm', new_slots={'5': 'key'}))
        self.f.evidence = directory
        self.f.last_count = 6
        self.f.passive = False
        self.image = np.zeros((1068,1920,3),np.uint8)
        self.f.frame.return_value = self.image
        self.card = itemcheck.Card('银色宝箱', '优秀宝箱', '保留', '核实', '使用', inside=2)

    def switch(self, enabled):
        return automation.save_settings(self.root, {'deskrawl_auto_chests': enabled})

    def test_missing_old_invalid_and_live_configuration(self):
        self.assertFalse(daily_chests.enabled())
        self.assertFalse(automation.snapshot(self.root)['settings']['deskrawl_auto_chests'])
        old = dict(settings={'tbh_minutes': 17}, deskrawl={'paused': True}, tbh={'session': 'keep'})
        automation.atomic(self.root/'config.json', old)
        self.assertFalse(daily_chests.enabled())
        self.switch(True)
        self.assertTrue(daily_chests.enabled())
        got = automation.config(self.root)
        self.assertEqual((got['settings']['tbh_minutes'],got['tbh'],got['deskrawl']),
                         (17,old['tbh'],old['deskrawl']))
        for invalid in [1,'true',{},None]:
            with self.assertRaises(ValueError):
                self.switch(invalid)
        self.switch(False)
        self.assertFalse(daily_chests.enabled())
        automation.atomic(self.root/'config.json', {'settings': {'deskrawl_auto_chests': 'false'}})
        self.assertFalse(daily_chests.enabled())
        (self.root/'config.json').write_text('{')
        self.assertFalse(daily_chests.enabled())

    def test_pickup_is_recorded_even_when_no_chests_are_queued(self):
        slots=[5,6,7,8,9]
        items=[dict(name=name,count=1,slot=i+1) for i,name in zip(slots,
            ['银色宝箱','神话宝箱','黄金宝箱','普通宝箱','英雄宝箱'])]
        for on in (False,True):
            self.switch(on)
            self.f.session=dict(id='trip',stage='farm')
            with patch.object(farm,'save'),patch.object(farm.vis,'scan_grid',side_effect=[
                    SimpleNamespace(count=5,cells=[]),SimpleNamespace(count=10,cells=[])]), \
                    patch.object(farm.vis,'new_slots',return_value=slots),patch.object(itemcheck,'previous_intact',return_value=True):
                key=farm.Farm.add_batch(self.f,5,10,items,self.image,slots,self.image)
            self.f.db.loot.assert_called_with(items,key)
            self.assertEqual(self.f.session['new_slots'],{str(i):key for i in slots})
            self.assertEqual(self.f.session.get('chest_check',[]),[5,7,8] if on else [])
            self.assertEqual(self.f.last_count,10)

    def test_default_off_removes_only_unsent_work_for_both_bags(self):
        for mode in ('gray4','rift50'):
            self.f.mode=mode
            for shifted in (True,False):
                self.f.session.update(chest_check=[5],field_burst={'field':True,'intent':{'sent':0}})
                chest_burst.field_boxes(self.f,shifted=shifted)
                self.assertNotIn('field_burst',self.f.session)
                self.assertNotIn('chest_check',self.f.session)
                self.assertEqual(self.f.session['new_slots'],{'5':'key'})
        self.f.dev.ctrl.post_click.assert_not_called()
        self.f.frame.assert_not_called()

    def test_off_does_not_block_priority_or_manual_job(self):
        f=self.f
        f.session['chest_check']=[5]
        w=SimpleNamespace(farm=f,stranded=False,target='gray4',last_observed=None,
                          state={},_needs_gray_log=lambda frame:False)
        self.assertEqual(rift_worker.DeskWorker.priority(w),0)
        f.stash.advance.side_effect=lambda stage,**data:f.session.update(stage=stage,**data)
        chest_job.start(w,'manual')
        f.stash.advance.assert_called_once()
        self.assertEqual(f.session['chest_job']['id'],'manual')
        self.assertFalse(daily_chests.enabled())

    def test_disable_preserves_prior_receipt_and_never_resends(self):
        ctx={'field':True,'intent':{'sent':1},'pending_boxes':[{'bag_slot':5}]}
        self.f.session.update(field_burst=ctx,chest_check=[5])
        with patch.object(chest_burst,'settle',side_effect=Blocked('待核')) as settle:
            with self.assertRaisesRegex(Blocked,'待核'):
                chest_burst.field_boxes(self.f)
            settle.assert_called_once_with(self.f,ctx)
        self.assertIs(self.f.session['field_burst'],ctx)
        self.f.dev.ctrl.post_click.assert_not_called()

    def test_town_and_legacy_do_not_bypass_switch(self):
        with patch.object(merchant,'park',return_value=self.image), \
                patch.object(merchant,'grid',return_value=SimpleNamespace(count=6,occupied=[5])), \
                patch.object(merchant,'read_slot',return_value=self.card), \
                patch.object(merchant,'show'),patch.object(merchant,'collect_chest') as open_box:
            self.assertIn(5,merchant.scan(self.f)[0])
            open_box.assert_not_called()
            with self.assertRaisesRegex(Blocked,'已关闭'):
                merchant.right_once(self.f,5,self.card,'开箱',Mock())
            self.f.dev.ctrl.post_click.assert_not_called()
            self.switch(True)
            self.assertEqual(merchant.scan(self.f),(None,None))
            open_box.assert_called_once_with(self.f,5,self.card,False)

    def test_disable_during_burst_settles_only_dispatched_prefix(self):
        self.switch(True)
        f=self.f
        ctx=dict(field=True,active=True,pending_boxes=[{'bag_slot':5},{'bag_slot':6}])
        f.session.update(field_burst=ctx,chest_check=[5,6])
        for name,result in [('_snapshot',(self.image,self.image,SimpleNamespace(count=6))),
                            ('_verify_sources',[5,6]),('_target',True),('pause',None)]:
            self.stack.enter_context(patch.object(chest_burst,name,return_value=result))
        self.stack.enter_context(patch.object(chest_burst.stash,'_present',return_value=True))
        self.stack.enter_context(patch.object(chest_burst.boxes,'_hovered_art',return_value=True))
        settle=self.stack.enter_context(patch.object(chest_burst,'settle',return_value='receipt'))
        # The setting is changed after the first click, while hovering the second slot.
        f.dev.hover.side_effect=lambda pos: self.switch(False) if pos==itemcheck.point(6) else None
        self.assertEqual(chest_burst.run(f,ctx),'receipt')
        self.assertEqual(ctx['intent']['sent'],1)
        f.dev.ctrl.post_click.assert_called_once_with(*itemcheck.point(5),contact=1)
        settle.assert_called_once_with(f,ctx)

    def test_emergency_stop_has_priority_and_count_must_be_exact(self):
        self.switch(True)
        (daily_chests.DATA/'DISABLE_CHESTS').touch()
        self.assertFalse(daily_chests.enabled())
        for text in ('至少内含2件物品','内含最少2件物品','内含2件物品以上','内含2+件物品','内含2至4件物品',''):
            self.assertIsNone(itemcheck.exact_chest_count(text))
        self.assertEqual(itemcheck.exact_chest_count('内含2件物品'),2)
