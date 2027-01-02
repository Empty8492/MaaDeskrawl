"""Guard dashboard actions with scheduler state and the existing visual receipts."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime
from functools import cached_property
import json
import msvcrt
import os
from pathlib import Path
import sqlite3
import time

from . import automation, throne_ledger

_ACTIONS = ("pause-all", *(
    f"{verb}-{game}" for game in automation.GAMES
    for verb in ("start", "pause", "resume", "stop")
))
_SUCCESS = {
    "start": "已请求启动助手",
    "pause": "已请求暂停输入",
    "resume": "已请求重新核验并继续",
    "stop": "已请求停止助手，游戏继续运行",
}
_UNREADABLE = "运行状态暂时无法核验，请在电脑端检查"
_UNSETTLED = "当前有操作待核，请在电脑端确认现场"
_UNCONFIRMED = "未能确认请求是否生效，请查看最新状态"
_DRAINING = "请等待调度器确认并交还键鼠"
_GAMES_START, _GAMES_EXIT = "games-start", "games-exit"
_GAME_ACTIONS = (_GAMES_START, _GAMES_EXIT)
_HANDOFF = "web-game-handoff.json"
_DRAIN_SECONDS = 12
_READ_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, sqlite3.Error)


class _Rejected(ValueError):
    pass


class _Waiting(_Rejected):
    pass


def _record(path: Path) -> tuple[dict | None, int]:
    """Read one complete record and its version from the same file handle."""
    try:
        with path.open(encoding="utf-8") as source:
            record = json.load(source)
            written = os.fstat(source.fileno()).st_mtime_ns
    except FileNotFoundError:
        return None, 0
    if not isinstance(record, dict):
        raise ValueError(_UNREADABLE)
    return record, written


def _config_revision(folder: Path) -> list[int]:
    stat = (folder / "config.json").stat()
    return [stat.st_dev, stat.st_ino, stat.st_mtime_ns]


def _deskrawl_unsettled(folder: Path) -> bool:
    route, _ = _record(folder / "route.json")
    active_mode = (route or {}).get("session_mode")
    if active_mode is not None and active_mode not in automation.MODES["deskrawl"]:
        raise ValueError(_UNREADABLE)
    for mode in automation.MODES["deskrawl"]:
        trip, _ = _record(folder / (mode + ".json"))
        if trip is None:
            if mode == active_mode:
                raise ValueError(_UNREADABLE)
            continue
        job = trip.get("chest_job") or {}
        if not isinstance(job, dict) or not isinstance(trip.get("stage"), str):
            raise ValueError(_UNREADABLE)
        if any(trip.get(name) for name in (
            "pending_item", "pending_deposit", "pickup_intent", "navigation_intent",
            "gate_recheck", "chest_check", "field_burst", "stash_plan"
        )) or any(job.get(name) for name in ("active", "intent", "pending_boxes")):
            return True
        if trip["stage"] in ("hold", "reconcile", "verify_manual", "recover_gray"):
            return True
        if active_mode in (None, mode) and trip["stage"] not in ("farm", "full", "wait_end"):
            return True
    return False


def _unsettled(folder: Path, game: str, *, observed: bool, logs=False) -> bool:
    location = folder / game
    if game == "deskrawl":
        if observed:
            (location / "route.json").stat()
        return _deskrawl_unsettled(location)
    if game == "tbh":
        progress, _ = _record(location / "progress.json")
        if progress is None and not observed:
            return False
        if progress is None or not isinstance(progress.get("stage"), str):
            raise ValueError(_UNREADABLE)
        pending = ("pending", "fill_sent", "result_next_stage", "harvest_outbox", "cube_continuous_switch")
        if logs:
            pending += ("review_cards", "native_log_rows")
        return progress["stage"] not in ("idle", "scan") or any(progress.get(name) for name in pending)
    file = location / "ledger.sqlite3"
    try:
        file.stat()
    except FileNotFoundError:
        if observed:
            raise
        return False
    with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=.15)) as db:
        db.row_factory = sqlite3.Row
        return throne_ledger._pending(db) is not None


class _Controls:
    def __init__(self, settings: dict, live: bool, folder: Path):
        self.settings = settings
        self.live = live
        self.folder = folder

    def entry(self, game: str) -> dict:
        entry = self.settings[game]
        if not isinstance(entry, dict) or any(type(entry.get(key)) is not bool for key in ("enabled", "paused")):
            raise ValueError(_UNREADABLE)
        return entry

    @cached_property
    def status(self) -> tuple[dict | None, int]:
        return _record(self.folder / "status.json")

    def entries(self) -> dict:
        return {game: self.entry(game) for game in automation.GAMES}

    def settled_status(self) -> dict | None:
        config_written = (self.folder / "config.json").stat().st_mtime_ns
        status, written = self.status
        if self.live:
            if status is None:
                raise ValueError(_UNREADABLE)
            age = time.time() - datetime.fromisoformat(status["updated_at"]).timestamp()
            if type(status.get("pid")) is not int or status["pid"] <= 0:
                raise ValueError(_UNREADABLE)
            # Status normally publishes every 0.8 seconds. Allow a full cycle
            # after the configuration change before trusting a released owner.
            if not -3 <= age <= 12 or written - config_written < 1_000_000_000:
                raise _Waiting(_DRAINING)
        else:
            if any(entry["enabled"] for entry in self.entries().values()):
                raise _Rejected("调度器未连接，请在电脑端检查")
            if status is None:
                if any(entry.get("session") for entry in self.entries().values()):
                    raise _Rejected(_UNREADABLE)
                return None
            if status["pid"] is not None or status["owner"] is not None:
                raise _Rejected("调度器未确认停止，请在电脑端检查")
        if status["owner"] not in (None, *automation.GAMES):
            raise ValueError(_UNREADABLE)
        return status

    @staticmethod
    def worker(status: dict | None, game: str) -> dict:
        if status is None:
            return {}
        worker = status[game]
        if not isinstance(worker, dict) or type(worker.get("hold")) is not bool:
            raise ValueError(_UNREADABLE)
        if worker["hold"]:
            raise _Rejected(_UNSETTLED)
        if worker.get("next_at") is not None:
            raise _Waiting(_DRAINING)
        return worker

    def quiescent_worker(self, verb: str, game: str) -> dict:
        if verb != "start" and not self.live:
            raise _Rejected("调度器未连接，请在电脑端检查")
        if verb == "start" and self.live and not any(e["enabled"] for e in self.entries().values()):
            raise _Waiting("请等待调度器完成停止")
        status = self.settled_status()
        if status is not None and status["owner"] == game:
            raise _Waiting(_DRAINING)
        return self.worker(status, game)

    def group_drained(self) -> None:
        entries = self.entries()
        if any(entry["enabled"] and not entry["paused"] for entry in entries.values()):
            raise _Rejected("请先暂停正在运行的助手")
        status = self.settled_status()
        if status is not None and status["owner"] is not None:
            raise _Waiting(_DRAINING)
        for game, entry in entries.items():
            worker = self.worker(status, game)
            if entry.get("chest_request") or _unsettled(self.folder, game, observed=bool(worker.get("scans")), logs=True):
                raise _Rejected(_UNSETTLED)
        try:
            with os.scandir(self.folder / "events-pending") as records:
                if any(record.name.endswith(".json") for record in records):
                    raise _Rejected("还有日志等待入账，请在电脑端确认")
        except FileNotFoundError:
            pass

    def check(self, action: str) -> None:
        verb, game = action.split("-", 1)
        if verb == "pause":
            games = automation.GAMES if game == "all" else (game,)
            entries = [self.entry(name) for name in games]
            if not any(entry["enabled"] and not entry["paused"] for entry in entries):
                raise _Rejected("当前没有需要暂停的助手")
            return

        entry = self.entry(game)
        if verb == "start" and (entry["enabled"] or entry["paused"]):
            raise _Rejected("当前助手已启用，请查看运行状态")
        if verb in ("resume", "stop") and not (entry["enabled"] and entry["paused"]):
            raise _Rejected("请先暂停该助手")
        worker = self.quiescent_worker(verb, game)
        if entry.get("chest_request") or _unsettled(self.folder, game, observed=bool(worker.get("scans"))):
            raise _Rejected(_UNSETTLED)


def _reply(ok: bool, message: str) -> dict:
    return {"ok": ok, "message": message}


def _request(action, check, *, keep_session=False) -> dict:
    rejection = None

    def guard(settings, live):
        nonlocal rejection
        try:
            check(_Controls(settings, live, automation.ROOT))
        except _Rejected as error:
            rejection = str(error)
            raise
        except _READ_ERRORS:
            rejection = _UNREADABLE
            raise ValueError(rejection) from None

    try:
        result = automation.request(action, guard=guard, keep_session=keep_session)
    except _READ_ERRORS:
        result = {}
    if result.get("ok") is True:
        return _reply(True, _SUCCESS[action.split("-", 1)[0]])
    return _reply(False, rejection or _UNCONFIRMED)


def _steam():
    from . import web_steam
    return web_steam


def _steam_games(status: dict, key="games") -> dict:
    if key == "games" and status.get("known") is not True:
        raise _Rejected("游戏窗口状态暂时无法核验，请在电脑端检查")
    games = status[key]
    if not isinstance(games, dict) or any(type(games.get(game)) is not bool for game in automation.GAMES):
        raise ValueError(_UNREADABLE)
    return {name: games[name] for name in automation.GAMES}


@contextmanager
def _locked_controls():
    folder = automation.ROOT
    with automation.locked(folder):
        yield _Controls(automation.config(folder), automation.running(folder), folder)


@contextmanager
def _game_operation():
    folder = automation.ROOT
    folder.mkdir(exist_ok=True, parents=True)
    with (folder / "web-game-control.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise _Rejected("另一端正在处理 Steam 游戏，请等待结果") from None
        yield


def _check_exit(controls, expected):
    if controls.entries() != expected:
        raise _Rejected("助手状态已在电脑端变更，已中止退出流程")
    controls.group_drained()


def _wait_quiet(check, deadline):
    while True:
        try:
            with _locked_controls() as controls:
                check(controls)
            return
        except _Waiting:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.2)


def _exit_games(steam) -> dict:
    if not any(_steam_games(steam.status()).values()):
        return _reply(False, "三款游戏当前均已关闭")
    before = {}

    def prepare(controls):
        before.update({game: dict(entry) for game, entry in controls.entries().items()})

    pause = _request("pause-all", prepare)
    if not pause["ok"]:
        return pause
    expected = {game: dict(entry, paused=True) if entry["enabled"] else entry for game, entry in before.items()}
    try:
        _wait_quiet(lambda controls: _check_exit(controls, expected), time.monotonic() + _DRAIN_SECONDS)
    except _Rejected as error:
        return _reply(False, str(error) + "。已请求暂停助手，游戏退出未提交")
    except _READ_ERRORS:
        return _reply(False, _UNREADABLE + "。已请求暂停助手，游戏退出未提交")
    rejected = None
    confirmed = False

    @contextmanager
    def close_guard():
        nonlocal rejected, confirmed
        try:
            with _locked_controls() as controls:
                _check_exit(controls, expected)
                yield
                confirmed = True
        except _Rejected as error:
            rejected = str(error)
            raise

    ended = steam.exit_games(close_guard=close_guard)
    if rejected:
        return _reply(False, rejected)
    if any(_steam_games(steam.status()).values()):
        return _reply(False, ended["message"] + "。已请求暂停助手输入")

    restore = {game: entry for game, entry in before.items()
               if confirmed and entry["enabled"] and not entry["paused"]}
    stopped_settings = None

    def stop_guard(controls):
        nonlocal stopped_settings
        _check_exit(controls, expected)
        stopped_settings = automation.change(
            {**controls.settings, **{game: dict(entry) for game, entry in controls.entries().items()}},
            "stop-all", controls.live,
        )

    stopped = _request("stop-all", stop_guard)
    status = stopped["message"] if not stopped["ok"] else "已请求停止助手"
    if stopped["ok"]:
        revision = _config_revision(automation.ROOT)
        with _locked_controls() as controls:
            if revision != _config_revision(controls.folder) or controls.settings != stopped_settings:
                return _reply(False, ended["message"] + "。助手已在本机变更，原会话需要本机核对")
            _save_handoff(controls.folder, restore, controls.settings["settings"], revision)
    return _reply(ended["ok"] is True and stopped["ok"], ended["message"] + "。" + status)


def _save_handoff(folder, restore, settings, revision):
    path = folder / _HANDOFF
    if restore:
        automation.atomic(path, dict(restore=restore, settings=settings, revision=revision))
    else:
        path.unlink(missing_ok=True)


def _handoff(folder: Path) -> dict | None:
    handoff, _ = _record(folder / _HANDOFF)
    if handoff is None:
        return None
    restore = handoff.get("restore")
    if not isinstance(restore, dict) or not restore or set(restore) - set(automation.GAMES):
        raise ValueError(_UNREADABLE)
    if handoff.get("revision") != _config_revision(folder):
        raise _Rejected("本机助手配置已变更，原会话需要本机核对")
    if any(not isinstance(entry, dict) or entry.get("enabled") is not True or entry.get("paused") is not False
           for entry in restore.values()):
        raise ValueError(_UNREADABLE)
    return handoff


def _restore_assistants(steam, verified: dict, handoff: dict) -> tuple[int, int]:
    restore = dict(handoff["restore"])
    expected_count = len(restore)
    revision = handoff["revision"]
    restarted = 0
    deadline = time.monotonic() + _DRAIN_SECONDS
    # Deskrawl may update its configured route on independent visual proof.
    for game in ("tbh", "throne", "deskrawl"):
        if game not in restore or not verified[game]:
            continue
        action = "start-" + game
        after_start = None

        def guard(controls):
            nonlocal after_start
            expected = dict(restore[game], enabled=False, paused=False)
            if (controls.settings["settings"] != handoff["settings"]
                    or _config_revision(controls.folder) != revision
                    or controls.entry(game) != expected):
                raise _Rejected("本机助手配置已变更，请核对后启动")
            controls.check(action)
            after_start = dict(controls.settings, **{game: dict(expected, enabled=True)})

        try:
            _wait_quiet(guard, deadline)
            current = steam.status()
            if current.get("logged_in") is not True or not _steam_games(current)[game]:
                continue
        except _READ_ERRORS:
            continue
        if _request(action, guard, keep_session=True)["ok"]:
            restarted += 1
            restore.pop(game)
            next_revision = _config_revision(automation.ROOT)
            with _locked_controls() as controls:
                if next_revision != _config_revision(controls.folder) or controls.settings != after_start:
                    _save_handoff(controls.folder, restore, handoff["settings"], revision)
                    break
                revision = next_revision
                _save_handoff(controls.folder, restore, handoff["settings"], revision)
    return restarted, expected_count


def _start_games(steam) -> dict:
    status = steam.status()
    if status.get("logged_in") is not True:
        return _reply(False, "未确认 Steam 已登录，请在电脑端检查")
    verify_only = all(_steam_games(status).values())
    if verify_only:
        if _handoff(automation.ROOT) is None:
            return _reply(False, "三款游戏当前均已开启")
    else:
        _wait_quiet(lambda controls: controls.group_drained(), time.monotonic() + _DRAIN_SECONDS)

    @contextmanager
    def start_guard():
        if verify_only:
            raise _Rejected("有游戏已退出，请重新核对后启动")
        with _locked_controls() as controls:
            controls.group_drained()
            # A paused scheduler still owns the input mutex. In that case
            # launch and observe only, never create a second input owner.
            yield None if controls.live else controls.settings["settings"]

    started = steam.start_games(start_guard=start_guard)
    try:
        verified = _steam_games(started, "verified")
        handoff = _handoff(automation.ROOT)
        if handoff is not None:
            restarted, expected = _restore_assistants(steam, verified, handoff)
            if expected:
                return _reply(started["ok"] is True and restarted == expected,
                              f"{started['message']}。已请求恢复 {restarted} 个原会话，{expected - restarted} 个需要本机核对")
    except _READ_ERRORS:
        return _reply(False, started["message"] + "。原助手会话需要本机核对")
    return _reply(started["ok"] is True, started["message"])


def pending_restore() -> bool:
    """The desktop may re-check active games without reissuing -applaunch."""
    try:
        return _handoff(automation.ROOT) is not None
    except _READ_ERRORS:
        return False


def available() -> list[str]:
    """Return currently permitted actions. Dispatch always validates them again."""
    folder = automation.ROOT
    try:
        controls = _Controls(automation.config(folder), automation.running(folder), folder)
    except _READ_ERRORS:
        return []
    result = []
    for action in _ACTIONS:
        try:
            controls.check(action)
        except _READ_ERRORS:
            continue
        result.append(action)
    try:
        status = _steam().status()
        games = _steam_games(status)
        if any(games.values()):
            result.append(_GAMES_EXIT)
        if status.get("logged_in") is True and not all(games.values()):
            controls.group_drained()
            result.append(_GAMES_START)
        elif status.get("logged_in") is True and _handoff(folder) is not None:
            result.append(_GAMES_START)
    except _READ_ERRORS + (ImportError,):
        pass
    return result


def supports(action: str) -> bool:
    """Identify recognised commands before accepting a remote request."""
    return isinstance(action, str) and action in (*_ACTIONS, *_GAME_ACTIONS)


def execute(action: str) -> dict:
    """Submit one whitelisted action through the shared scheduler controller."""
    if not supports(action):
        return _reply(False, "网页控制不支持该操作")
    if action in _ACTIONS:
        return _request(action, lambda controls: controls.check(action))
    try:
        with _game_operation():
            steam = _steam()
            return _exit_games(steam) if action == _GAMES_EXIT else _start_games(steam)
    except _Rejected as error:
        return _reply(False, str(error))
    except _READ_ERRORS + (ImportError,):
        return _reply(False, _UNCONFIRMED)
