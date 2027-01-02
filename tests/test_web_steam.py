from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from deskrawl import web_steam as steam


class SteamTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / "logs" / "cloud_log.txt"
        self.log.parent.mkdir()
        self.log.touch()
        self.installed = {name: self.root / game.exe for name, game in steam._GAMES.items()}
        self.processes = {name: steam._Process(i, 123.0, exe) for i, (name, exe) in enumerate(self.installed.items(), 10)}
        self.client = steam._Process(2, 5.0, self.root / "steam.exe")
        self.running = {}
        self.logged_in = True
        self.guard_active = False
        self.now = 0
        self.changes = ExitStack()
        self.addCleanup(self.changes.close)
        for name, value in (
            ("_watch", None), ("_WAIT", 2), ("_desktop", self.desktop), ("_SHARED_FILE", self.root / "status.json"),
            ("time", SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)),
        ):
            self.changes.enter_context(patch.object(steam, name, value))
        self.prompt = self.changes.enter_context(patch.object(steam, "_steam_prompt", return_value=False))
        self.window = self.changes.enter_context(patch.object(steam, "_main_window", return_value=7))
        self.launch = self.changes.enter_context(patch.object(steam, "_launch", side_effect=self.spawn))
        self.close = self.changes.enter_context(patch.object(steam, "_post_close", side_effect=self.finish))
        self.real_vision = steam._visually_ready
        self.visual = self.changes.enter_context(patch.object(steam, "_visually_ready", return_value=True))

    def desktop(self):
        return steam._Desktop(self.root, self.installed.copy(), self.running.copy(), set(),
                              self.client, {self.client.pid}, self.logged_in)

    def sleep(self, delay):
        self.assertFalse(self.guard_active)
        self.now += delay

    @contextmanager
    def guard(self):
        self.assertFalse(self.guard_active)
        self.guard_active = True
        try:
            yield
        finally:
            self.guard_active = False

    def spawn(self, root, game):
        self.assertEqual(root, self.root)
        name = steam._BY_APP[game.app]
        self.assertNotIn(name, self.running)
        self.running[name] = self.processes[name]

    def append(self, name, *messages):
        stamp = datetime.now().isoformat(sep=" ", timespec="seconds")
        app = steam._GAMES[name].app
        with self.log.open("a", encoding="utf-8") as out:
            for message in messages:
                out.write(f"[{stamp}] [AppID {app}] {message}\n")

    def finish(self, name, process, window):
        self.assertTrue(self.guard_active)
        self.assertEqual(self.running.pop(name), process)
        self.append(name, "Starting sync (up,AC Exit,)", "Upload complete, result OK")
        return True

    def test_start_checks_login_and_never_launches_when_a_steam_prompt_is_visible(self):
        self.logged_in = False
        self.assertFalse(steam.start_games()["ok"])
        self.logged_in = True
        self.prompt.return_value = True
        result = steam.start_games()
        self.assertFalse(result["ok"])
        self.assertFalse(any(result["verified"].values()))
        self.launch.assert_not_called()

    def test_short_lived_launcher_cannot_replace_logged_in_steam_client(self):
        launcher = steam._Process(45, 8.0, self.client.exe)
        with patch.object(steam, "_steam_root", return_value=self.root), \
             patch.object(steam, "_installed", return_value=self.installed), \
             patch.object(steam, "_registry", side_effect=lambda key, field: self.client.pid if field == "pid" else 1), \
             patch.object(steam.psutil, "process_iter", return_value=[
                 SimpleNamespace(info={"name": "steam.exe"}) for _ in range(2)]):
            for order in ((launcher, self.client), (self.client, launcher)):
                with patch.object(steam, "_identity", side_effect=order):
                    state = steam._desktop()
                    self.assertEqual(state.client, self.client)
                    self.assertTrue(state.logged_in)

    def test_never_queue_next_game_if_steam_has_not_launched_the_first(self):
        self.launch.side_effect = None
        self.assertFalse(steam.start_games(start_guard=self.guard)["ok"])
        self.assertEqual(self.launch.call_count, 1)

    def test_welcome_never_touches_an_existing_game_or_replaced_window(self):
        welcome = steam._Welcome(self.client)
        from unittest.mock import Mock
        guard = Mock()
        proc = self.processes["deskrawl"]
        welcome.advance("deskrawl", proc, 7, self.desktop(), guard)
        welcome.windows["deskrawl"] = (proc, 7)
        welcome.advance("deskrawl", proc, 8, self.desktop(), guard)
        welcome.advance("deskrawl", steam._Process(proc.pid, 777, proc.exe), 7, self.desktop(), guard)
        welcome.sent.add("deskrawl")
        welcome.advance("deskrawl", proc, 7, self.desktop(), guard)
        guard.assert_not_called()

    def test_welcome_needs_a_new_hud_after_sending(self):
        self.visual.side_effect = lambda name: name != "deskrawl"
        with patch.object(steam._Welcome, "advance") as advance:
            result = steam.start_games(start_guard=self.guard)
        self.assertTrue(advance.called)
        self.assertFalse(result["verified"]["deskrawl"])
        self.assertFalse(result["ok"])
        self.assertEqual(self.launch.call_count, 3)

    def test_town_is_ready_only_after_rewards_are_cleared(self):
        import numpy as np
        from deskrawl import device, rift_vision, town, vision, web_title
        frame = np.zeros((*vision.SHAPE, 3), dtype=np.uint8)
        with patch.object(device, "Device") as capture, patch.object(vision, "valid", return_value=False), \
                patch.object(rift_vision, "hud", return_value=False), patch.object(rift_vision, "win", return_value=False), \
                patch.object(town, "roof", return_value=(1382, 940)), patch.object(web_title, "reward_visible") as reward:
            capture.return_value.frame.return_value = frame
            reward.return_value = True
            self.assertFalse(self.real_vision("deskrawl"))
            reward.return_value = False
            self.assertTrue(self.real_vision("deskrawl"))

    def test_start_only_launches_missing_games_and_releases_guard_before_hud_check(self):
        self.running["deskrawl"] = self.processes["deskrawl"]

        def spawn(root, game):
            self.assertTrue(self.guard_active)
            self.spawn(root, game)

        def visual(name):
            self.assertFalse(self.guard_active)
            return name != "throne"

        self.launch.side_effect = spawn
        self.visual.side_effect = visual
        result = steam.start_games(start_guard=self.guard)
        self.assertFalse(result["ok"])
        self.assertTrue(all(result["games"].values()))
        self.assertEqual(result["verified"], {"deskrawl": True, "tbh": True, "throne": False})
        self.assertEqual([call.args[1].app for call in self.launch.call_args_list], [3678970, 5588000])
        self.visual.side_effect = None
        self.assertTrue(steam.start_games(start_guard=self.guard)["ok"])
        self.assertEqual(self.launch.call_count, 2)

    def test_guard_rejection_never_sends_a_close(self):
        self.running.update(self.processes)

        @contextmanager
        def denied():
            raise ValueError("PRIVATE")
            yield

        result = steam.exit_games(close_guard=denied)
        self.assertFalse(result["ok"])
        self.assertNotIn("PRIVATE", result["message"])
        self.close.assert_not_called()
        self.assertTrue(all(steam.status()["games"].values()))

    def test_exit_requires_one_new_successful_exit_batch_for_every_app(self):
        self.running.update(self.processes)
        result = steam.exit_games(close_guard=self.guard)
        self.assertTrue(result["ok"])
        self.assertFalse(any(result["games"].values()))
        self.assertEqual(result["cloud"], dict.fromkeys(steam._GAMES, "synced"))
        self.assertEqual(self.close.call_count, 3)
        self.assertEqual(steam.status()["cloud"], result["cloud"])

    def test_stale_or_launch_sync_does_not_prove_exit_sync(self):
        self.running.update(self.processes)
        self.append("throne", "Starting sync (up,AC Exit,)", "Upload complete, result OK")

        def finish(name, process, window):
            if name == "throne":
                self.running.pop(name)
                self.append(name, "Starting sync (AC Launch,down,)", "Upload complete, result OK")
                return True
            return self.finish(name, process, window)

        self.close.side_effect = finish
        result = steam.exit_games(close_guard=self.guard)
        self.assertFalse(result["ok"])
        self.assertFalse(any(result["games"].values()))
        self.assertEqual(result["cloud"]["throne"], "unknown")
        self.assertEqual(result["cloud"]["deskrawl"], "synced")

    def test_upload_error_is_sanitized_and_does_not_count_as_success(self):
        self.running.update(self.processes)

        def finish(name, process, window):
            if name == "tbh":
                self.running.pop(name)
                self.append(name, "Starting sync (up,AC Exit,)", "Upload complete, result PRIVATE")
                return True
            return self.finish(name, process, window)

        self.close.side_effect = finish
        result = steam.exit_games(close_guard=self.guard)
        self.assertFalse(result["ok"])
        self.assertEqual(result["cloud"]["tbh"], "error")
        self.assertNotIn("PRIVATE", repr(result))

    def test_pending_window_is_not_sent_another_close(self):
        self.running["throne"] = self.processes["throne"]
        self.close.side_effect = None
        self.close.return_value = True
        result = steam.exit_games(close_guard=self.guard)
        self.assertFalse(result["ok"])
        self.assertTrue(result["games"]["throne"])
        self.assertFalse(steam.exit_games(close_guard=self.guard)["ok"])
        self.close.assert_called_once()

    def test_log_tail_rejects_replaced_file_and_ignores_preexisting_fragment(self):
        self.log.write_bytes(b"old fragment")
        tail = steam._Tail(self.log)
        with self.log.open("ab") as out:
            out.write(b" now completed\nnew frag")
        self.assertEqual(tail.read(), [])
        with self.log.open("ab") as out:
            out.write(b"ment\n")
        self.assertEqual(tail.read(), ["new fragment"])
        self.log.rename(self.log.with_suffix(".old"))
        self.log.write_text("replacement\n", encoding="utf-8")
        self.assertFalse(tail.read())
        self.assertTrue(tail.lost)

    def test_shared_receipts_are_display_only_and_do_not_override_running(self):
        self.running.update(self.processes)
        self.assertTrue(steam.exit_games(close_guard=self.guard)["ok"])
        with patch.object(steam, "_watch", None):
            self.assertEqual(steam.status()["cloud"], dict.fromkeys(steam._GAMES, "synced"))
            self.assertFalse(steam.exit_games(close_guard=self.guard)["ok"])
            self.running["throne"] = self.processes["throne"]
            self.assertEqual(steam.status()["cloud"]["throne"], "running")

    def test_a_new_run_invalidates_old_exit_proof(self):
        self.running.update(self.processes)
        self.assertTrue(steam.exit_games(close_guard=self.guard)["ok"])
        self.append("deskrawl", "Starting sync (AC Launch,down,)",
                    "Starting sync (up,AC Exit,)", "Upload complete, result OK")
        self.assertEqual(steam.status()["cloud"]["deskrawl"], "unknown")
