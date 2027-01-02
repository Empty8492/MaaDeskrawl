"""Exercise the remote controls with a temporary scheduler state and no keyboard."""
from contextlib import closing
from datetime import datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from deskrawl import automation, control, throne_ledger, web_controls


class WebControlsTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(patch.object(automation, "ROOT", self.root))
        self.running = self.enterContext(patch.object(automation, "running", return_value=True))
        self.real_request = automation.request
        self.request = self.enterContext(patch.object(automation, "request", wraps=self.real_request))
        self.launch = self.enterContext(patch.object(automation.subprocess, "Popen"))
        self.launch.return_value.poll.return_value = None
        self.enterContext(patch.object(control, "active", return_value=False))
        self.steam = self.enterContext(patch.object(web_controls, "_steam")).return_value
        self.steam_state()
        self.set_game("deskrawl", enabled=True)
        self.publish()

    def set_game(self, game, *, settled=True, **values):
        config = automation.config(self.root)
        config[game].update(values)
        if config[game]["enabled"] and not config[game]["session"]:
            config[game].update(session="test-" + game, started=time.time() - 90)
        automation.atomic(self.root / "config.json", config)
        if settled:
            self.ack_config()

    def ack_config(self):
        earlier = time.time() - 3
        os.utime(self.root / "config.json", (earlier, earlier))

    def publish(self, *, pid=123, owner=None, age=0, **workers):
        status = {game: {"hold": False, "next_at": None} for game in automation.GAMES}
        for game, fields in workers.items():
            status[game].update(fields)
        updated = datetime.now().astimezone() - timedelta(seconds=age)
        status.update(pid=pid, owner=owner, updated_at=updated.isoformat())
        automation.atomic(self.root / "status.json", status)

    def steam_state(self, *, opened=False, logged_in=False, known=True):
        self.steam.status.return_value = {
            "games": dict.fromkeys(automation.GAMES, opened), "logged_in": logged_in, "known": known,
        }

    def acknowledge_scheduler_requests(self, **worker_state):
        def reply(action, **kwargs):
            result = self.real_request(action, **kwargs)
            if result["ok"]:
                self.ack_config()
                if action == "stop-all":
                    self.running.return_value = False
                    self.publish(pid=None)
                else:
                    self.publish(**worker_state)
            return result

        self.request.side_effect = reply

    def test_whitelist_excludes_items_modes_and_bulk_resume(self):
        for action in ("warehouse-chests-deskrawl", "stop-all", "resume-all", "start-all", "mode-tbh", None):
            with self.subTest(action=action):
                self.assertFalse(web_controls.execute(action)["ok"])
                self.assertNotIn(action, web_controls.available())
        self.request.assert_not_called()

    def test_pause_with_stale_or_unreadable_status_and_offline_scheduler(self):
        self.set_game("tbh", enabled=True)
        self.publish(age=60, owner="deskrawl")
        self.assertIn("pause-deskrawl", web_controls.available())
        self.running.return_value = False
        (self.root / "status.json").write_text("invalid", encoding="utf8")
        self.assertCountEqual(web_controls.available(), ["pause-all", "pause-deskrawl", "pause-tbh"])
        self.assertTrue(web_controls.execute("pause-all")["ok"])
        config = automation.config(self.root)
        self.assertTrue(config["deskrawl"]["paused"])
        self.assertTrue(config["tbh"]["paused"])
        self.assertFalse(web_controls.execute("pause-all")["ok"])
        self.launch.assert_not_called()

    def test_pause_resume_and_stop_one_game_without_changing_other_game(self):
        self.set_game("tbh", enabled=True)
        self.assertFalse(web_controls.execute("stop-deskrawl")["ok"])
        self.assertTrue(web_controls.execute("pause-deskrawl")["ok"])
        self.assertFalse(web_controls.execute("resume-deskrawl")["ok"])
        self.ack_config()
        self.publish(owner="deskrawl")
        self.assertFalse(web_controls.execute("resume-deskrawl")["ok"])
        self.publish()
        self.assertTrue(web_controls.execute("resume-deskrawl")["ok"])
        token = automation.config(self.root)["deskrawl"]["resume_token"]
        self.assertFalse(web_controls.execute("resume-deskrawl")["ok"])
        self.assertEqual(automation.config(self.root)["deskrawl"]["resume_token"], token)
        self.assertTrue(web_controls.execute("pause-deskrawl")["ok"])
        self.ack_config()
        self.publish()
        self.assertTrue(web_controls.execute("stop-deskrawl")["ok"])
        config = automation.config(self.root)
        self.assertFalse(config["deskrawl"]["enabled"])
        self.assertTrue(config["tbh"]["enabled"])
        self.assertFalse(config["tbh"]["paused"])
        self.launch.assert_not_called()

    def test_heartbeat_and_worker_hold_block_non_pause_actions(self):
        self.set_game("deskrawl", paused=True)
        for status in (
            {"age": 60}, {"age": -60}, {"deskrawl": {"hold": True}},
            {"deskrawl": {"next_at": 100}},
        ):
            with self.subTest(status=status):
                self.publish(**status)
                self.assertFalse(web_controls.execute("resume-deskrawl")["ok"])
                self.assertFalse(web_controls.execute("stop-deskrawl")["ok"])
        self.set_game("deskrawl", paused=False)
        self.publish(deskrawl={"hold": True})
        self.assertTrue(web_controls.execute("pause-deskrawl")["ok"])

    def test_pending_deskrawl_intents_block_resume_stop_and_restart(self):
        self.set_game("tbh", enabled=True)
        trip = self.root / "deskrawl" / "rift50.json"
        for intent in (
            {"pending_item": {"operation": "分解"}},
            {"pending_deposit": {"label": "跨仓页"}},
            {"pickup_intent": {"when": 1}},
            {"navigation_intent": {"kind": "进入50"}},
            {"field_burst": {"intent": {"sent": 1}}},
            {"chest_job": {"intent": {"kind": "store_all"}}},
            {"stage": "hold"},
        ):
            with self.subTest(intent=intent):
                automation.atomic(trip, {"stage": "farm", **intent})
                self.set_game("deskrawl", enabled=True, paused=True)
                self.publish()
                self.assertFalse(web_controls.execute("resume-deskrawl")["ok"])
                self.assertFalse(web_controls.execute("stop-deskrawl")["ok"])
                self.set_game("deskrawl", enabled=False, paused=False)
                self.publish()
                self.assertFalse(web_controls.execute("start-deskrawl")["ok"])
        automation.atomic(trip, {"stage": "farm", "chest_job": {"active": False}})
        self.assertTrue(web_controls.execute("start-deskrawl")["ok"])

    def test_tbh_input_and_unfinished_result_are_blocked(self):
        progress = self.root / "tbh" / "progress.json"
        self.set_game("tbh", enabled=True, paused=True)
        self.publish()
        for outstanding in (
            {"pending": {"operation": "腐蚀"}},
            {"fill_sent": True},
            {"stage": "close_result", "result_next_stage": "deposit"},
            {"harvest_outbox": {"loot_key": "result"}},
            {"stage": "hold"},
        ):
            with self.subTest(outstanding=outstanding):
                automation.atomic(progress, {"stage": "idle", **outstanding})
                self.assertFalse(web_controls.execute("resume-tbh")["ok"])
                self.assertFalse(web_controls.execute("stop-tbh")["ok"])
        automation.atomic(progress, {"stage": "idle", "last_receipt": {"operation": "腐蚀"}})
        self.assertTrue(web_controls.execute("resume-tbh")["ok"])

    def test_throne_durable_pending_and_review_survive_pause(self):
        self.set_game("throne", enabled=True, paused=True)
        self.publish(throne={"scans": 10})
        with closing(throne_ledger.Ledger(self.root, "test-throne")) as ledger:
            ident = ledger.begin_action("合成", {"bag_used": 9})
            self.assertFalse(web_controls.execute("resume-throne")["ok"])
            ledger.finish_action(ident, None, outcome="review", detail="待核")
            self.assertFalse(web_controls.execute("resume-throne")["ok"])
            self.assertFalse(web_controls.execute("stop-throne")["ok"])
            self.set_game("throne", enabled=False, paused=False)
            self.publish(throne={"scans": 10})
            self.assertFalse(web_controls.execute("start-throne")["ok"])

    def test_corrupt_config_or_ledger_never_exposes_file_details(self):
        self.set_game("throne", enabled=True, paused=True)
        self.publish()
        ledger = self.root / "throne" / "ledger.sqlite3"
        ledger.parent.mkdir()
        ledger.write_text("marker-secret-file-content", encoding="utf8")
        denied = web_controls.execute("resume-throne")
        self.assertFalse(denied["ok"])
        self.assertNotIn(str(self.root), denied["message"])
        config = self.root / "config.json"
        config.write_text("marker-secret-config-content", encoding="utf8")
        self.assertEqual(web_controls.available(), [])
        denied = web_controls.execute("pause-all")
        self.assertFalse(denied["ok"])
        self.assertNotIn("marker-secret", denied["message"])

    def test_start_only_after_orderly_stop_and_no_other_enabled_game(self):
        self.running.return_value = False
        self.publish(pid=123)
        self.assertFalse(web_controls.execute("start-tbh")["ok"])
        self.set_game("deskrawl", enabled=False)
        self.assertFalse(web_controls.execute("start-tbh")["ok"])
        self.publish(pid=None)
        self.running.side_effect = [False, True]
        self.assertTrue(web_controls.execute("start-tbh")["ok"])
        self.launch.assert_called_once()

    def test_game_exit_checks_recent_logs_after_pausing_and_never_closes_on_ambiguity(self):
        self.steam_state(opened=True, logged_in=True)
        self.set_game("tbh", enabled=True)
        self.acknowledge_scheduler_requests()
        automation.atomic(self.root / "tbh" / "progress.json", {"stage": "idle", "native_log_rows": [{"count": 2}]})
        result = web_controls.execute("games-exit")
        self.assertFalse(result["ok"])
        self.assertIn("操作待核", result["message"])
        self.steam.exit_games.assert_not_called()
        self.assertTrue(automation.config(self.root)["tbh"]["paused"])
        self.assertFalse((self.root / "web-game-handoff.json").exists())

    def test_game_exit_waits_for_input_and_aborts_when_desktop_resumes(self):
        self.steam_state(opened=True, logged_in=True)
        self.acknowledge_scheduler_requests(owner="deskrawl")
        with patch.object(web_controls, "_DRAIN_SECONDS", 0):
            self.assertFalse(web_controls.execute("games-exit")["ok"])
        self.steam.exit_games.assert_not_called()
        self.acknowledge_scheduler_requests()

        def close(*, close_guard):
            self.set_game("deskrawl", paused=False)
            with close_guard():
                self.fail("Must retain the local operator's control")

        self.steam.exit_games.side_effect = close
        self.assertFalse(web_controls.execute("games-exit")["ok"])
        self.assertTrue(automation.config(self.root)["deskrawl"]["enabled"])
        self.assertFalse(automation.config(self.root)["deskrawl"]["paused"])

    def test_unverified_process_probe_must_not_stop_helpers(self):
        self.steam_state(opened=True, logged_in=True)
        self.acknowledge_scheduler_requests()

        def close(*, close_guard):
            with close_guard():
                self.steam_state(known=False)
            return {"ok": False, "message": "退出尚待核实"}

        self.steam.exit_games.side_effect = close
        result = web_controls.execute("games-exit")
        self.assertFalse(result["ok"])
        self.assertTrue(automation.config(self.root)["deskrawl"]["enabled"])
        self.assertFalse((self.root / "web-game-handoff.json").exists())

    def test_closed_games_with_cloud_pending_restore_only_a_verified_previous_active_session(self):
        self.steam_state(opened=True, logged_in=True)
        self.set_game("tbh", enabled=True, paused=True)
        self.set_game("throne", enabled=True)
        before = automation.config(self.root)
        self.acknowledge_scheduler_requests()

        def close(*, close_guard):
            with close_guard():
                self.steam_state(logged_in=True)
            return {"ok": False, "message": "三款游戏已关闭，云存档仍有待核项"}

        self.steam.exit_games.side_effect = close
        ended = web_controls.execute("games-exit")
        self.assertFalse(ended["ok"])
        self.assertIn("云存档仍有待核项", ended["message"])
        self.assertIn("已请求停止助手", ended["message"])
        self.assertFalse(any(automation.config(self.root)[game]["enabled"] for game in automation.GAMES))

        def start(*, start_guard):
            with start_guard():
                self.steam_state(opened=True, logged_in=True)
            return {"ok": False, "message": "王座画面待核实",
                    "verified": {"deskrawl": True, "tbh": True, "throne": False}}

        def spawn(*args, **kwargs):
            self.running.return_value = True
            self.publish()
            return Mock(**{"poll.return_value": None})

        self.steam.start_games.side_effect = start
        self.launch.side_effect = spawn
        started = web_controls.execute("games-start")
        self.assertFalse(started["ok"])
        self.assertIn("已请求恢复 1 个原会话", started["message"])
        config = automation.config(self.root)
        self.assertEqual(config["deskrawl"], before["deskrawl"])
        self.assertFalse(config["tbh"]["enabled"])
        self.assertFalse(config["throne"]["enabled"])
        pending, _ = web_controls._record(self.root / "web-game-handoff.json")
        self.assertEqual(pending["restore"], {"throne": before["throne"]})
        self.assertIn("games-start", web_controls.available())

        self.steam.start_games.side_effect = None
        self.steam.start_games.return_value = {
            "ok": True, "message": "三款游戏已核实", "verified": dict.fromkeys(automation.GAMES, True),
        }
        retried = web_controls.execute("games-start")
        self.assertTrue(retried["ok"], retried["message"])
        self.assertIn("已请求恢复 1 个原会话", retried["message"])
        config = automation.config(self.root)
        self.assertEqual(config["deskrawl"], before["deskrawl"])
        self.assertEqual(config["throne"], before["throne"])
        self.assertFalse(config["tbh"]["enabled"])
        starts = [call.args[0] for call in self.request.call_args_list if call.args[0].startswith("start-")]
        self.assertEqual(starts, ["start-deskrawl", "start-throne"])
        self.assertFalse((self.root / "web-game-handoff.json").exists())
        self.launch.assert_called_once()

    def test_explicit_stop_invalidates_pending_restore_even_if_config_values_match(self):
        old = dict(automation.config(self.root)["deskrawl"])
        self.set_game("deskrawl", enabled=False)
        self.running.return_value = False
        self.publish(pid=None)
        self.steam_state(opened=True, logged_in=True)
        stopped = automation.config(self.root)
        web_controls._save_handoff(self.root, {"deskrawl": old}, stopped["settings"],
                                   web_controls._config_revision(self.root))

        self.assertTrue(self.real_request("stop-deskrawl")["ok"])
        self.assertEqual(automation.config(self.root), stopped)
        self.assertNotIn("games-start", web_controls.available())
        denied = web_controls.execute("games-start")
        self.assertFalse(denied["ok"])
        self.assertIn("本机助手配置已变更", denied["message"])
        self.steam.start_games.assert_not_called()
        self.request.assert_not_called()
        self.assertTrue((self.root / "web-game-handoff.json").is_file())

    def test_game_launch_requires_steam_login_and_never_starts_a_new_helper_without_handoff(self):
        self.set_game("deskrawl", enabled=False)
        self.running.return_value = False
        self.publish(pid=None)
        self.assertFalse(web_controls.execute("games-start")["ok"])
        self.steam.start_games.assert_not_called()
        self.steam_state(logged_in=True)

        def start(*, start_guard):
            with start_guard():
                self.steam_state(opened=True, logged_in=True)
            return {"ok": True, "message": "三款游戏已启动", "verified": dict.fromkeys(automation.GAMES, True)}

        self.steam.start_games.side_effect = start
        self.assertTrue(web_controls.execute("games-start")["ok"])
        self.request.assert_not_called()
        self.launch.assert_not_called()

    def test_game_operation_lock_rejects_a_simultaneous_command(self):
        self.steam_state(opened=True, logged_in=True)
        with web_controls._game_operation():
            result = web_controls.execute("games-exit")
        self.assertFalse(result["ok"])
        self.assertIn("另一端正在处理", result["message"])
        self.steam.status.assert_not_called()
        self.request.assert_not_called()

    def test_session_reuse_requires_a_guard(self):
        self.set_game("deskrawl", enabled=False)
        self.assertFalse(self.real_request("start-deskrawl", keep_session=True)["ok"])
        self.assertFalse(automation.config(self.root)["deskrawl"]["enabled"])


if __name__ == "__main__":
    unittest.main()
