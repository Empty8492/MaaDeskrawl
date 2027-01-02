"""A single real foreground lease shared by the two visual workers."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import time

from . import tbh_vision
from .device import Blocked, USER, LastInput, _move_to_screen, idle_seconds, process_id

USER.FindWindowExW.argtypes = (wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
USER.FindWindowExW.restype = wt.HWND
USER.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
USER.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
USER.IsIconic.argtypes = (wt.HWND,)
USER.IsWindowVisible.argtypes = (wt.HWND,)
USER.IsWindowEnabled.argtypes = (wt.HWND,)
USER.SetForegroundWindow.argtypes = (wt.HWND,)
USER.SwitchToThisWindow.argtypes = (wt.HWND, wt.BOOL)
USER.SwitchToThisWindow.restype = None
USER.BringWindowToTop.argtypes = (wt.HWND,)
USER.BringWindowToTop.restype = wt.BOOL
_dwm_attribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
_dwm_attribute.argtypes = (wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
DWMWA_CLOAKED = 14
SYSTEM_DIALOG_WAIT = '等待人工处理 Windows 系统对话框 · 关闭后自动继续'
UNITY_GAMES = ('Deskrawl', 'TaskBarHero')
DIALOG_CLASSES = ('#32770', 'Shell_SystemDialog')


class FocusUnavailable(Blocked):
    """No action was dispatched. Recheck the idle policy before a later retry."""


def input_stamp():
    entry = LastInput(ctypes.sizeof(LastInput), 0)
    if not USER.GetLastInputInfo(ctypes.byref(entry)):
        raise Blocked("无法核实输入空闲")
    return entry.dwTime


def pointer():
    p = wt.POINT()
    if not USER.GetCursorPos(ctypes.byref(p)):
        raise Blocked("无法核实鼠标位置")
    return p.x,p.y


def manual():
    return any(USER.GetAsyncKeyState(k) & 0x8000 for k in (1,2,4,5,6,16,17,18,91,92))


def window_class(hwnd):
    name = ctypes.create_unicode_buffer(256)
    return name.value if USER.GetClassNameW(hwnd, name, len(name)) else ''


def game_window(dev):
    if (dev.control is not True or window_class(dev.hwnd) != 'UnityWndClass'
            or not USER.IsWindowEnabled(dev.hwnd)):
        return False
    title = ctypes.create_unicode_buffer(256)
    return bool(USER.GetWindowTextW(dev.hwnd, title, len(title)) and title.value == dev.game)


def system_dialog_open():
    # A shell dialog can keep covering the games after another HWND gains focus.
    previous = None
    while True:
        hwnd = USER.FindWindowExW(None, previous, 'Shell_SystemDialog', None)
        if not hwnd:
            return False
        if hwnd == previous:
            return True
        if USER.IsWindowVisible(hwnd) and not USER.IsIconic(hwnd):
            cloaked = wt.DWORD()
            result = _dwm_attribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if result != 0 or not cloaked.value:
                return True
        previous = hwnd


def available(hwnd, pid):
    return bool(pid and process_id(hwnd) == pid and USER.IsWindowVisible(hwnd)
                and not USER.IsIconic(hwnd))


class Lease:
    """Idle is required at the start of a batch, not after our own synthetic inputs."""
    def __init__(self, permitted=lambda dev:True, release_allowed=lambda:True):
        self.permitted = permitted
        self.release_allowed = release_allowed
        self.owner = None
        self.interrupted = False
        self.start_hwnd = None
        self.last = None
        self.credit = None
        self.denied_dialog = None

    def idle_for(self):
        # Win32 counts the helper's own scrolls, moves and key presses too.
        # Only carry over verified idle time while the desktop, cursor and
        # exact last-input timestamp still match the successful release.
        elapsed=idle_seconds()
        if self.credit:
            tick,pos,hwnd,start=self.credit
            if (input_stamp()==tick and pointer()==pos and
                    USER.GetForegroundWindow()==hwnd and not manual()):
                elapsed=max(elapsed,time.monotonic()-start)
            else:
                self.credit=None
        return elapsed

    def sent(self):
        self.last = input_stamp()
        self.xy = pointer()

    def begin(self, handles, settings):
        self.owner = None
        self.interrupted = False
        self.start_hwnd = None
        if system_dialog_open():
            raise FocusUnavailable(SYSTEM_DIALOG_WAIT)
        self.sent()
        h = USER.GetForegroundWindow()
        elapsed=self.idle_for()
        if not h or manual() or elapsed < settings['idle_seconds']:
            raise Blocked('等待电脑空闲')
        if settings['focus']=='games' and h not in handles:
            raise Blocked('仅游戏间切换 · 等待游戏前台')
        self.idle_origin=time.monotonic()-elapsed
        self.credit=None
        self.start_hwnd = h
        self.start_pid = process_id(h)
        self.start_xy = self.xy
        self.restore = settings['restore']

    def quiet(self):
        return not self.interrupted and not manual() and self.last == input_stamp() and self.xy == pointer()

    def check(self,dev):
        if system_dialog_open():
            self.interrupted = True
            raise Blocked(SYSTEM_DIALOG_WAIT)
        if self.owner is not dev or not dev.front() or not self.quiet():
            self.interrupted=True
            raise Blocked('已让出键鼠 · 手动操作或前台变化')
        if not self.permitted(dev):
            self.interrupted = True
            raise Blocked('暂停、停止或配置已变更')

    def _check_switch(self, dev, previous, previous_pid, *, require_target=True):
        if not self.permitted(dev):
            self.interrupted=True
            raise Blocked('暂停、停止或配置已变更')
        # The scheduler consumes F12's key transition for the emergency stop.
        if (getattr(dev, 'game', None) in UNITY_GAMES
                and any(USER.GetAsyncKeyState(key) & 0x8000 for key in range(1, 255) if key != 0x7B)):
            self.interrupted = True
            raise Blocked('检测到人工输入，取消前台恢复')
        target_available = not require_target or available(dev.hwnd, dev.pid)
        if system_dialog_open():
            self.interrupted = True
            raise FocusUnavailable(SYSTEM_DIALOG_WAIT)
        front = USER.GetForegroundWindow()
        if (not self.start_hwnd or not self.quiet() or front not in (previous, dev.hwnd)
                or (front == previous and process_id(previous) != previous_pid)):
            self.interrupted=True
            raise Blocked('前台或用户输入变化，取消切换')
        if not target_available:
            raise Blocked('目标游戏不可用')

    def _recovery_ready(self, dev, source, target, expected_front):
        previous, previous_pid, previous_class = source
        if (not previous_class or previous_class in DIALOG_CLASSES
                or process_id(previous) != previous_pid or window_class(previous) != previous_class
                or (dev.hwnd, dev.pid, dev.game) != target or not game_window(dev)):
            return False
        self._check_switch(dev, previous, previous_pid)
        return USER.GetForegroundWindow() == expected_front

    def _restore_probe_cursor(self, dev, source, target, original, landing):
        if self.interrupted or self.xy != landing or original == landing:
            return
        previous, previous_pid, previous_class = source
        try:
            front = USER.GetForegroundWindow()
            if front == previous:
                if window_class(previous) != previous_class:
                    return
            elif (front != target[0] or (dev.hwnd, dev.pid, dev.game) != target
                    or not game_window(dev)):
                return
            self._check_switch(dev, previous, previous_pid, require_target=front != previous)
            if USER.GetForegroundWindow() != front:
                return
            if USER.SetCursorPos(*original) and input_stamp() == self.last and pointer() == original:
                self.xy = original
            else:
                self.interrupted = True
        except Blocked:
            self.interrupted = True

    def _retry_tbh_focus(self, dev, source, target, reason):
        previous = source[0]
        if not self._recovery_ready(dev, source, target, previous):
            return
        # The active worker owns both take() and the FramePool capture.
        try:
            frame = dev.frame()
        except Blocked as error:
            raise FocusUnavailable(reason) from error
        height, width = frame.shape[:2]
        region = (0, max(0, height - 230), width, height)
        matches = {point for name in ('panels-expand', 'panels-collapse')
                   if (point := tbh_vision.locate(frame, name, region, .97)) is not None}
        if len(matches) != 1:
            return
        point, = matches
        self._focus_at_visible_point(dev, source, target, reason, point)

    def _focus_at_visible_point(self, dev, source, target, reason, point):
        previous = source[0]
        geometry = dev.origin, dev.size
        if not all(0 <= i < limit for i, limit in zip(point, dev.size)):
            return
        screen = dev.point(point)
        landing = screen.x, screen.y
        if dev.geometry() != geometry or not self._recovery_ready(dev, source, target, previous):
            return
        original = self.xy
        try:
            _move_to_screen(*landing)
        except Blocked as error:
            raise FocusUnavailable(reason) from error
        confirmed = False
        try:
            self.sent()
            if self.xy != landing:
                self.interrupted = True
                raise Blocked('鼠标位置变化，取消前台恢复')
            time.sleep(.4)
            if dev.geometry() != geometry:
                raise FocusUnavailable(reason)
            if not dev.front() and self._recovery_ready(dev, source, target, previous):
                USER.SetForegroundWindow(dev.hwnd)
                time.sleep(.3)
            if (not self._recovery_ready(dev, source, target, dev.hwnd)
                    or dev.geometry() != geometry or not dev.owns(point)):
                raise FocusUnavailable(reason)
            confirmed = True
        finally:
            if not confirmed:
                self._restore_probe_cursor(dev, source, target, original, landing)

    def take(self,dev, *, title_point=None):
        if not self.start_hwnd:
            raise Blocked('未取得键鼠使用权')
        previous = self.owner.hwnd if self.owner else self.start_hwnd
        previous_pid = self.owner.pid if self.owner else self.start_pid
        if USER.GetForegroundWindow() != previous:
            self.interrupted = True
            raise Blocked('前台发生变化，取消切换')
        self._check_switch(dev, previous, previous_pid)
        game = getattr(dev, 'game', None)
        target = dev.hwnd, dev.pid, game
        cls = window_class(previous)
        source = previous, previous_pid, cls
        if game in UNITY_GAMES and not game_window(dev):
            raise FocusUnavailable('无法核实目标 Unity 游戏窗口')
        if not dev.front():
            if cls == 'Shell_SystemDialog':
                self.interrupted = True
                raise FocusUnavailable(SYSTEM_DIALOG_WAIT)
            dialog = cls == '#32770'
            token = (previous, previous_pid, cls, dev.hwnd, dev.pid)
            reason = (f'前台对话框 {cls} 仍占用前台 · 关闭或切回游戏后自动重试'
                      if dialog else '系统未授予游戏前台 · 保留任务，稍后重试')
            if (dialog and self.denied_dialog and self.denied_dialog[0] == token
                    and time.monotonic() < self.denied_dialog[1]):
                raise FocusUnavailable(reason)
            self._check_switch(dev, previous, previous_pid)
            USER.SetForegroundWindow(dev.hwnd)
            time.sleep(.3)
            self._check_switch(dev, previous, previous_pid)
            if not dev.front() and not dialog:
                USER.SwitchToThisWindow(dev.hwnd, False)
                time.sleep(.35)
                self._check_switch(dev, previous, previous_pid)
                if not dev.front() and game == 'TaskBarHero':
                    self._retry_tbh_focus(dev, source, target, reason)
                elif not dev.front() and game == 'Deskrawl' and title_point is not None:
                    # A transparent Unity launcher can ignore foreground requests
                    # until its verified, opaque Start button is under the pointer.
                    self._focus_at_visible_point(dev, source, target, reason, title_point)
            if not dev.front():
                if dialog:
                    self.denied_dialog = (token, time.monotonic() + 120)
                raise FocusUnavailable(reason)
        if game == 'Deskrawl' and cls not in DIALOG_CLASSES:
            # Unity can have the foreground HWND while still underneath another app.
            if (not self._recovery_ready(dev, source, target, dev.hwnd)
                    or not USER.BringWindowToTop(dev.hwnd)):
                raise FocusUnavailable('无法核实游戏窗口已移到前面 · 稍后重试')
            self._check_switch(dev, previous, previous_pid)
        if game in UNITY_GAMES and ((dev.hwnd, dev.pid, dev.game) != target or not game_window(dev)):
            raise FocusUnavailable('无法核实目标 Unity 游戏窗口')
        self.denied_dialog = None
        self.owner=dev
        self.check(dev)

    def finish(self):
        prior=self.start_hwnd
        try:
            def can_restore():
                return (self.restore and self.release_allowed() and self.quiet()
                        and not system_dialog_open()
                        and available(prior, self.start_pid))
            if not prior or not self.owner or not self.owner.front() or not can_restore():return False
            if prior!=self.owner.hwnd:
                if not available(self.owner.hwnd, self.owner.pid):return False
                USER.SetForegroundWindow(prior)
                time.sleep(.18)
                if self.owner.front() and can_restore() and available(self.owner.hwnd, self.owner.pid):
                    USER.SwitchToThisWindow(prior, False)
                    time.sleep(.25)
            if USER.GetForegroundWindow()!=prior or not can_restore():
                return False
            if self.xy != self.start_xy and not USER.SetCursorPos(*self.start_xy):
                return False
            if manual() or self.last != input_stamp() or pointer() != self.start_xy:
                return False
            self.credit=(self.last,self.start_xy,prior,self.idle_origin)
            return True
        finally:
            self.owner=None
            self.start_hwnd=None
