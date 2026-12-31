"""Recovery dispatch never controls a real window."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import cv2
import numpy as np

from deskrawl import scheduler, automation, tbh_actions as actions, tbh_tabs as tabs
from deskrawl import tbh_vision as v
from deskrawl.device import Blocked
from deskrawl.tbh_worker import TBHWorker


class DialogQueue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for patcher in (patch.object(scheduler, 'ROOT', self.root),
                        patch.object(scheduler, 'USER', Mock()),
                        patch.object(scheduler.focus, 'system_dialog_open', return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        scheduler.USER.GetAsyncKeyState.return_value = 0
        self.settings = automation.config(self.root)
        automation.change(self.settings,'start-both')
        automation.atomic(self.root/'config.json',self.settings)
        self.runner=scheduler.Scheduler()
        self.runner.lease=Mock(interrupted=False)
        self.runner.journal=Mock()
        self.runner.lease.idle_for.return_value=60
        for game, stream in self.runner.streams.items():
            entry=self.settings[game]
            stream.sign=(entry['session'],entry.get('resume_token'))
            stream.mode=self.settings['settings'][game+'_mode']
            stream.dev=Mock()
            stream.task=(2 if game=='tbh' else 1,10)
            stream.pending=True

    def test_pre_operation_scroll_failure_never_becomes_a_transaction_hold(self):
        r=self.runner
        stream=r.streams['tbh']
        stream.worker=Mock(s={'stage':'idle'},state={})
        stream.failed=2
        stream.request.set()
        def occluded():
            r.shutdown.set()
            raise Blocked("滚动位置不属于当前游戏")
        with patch.object(stream,'act',side_effect=occluded),patch.object(stream,'notice'),patch.object(r,'allowed',return_value=True):
            stream.run()
        self.assertFalse(stream.hold)
        self.assertEqual(stream.failed,2)
        self.assertTrue(stream.pending)
        self.assertFalse(stream.timer)
        self.assertIn("重新扫描",stream.error)

    def test_blocked_queue_is_retained_and_resumes_once_after_idle(self):
        r=self.runner
        for _ in range(10):r.tick(self.settings)
        self.assertEqual(r.system_wait,{'tbh','deskrawl'})
        self.assertEqual(r.journal.record.call_count,2)
        self.assertFalse(r.opened)
        r.lease.begin.assert_not_called()
        for stream in r.streams.values():
            self.assertFalse(stream.request.is_set())
            self.assertTrue(stream.pending)
            self.assertFalse(stream.hold)
            self.assertFalse(stream.timer)
        r.publish(self.settings)
        status=automation.read(self.root/'status.json')
        self.assertEqual(status['tbh']['phase'],'等待系统对话框')
        scheduler.focus.system_dialog_open.return_value=False
        r.system_check_at=0
        r.lease.idle_for.return_value=2
        r.tick(self.settings)
        self.assertFalse(r.system_wait)
        self.assertIsNone(r.active)
        r.lease.idle_for.return_value=60
        r.tick(self.settings)
        r.tick(self.settings)
        self.assertEqual(r.active.game,'tbh')
        r.lease.begin.assert_called_once()
        self.assertTrue(r.streams['tbh'].request.is_set())
        self.assertFalse(r.streams['deskrawl'].request.is_set())

    def test_pause_and_changed_policy_during_wait_win_over_recovery(self):
        r=self.runner
        r.tick(self.settings)
        automation.change(self.settings,'pause-both')
        scheduler.focus.system_dialog_open.return_value=False
        r.system_check_at=0
        r.tick(self.settings)
        r.lease.begin.assert_not_called()
        automation.change(self.settings,'resume-both')
        r.tick(self.settings)
        stream=r.active
        stream.sign=(self.settings[stream.game]['session'],self.settings[stream.game]['resume_token'])
        automation.atomic(self.root/'config.json',self.settings)
        self.assertTrue(r.allowed(stream.dev))
        self.settings['settings']['focus']='games'
        automation.atomic(self.root/'config.json',self.settings)
        self.assertFalse(r.allowed(stream.dev))
        self.assertFalse(r.release_allowed())


class MaterialBank(unittest.TestCase):
    def setUp(self):
        self.o=(0,0)
        self.frame=np.zeros((900,420,3),dtype=np.uint8)
        self.frame[366:411,25:65]=(90,190,60)
        self.normal=self.frame.copy()
        self.normal[366:411,25:65]=0
        self.w=Mock()
        self.w.s={'stage':'deposit'}
        self.w.dev.frame.return_value=self.normal

    def test_hover_keeps_the_original_active_tab(self):
        # A bright unselected tab has its border five pixels lower than
        # the current page. Both gold borders must not count as selected.
        for digit,raised in [(1,True),(2,False)]:
            x=45+45*digit
            y=366
            top=y+(2 if raised else 7)
            self.frame[top:top+2,x-19:x+19]=(25,135,197)
            if raised:self.frame[y+34:y+37,x-19:x+19]=(25,135,197)
            self.frame[y+10:y+29,x-18:x+19]=(17,39,99)
            ref=v.template('bank-num-'+str(digit))[:,:,0]
            h,w=ref.shape
            t=y+(11 if raised else 17)
            self.frame[t:t+h,x-6:x-6+w,0]=ref
        self.assertEqual(tabs.tabs(self.frame,self.o),[(1,(90,390),True),(2,(135,390),False)])
        self.assertEqual(tabs.page_id(self.frame,self.o),1)

    def test_special_tab_can_only_switch_to_recognized_number(self):
        self.assertTrue(tabs.material_tab_selected(self.frame,self.o))
        self.assertFalse(tabs.material_tab_selected(self.normal,self.o))
        def click(p,guard):
            self.assertEqual(p,(360,390))
            self.assertTrue(guard(self.frame))
            self.assertFalse(guard(self.normal))
        self.w.dev.click.side_effect=click
        with patch.object(v,'bank',return_value=self.o),patch.object(
                actions,'tabs',return_value=[(6,(315,390),False),(7,(360,390),False)]),patch.object(
                actions,'page_id',return_value=7),patch.object(actions,'deposit_direction',return_value=True):
            actions.deposit(self.w,self.frame)
        self.w.dev.click.assert_called_once()
        self.w.intent.assert_not_called()
        self.w.bag.assert_not_called()

    def test_unreadable_target_never_attempts_transfer(self):
        with patch.object(v,'bank',return_value=self.o),patch.object(actions,'tabs',return_value=[]):
            with self.assertRaises(Blocked):actions.deposit(self.w,self.frame)
        self.w.dev.click.assert_not_called()
        self.w.intent.assert_not_called()

    def test_local_halted_result_back_to_normal_bank(self):
        root=Path(__file__).resolve().parents[1]/'runtime/v2'
        paths=[root/'tbh/evidence/1798518551874287900-hold.png',root/'probe/tbh-store-result.png']
        if not all(p.is_file() for p in paths):self.skipTest('需要本机结果与仓库回放样本')
        before,ready=[cv2.imdecode(np.fromfile(p,np.uint8),1)for p in paths]
        self.assertTrue(tabs.material_tab_selected(before,v.bank(before)))
        self.assertFalse(tabs.material_tab_selected(ready,v.bank(ready)))
        with tempfile.TemporaryDirectory() as tmp:
            d=Mock()
            w=TBHWorker(d,Mock(),Path(tmp))
            w.persist(stage='hold',reason='切换魔方配方前未确认九格为空',pending=None,fill_sent=False)
            w.resume()
            special=ready.copy()
            special[305:842,:400]=before[305:842,:400]
            d.frame.side_effect=[before,special]
            d.click.side_effect=lambda p,g:self.assertTrue(g(before))
            w.act(pickup=True)
            self.assertEqual(w.s['stage'],'scan')
            self.assertEqual(d.click.call_args.args[0],(1078,701))
            self.assertFalse(w.s.get('pending'))
            d.click.reset_mock()
            d.frame.side_effect=[special,ready]
            def to_seven(p,g):
                self.assertTrue(g(special))
                self.assertFalse(g(before))
                self.assertEqual(p,(360,390))
            d.click.side_effect=to_seven
            w.persist(stage='deposit')
            w.act(pickup=True)
            d.click.assert_called_once()
            self.assertFalse(w.s.get('pending'))
            d.key.assert_not_called()
