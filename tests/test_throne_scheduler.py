"""Three-game intent, read-only binding and dispatch without accessing the desktop."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from deskrawl import automation, monitor, scheduler
from deskrawl.device import Blocked


class TripleControls(TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.folder = Path(self.stack.enter_context(TemporaryDirectory()))
        self.stack.enter_context(patch.object(automation, "ROOT", self.folder))
        self.c = automation.config(self.folder)

    def test_upgrade_defaults_and_both_vs_all(self):
        self.assertFalse(self.c["throne"]["enabled"])
        self.assertEqual(self.c["settings"]["throne_mode"], "observe")
        self.assertFalse(any(self.c["settings"][k] for k in (
            "throne_audit","throne_eggs","throne_collect","throne_forge","throne_skills","throne_skill_allow",
            "throne_skill_daily","throne_skill_once","throne_gold_floor")))
        automation.change(self.c, "start-both")
        self.assertFalse(self.c["throne"]["enabled"])
        automation.change(self.c, "start-throne")
        session = self.c["throne"]["session"]
        for action in ("pause-both", "resume-both", "stop-both"):
            automation.change(self.c, action)
            self.assertTrue(self.c["throne"]["enabled"])
            self.assertFalse(self.c["throne"]["paused"])
            self.assertEqual(self.c["throne"]["session"], session)
        automation.change(self.c, "start-all")
        self.assertTrue(all(self.c[g]["enabled"] for g in automation.GAMES))
        automation.change(self.c, "pause-all")
        automation.change(self.c, "start-all")
        self.assertTrue(all(self.c[g]["paused"] for g in automation.GAMES))
        automation.change(self.c, "resume-all")
        self.assertTrue(all(not self.c[g]["paused"] for g in automation.GAMES))
        automation.change(self.c, "stop-all")
        self.assertFalse(any(self.c[g]["enabled"] for g in automation.GAMES))

    def test_legacy_config_and_settings_roundtrip(self):
        old = {**self.c, "settings":{"tbh_minutes":23, "deskrawl_auto_chests":True}}
        del old["throne"]
        automation.atomic(self.folder/"config.json", old)
        self.assertIs(automation.config(self.folder)["settings"]["throne_forge"], False)
        options = {"throne_minutes":15, "throne_free":20, "throne_mode":"push",
                   "throne_forge":True, "throne_skills":True, "throne_gold_floor":500, "throne_skill_daily":1000,
                   "throne_skill_once":80, "throne_skill_allow":[automation.THRONE_SKILLS[0]]}
        self.assertTrue(automation.save_settings(self.folder, options)["ok"])
        c = automation.config(self.folder)
        self.assertFalse(c["throne"]["enabled"])
        self.assertEqual(c["settings"]["tbh_minutes"], 23)
        self.assertTrue(c["settings"]["deskrawl_auto_chests"])
        self.assertEqual({k:c["settings"][k] for k in options}, options)
        invalid = ({"throne_minutes":0}, {"throne_free":201}, {"throne_mode":"blind"},
                   {"throne_eggs":1}, {"throne_forge":1}, {"throne_gold_floor":-1}, {"throne_skill_once":True},
                   {"throne_skill_daily":"20"}, {"throne_skill_allow":"狂战士/战吼"},
                   {"throne_skill_allow":[{}]}, {"throne_skill_allow":["狂战士/突破"]})
        for bad in invalid:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                automation.save_settings(self.folder, bad)
        self.assertEqual(automation.config(self.folder), c)

    def test_forge_alone_can_dispatch_in_daily_and_push(self):
        with patch.object(scheduler, "ROOT", self.folder):
            stream = scheduler.ThroneStream(Mock())
        for mode in ("observe", "daily", "push"):
            with self.subTest(mode=mode):
                settings = automation.normalized({"throne_mode": mode, "throne_forge": True})
                stream.mode = mode
                stream.options = {key: value for key, value in settings.items() if key.startswith("throne_")}
                self.assertEqual(stream.matches(settings), mode != "observe")
                settings["throne_forge"] = False
                self.assertFalse(stream.matches(settings))
                stream.options["throne_forge"] = False
                self.assertFalse(stream.matches(settings))

    def test_paused_throne_closes_the_device_and_keeps_hold_until_explicit_resume(self):
        with patch.object(scheduler, "ROOT", self.folder):
            stream = scheduler.ThroneStream(Mock())
        automation.change(self.c, "start-throne")
        stream.sign = (self.c["throne"]["session"], None)
        stream.mode = self.c["settings"]["throne_mode"]
        old_device = stream.dev = Mock()
        old_worker = stream.worker = Mock()
        stream.hold = True
        stream.task = (1, 0)

        automation.change(self.c, "pause-throne")
        stream.scan(self.c)
        old_device.close.assert_called_once()
        old_worker.close.assert_called_once()
        self.assertIsNone(stream.dev)
        self.assertIsNone(stream.task)
        self.assertTrue(stream.view(self.c)["hold"])
        stream.scan(self.c)
        self.assertTrue(stream.view(self.c)["hold"])

        automation.change(self.c, "resume-throne")
        new_worker = Mock(state={"hold": False})
        with patch("deskrawl.throne_device.ThroneDevice", return_value=Mock()), patch.object(
                scheduler, "worker_for", return_value=new_worker):
            stream.scan(self.c)
        new_worker.observe.assert_called_once()
        self.assertFalse(stream.view(self.c)["hold"])

    def test_a_cold_start_both_does_not_start_stale_throne(self):
        automation.change(self.c, "start-throne")
        automation.atomic(self.folder/"config.json", self.c)
        with patch.object(automation, "running", side_effect=[False, True]), patch(
                "deskrawl.control.active",return_value=False), patch.object(
                automation.subprocess, "Popen",return_value=Mock(poll=Mock(return_value=None))):
            self.assertTrue(automation.request("start-both")["ok"])
        latest = automation.config(self.folder)
        self.assertTrue(latest["throne"]["paused"])
        self.assertTrue(all(latest[g]["enabled"] and not latest[g]["paused"] for g in automation.DUAL_GAMES))

    def test_previous_scheduler_version_reports_unsupported_control(self):
        automation.atomic(self.folder/"status.json", {"deskrawl":{}, "tbh":{}})
        with patch.object(automation, "running", return_value=True):
            self.assertFalse(automation.request("start-all")["ok"])
            self.assertTrue(automation.request("start-both")["ok"])
        self.assertFalse(automation.config(self.folder)["throne"]["enabled"])

    def test_heartbeat_and_game_frame_are_independent(self):
        self.c["throne"].update(enabled=True, paused=False, session="test")
        now=1800000000
        stamp=lambda t: datetime.fromtimestamp(t).astimezone().isoformat()
        current=dict(level="简单 8-10", phase="观察战场", last_frame_at=stamp(now-600))
        raw=dict(updated_at=stamp(now),throne=current)
        self.assertIn("画面待重新核验",monitor.describe("throne",self.c,raw,True,now,80))
        current.update(last_frame_at=stamp(now), next_kind="核账", next_at=now+200)
        shown=monitor.describe("throne",self.c,raw,True,now,80)
        self.assertNotIn("画面待重新核验",shown)
        self.assertIn("下次核账",shown)
