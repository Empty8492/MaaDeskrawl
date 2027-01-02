"""Outbound connection from this desktop to the MaaDeskrawl web console."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from functools import lru_cache
from getpass import getpass
import hashlib
from http.client import HTTPException
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
import sys
import time
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener

from . import automation, web_auth, web_controls, web_snapshot, web_steam


SITE = "https://maa-deskrawl-live.empty8492.chatgpt.site"
_BRIDGE = "/api/bridge"
_ENROLL = "/api/enroll"
_CONSOLE = automation.BASE / "runtime" / "web-console"
_DEVICE_FILE = "bridge-device.json"
_STOP_FILE = "bridge.stop"
_MUTEX = r"Global\MaaDeskrawl.WebAgent.Client.v1"
_DEVICES = ("company", "home")
_HTTP_TIMEOUT = 4.0
_MAX_UPLOAD = 128 * 1024
_MAX_REPLY = 16 * 1024
_TICK_SECONDS = 4.5
_STATS_SECONDS = 25.0
_COMMAND_AGE_MS = 30_000
_CLOCK_SKEW_MS = 3_000
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_STATS = (
    "wins", "pickups", "items", "pending", "gold", "goldKnownRuns",
    "marketValueFen", "marketPricedItems", "collectedItems", "collectionPending",
)
_STATE = ("id", "enabled", "paused", "hold", "phase", "detail", "level", "used", "capacity", "nextAt", "lastAt", "extra")
_LOG = logging.getLogger(__name__)


class BridgeError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@lru_cache(maxsize=1)
def _opener():
    return build_opener(_NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))


def _post(route: str, bearer: str, payload: dict) -> dict:
    if route not in (_BRIDGE, _ENROLL):
        raise BridgeError("网页接口无效")
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(data) > _MAX_UPLOAD:
        raise BridgeError("同步快照超出大小限制")
    request = Request(
        SITE + route, data=data, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {bearer}",
                 "User-Agent": "MaaDeskrawl/1.0"},
    )
    started = time.monotonic()
    try:
        with _opener().open(request, timeout=_HTTP_TIMEOUT) as reply:
            if reply.status != 200 or reply.headers.get_content_type() != "application/json":
                raise BridgeError("网页返回的响应无效")
            raw = reply.read(_MAX_REPLY + 1)
            stamp = reply.headers.get("Date")
    except HTTPError as error:
        error.close()
        raise BridgeError("网页拒绝或未能处理本机请求") from None
    except (HTTPException, OSError):
        raise BridgeError("暂时无法连接网页") from None
    if len(raw) > _MAX_REPLY:
        raise BridgeError("网页返回的响应过大")
    try:
        result = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise BridgeError("网页返回的响应无效") from None
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise BridgeError("网页未确认本机请求")
    # The HTTPS server and a Windows desktop can differ by tens of seconds.
    # Use this response's Date only for the command it carried. Charge the
    # entire round trip and Date's full one-second precision against its TTL.
    if route == _BRIDGE and result.get("command") is not None:
        try:
            remote = int(parsedate_to_datetime(stamp).timestamp() * 1000)
        except (TypeError, ValueError, OverflowError, OSError):
            raise BridgeError("无法核对网页指令时间") from None
        elapsed = int((time.monotonic() - started) * 1000)
        if abs(remote - _now_ms()) > 61000 or elapsed > _HTTP_TIMEOUT * 1000:
            raise BridgeError("网页指令时间偏差过大")
        result["_checkedAt"] = remote + elapsed + 1000
    return result


def _bearer(directory: Path) -> str:
    code = web_auth.reveal(directory)
    return hashlib.sha256(("bridge-v1:" + code).encode("ascii")).hexdigest()


@contextmanager
def _exclusive():
    if sys.platform != "win32":
        raise BridgeError("电脑端同步需要 Windows")
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, True, _MUTEX)
    existing = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    if not handle:
        raise BridgeError("无法获取本电脑的同步进程锁")
    try:
        if existing:
            raise BridgeError("本电脑的网页同步端已在运行")
        yield
    finally:
        if not existing:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def _device(directory: Path, *, optional: bool = False) -> str | None:
    try:
        with (directory / _DEVICE_FILE).open("rb") as file:
            raw = file.read(129)
    except FileNotFoundError:
        if optional:
            return None
        raise BridgeError("本机尚未绑定设备。公司电脑请运行 init，家里电脑请运行 pair") from None
    try:
        if len(raw) > 128:
            raise ValueError
        config = json.loads(raw)
    except (ValueError, RecursionError):
        raise BridgeError("本机设备配置损坏") from None
    if not isinstance(config, dict) or set(config) != {"device"} or config["device"] not in _DEVICES:
        raise BridgeError("本机设备配置损坏")
    return config["device"]


def _initialize(directory: Path) -> None:
    with _exclusive():
        device = _device(directory, optional=True)
        if device == "home":
            raise BridgeError("本电脑已绑定为家里设备")
        if device == "company":
            web_auth.generation(directory)
        else:
            web_auth.ensure(directory)
            automation.atomic(directory / _DEVICE_FILE, {"device": "company"})


def _pair(directory: Path) -> None:
    with _exclusive():
        device = _device(directory, optional=True)
        if device == "company":
            raise BridgeError("本电脑已绑定为公司设备")
        if device == "home":
            web_auth.generation(directory)
            return
        if sys.stdin is None or not sys.stdin.isatty():
            raise BridgeError("请在本机终端输入网页生成的配对码")
        code = getpass("网页配对码：").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{32}", code):
            raise BridgeError("请输入完整的 32 位网页配对码")
        web_auth.ensure(directory)
        _post(_ENROLL, _bearer(directory), {"device": "home", "code": code})
        automation.atomic(directory / _DEVICE_FILE, {"device": "home"})


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


@dataclass(frozen=True)
class _Command:
    id: str
    action: str
    expires_at: int


def _command(raw, boot: str, device: str, now: int) -> _Command | None:
    if not isinstance(raw, dict) or raw.get("boot") != boot or raw.get("device") != device:
        return None
    identity, action = raw.get("id"), raw.get("action")
    issued, expires = raw.get("issuedAt"), raw.get("expiresAt")
    if not isinstance(identity, str) or not _UUID.fullmatch(identity):
        return None
    if not web_controls.supports(action):
        return None
    if type(issued) is not int or type(expires) is not int:
        return None
    if not (0 < expires - issued <= _COMMAND_AGE_MS and now < expires and issued <= now + _CLOCK_SKEW_MS):
        return None
    return _Command(identity, action, expires)


def _reserve(directory: Path, identity: str) -> bool:
    with closing(sqlite3.connect(directory / "bridge-receipts.sqlite3", timeout=0.5)) as db, db:
        db.execute("PRAGMA synchronous = FULL")
        db.execute("CREATE TABLE IF NOT EXISTS received (id TEXT PRIMARY KEY NOT NULL)")
        return db.execute("INSERT OR IGNORE INTO received VALUES (?)", (identity,)).rowcount == 1


def _ack(command: _Command, ok: bool, message: str) -> dict:
    return {"id": command.id, "ok": ok, "message": message}


def _execute(command: _Command, stop: Path) -> dict:
    if stop.exists():
        return _ack(command, False, "本机已请求退出网页同步")
    if _now_ms() >= command.expires_at:
        return _ack(command, False, "指令已过期")
    result = web_controls.execute(command.action)
    message = result.get("message")
    if not isinstance(message, str) or not 0 < len(message) <= 160 or not message.isprintable():
        message = "请在电脑端核对操作状态"
    return _ack(command, result.get("ok") is True, message)


class _Agent:
    def __init__(self, directory, device, bearer, controls, stats):
        self.directory = directory
        self.runtime = directory.parent
        self.device = device
        self.bearer = bearer
        self.controls = controls
        self.stats = stats
        self.boot = secrets.token_hex(16)
        self.seq = 0
        self.job = None
        self.pending_ack = None
        self.history_job = None
        self.history = {}
        self.next_history = 0.0

    def _finish_control(self):
        if self.job is None or not self.job[1].done():
            return
        command, task = self.job
        try:
            self.pending_ack = task.result()
        except Exception:
            self.pending_ack = _ack(command, False, "未能确认操作结果，请在电脑端核对")
            _LOG.warning("有一条操作回执需要在电脑端核对")
        self.job = None

    def _refresh_history(self):
        now = time.monotonic()
        if self.history_job is not None:
            if not self.history_job.done():
                return
            try:
                self.history = self.history_job.result()
            except Exception:
                _LOG.warning("最近收益暂时无法读取")
            self.history_job = None
            self.next_history = now + _STATS_SECONDS
        if now >= self.next_history:
            self.history_job = self.stats.submit(web_snapshot.snapshot, self.runtime)

    def _snapshot(self, controls_enabled: bool):
        current = web_snapshot.state(self.runtime)
        history = {row["id"]: row for row in self.history.get("games", ())}
        games = []
        for status in current["games"]:
            stats = history.get(status["id"], {})
            game = {key: stats[key] for key in _STATS if key in stats}
            game.update({key: status[key] for key in _STATE if key in status})
            games.append(game)
        return {
            "updatedAt": current["updatedAt"], "scheduler": current["scheduler"], "owner": current["owner"],
            "games": games, "loot": self.history.get("loot", []), "events": self.history.get("events", []),
            "trend": self.history.get("trend", []), "steam": web_steam.status(),
            "actions": web_controls.available() if controls_enabled and self.job is None else [],
        }

    def exchange(self, *, accept_commands: bool = True):
        self._finish_control()
        if accept_commands:
            self._refresh_history()
        snapshot = self._snapshot(accept_commands)
        self.seq += 1
        payload = dict(device=self.device, boot=self.boot, seq=self.seq, sentAt=_now_ms(), snapshot=snapshot)
        if self.pending_ack is not None:
            payload["ack"] = self.pending_ack
        reply = _post(_BRIDGE, self.bearer, payload)
        if "command" not in reply:
            raise BridgeError("网页返回的同步响应不完整")
        self.pending_ack = None
        stop = self.directory / _STOP_FILE
        if not accept_commands or self.job is not None or stop.exists():
            return
        local_now = _now_ms()
        checked_at = reply.get("_checkedAt", local_now)
        command = _command(reply["command"], self.boot, self.device, checked_at)
        if command is None:
            return
        command = _Command(command.id, command.action, local_now + (command.expires_at - checked_at))
        try:
            reserved = _reserve(self.directory, command.id)
        except sqlite3.Error:
            self.pending_ack = _ack(command, False, "本机无法安全记录这条指令")
            _LOG.warning("指令未执行，无法保存本机回执")
            return
        if reserved:
            self.job = command, self.controls.submit(_execute, command, stop)

    def drain(self):
        if self.job is not None:
            try:
                self.job[1].result()
            except Exception:
                pass  # The finished task is reported on the final exchange.
            self._finish_control()
        if self.pending_ack is not None:
            try:
                self.exchange(accept_commands=False)
            except (BridgeError, OSError, ValueError, KeyError):
                _LOG.info("退出前未能确认网页收到最后的操作回执")


def _wait_for_stop(path: Path, delay: float) -> None:
    until = time.monotonic() + delay
    while not path.exists() and (remaining := until - time.monotonic()) > 0:
        time.sleep(min(remaining, 0.5))


def _run(directory: Path):
    with _exclusive():
        device = _device(directory)
        stop = directory / _STOP_FILE
        stop.unlink(missing_ok=True)
        bearer = _bearer(directory)
        log = RotatingFileHandler(directory / "bridge.log", maxBytes=128 * 1024, backupCount=1, encoding="utf-8")
        log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        _LOG.addHandler(log)
        _LOG.setLevel(logging.INFO)
        _LOG.propagate = False
        try:
            with ThreadPoolExecutor(max_workers=1) as controls, ThreadPoolExecutor(max_workers=1) as stats:
                agent = _Agent(directory, device, bearer, controls, stats)
                _LOG.info("已启动网页同步")
                failures = 0
                try:
                    while not stop.exists():
                        started = time.monotonic()
                        try:
                            agent.exchange()
                        except (BridgeError, OSError, ValueError, KeyError):
                            if failures == 0:
                                _LOG.warning("网页同步暂时失败，稍后重连")
                            failures = min(5, failures + 1)
                            interval = min(60.0, _TICK_SECONDS * 2**(failures - 1))
                        else:
                            if failures:
                                _LOG.info("已恢复网页同步")
                            failures = 0
                            interval = _TICK_SECONDS
                        _wait_for_stop(stop, interval - (time.monotonic() - started))
                finally:
                    agent.drain()
                    _LOG.info("网页同步已退出")
        finally:
            _LOG.removeHandler(log)
            log.close()


def _notice(message, stream=None):
    if stream is not None:
        print(message, file=stream)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MaaDeskrawl 网页电脑端")
    parser.add_argument("command", choices=("init", "pair", "show", "run", "stop"))
    parser.add_argument("--device", choices=_DEVICES)
    args = parser.parse_args(argv)
    if args.device is not None and args.device != {"init": "company", "pair": "home"}.get(args.command):
        parser.error("init 用于公司设备，pair 用于家里设备")

    try:
        if args.command == "init":
            _initialize(_CONSOLE)
            _notice("本机已绑定为公司设备", sys.stdout)
        elif args.command == "pair":
            _pair(_CONSOLE)
            _notice("本机已绑定为家里设备，可以运行 run", sys.stdout)
        elif args.command == "show":
            if sys.stdout is None or not sys.stdout.isatty():
                raise BridgeError("请在本机终端查看配对码")
            print(web_auth.reveal(_CONSOLE))
        elif args.command == "stop":
            (_CONSOLE / _STOP_FILE).touch()
            _notice("已请求退出网页同步", sys.stdout)
        else:
            _run(_CONSOLE)
    except (BridgeError, web_auth.CredentialError) as error:
        _notice(str(error), sys.stderr)
        return 1
    except OSError:
        _notice("无法访问网页同步的本机文件", sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
