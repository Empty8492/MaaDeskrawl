"""A pre-deposit bag scan may have folded the hero to reveal the log."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import tbh_actions as actions, tbh_vision as vision
from deskrawl.device import Blocked
from deskrawl.tbh_worker import TBHWorker


class DepositPanelTests(TestCase):
    def setUp(self):
        self.w=Mock(s={'stage':'deposit'})
        self.w.click_tpl=lambda *args,**kwargs: TBHWorker.click_tpl(self.w,*args,**kwargs)
        self.frame=np.zeros((1115,1212,3),np.uint8)
        self.w.dev.frame.return_value=self.frame
        glyph=vision.template('panels-expand')
        h,w=glyph.shape[:2]
        self.frame[980:980+h,786:786+w]=glyph

    def test_folded_hero_is_reacquired_before_the_warehouse(self):
        with patch('deskrawl.tbh_inventory.open_hero',return_value=(0,0)) as open_hero:
            self.assertFalse(actions.deposit(self.w,self.frame))
            open_hero.assert_called_once_with(self.w.dev)
        self.w.dev.click.assert_not_called()
        self.w.intent.assert_not_called()
        self.w.dev.key.assert_not_called()

    def test_settled_bank_can_fold_for_log_and_rechecks_before_click(self):
        w=self.w
        w.s={'stage':'idle'}
        frame=self.frame
        frame.fill(0)
        arrow=vision.template('panels-collapse')
        h,b=arrow.shape[:2]
        frame[980:980+h,786:786+b]=arrow
        shown=np.zeros_like(frame)
        w.dev.frame.return_value=shown
        with patch.object(vision,'hero',side_effect=lambda f:(0,0) if f is frame else None), \
             patch.object(vision,'bank',return_value=(0,0)), \
             patch.object(vision,'battle',return_value=True), \
             patch.object(actions,'deposit_direction',return_value=True) as direction:
            self.assertIs(TBHWorker.reveal_log(w,frame),shown)
            w.dev.click.assert_called_once()
            point,guard=w.dev.click.call_args.args
            self.assertEqual(point,(786+b//2,980+h//2))
            self.assertTrue(guard(frame))
            direction.return_value=False
            self.assertFalse(guard(frame))
            direction.return_value=True
            for change in ({'pending':{'operation':'存仓'}},{'stage':'deposit'},
                           {'fill_sent':True},{'result_next_stage':'deposit'},
                           {'pending':{'operation':'开箱'}}):
                w.s={'stage':'idle',**change}
                self.assertFalse(guard(frame))
                self.assertIs(TBHWorker.reveal_log(w,frame),frame)
            w.dev.click.assert_called_once()
            w.s={'stage':'idle','pending':{'operation':'开箱','sent_at':12}}
            self.assertTrue(guard(frame))
        w.dev.key.assert_not_called()
        w.intent.assert_not_called()

    def test_unknown_screen_and_pending_receipt_never_open_panels(self):
        with patch('deskrawl.tbh_inventory.open_hero') as open_hero:
            with self.assertRaises(Blocked):
                actions.deposit(self.w,np.zeros_like(self.frame))
            self.w.s['pending']={'operation':'存仓'}
            with self.assertRaises(Blocked):
                actions.deposit(self.w,self.frame)
            open_hero.assert_not_called()
        self.w.dev.click.assert_not_called()
        self.w.dev.key.assert_not_called()
