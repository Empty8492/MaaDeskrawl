"""A single real foreground lease shared by the two visual workers."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import time
from .device import Blocked, USER, LastInput, idle_seconds, process_id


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


class Lease:
    """Idle is required at the start of a batch, not after our own synthetic inputs."""
    def __init__(self, permitted=lambda dev:True):
        self.permitted = permitted
        self.owner = None
        self.interrupted = False
        self.start_hwnd = None
        self.last = None
        self.credit = None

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
        if self.owner is not dev or not dev.front() or not self.quiet():
            self.interrupted=True
            raise Blocked('已让出键鼠 · 手动操作或前台变化')
        if not self.permitted(dev):
            raise Blocked('暂停、停止或配置已变更')

    def _panel_focus(self,dev,previous):
        """Some transparent windows accept focus only over an owned, solid heading."""
        if not self.quiet() or USER.GetForegroundWindow()!=previous:return
        def title(im):
            if dev.game=="TaskBarHero":
                from . import tbh_vision as v
                return v.locate(im,"hero")
            from . import vision as v,rift_vision as r
            from .town import right_panel, roof, PARK
            if right_panel(im):return PARK
            gate=r.memorial_menu(im)
            if gate:return (gate[0],gate[1]-24)
            panel=r.entry(im)
            if panel:
                dx,dy=panel["origin"]
                return (955+dx,43+dy)
            if v.role(im) and not v.overlay(im):return (708,357)
            if v.combat_log(im):return (312,450)
            from .merchant import trade_menu,shop,shifted_bag
            if trade_menu(im):return (640,805)
            if shop(im):return (945,435)
            if shifted_bag(im):return (1441,322)
            if not v.overlay(im) and roof(im):
                return (117,1055)
            if v.valid(im) and not v.overlay(im) and (r.hud(im) or v.lava(im)):
                return (117,1055)
            return None
        pos=title(dev.frame())
        if not pos or not self.quiet() or not self.permitted(dev):return
        p=dev.point(pos)
        if not USER.SetCursorPos(p.x,p.y):return
        self.sent()
        time.sleep(.5)
        if not self.quiet() or pointer()!=(p.x,p.y):return
        if dev.front():return
        if title(dev.frame())!=pos:return
        # Unity only updates mouse transparency on motion. A verified heading
        # is the sole fallback target; never click an inactive window.
        for step in (1,-1):
            if USER.GetForegroundWindow()!=previous or not self.quiet() or not self.permitted(dev):return
            if not dev.ctrl.post_relative_move(step,0).wait().succeeded:return
            self.sent()
            time.sleep(.09)
        if USER.GetForegroundWindow()!=previous or not self.quiet() or not self.permitted(dev):return
        if title(dev.frame())!=pos:return
        USER.SetForegroundWindow(dev.hwnd)
        time.sleep(.4)

    def take(self,dev):
        expected=self.owner.hwnd if self.owner else self.start_hwnd
        if not self.start_hwnd or USER.GetForegroundWindow()!=expected or not self.quiet():
            self.interrupted=True
            raise Blocked('前台或用户输入变化，取消切换')
        if not self.permitted(dev) or process_id(dev.hwnd)!=dev.pid or USER.IsIconic(dev.hwnd) or not USER.IsWindowVisible(dev.hwnd):
            raise Blocked('目标游戏不可用')
        if not dev.front():
            USER.SetForegroundWindow(dev.hwnd)
            time.sleep(.3)
        if not dev.front() and self.quiet() and USER.GetForegroundWindow()==expected and self.permitted(dev):
            USER.SwitchToThisWindow(dev.hwnd, True)
            time.sleep(.35)
        if not dev.front():
            self._panel_focus(dev,expected)
        if not dev.front():
            if self.quiet() and USER.GetForegroundWindow()==expected and self.restore:
                USER.SetCursorPos(*self.start_xy)
            raise FocusUnavailable('系统未授予游戏前台 · 保留任务，稍后重试')
        self.owner=dev
        self.check(dev)

    def finish(self):
        prior=self.start_hwnd
        try:
            if not prior or not self.owner or not self.restore or not self.quiet() or not self.owner.front():
                return False
            if not USER.IsWindow(prior) or process_id(prior)!=self.start_pid or USER.IsIconic(prior):
                return False
            if prior!=self.owner.hwnd:
                USER.SetForegroundWindow(prior)
                time.sleep(.18)
                if self.quiet() and self.owner.front():
                    USER.SwitchToThisWindow(prior, True)
                    time.sleep(.25)
                if self.quiet() and self.owner.front() and self.permitted(self.owner):
                    # Some observation-only turns never moved the cursor.
                    # Release over the verified game window, without clicking.
                    if self.owner.owns((self.xy[0]-self.owner.origin[0], self.xy[1]-self.owner.origin[1])):
                        for step in (1,-1):
                            if not self.quiet() or not self.owner.front():return False
                            self.owner.ctrl.post_relative_move(step,0).wait()
                            self.sent()
                        if self.quiet() and self.owner.front() and process_id(prior)==self.start_pid:
                            USER.SetForegroundWindow(prior)
                            time.sleep(.25)
            if USER.GetForegroundWindow()!=prior or not self.quiet():
                return False
            if self.xy != self.start_xy:
                USER.SetCursorPos(*self.start_xy)
            if not manual() and self.last==input_stamp() and pointer()==self.start_xy:
                self.credit=(self.last,self.start_xy,prior,self.idle_origin)
            return True
        finally:
            self.owner=None
            self.start_hwnd=None
