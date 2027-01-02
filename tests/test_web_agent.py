from concurrent.futures import Future
from contextlib import closing, nullcontext
from email.message import Message
import json
from pathlib import Path
import sqlite3
import ssl
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch
from urllib.request import HTTPSHandler, HTTPRedirectHandler
from uuid import uuid4

from deskrawl import web_agent


_NOW = 1_800_000_000_000
_BEARER = "a" * 64


class _ManualExecutor:
    def __init__(self):
        self.tasks = []

    def submit(self, operation, *args):
        future = Future()
        self.tasks.append((future, operation, args))
        return future

    def complete(self):
        future, operation, args = self.tasks.pop(0)
        future.set_result(operation(*args))


class BridgeTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory())) / "runtime" / "web-console"
        self.directory.mkdir(parents=True)
        self.controls, self.stats = _ManualExecutor(), _ManualExecutor()
        self.agent = web_agent._Agent(self.directory, "company", _BEARER, self.controls, self.stats)
        self.live = {"updatedAt": "now", "scheduler": True, "owner": None,
                     "games": [{"id": "deskrawl", "phase": "最新阶段", "raw": "private"}], "raw": "private"}
        self.steam = {"games": {"deskrawl": True, "tbh": False, "throne": False}, "client": True}
        self.enterContext(patch.object(web_agent, "_now_ms", return_value=_NOW))
        self.enterContext(patch.object(web_agent.web_snapshot, "state", return_value=self.live))
        self.enterContext(patch.object(web_agent.web_steam, "status", return_value=self.steam))
        self.enterContext(patch.object(web_agent.web_controls, "available", return_value=["pause-deskrawl"]))

    def command(self, **overrides):
        return dict({"id": str(uuid4()), "action": "pause-deskrawl", "device": self.agent.device,
                     "boot": self.agent.boot, "issuedAt": _NOW - 500, "expiresAt": _NOW + 2000}, **overrides)

    def test_healthy_updates_merge_new_state_and_only_public_history(self):
        history = {"games": [{"id": "deskrawl", "phase": "旧阶段", "wins": 5, "raw": "private"}],
                   "loot": [{"game": "deskrawl"}], "events": [], "trend": []}
        with patch.object(web_agent.web_snapshot, "snapshot", return_value=history) as refresh:
            with patch.object(web_agent, "_post", return_value={"ok": True, "command": None}) as transmit:
                self.agent.exchange()
                self.stats.complete()
                self.agent.exchange()
        refresh.assert_called_once_with(self.directory.parent)
        route, _, body = transmit.call_args.args
        self.assertEqual(route, "/api/bridge")
        self.assertEqual(set(body), {"device", "boot", "seq", "sentAt", "snapshot"})
        self.assertEqual(body["device"], "company")
        self.assertEqual(body["seq"], 2)
        self.assertEqual(body["sentAt"], _NOW)
        self.assertRegex(body["boot"], r"^[0-9a-f]{32}$")
        self.assertEqual(body["snapshot"]["games"], [{"id": "deskrawl", "phase": "最新阶段", "wins": 5}])
        self.assertEqual(body["snapshot"]["steam"], self.steam)
        self.assertEqual(body["snapshot"]["actions"], ["pause-deskrawl"])
        self.assertNotIn("raw", body["snapshot"])

    def test_commands_are_serialized_durably_and_retry_only_the_ack(self):
        command = self.command()
        during = self.command()
        replies = [{"ok": True, "command": command}, {"ok": True, "command": during},
                   web_agent.BridgeError("offline"), {"ok": True, "command": command}]

        def execution(action):
            with closing(sqlite3.connect(self.directory / "bridge-receipts.sqlite3")) as db:
                ids = db.execute("SELECT id FROM received").fetchall()
            self.assertEqual(ids, [(command["id"],)])
            return {"ok": True, "message": "已请求暂停输入"}

        with patch.object(web_agent, "_post", side_effect=replies) as transmit:
            with patch.object(web_agent.web_controls, "execute", side_effect=execution) as execute:
                self.agent.exchange()
                self.agent.exchange()
                self.assertEqual(len(self.controls.tasks), 1)
                self.controls.complete()
                with self.assertRaises(web_agent.BridgeError):
                    self.agent.exchange()
                self.agent.exchange()
        execute.assert_called_once_with("pause-deskrawl")
        bodies = [call.args[2] for call in transmit.call_args_list]
        self.assertEqual([body["seq"] for body in bodies], [1, 2, 3, 4])
        self.assertEqual(bodies[1]["snapshot"]["actions"], [])
        self.assertEqual(bodies[2]["ack"], {"id": command["id"], "ok": True, "message": "已请求暂停输入"})
        self.assertEqual(bodies[3]["ack"], bodies[2]["ack"])
        self.assertEqual(self.controls.tasks, [])

        # A restarted process keeps the receipt even when the same ID is given its new boot.
        restarted = web_agent._Agent(self.directory, "company", _BEARER, self.controls, self.stats)
        command["boot"] = restarted.boot
        with patch.object(web_agent, "_post", return_value={"ok": True, "command": command}):
            restarted.exchange()
        self.assertEqual(self.controls.tasks, [])

    def test_malformed_or_stale_commands_are_ignored(self):
        for change in (
            dict(boot="invalid"), dict(device="home"), dict(id="a" * 32), dict(action="unlisted"),
            dict(issuedAt=0), dict(issuedAt=_NOW + 3001, expiresAt=_NOW + 4000),
            dict(expiresAt=_NOW), dict(expiresAt=_NOW + 30_000), dict(expiresAt=True),
        ):
            with self.subTest(change=change):
                with patch.object(web_agent, "_post", return_value={"ok": True, "command": self.command(**change)}):
                    self.agent.exchange()
                self.assertEqual(self.controls.tasks, [])
        self.assertFalse((self.directory / "bridge-receipts.sqlite3").exists())

    def test_failure_to_save_receipt_rejects_control(self):
        (self.directory / "bridge-receipts.sqlite3").write_bytes(b"corrupt")
        command = self.command()
        replies = [{"ok": True, "command": command}, {"ok": True, "command": None}]
        with patch.object(web_agent, "_post", side_effect=replies) as transmit:
            with self.assertLogs(web_agent._LOG, "WARNING"):
                self.agent.exchange()
            self.agent.exchange()
        self.assertEqual(self.controls.tasks, [])
        self.assertEqual(transmit.call_args.args[2]["ack"]["id"], command["id"])
        self.assertIs(transmit.call_args.args[2]["ack"]["ok"], False)

    def test_local_stop_before_execution_cancels_a_steam_action(self):
        command = self.command(action="games-exit")
        with patch.object(web_agent, "_post", return_value={"ok": True, "command": command}):
            self.agent.exchange()
        self.assertEqual(len(self.controls.tasks), 1)
        (self.directory / "bridge.stop").touch()
        with patch.object(web_agent.web_controls, "execute") as execute:
            self.controls.complete()
        execute.assert_not_called()
        self.agent._finish_control()
        self.assertIs(self.agent.pending_ack["ok"], False)

    def test_https_request_stays_on_fixed_origin_with_verified_tls(self):
        headers = Message()
        headers["Content-Type"] = "application/json; charset=utf-8"
        response = Mock(status=200, headers=headers)
        response.read.return_value = b'{"ok":true,"command":null}'
        opener = Mock()
        opener.open.return_value = nullcontext(response)
        with patch.object(web_agent, "_opener", return_value=opener):
            self.assertEqual(web_agent._post("/api/bridge", _BEARER, {"seq": 1}), {"ok": True, "command": None})
        request, = opener.open.call_args.args
        self.assertEqual(request.full_url, "https://maa-deskrawl-live.empty8492.chatgpt.site/api/bridge")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(request.get_header("User-agent"), "MaaDeskrawl/1.0")
        self.assertTrue(request.get_header("Authorization") == f"Bearer {_BEARER}")
        self.assertEqual(json.loads(request.data), {"seq": 1})
        self.assertGreater(opener.open.call_args.kwargs["timeout"], 0)

        handlers = web_agent._opener().handlers
        tls, = [handler for handler in handlers if isinstance(handler, HTTPSHandler)]
        redirect, = [handler for handler in handlers if isinstance(handler, HTTPRedirectHandler)]
        self.assertEqual(tls._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(tls._context.check_hostname)
        self.assertIsNone(redirect.redirect_request(request, None, 302, "", headers, "https://other.example/"))

    def test_command_uses_server_clock_without_extending_original_lifetime(self):
        from email.utils import formatdate
        server = _NOW + 38000
        headers = Message()
        headers["Content-Type"] = "application/json"
        headers["Date"] = formatdate(server / 1000, usegmt=True)
        response = Mock(status=200, headers=headers)
        opener = Mock()
        opener.open.side_effect = lambda *a, **kw: nullcontext(response)
        def reply(ttl):
            cmd = self.command(issuedAt=server - 1500, expiresAt=server + ttl)
            response.read.return_value = json.dumps(dict(ok=True, command=cmd)).encode()
            self.agent.exchange()
        with patch.object(web_agent, "_opener", return_value=opener):
            reply(400)
            self.assertFalse(self.controls.tasks)
            reply(20000)
            self.assertEqual(len(self.controls.tasks), 1)
            self.assertLessEqual(self.controls.tasks[0][2][0].expires_at, _NOW + 19000)

    def test_home_pair_saves_only_after_confirmation_and_cannot_change_company(self):
        input_stream = Mock()
        input_stream.isatty.return_value = True
        with patch.object(web_agent, "_exclusive", side_effect=nullcontext):
            with patch.object(web_agent.sys, "stdin", input_stream):
                with patch.object(web_agent, "getpass", return_value="b" * 32):
                    with patch.object(web_agent.web_auth, "ensure"):
                        with patch.object(web_agent, "_bearer", return_value=_BEARER):
                            self._exercise_pair()

    def _exercise_pair(self):
        with patch.object(web_agent, "_post", side_effect=web_agent.BridgeError("rejected")):
            with self.assertRaises(web_agent.BridgeError):
                web_agent._pair(self.directory)
        self.assertIsNone(web_agent._device(self.directory, optional=True))

        def confirm(route, bearer, payload):
            self.assertEqual(route, "/api/enroll")
            self.assertTrue(bearer == _BEARER and payload == {"device": "home", "code": "b" * 32})
            self.assertIsNone(web_agent._device(self.directory, optional=True))
            return {"ok": True}

        with patch.object(web_agent, "_post", side_effect=confirm) as enroll:
            web_agent._pair(self.directory)
            with patch.object(web_agent.web_auth, "generation"):
                web_agent._pair(self.directory)
            enroll.assert_called_once()
        self.assertEqual(web_agent._device(self.directory), "home")
        with self.assertRaises(web_agent.BridgeError):
            web_agent._initialize(self.directory)

        company = self.directory.parent / "company" / "web-console"
        web_agent._initialize(company)
        self.assertEqual(web_agent._device(company), "company")
        with patch.object(web_agent, "_post") as enroll:
            with self.assertRaises(web_agent.BridgeError):
                web_agent._pair(company)
            enroll.assert_not_called()
        self.assertEqual(web_agent._device(company), "company")


if __name__ == "__main__":
    main()
