import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
from deskrawl import automation as api
from deskrawl.scheduler import due_at, choose, Scheduler
from deskrawl.desktop_board import BoardAPI
from deskrawl import focus
from deskrawl.device import Blocked


class OperationTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d=Path(tmp.name)
        self.c=api.config(self.d)
        with patch.object(api.time,'time',return_value=100):
            api.change(self.c,"start-both")

    def test_concurrent_replace_reads_the_new_stop_and_never_stale_permission(self):
        api.atomic(self.d/'config.json',self.c)
        stopped=api.change(api.config(self.d),'stop-both')
        with patch.object(api,'read',side_effect=[{},stopped]),patch.object(api.time,'sleep'):
            current=api.config(self.d)
        self.assertFalse(current['deskrawl']['enabled'])
        self.assertFalse(current['tbh']['enabled'])
        with patch.object(api,'read',return_value={}),patch.object(api.time,'sleep'):
            with self.assertRaisesRegex(ValueError,'暂停输入'):
                api.config(self.d)

    def test_immediate_and_independent_timers(self):
        self.assertEqual([due_at(self.c,g,{}) for g in api.GAMES],[100,100,None])
        self.c["settings"]["immediate"]=False
        self.assertEqual([due_at(self.c,g,{}) for g in api.GAMES],[700,700,None])
        self.c["settings"]["tbh_minutes"]=5
        timer={"session":self.c["tbh"]["session"],"last_pick":5300}
        self.assertEqual(due_at(self.c,"tbh",timer),5600)
        self.assertEqual(due_at(self.c,"deskrawl",timer),700)
        self.c["settings"]["tbh_minutes"]=1
        self.assertEqual(due_at(self.c,"tbh",timer),5360)

    def test_timer_restart_and_resume(self):
        last=dict(session=self.c["deskrawl"]["session"],last_pick=250)
        api.change(self.c,"pause-deskrawl")
        self.assertIsNone(due_at(self.c,"deskrawl",last))
        self.assertEqual(due_at(self.c,"tbh",{}),100)
        api.change(self.c,"resume-deskrawl")
        self.assertEqual(due_at(self.c,"deskrawl",last),850)
        api.change(self.c,"stop-both")
        with patch.object(api.time,'time',return_value=520):
            api.change(self.c,"start-deskrawl")
        self.assertEqual(due_at(self.c,"deskrawl",last),520)
        self.assertFalse(self.c['tbh']['enabled'])

    def test_priority_and_latest_preferences(self):
        self.assertEqual(choose({"tbh":(1,40),"deskrawl":(3,80)}),"deskrawl")
        self.assertEqual(choose({"tbh":(2,40),"deskrawl":(1,1)}),"tbh")
        self.assertEqual(choose({"tbh":(1,40),"deskrawl":(1,80)}),"tbh")
        api.save_settings(self.d,dict(tbh_free=17,focus="games",notify=False))
        api.save_settings(self.d,dict(deskrawl_minutes=8))
        config=api.config(self.d)
        self.assertEqual(config["settings"]["tbh_free"],17)
        self.assertFalse(config["settings"]["notify"])
        self.assertEqual(config["settings"]["deskrawl_minutes"],8)
        for invalid in (dict(restore=2),dict(focus="other"),dict(idle_seconds=-1),dict(tbh_free=106),dict(tbh_minutes=True),dict(deskrawl_mode="rift51")):
            with self.assertRaises(ValueError):api.save_settings(self.d,invalid)
        self.assertEqual(api.config(self.d),config)

    def test_journal_and_private_preview(self):
        board=BoardAPI(self.d,readonly=True)
        with self.assertRaises(ValueError):api.change(self.c,"sell-all")
        self.assertFalse(board.request("start-both")["ok"])
        self.assertFalse(board.save_automation(dict(restore=False))["ok"])
        self.assertFalse((self.d/"v2").exists())
        journal=api.Journal(self.d/"v2")
        for g in api.GAMES:journal.record(g,"验证","离线数据",count=2)
        snap=board.snapshot()["data"]["automation"]
        self.assertEqual([e["game"] for e in snap["events"]],["throne","tbh","deskrawl"])
        self.assertFalse(snap["tbh"]["enabled"])
        self.assertEqual(snap["events"][0]["count"],2)

    def test_prevent_start_from_clearing_paused_batch(self):
        api.change(self.c,"pause-tbh")
        api.change(self.c,"start-both")
        self.assertTrue(self.c["tbh"]["paused"])
        self.assertFalse(self.c["deskrawl"]["paused"])

    def test_config_corruption_fails_closed(self):
        (self.d/"config.json").write_text("{",encoding='utf8')
        with self.assertRaises(ValueError):api.config(self.d)
        self.assertFalse(api.snapshot(self.d)["deskrawl"]["enabled"])


class FocusTests(unittest.TestCase):
    def setUp(self):
        self.fg=77
        self.stamp=100
        self.pos=(20,10)
        self.user=Mock()
        self.user.FindWindowExW.return_value=0
        self.user.GetForegroundWindow.side_effect=lambda:self.fg
        self.user.SetForegroundWindow.side_effect=self.set_fg
        self.user.IsWindow.return_value=True
        self.user.IsIconic.return_value=False
        self.user.IsWindowVisible.return_value=True
        self.user.GetAsyncKeyState.return_value=0
        for key,value in dict(USER=self.user,input_stamp=lambda:self.stamp,pointer=lambda:self.pos,
                              idle_seconds=lambda:90,process_id=lambda h:h).items():
            p=patch.object(focus,key,value)
            p.start();self.addCleanup(p.stop)
        p=patch.object(focus.time,"sleep")
        p.start();self.addCleanup(p.stop)
        self.games=[Mock(hwnd=h,pid=h) for h in (11,22)]
        for g in self.games:g.front.side_effect=lambda h=g.hwnd:self.fg==h
        self.b=focus.Lease()
        self.cfg=dict(focus="global",idle_seconds=50,restore=True)

    def set_fg(self,h):self.fg=h

    def test_batch_switches_and_restores(self):
        self.b.begin([11,22],self.cfg)
        self.b.take(self.games[0])
        self.assertEqual(self.fg,11)
        self.stamp+=2
        self.b.sent()
        self.b.take(self.games[1])
        self.assertEqual(self.fg,22)
        self.assertTrue(self.b.finish())
        self.assertEqual(self.fg,77)

    def test_synthetic_release_preserves_idle_but_user_motion_invalidates_it(self):
        self.b.begin([11,22],self.cfg)
        self.b.take(self.games[0])
        self.stamp+=2
        self.b.sent()
        self.assertTrue(self.b.finish())
        with patch.object(focus,'idle_seconds',return_value=1):
            self.assertGreaterEqual(self.b.idle_for(),50)
            self.stamp+=1
            self.assertEqual(self.b.idle_for(),1)
            with self.assertRaises(Blocked):self.b.begin([11,22],self.cfg)

    def test_input_or_focus_change_prevents_restore_and_further_key(self):
        for kind in ['keyboard','cursor','change']:
            self.fg=77
            self.b.begin([11,22],self.cfg)
            self.b.take(self.games[0])
            if kind=='keyboard':self.stamp+=1
            if kind=='cursor':self.pos=(11,12)
            if kind=='change':self.fg=43
            with self.assertRaises(Blocked):self.b.check(self.games[0])
            with self.assertRaises(Blocked):self.b.take(self.games[1])
            self.assertFalse(self.b.finish())
            self.assertNotEqual(self.fg,77)

    def test_games_only_and_idle_gate(self):
        with self.assertRaises(Blocked):self.b.begin([11,22],dict(self.cfg,focus="games"))
        with self.assertRaises(Blocked):self.b.begin([11,22],dict(self.cfg,idle_seconds=100))
        self.user.SetForegroundWindow.assert_not_called()

    def test_denied_foreground_is_no_dispatch_not_hold(self):
        self.user.SetForegroundWindow.side_effect=None
        self.b.begin([11,22],self.cfg)
        with self.assertRaises(focus.FocusUnavailable):self.b.take(self.games[0])
        self.assertIsNone(self.b.owner)
        self.assertFalse(self.b.finish())
        self.assertEqual(self.fg,77)
        self.games[0].ctrl.post_click.assert_not_called()

    def test_temporary_rejection_cannot_become_inventory_error(self):
        with TemporaryDirectory() as temp, patch('deskrawl.scheduler.ROOT', Path(temp)):
            runner=Scheduler()
            s=runner.streams["tbh"]
            s.request.set()
            def retry():
                runner.shutdown.set()
                raise focus.FocusUnavailable("临时失去前台")
            with patch.object(s,"act",side_effect=retry),patch.object(s,'notice'):
                s.failed=2
                s.run()
            self.assertFalse(s.hold)
            self.assertEqual(s.failed,2)
            self.assertIsNone(s.task)
            self.assertGreater(s.not_before,0)
