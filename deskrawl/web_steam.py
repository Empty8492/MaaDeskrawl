"""Launch the three installed Steam games and verify their normal exits."""
from __future__ import annotations

from contextlib import nullcontext
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import os
from pathlib import Path
import re
import subprocess
from threading import Lock
import time

import psutil

from .automation import ROOT, atomic, read


@dataclass(frozen=True)
class _Game:
    app: int
    exe: str
    title: str
    window_class: str


_GAMES = {
    "deskrawl": _Game(4623570, "Deskrawl.exe", "Deskrawl", "UnityWndClass"),
    "tbh": _Game(3678970, "TaskBarHero.exe", "TaskBarHero", "UnityWndClass"),
    "throne": _Game(5588000, "AFKThrone.exe", "挂机王座", "Engine"),
}
_BY_APP = {game.app: name for name, game in _GAMES.items()}
_EXES = {game.exe.casefold(): name for name, game in _GAMES.items()}
_STEAM_KEY = r"Software\Valve\Steam"
_CLOUD_LINE = re.compile(
    r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\](?: \[(?!AppID )[^\]\r\n]{1,80}\])* "
    r"\[AppID (\d{1,10})\] ([^\r\n]+)"
)
_START_SYNC = re.compile(r"Starting sync \(([^)]*)\)")
_STEAM_PROMPT = re.compile(r"云|存档|同步|冲突|登录|登入|错误|cloud|sync|conflict|sign[ -]?in|log[ -]?in|error", re.I)
_WINDOW_CALLBACK = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_WAIT = 90
_SHARED_FILE = ROOT / "web-steam.json"
_SHARED_MAX_AGE = 600
_RECEIPT_STATES = {"pending", "synced", "unknown", "error", "unsupported"}
_OPERATION_LOCK = Lock()
_WATCH_LOCK = Lock()
_watch = None


def _registry(subkey, value, *, machine=False):
    import winreg

    root = winreg.HKEY_LOCAL_MACHINE if machine else winreg.HKEY_CURRENT_USER
    try:
        with winreg.OpenKey(root, subkey) as key:
            return winreg.QueryValueEx(key, value)[0]
    except OSError:
        return None


def _steam_root():
    location = _registry(_STEAM_KEY, "SteamPath") or _registry(
        r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath", machine=True
    )
    if isinstance(location, str):
        path = Path(location)
        try:
            if path.is_absolute() and (path / "steam.exe").is_file():
                return path.resolve()
        except OSError:
            pass
    return None


def _vdf(path):
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return ""


def _installed(root):
    libraries = [root]
    for value in re.findall(r'"path"\s+"([^"\r\n]+)"', _vdf(root / "steamapps" / "libraryfolders.vdf")):
        library = Path(value.replace("\\\\", "\\"))
        if re.fullmatch(r"[A-Za-z]:", library.drive) and library.is_absolute() and library not in libraries:
            libraries.append(library)
    executables = {}
    for library in libraries:
        for name, game in _GAMES.items():
            apps = library / "steamapps"
            manifest = _vdf(apps / f"appmanifest_{game.app}.acf")
            if not re.search(rf'"appid"\s+"{game.app}"', manifest):
                continue
            folder = re.search(r'"installdir"\s+"([^"\r\n]+)"', manifest)
            if folder is None or Path(folder[1]).name != folder[1] or folder[1] in (".", ".."):
                continue
            try:
                exe = apps / "common" / folder[1] / game.exe
                if exe.is_file():
                    executables.setdefault(name, set()).add(exe.resolve())
            except OSError:
                continue
    return {name: next(iter(paths)) for name, paths in executables.items() if len(paths) == 1}


@dataclass(frozen=True)
class _Process:
    pid: int
    born: float
    exe: Path


@dataclass
class _Desktop:
    root: Path | None
    installed: dict
    running: dict
    uncertain: set
    client: _Process | None
    steam_pids: set
    logged_in: bool

    def games(self):
        return {name: bool(self.running.get(name)) or name in self.uncertain for name in _GAMES}


def _identity(process):
    return _Process(process.pid, process.create_time(), Path(process.exe()).resolve())


def _desktop():
    root = _steam_root()
    # -applaunch creates a short-lived second steam.exe. It is a messenger,
    # not the logged-in client, regardless of process enumeration order.
    active_pid = _registry(_STEAM_KEY + r"\ActiveProcess", "pid")
    installed = _installed(root) if root is not None else {}
    found = {name: [] for name in _GAMES}
    uncertain = set()
    client = None
    steam_pids = set()
    for process in psutil.process_iter(("name",)):
        executable = (process.info["name"] or "").casefold()
        name = _EXES.get(executable)
        if name is None and (root is None or executable not in ("steam.exe", "steamwebhelper.exe")):
            continue
        try:
            identity = _identity(process)
        except psutil.NoSuchProcess:
            continue
        except (psutil.Error, OSError):
            if name is not None:
                uncertain.add(name)
            continue
        if name is not None:
            if identity.exe == installed.get(name):
                found[name].append(identity)
            else:
                uncertain.add(name)
        elif identity.exe == root / "steam.exe":
            if client is None or identity.pid == active_pid:
                client = identity
            steam_pids.add(identity.pid)
        elif executable == "steamwebhelper.exe" and identity.exe.is_relative_to(root):
            steam_pids.add(identity.pid)
    unique = {name: values[0] for name, values in found.items() if len(values) == 1}
    uncertain.update(name for name, values in found.items() if len(values) > 1)
    active_pid = _registry(_STEAM_KEY + r"\ActiveProcess", "pid")
    active_user = _registry(_STEAM_KEY + r"\ActiveProcess", "ActiveUser")
    logged_in = bool(client and active_pid == client.pid and type(active_user) is int and active_user > 0)
    return _Desktop(root, installed, unique, uncertain, client, steam_pids, logged_in)


@lru_cache(maxsize=1)
def _user32():
    user = ct.WinDLL("user32", use_last_error=True)
    user.EnumWindows.argtypes = (_WINDOW_CALLBACK, wt.LPARAM)
    user.EnumWindows.restype = wt.BOOL
    user.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
    user.GetWindowThreadProcessId.restype = wt.DWORD
    user.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)
    user.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ct.c_int)
    user.IsWindowVisible.argtypes = (wt.HWND,)
    user.GetWindow.argtypes = (wt.HWND, wt.UINT)
    user.GetWindow.restype = wt.HWND
    user.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    user.PostMessageW.restype = wt.BOOL
    return user


def _window(hwnd):
    user = _user32()
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    title = ct.create_unicode_buffer(256)
    category = ct.create_unicode_buffer(128)
    user.GetWindowTextW(hwnd, title, len(title))
    user.GetClassNameW(hwnd, category, len(category))
    return pid.value, title.value, category.value, bool(user.GetWindow(hwnd, 4))


def _windows(pids):
    user = _user32()
    matches = []

    @_WINDOW_CALLBACK
    def visit(hwnd, _):
        if user.IsWindowVisible(hwnd):
            pid = wt.DWORD()
            user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            if pid.value in pids:
                matches.append((hwnd, _window(hwnd)))
        return True

    if not user.EnumWindows(visit, 0):
        raise OSError("无法核对窗口")
    return matches


def _main_window(name, process):
    game = _GAMES[name]
    expected = (process.pid, game.title, game.window_class, False)
    matches = [hwnd for hwnd, info in _windows({process.pid}) if info == expected]
    return matches[0] if len(matches) == 1 else None


def _steam_prompt(desktop):
    if not desktop.steam_pids:
        return False
    return any(
        _STEAM_PROMPT.search(title) or category == "#32770" or (owned and title.casefold() == "steam")
        for _, (_, title, category, owned) in _windows(desktop.steam_pids)
    )


def _post_close(name, process, hwnd):
    try:
        if _identity(psutil.Process(process.pid)) != process or _main_window(name, process) != hwnd:
            return False
        return bool(_user32().PostMessageW(hwnd, 0x0010, 0, 0))  # WM_CLOSE
    except (psutil.Error, OSError):
        return False


def _visually_ready(name):
    from .device import Blocked, Device

    try:
        if name == "throne":
            from .throne_device import ThroneDevice
            from .throne_vision import _has_left_toolbar, _has_toolbar, _normalize_frame

            device = ThroneDevice(control=False)
            try:
                image = _normalize_frame(device.frame())
                return image is not None and (_has_toolbar(image) or _has_left_toolbar(image))
            finally:
                device.close()
        device = Device(control=False, game=_GAMES[name].title)
        frame = device.frame()
        if name == "deskrawl":
            from . import rift_vision, vision, web_title, town

            return not web_title.reward_visible(frame) and (
                vision.valid(frame) or rift_vision.hud(frame) or rift_vision.win(frame)
                or (frame.shape[:2] == vision.SHAPE and town.roof(frame) is not None))
        from . import tbh_vision

        # The combat strip keeps animating underneath the offline reward.
        # Do not hand input to the scheduler through a modal.
        from .web_reward import unobscured
        return tbh_vision.battle(frame) and unobscured(frame)
    except (Blocked, OSError, RuntimeError, ValueError):
        return False


class _Tail:
    """Only complete records appended after the close request are eligible."""
    _LIMIT = 256 * 1024

    def __init__(self, path):
        self.path = path
        self.identity = None
        self.offset = 0
        self.remainder = b""
        self.skip_first = False
        self.lost = False
        try:
            with path.open("rb") as log:
                info = os.fstat(log.fileno())
                self.identity = info.st_dev, info.st_ino
                self.offset = info.st_size
                if self.offset:
                    log.seek(self.offset - 1)
                    self.skip_first = log.read(1) != b"\n"
        except FileNotFoundError:
            pass
        except OSError:
            self.lost = True

    def read(self):
        if self.lost:
            return ()
        try:
            with self.path.open("rb") as log:
                info = os.fstat(log.fileno())
                identity = info.st_dev, info.st_ino
                if self.identity is not None and (identity != self.identity or info.st_size < self.offset):
                    self.lost = True
                    return ()
                self.identity = identity
                log.seek(self.offset)
                data = log.read(self._LIMIT + 1)
                self.offset = log.tell()
        except OSError:
            return ()

        if len(data) > self._LIMIT or len(self.remainder) > self._LIMIT:
            self.lost = True
            return ()
        records = (self.remainder + data).split(b"\n")
        self.remainder = records.pop()
        if self.skip_first and records:
            records.pop(0)
            self.skip_first = False
        return [line.decode("utf-8", errors="replace").rstrip("\r") for line in records]


@dataclass
class _Attempt:
    process: _Process
    after: datetime
    result: str = "pending"
    exit_upload: bool = False
    invalidated: bool = False

    def invalidate(self):
        self.result, self.exit_upload, self.invalidated = "unknown", False, True

    def accept(self, message):
        if start := _START_SYNC.fullmatch(message):
            flags = set(start[1].split(","))
            self.exit_upload = {"up", "AC Exit"} <= flags
            if self.exit_upload:
                self.result = "pending"
        elif self.exit_upload and message.startswith("Upload complete, result "):
            self.result = "synced" if message == "Upload complete, result OK" else "error"
            self.exit_upload = False
        elif message in ("App does not support Steam Cloud", "Steam Cloud is not supported by this app"):
            self.result, self.exit_upload = "unsupported", False
        elif self.exit_upload and message in ("Cloud sync failed", "Upload failed", "Cloud sync conflict"):
            self.result, self.exit_upload = "error", False


class _Watch:
    def __init__(self, desktop):
        self.client = desktop.client
        self.tail = _Tail(desktop.root / "logs" / "cloud_log.txt")
        self.attempts = {}
        self.expires = time.monotonic() + _WAIT

    def poll(self, desktop):
        for name, attempt in self.attempts.items():
            if (desktop.client != self.client or name in desktop.uncertain
                    or (name in desktop.running and desktop.running[name] != attempt.process)):
                attempt.invalidate()
        if self.attempts:
            for line in self.tail.read():
                parsed = _CLOUD_LINE.fullmatch(line)
                if parsed is None or (name := _BY_APP.get(int(parsed[2]))) not in self.attempts:
                    continue
                attempt = self.attempts[name]
                if attempt.invalidated:
                    continue
                try:
                    when = datetime.fromisoformat(parsed[1])
                except ValueError:
                    continue
                if when < attempt.after:
                    continue
                start = _START_SYNC.fullmatch(parsed[3])
                if start is not None and "AC Launch" in start[1].split(","):
                    attempt.invalidate()
                elif time.monotonic() <= self.expires:
                    attempt.accept(parsed[3])
        if self.tail.lost or time.monotonic() >= self.expires:
            for attempt in self.attempts.values():
                if attempt.result == "pending":
                    attempt.result = "unknown"
        return {name: attempt.result for name, attempt in self.attempts.items()}


def _shared_cloud():
    current = datetime.now().timestamp()
    saved = read(_SHARED_FILE)
    result = {}
    for name in _GAMES:
        row = saved.get(name)
        if not isinstance(row, dict):
            continue
        state, at = row.get("state"), row.get("at")
        if not isinstance(state, str) or state not in _RECEIPT_STATES or type(at) not in (int, float):
            continue
        max_age = _WAIT if state == "pending" else _SHARED_MAX_AGE
        if 0 < at <= current and current - at < max_age:
            result[name] = {"state": state, "at": at}
    return result


def _share(states):
    saved = _shared_cloud()
    now = datetime.now().timestamp()
    for name, state in states.items():
        if name in _GAMES and state in _RECEIPT_STATES:
            saved[name] = {"state": state, "at": now}
    try:
        atomic(_SHARED_FILE, saved)
    except OSError:
        # The in-process confirmation still uses the actual log and process state.
        pass


def _forget(name):
    with _WATCH_LOCK:
        if _watch is not None:
            _watch.attempts.pop(name, None)
    _share({name: "unknown"})


def _report(desktop, *, shared=True):
    games = desktop.games()
    cloud = {name: row["state"] for name, row in _shared_cloud().items()} if shared else {}
    with _WATCH_LOCK:
        if _watch is not None:
            cloud.update(_watch.poll(desktop))
    return {
        "games": games, "known": True, "client": desktop.client is not None, "logged_in": desktop.logged_in,
        "installed": {name: name in desktop.installed for name in _GAMES},
        "cloud": {name: "running" if games[name] else cloud.get(name, "unknown") for name in _GAMES},
    }


def status():
    """Read Steam and game state. No path, account identifier or log text is returned."""
    try:
        return _report(_desktop())
    except (OSError, psutil.Error):
        return dict(known=False, client=False, logged_in=False, games=dict.fromkeys(_GAMES, True),
                    installed=dict.fromkeys(_GAMES, False), cloud=dict.fromkeys(_GAMES, "unknown"),
                    note="暂时无法核对 Steam 和游戏状态")


def _result(ok, message, desktop, verified=None):
    result = dict(ok=ok, message=message, **_report(desktop))
    if verified is not None:
        result["verified"] = verified
    return result


def _launch(root, game):
    subprocess.Popen(
        [str(root / "steam.exe"), "-applaunch", str(game.app)], cwd=root,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


class _Welcome:
    """One input lease for just the processes spawned by this launch."""
    def __init__(self, client):
        self.client = client
        self.windows = {}
        self.sent = set()
        self.lease = None

    def advance(self, name, process, hwnd, desktop, start_guard):
        if (name not in ("deskrawl", "tbh") or name in self.sent
                or self.windows.get(name) != (process, hwnd)):
            return

        def permitted():
            state = _desktop()
            return (state.logged_in and state.client == self.client and not state.uncertain
                    and state.running.get(name) == process and _main_window(name, process) == hwnd
                    and not _steam_prompt(state))

        with start_guard() as settings:
            if not settings:
                return
            from . import farm, focus, web_reward, web_title
            from .device import Device, Blocked
            if self.lease is None:
                self.lease = focus.Lease()
            lease = self.lease
            lease.permitted = lambda dev: permitted()
            lease.release_allowed = permitted
            settings = dict(settings, idle_seconds=max(50, settings["idle_seconds"]))
            if lease.idle_for() < settings["idle_seconds"] or not permitted():
                return
            handles = tuple(_main_window(k, p) for k, p in desktop.running.items())
            with farm.lock():
                if name == "deskrawl":
                    frame = Device(game="Deskrawl", control=False).frame()
                    reward = web_title.reward_visible(frame)
                    stage = name if reward else "selected-role"
                    if stage in self.sent:
                        return
                    entry = web_title.DeskrawlTitleEntry(process.pid, hwnd)
                    if entry.try_enter(settings, permitted=permitted, game_handles=handles,
                                       lease=lease, reward=reward) != "waiting":
                        self.sent.add(stage)
                    return
                try:
                    device = Device(game="TaskBarHero", control=True, guard=lease)
                    if (device.pid, device.hwnd) != (process.pid, hwnd):
                        return
                    if web_reward.reward_close_point(device.frame()) is None:
                        return
                    lease.begin(handles, settings)
                    lease.take(device)
                    web_reward.close_offline_reward(device, on_send=lambda: self.sent.add(name))
                except Blocked:
                    # A send may have happened. Only an unobscured HUD permits restart.
                    pass
                finally:
                    lease.finish()


def start_games(*, start_guard=nullcontext):
    """Start missing games through Steam, then require their visual HUDs before resuming."""
    if not _OPERATION_LOCK.acquire(blocking=False):
        return dict(ok=False, message="已有 Steam 游戏操作正在进行", verified=dict.fromkeys(_GAMES, False))
    verified = dict.fromkeys(_GAMES, False)
    try:
        desktop = _desktop()
        if not desktop.logged_in:
            return _result(False, "未核实 Steam 已登录，请到电脑端检查", desktop, verified)
        if desktop.uncertain or set(desktop.installed) != set(_GAMES):
            return _result(False, "游戏安装或进程状态待核，请到电脑端检查", desktop, verified)
        if _steam_prompt(desktop) or "error" in _report(desktop)["cloud"].values():
            return _result(False, "请到电脑端处理 Steam 登录或云存档提示", desktop, verified)

        # Allow for the global idle interval, Steam, and the game-specific login screens.
        deadline = time.monotonic() + 2 * _WAIT
        expected_client = desktop.client
        welcome = _Welcome(expected_client)
        for name, game in _GAMES.items():
            desktop = _desktop()
            if not desktop.logged_in or desktop.client != expected_client or _steam_prompt(desktop):
                return _result(False, "Steam 会话有变化，请到电脑端检查", desktop, verified)
            if name in desktop.uncertain or name not in desktop.installed:
                return _result(False, "游戏安装或进程状态待核，请到电脑端检查", desktop, verified)
            if name not in desktop.running:
                launched = False
                with start_guard():
                    desktop = _desktop()
                    if (not desktop.logged_in or desktop.client != expected_client or name in desktop.uncertain
                            or name not in desktop.installed or _steam_prompt(desktop)):
                        return _result(False, "启动前核验未通过，请到电脑端检查", desktop, verified)
                    if name not in desktop.running:
                        _forget(name)
                        _launch(desktop.root, game)
                        launched = True
                # Do not queue the next title while Steam is still processing
                # this launch. A prompt or missing process requires inspection.
                while True:
                    desktop = _desktop()
                    if not desktop.logged_in or desktop.client != expected_client or _steam_prompt(desktop):
                        return _result(False, "请到电脑端处理 Steam 登录或云存档提示", desktop, verified)
                    if name in desktop.uncertain or time.monotonic() >= deadline:
                        return _result(False, "游戏启动仍待核实，请到电脑端检查", desktop, verified)
                    if name in desktop.running and (hwnd := _main_window(name, desktop.running[name])):
                        if launched:
                            welcome.windows[name] = (desktop.running[name], hwnd)
                        break
                    time.sleep(0.5)

        confirmed = {}
        while True:
            desktop = _desktop()
            if not desktop.logged_in or desktop.client != expected_client or _steam_prompt(desktop):
                return _result(False, "请到电脑端处理 Steam 登录或云存档提示",
                               desktop, dict.fromkeys(_GAMES, False))
            for name in _GAMES:
                process = desktop.running.get(name)
                if process is None or name in desktop.uncertain:
                    confirmed.pop(name, None)
                elif confirmed.get(name) != process and (hwnd := _main_window(name, process)):
                    if _visually_ready(name):
                        confirmed[name] = process
                    elif time.monotonic() < deadline:
                        welcome.advance(name, process, hwnd, desktop, start_guard)
            verified = {name: confirmed.get(name) is not None and confirmed[name] == desktop.running.get(name)
                        for name in _GAMES}
            if all(verified.values()):
                if _steam_prompt(desktop):
                    return _result(False, "请到电脑端处理 Steam 提示", desktop, dict.fromkeys(_GAMES, False))
                return _result(True, "三款游戏均已识别到游戏画面", desktop, verified)
            if time.monotonic() >= deadline:
                return _result(False, "部分游戏画面仍未核实，请到电脑端检查", desktop, verified)
            time.sleep(1)
    except (OSError, psutil.Error, RuntimeError, ValueError):
        return dict(ok=False, message="Steam 启动未完成，请到电脑端检查", verified=verified)
    finally:
        _OPERATION_LOCK.release()


def exit_games(*, close_guard=nullcontext):
    """Post each verified main window a single close request and wait for fresh receipts."""
    global _watch
    if not _OPERATION_LOCK.acquire(blocking=False):
        return dict(ok=False, message="已有 Steam 游戏操作正在进行")
    try:
        desktop = _desktop()
        if desktop.uncertain:
            return _result(False, "有游戏进程待核，请到电脑端检查", desktop)
        if not desktop.running:
            synced = all(value == "synced" for value in _report(desktop, shared=False)["cloud"].values())
            return _result(synced, "三款游戏已关闭且云存档已同步" if synced else "游戏已关闭，本次没有新的退出同步回执", desktop)
        if desktop.client is None or _steam_prompt(desktop):
            return _result(False, "请到电脑端检查 Steam 会话或处理 Steam 提示", desktop)

        targets = {name: _main_window(name, process) for name, process in desktop.running.items()}
        if not all(targets.values()):
            return _result(False, "游戏主窗口待核，请到电脑端检查", desktop)

        with _WATCH_LOCK:
            duplicate = _watch is not None and any(
                name in _watch.attempts and _watch.attempts[name].process == process
                for name, process in desktop.running.items()
            )
        if duplicate:
            return _result(False, "已有关闭请求待核，请到电脑端检查", desktop)
        watch = _Watch(desktop)
        try:
            with close_guard():
                if _steam_prompt(desktop):
                    return _result(False, "请到电脑端处理 Steam 提示", desktop)
                for name, hwnd in targets.items():
                    process = desktop.running[name]
                    after = datetime.now().replace(microsecond=0)
                    if _post_close(name, process, hwnd):
                        watch.attempts[name] = _Attempt(process, after)
        finally:
            if watch.attempts:
                with _WATCH_LOCK:
                    _watch = watch
                _share(dict.fromkeys(watch.attempts, "pending"))

        if not watch.attempts:
            return _result(False, "游戏窗口已变化，请到电脑端检查", _desktop())

        while True:
            desktop = _desktop()
            current = _report(desktop, shared=False)
            closed = {name: current["cloud"][name] for name in watch.attempts if not current["games"][name]}
            if all(value == "synced" for value in current["cloud"].values()):
                _share(closed)
                return dict(ok=True, message="三款游戏已关闭，Steam 云存档均已核实同步", **current)
            if _steam_prompt(desktop):
                _share(closed)
                return dict(ok=False, message="请到电脑端处理 Steam 提示，云存档仍有待核项", **current)
            finishing = any(desktop.games()[name] or current["cloud"][name] == "pending"
                            for name in watch.attempts)
            if not finishing or time.monotonic() >= watch.expires:
                _share(closed)
                message = ("部分游戏仍在运行，请到电脑端检查" if any(current["games"].values())
                           else "游戏已关闭，Steam 云存档仍有待核项")
                return dict(ok=False, message=message, **current)
            time.sleep(1)
    except (OSError, psutil.Error, RuntimeError, ValueError):
        return dict(ok=False, message="关闭前核验或退出未完成，请到电脑端检查")
    finally:
        _OPERATION_LOCK.release()
