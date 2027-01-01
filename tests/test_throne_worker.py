import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl.automation import normalized
from deskrawl.device import Blocked
from deskrawl.throne_device import ThroneDevice
from deskrawl.throne_jobs import Jobs
from deskrawl.throne_ledger import snapshot
from deskrawl.throne_panels import Panel, Panels, pet_icon, capacity
from deskrawl.throne_vision import BattleReading
from deskrawl.throne_worker import ThroneWorker


class ThroneWorkflow(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.dev = Mock(control=False,pid=42)
        self.dev.refresh.return_value = {}
        self.emit = Mock()
        self.frame = np.zeros((213,765,3),np.uint8)
        self.vision = Mock()
        self.w = ThroneWorker(self.dev,self.emit,folder=self.path,vision=self.vision)
        self.addCleanup(self.w.close)
        self.w.configure(normalized({}),"session")

    def sample(self, stage=4, count=2, banner=None, **more):
        self.vision.read.return_value = BattleReading(
            level=f"简单 9-{stage}",difficulty="简单",chapter=9,stage=stage,
            follower=count,follower_capacity=20,banner=banner,**more)
        self.w.observe(self.frame,self.w.mode)

    def test_start_in_observe_never_grants_input(self):
        self.sample()
        self.assertNotIn("level",self.w.state)
        self.sample()
        self.assertEqual(self.w.state["level"],"简单 9-4")
        self.assertEqual(self.w.state["follower"],2)
        self.assertEqual(self.w.priority(),0)
        self.assertFalse(self.w.act(True))
        self.assertFalse(self.w.act(False))
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()
        self.dev.guard.check.assert_not_called()
        self.assertFalse(snapshot(self.path)["actions"])

    def test_partial_banner_across_transition_and_missing_frame(self):
        self.sample()
        self.sample()
        b=dict(level="简单 9-4",kind="通关",seconds=202.66,gold=538)
        self.sample(banner=b)
        self.sample(5,banner_visible=True,banner_level="简单 9-4")
        self.sample(5,banner={k:v for k,v in b.items() if k!="seconds"})
        self.sample(5)
        self.sample(4)
        self.sample(4)
        book=snapshot(self.path)
        self.assertEqual((book["wins"],book["losses"]),(1,0))
        self.assertEqual(book["runs"][0]["gold"],538)
        self.assertEqual(book["runs"][0]["seconds"],202.66)
        self.assertEqual(book["best_seen"],"简单 9-5")
        self.assertEqual(book["best_clear"],"简单 9-4")
        self.vision.read.return_value=None
        self.w.observe(self.frame,"observe")
        self.assertTrue(self.w.state["frame_stale"])
        self.assertFalse(self.w.priority())

    def test_cached_win_waits_for_two_consecutive_next_stage_frames(self):
        self.sample()
        sign = dict(level="简单 9-4", kind="通关", seconds=186.15, gold=535)
        self.sample(banner=sign)
        self.sample(banner_visible=True, banner_level=sign["level"])
        self.sample(5)
        self.assertEqual(snapshot(self.path)["wins"], 0)
        self.sample(5, partial=True)
        self.sample(5)
        self.assertEqual(snapshot(self.path)["wins"], 0)
        self.sample(5)
        self.sample(5)
        book = snapshot(self.path)
        self.assertEqual((book["wins"], book["losses"]), (1, 0))
        self.assertEqual((book["runs"][0]["seconds"], book["runs"][0]["gold"]), (186.15, 535))

    def test_one_timed_banner_does_not_confirm_on_stage_change(self):
        self.sample()
        self.sample(banner=dict(level="简单 9-4", kind="通关"))
        self.sample(banner=dict(level="简单 9-4", kind="通关", seconds=186.15))
        self.sample(5, banner=dict(level="简单 9-4", kind="阵亡"))
        self.sample(5)
        self.sample(5)
        self.assertEqual(snapshot(self.path)["wins"], 0)

    def test_cached_win_is_discarded_after_an_unrelated_stage(self):
        self.sample()
        sign = dict(level="简单 9-4", kind="通关", seconds=186.15, gold=535)
        self.sample(banner=sign)
        self.sample(banner=sign)
        self.sample(6)
        self.sample(5)
        self.sample(5)
        self.assertEqual(snapshot(self.path)["wins"], 0)

    def test_cached_win_expires_and_does_not_survive_rebind(self):
        sign = dict(level="简单 9-4", kind="通关", seconds=186.15, gold=535)
        with patch("deskrawl.throne_worker.time.monotonic", return_value=100) as clock:
            self.sample()
            self.sample(banner=sign)
            self.sample(banner=sign)
            clock.return_value = 107
            self.sample(5)
            self.sample(5)
            self.assertEqual(snapshot(self.path)["wins"], 0)

            self.sample()
            self.sample(banner=sign)
            self.sample(banner=sign)
            self.w.configure(normalized({}), "rebound")
            self.sample(5)
            self.sample(5)
            self.assertEqual(snapshot(self.path)["wins"], 0)

    def test_old_banner_at_bind_never_counts(self):
        row=dict(level="简单 9-3",kind="通关",seconds=90)
        for _ in range(4):
            self.sample(banner=row)
        self.assertEqual(snapshot(self.path)["wins"],0)

    def test_stable_bag_only_does_not_create_drops(self):
        self.w.accept(Panel("items","equipment",1,{"bag_used":20,"capacity":80}))
        self.w.accept(Panel("butler","history",1,{"collected_total":99}))
        self.assertEqual(snapshot(self.path)["loot"],[])
        with patch("deskrawl.throne_ledger._stamp",return_value="2099-02-01T02:45:47+08:00"):
            self.w.accept(Panel("items","equipment",1,{"bag_used":22,"capacity":80}))
            panel=Panel("butler","history",1,{"collected_total":101})
            self.w.accept(panel)
            self.w.accept(panel)
        self.assertEqual([(x["kind"],x["count"]) for x in snapshot(self.path)["loot"]],[("进包",2)])

    def test_settings_and_user_windows_gate_jobs(self):
        self.dev.control=True
        self.w.configure(normalized(dict(throne_mode="push",throne_skills=True)),"session")
        self.sample()
        self.sample()
        self.assertFalse(self.w.priority())
        self.w.configure(normalized(dict(throne_mode="daily",throne_eggs=True)),"session")
        self.sample()
        self.assertEqual(self.w.state["next_kind"],"育蛋")
        self.assertEqual(self.w.priority(),1)
        self.dev.refresh.return_value={2:Mock()}
        self.assertFalse(self.w.act(False))
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()
        self.assertFalse(self.w.can_collect())

    def test_restart_pending_never_replays(self):
        self.w.ledger.begin_action("破壳",{"nests":["可破壳","空窝","空窝"]},"1")
        self.w.close()
        self.dev.control=True
        self.w.configure(normalized(dict(throne_mode="daily",throne_eggs=True)),"other")
        self.sample()
        self.sample()
        self.assertTrue(self.w.state["hold"])
        self.assertFalse(self.w.priority())
        self.assertFalse(self.w.act(False))
        self.dev.click.assert_not_called()

    def test_unattended_skill_actions_require_every_gate(self):
        self.dev.control=True
        settings=dict(throne_mode="push",throne_skills=True,throne_skill_once=50,
                      throne_skill_daily=120,throne_skill_allow=["冰霜法师/冰霜新星"])
        for key in settings:
            self.w.configure(normalized({k:v for k,v in settings.items() if k!=key}),"session")
            self.assertFalse(self.w.skill_enabled(),key)
        self.w.configure(normalized(settings),"session")
        self.assertTrue(self.w.skill_enabled())

    def test_obscured_or_foreign_screen_never_matches(self):
        self.assertIsNone(pet_icon(self.frame))
        for shape in ((751,509),(660,790),(753,795),(400,605)):
            self.assertIsNone(Panels().identify(np.zeros((*shape,3),np.uint8)))
        self.assertIsNone(capacity("10/9"))
        self.assertIsNone(capacity("0/0"))
        self.assertEqual(capacity("0/80"),(0,80))
        with self.assertRaises(Blocked):
            ThroneDevice(control=True)
        with patch("deskrawl.throne_device.windows",return_value=(Mock(hwnd=10,pid=2),{})), \
             patch("deskrawl.throne_device._View"):
            dev=ThroneDevice()
            for key in ("SPACE","S","M","I"):
                with self.assertRaises(Blocked):
                    dev.key(key)
            with self.assertRaises(Blocked):
                dev.click(10,(1,1),lambda f: True)

    def test_lease_interrupted_before_action_prevents_dispatch(self):
        self.dev.control=True
        self.dev._permission.side_effect=Blocked("interrupted")
        self.w.configure(normalized(dict(throne_mode="daily",throne_audit=True)),"session")
        self.sample()
        self.sample()
        self.dev.guard.interrupted=True
        with self.assertRaises(Blocked):
            self.w.act(False)
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()
