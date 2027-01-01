"""Window-local capture and foreground-only input for AFK Throne's separate Engine panels."""
from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from pathlib import Path
import time
from ctypes import wintypes as wt

import psutil

from .device import (USER, Device, Blocked, Toolkit, Win32Controller, Capture, Input,
                     process_id, _move_to_screen, _wheel_at_cursor)
from .focus import window_class, pointer, manual, system_dialog_open

MAIN = "挂机王座"
PANEL = "AFK Throne"
EXE = "afkthrone.exe"


def _title(hwnd):
    name = ct.create_unicode_buffer(128)
    USER.GetWindowTextW(hwnd, name, len(name))
    return name.value


def _visible(hwnd):
    return USER.IsWindowVisible(hwnd) and not USER.IsIconic(hwnd)


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    title: str
    origin: tuple[int, int]
    size: tuple[int, int]

    def valid(self):
        return (process_id(self.hwnd) == self.pid and _visible(self.hwnd)
                and window_class(self.hwnd) == "Engine" and _title(self.hwnd) == self.title
                and Device.geometry(self) == (self.origin, self.size))


def windows():
    """Do not infer identity from z-order, geometry or the root owner of a pop-up."""
    found = []
    identities = {}
    for win in Toolkit.find_desktop_windows():
        if win.class_name != "Engine" or win.window_name not in (MAIN, PANEL):
            continue
        hwnd = int(win.hwnd)
        pid = process_id(hwnd)
        if not pid:
            continue
        try:
            if pid not in identities:
                proc = psutil.Process(pid)
                identities[pid] = (proc.name().casefold() == EXE and
                                   Path(proc.exe()).name.casefold() == EXE)
            if not identities[pid]:
                continue
            item = Window(hwnd, pid, win.window_name, (0, 0), (0, 0))
            origin, size = Device.geometry(item)
            if min(size) > 32:
                found.append(Window(hwnd, pid, win.window_name, origin, size))
        except (psutil.Error, OSError, Blocked) as exc:
            raise Blocked("王座窗口已变化，等待重新绑定") from exc
    mains = [w for w in found if w.title == MAIN]
    if len(mains) != 1 or len({w.pid for w in found}) != 1 or not mains[0].valid():
        raise Blocked("等待唯一可见的挂机王座战场")
    return mains[0], {w.hwnd: w for w in found if w.title == PANEL and _visible(w.hwnd)}


def throne_handles():
    root, panels = windows()
    return [root.hwnd, *panels]


class _View(Device):
    def __init__(self, info, control):
        self.info = info
        self.guard = None
        self.control = control
        self.game = "AFKThrone"
        self.hwnd, self.pid = info.hwnd, info.pid
        self.origin, self.size = info.origin, info.size
        mode = Input.Seize if control else Input.Null
        self.ctrl = Win32Controller(self.hwnd, Capture.FramePool, mode, mode)
        self.ctrl.set_screenshot_use_raw_size(True)
        if not self.ctrl.post_connection().wait().succeeded:
            raise Blocked("王座窗口连接失败")

    def frame(self):
        if not self.info.valid():
            raise Blocked("王座窗口移动或尺寸变化")
        im = super().frame()
        if not self.info.valid():
            raise Blocked("王座截图期间窗口变化")
        return im


class ThroneDevice:
    game = "AFKThrone"
    KEYS = {"I": 73, "D": 68, "H": 72}

    def __init__(self, *, control=False, guard=None):
        if control and guard is None:
            raise Blocked("王座只能由共享调度器操作")
        self.control = bool(control)
        self.guard = guard
        self.root, _ = windows()
        self.pid = self.root.pid
        self.hwnd = self.root.hwnd
        self.views = {self.hwnd: _View(self.root, self.control)}
        self._last_check = time.monotonic()
        self._panels = {}

    def close(self):
        self.views.clear()
        self._panels.clear()

    def front(self):
        return (USER.GetForegroundWindow() == self.hwnd and process_id(self.hwnd) == self.pid
                and _visible(self.hwnd))

    def refresh(self):
        root, panels = windows()
        if root != self.root:
            raise Blocked("王座战场需要重新绑定")
        for h in list(self.views):
            if h != self.root.hwnd and self.views[h].info != panels.get(h):
                del self.views[h]
        # A manually closed panel is no longer a valid lease target. Never
        # silently redirect an existing lease to a different HWND.
        if not panels and (self.guard is None or self.guard.owner is not self):
            self.hwnd = self.root.hwnd
        self._panels = panels
        self._last_check = time.monotonic()
        return panels

    def frame(self):
        if time.monotonic() - self._last_check > 2:
            self.refresh()
        return self.views[self.root.hwnd].frame()

    def _view(self, hwnd):
        if hwnd == self.root.hwnd:
            return self.views[hwnd]
        info = self._panels.get(hwnd)
        if info is None or not info.valid():
            raise Blocked("无法确认王座面板归属")
        if hwnd not in self.views:
            self.views[hwnd] = _View(info, self.control)
        return self.views[hwnd]

    def panel_frames(self):
        return {h: self._view(h).frame() for h in self.refresh()}

    def _permission(self):
        if not self.control or self.guard is None or self.guard.owner is not self:
            raise Blocked("王座未获得共享键鼠权限")
        self.guard.check(self)
        if USER.GetAsyncKeyState(0x7B) & 0x8000:
            raise KeyboardInterrupt

    def _check(self, hwnd):
        self._permission()
        self.refresh()
        view = self._view(hwnd)
        if self.hwnd != hwnd or not view.info.valid() or not USER.IsWindowEnabled(hwnd):
            raise Blocked("王座前台面板不匹配")
        self._permission()
        return view

    def transition(self, allowed, *, opening=False):
        """No input while Engine is switching windows. Keep all lease checks except its old HWND."""
        guard = self.guard
        if not self.control or guard is None or guard.owner is not self:
            raise Blocked("王座窗口切换未取得调度权限")
        h = USER.GetForegroundWindow()
        if not guard.quiet() or not guard.permitted(self) or system_dialog_open():
            guard.interrupted = True
            raise Blocked("窗口切换时检测到接管或配置变化，已停止操作")
        if h and (process_id(h) != self.pid or h not in allowed):
            # Enumeration and GetForegroundWindow aren't atomic. A window
            # created between the two must pass a *new* enumeration first.
            if (opening and h not in allowed and process_id(h) == self.pid
                    and window_class(h) == "Engine" and _title(h) == PANEL):
                return None
            guard.interrupted = True
            raise Blocked("王座前台已切换至其他窗口，已停止操作")
        return h

    def _sent(self, xy):
        # Don't absorb a simultaneous user move or held button into the new idle baseline.
        self.guard.sent()
        if (manual() or self.guard.xy != xy or not self.guard.quiet()
                or not self.guard.permitted(self)):
            self.guard.interrupted = True
            raise Blocked("输入期间检测到接管，停止王座操作")

    def adopt(self, allowed):
        """Accept only an expected foreground transition following this lease's own action."""
        if not self.control or self.guard is None or self.guard.owner is not self:
            raise Blocked("未获得王座面板权限")
        self.refresh()
        h = USER.GetForegroundWindow()
        if h not in allowed or not self.guard.quiet():
            self.guard.interrupted = True
            raise Blocked("前台变化，已让出王座控制")
        # Creating FramePool takes time. Engine may still move a new window
        # while connecting. Do not confuse layout invalidation with a user.
        info = self.root if h == self.root.hwnd else self._panels.get(h)
        if info is None or not info.valid():
            raise Blocked("王座窗口仍在移动，丢弃本次读数")
        self.hwnd = h
        self._permission()
        return h

    def focus_report(self, info):
        """The statistics window sometimes returns focus to the battlefield on key-up."""
        self._permission()
        if (self.hwnd != self.root.hwnd or info.pid != self.pid or info.title != PANEL
                or self.refresh() != {info.hwnd:info} or not info.valid()
                or not USER.IsWindowEnabled(info.hwnd)):
            raise Blocked("战报窗口变化，放弃前台交接")
        self._permission()
        USER.SetForegroundWindow(info.hwnd)
        # No fallback key, click or forced activation. The caller still has
        # to observe a stable foreground HWND and adopt it before any input.
        time.sleep(.15)
        self.transition({self.hwnd,info.hwnd})

    def key(self, name):
        if name not in self.KEYS:
            raise Blocked("王座快捷键不在许可范围")
        view = self._check(self.root.hwnd)
        if self._panels:
            raise Blocked("王座已有打开的面板，保留现场")
        code = self.KEYS[name]
        pos = self.guard.xy
        if not view.ctrl.post_key_down(code).wait().succeeded:
            raise Blocked("王座快捷键未确认")
        try:
            self._sent(pos)
            time.sleep(.065)
            if not self.guard.quiet():
                self.guard.interrupted = True
        finally:
            if not view.ctrl.post_key_up(code).wait().succeeded:
                self.guard.interrupted = True
                raise Blocked("王座快捷键释放未确认")
            self._sent(pos)

    def click(self, hwnd, xy, verify, *, on_send=None):
        view = self._check(hwnd)
        if not all(0 <= v < n for v, n in zip(xy, view.size)):
            raise Blocked("王座目标点越界")
        point = view.point(xy)
        if not verify(view.frame()):
            raise Blocked("王座按钮或面板已变化")
        self._permission()
        _move_to_screen(point.x, point.y)
        self._sent((point.x,point.y))
        time.sleep(.15)
        self._permission()
        if not view.owns(xy):
            raise Blocked("王座目标点被其他窗口遮挡")
        if not verify(view.frame()):
            raise Blocked("王座悬停后的面板或按钮与原图不符")
        self._permission()
        if on_send is not None:
            on_send()
        checked = self._check(hwnd)
        if (checked is not view or not view.owns(xy) or
                any(abs(v - expected) > 2 for v, expected in zip(pointer(), (point.x, point.y)))):
            raise Blocked("王座目标归属改变，未点击")
        self._permission()
        if not view.ctrl.post_click(*map(int, xy)).wait().succeeded:
            raise Blocked("王座点击结果不明，需核实")
        self._sent((point.x,point.y))

    def scroll_heroes_up(self, hwnd, panels):
        """Reveal the start of the verified skill-page roster without clicking it."""
        view = self._check(hwnd)
        info = view.info
        if self._panels != {hwnd: info} or info.title != PANEL or info.pid != self.pid:
            raise Blocked("无法核实唯一的王座英雄面板")

        def read_roster():
            panel = panels.identify(view.frame())
            above = panel.data.get("roster_above") if panel else None
            if (not panel or panel.kind != "heroes" or panel.page != "skills"
                    or not panel.data.get("hero") or panel.data.get("roster")
                    or type(above) is not int or not 1 <= above <= 4):
                raise Blocked("未核实英雄技能页的上方名单提示")
            return panel

        before = read_roster()
        xy = (round(155 * before.scale), round(350 * before.scale))
        if not all(0 <= v < n for v, n in zip(xy, view.size)):
            raise Blocked("英雄名单滚轮位置越界")
        point = view.point(xy)
        screen = point.x, point.y
        self._permission()
        _move_to_screen(*screen)
        self._sent(screen)
        time.sleep(.15)
        self._permission()
        if not view.owns(xy):
            raise Blocked("英雄名单滚轮位置被其他窗口遮挡")
        current = read_roster()
        if (current.scale != before.scale or current.data.get("hero") != before.data.get("hero")
                or current.data["roster_above"] != before.data["roster_above"]):
            raise Blocked("英雄名单悬停后已变化，保留现场")
        if (self._check(hwnd) is not view or self._panels != {hwnd: info}
                or not view.owns(xy) or pointer() != screen):
            raise Blocked("英雄名单滚轮位置已变化")
        self._permission()
        if not _wheel_at_cursor(4):
            raise Blocked("英雄名单向上滚动未确认")
        self._sent(screen)
