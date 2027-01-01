"""Maa's Win32 controller plus a strict guard for the transparent Unity window."""
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import time

import cv2
import numpy as np
import psutil
from maa.toolkit import Toolkit
from maa.controller import Win32Controller
from maa.define import MaaWin32ScreencapMethodEnum as Capture, MaaWin32InputMethodEnum as Input

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "runtime"
USER = ct.WinDLL("user32", use_last_error=True)
USER.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
USER.GetForegroundWindow.restype = wt.HWND
USER.WindowFromPoint.argtypes = (wt.POINT,)
USER.WindowFromPoint.restype = wt.HWND
USER.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
USER.GetAncestor.argtypes = (wt.HWND, wt.UINT)
USER.GetAncestor.restype = wt.HWND
USER.GetAsyncKeyState.restype = ct.c_short

class LastInput(ct.Structure):
    _fields_=[("cbSize",wt.UINT),("dwTime",wt.DWORD)]

def idle_seconds():
    state=LastInput(ct.sizeof(LastInput),0)
    if not USER.GetLastInputInfo(ct.byref(state)):
        return 0.
    return ((ct.windll.kernel32.GetTickCount()-state.dwTime)&0xffffffff)/1000

class Blocked(RuntimeError):
    """No input should follow until the target has been acquired again."""

def process_id(hwnd):
    pid = wt.DWORD()
    USER.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    return pid.value

def save(path, img):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, data = cv2.imencode(".png", img)
    if not ok:
        raise OSError(path)
    tmp = path.with_suffix('.part')
    tmp.write_bytes(data.tobytes())
    tmp.replace(path)

class _MouseInput(ct.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("extra", ct.c_size_t)]


class _PointerInput(ct.Structure):
    # MOUSEINPUT is the largest member of Win32 INPUT's union.
    _fields_ = [("type", wt.DWORD), ("mouse", _MouseInput)]


def _wheel_at_cursor(steps):
    # One foreground wheel event, no move or button flags. Unity consumes
    # the delta at its current pointer, so don't warp to client (0, 0).
    event = _PointerInput(0, _MouseInput(0, 0, 120 * steps, 0x0800, 0, 0))
    return USER.SendInput(1, ct.byref(event), ct.sizeof(event)) == 1


def _move_to_screen(x, y):
    # Absolute, virtual-desktop coordinates. Deliver an actual motion event
    # for Unity hover transitions while keeping every mouse button released.
    left,top,width,height=(USER.GetSystemMetrics(i) for i in (76,77,78,79))
    if not (left<=x<left+width and top<=y<top+height):
        raise Blocked('目标不在可见桌面内')
    dx=int((x-left+.5)*65536/width)
    dy=int((y-top+.5)*65536/height)
    event=_PointerInput(0, _MouseInput(dx,dy,0,0x8000 | 0x4000 | 0x0001,0,0))
    if USER.SendInput(1,ct.byref(event),ct.sizeof(event))!=1:
        raise Blocked('鼠标移动未完成')


class Device:
    def __init__(self, method="FramePool", *, control=False, game="Deskrawl", guard=None):
        self.guard = guard
        if game not in ("Deskrawl", "TaskBarHero") or (control and game != "Deskrawl" and guard is None):
            raise Blocked("该窗口只允许观察")
        self.game = game
        windows = [w for w in Toolkit.find_desktop_windows()
                   if w.window_name == game and w.class_name == "UnityWndClass"]
        if len(windows) != 1:
            raise Blocked(f"未找到唯一的 {game} 窗口")
        self.hwnd = int(windows[0].hwnd)
        self.pid = process_id(self.hwnd)
        if psutil.Process(self.pid).name().lower() != game.lower()+".exe":
            raise Blocked("游戏进程不匹配")
        if USER.IsIconic(self.hwnd) or not USER.IsWindowVisible(self.hwnd):
            raise Blocked("游戏已隐藏或最小化")
        self.control = control
        self.method = method
        self.origin, self.size = self.geometry()
        mode = Input.Seize if control else Input.Null
        self.ctrl = Win32Controller(self.hwnd, getattr(Capture, method), mode, mode)
        self.ctrl.set_screenshot_use_raw_size(True)
        if not self.ctrl.post_connection().wait().succeeded:
            raise Blocked("Maa 连接失败")

    def geometry(self):
        r, p = wt.RECT(), wt.POINT(0,0)
        if not USER.GetClientRect(self.hwnd,ct.byref(r)) or not USER.ClientToScreen(self.hwnd,ct.byref(p)):
            raise Blocked("游戏窗口已改变")
        return (p.x,p.y),(r.right,r.bottom)

    def front(self):
        return USER.GetForegroundWindow()==self.hwnd and not USER.IsIconic(self.hwnd)

    def resume_idle(self):
        """Request focus only after the computer has been idle. Never click through."""
        if self.front():return True
        if (DATA/'observer'/'no-focus').exists():return False
        if (not self.control or idle_seconds()<50 or USER.IsIconic(self.hwnd)
                or not USER.IsWindowVisible(self.hwnd) or process_id(self.hwnd)!=self.pid
                or (DATA/'STOP').exists() or (DATA/'PAUSE').exists()):
            return False
        USER.SetForegroundWindow(self.hwnd)
        time.sleep(.42)
        if not self.front() and idle_seconds()>50:
            # A transparent overlay can have the foreground while Deskrawl is
            # visible. Focus only via an already visible inert panel heading.
            from . import vision
            im=self.frame()
            if vision.role(im) and not vision.overlay(im):
                xy=(709,358)
                check=lambda a:vision.role(a) and not vision.overlay(a)
            elif vision.combat_log(im):
                xy=(314,449)
                check=vision.combat_log
            elif vision.near(im,'banktitle',1184,642):
                xy=(1221,656)
                check=lambda a:vision.near(a,'banktitle',1184,642)
            elif vision.lava(im) and not vision.overlay(im):
                xy=(117,1055)
                check=lambda a:vision.lava(a) and not vision.overlay(a)
            elif vision.locate(im,'snowroof',(300,730,1170,911))[0]>.81:
                xy=(117,1055)
                check=lambda a:vision.locate(a,'snowroof',(300,730,1170,911))[0]>.81
            else:
                from .mapnav import analyze
                if not analyze(im)['inferno']:return False
                xy=(646,457)
                check=lambda a:analyze(a)['inferno']
            if not check(self.frame()):return False
            screen=self.point(xy)
            USER.SetCursorPos(screen.x,screen.y)
            # The Unity window is mouse-transparent until the pointer is over a
            # solid region. A move is allowed but a click requires ownership.
            time.sleep(.65)
            p=wt.POINT()
            USER.GetCursorPos(ct.byref(p))
            if (p.x,p.y)!=(screen.x,screen.y) or not check(self.frame()) or not self.owns(xy):return False
            if (DATA/'STOP').exists() or (DATA/'PAUSE').exists():return False
            self.ctrl.post_click(*xy).wait()
            time.sleep(.55)
        return self.front()

    def frame(self):
        if self.pid!=process_id(self.hwnd):
            raise Blocked("游戏窗口已变化")
        if USER.IsIconic(self.hwnd) or not USER.IsWindowVisible(self.hwnd):
            raise Blocked("游戏已隐藏或最小化")
        im = self.ctrl.post_screencap().wait().get()
        if im is None or im.size == 0:
            raise Blocked("空帧")
        self.origin,self.size = self.geometry()
        if abs(im.shape[0]-self.size[1])>1 or abs(im.shape[1]-self.size[0])>1:
            raise Blocked(f"窗口与截图尺寸不匹配 {self.size}, {im.shape}")
        return np.ascontiguousarray(im[:,:,:3]).copy()

    def point(self, xy):
        return wt.POINT(int(self.origin[0]+xy[0]), int(self.origin[1]+xy[1]))

    def owns(self, xy):
        h = USER.WindowFromPoint(self.point(xy))
        return h==self.hwnd or bool(h and USER.GetAncestor(h,2)==self.hwnd)

    def check(self):
        if self.guard is not None:
            self.guard.check(self)
        elif (DATA/'PAUSE').exists():
            raise Blocked("已暂停")
        if not self.control or self.pid!=process_id(self.hwnd) or not self.front():
            raise Blocked("非游戏前台，未发送输入")
        if self.geometry() != (self.origin,self.size):
            raise Blocked("窗口位置变动")
        if (self.guard is None and (DATA / 'STOP').exists()) or USER.GetAsyncKeyState(0x7B)&0x8000:
            raise KeyboardInterrupt
        if any(USER.GetAsyncKeyState(k)&0x8000 for k in (1,2,16,17,18,91,92)):
            raise Blocked("检测到人工输入")

    def sent(self):
        if self.guard is not None:
            self.guard.sent()

    def scroll(self, xy, steps):
        if not isinstance(steps, int) or not 1 <= abs(steps) <= 60:
            raise Blocked('滚动范围异常')
        self.hover(xy)
        self.check()
        if not self.owns(xy):
            raise Blocked('滚动位置不属于当前游戏')
        # Both Unity lists consume the wheel at the actual cursor. A successful
        # controller post alone does not mean the highlighted list scrolled.
        cursor = wt.POINT()
        target = self.point(xy)
        if (not USER.GetCursorPos(ct.byref(cursor)) or abs(cursor.x-target.x)>5
                or abs(cursor.y-target.y)>5 or USER.WindowFromPoint(cursor)!=self.hwnd):
            raise Blocked('滚动位置不属于当前游戏')
        self.check()
        if not _wheel_at_cursor(steps):
            raise Blocked('滚动失败')
        self.sent()
        time.sleep(.23)
        self.check()

    def key(self, key):
        code = {"SPACE":32,"ESC":27,"I":73,"R":82,"M":77,"C":67,"J":74,"B":66,"H":72,"W":87,"P":80,"F":70,"Q":81,"TAB":9}[key]
        try:
            self.check()
        except Blocked as exc:
            # Only this guard precedes the controller request. A rejected
            # or interrupted controller request must remain ambiguous.
            exc.key_not_dispatched = True
            raise
        if not self.ctrl.post_key_down(code).wait().succeeded:
            raise Blocked("按键失败")
        pressed_at = time.time()
        try:
            self.sent()
            time.sleep(.11)
            self.check()
        except Blocked as exc:
            # A user can take over between key-down and key-up. The worker
            # still needs the delivery time to reconcile instead of replaying.
            exc.key_down_at = pressed_at
            raise
        finally:
            self.ctrl.post_key_up(code).wait()
            self.sent()

    def hover(self, xy):
        self.check()
        if not all(0<=x<s for x,s in zip(xy,self.size)):
            raise Blocked("位置越界")
        if self.game=='TaskBarHero':
            p=self.point(xy)
            for dx in (-6, 4, 0):
                self.check()
                _move_to_screen(p.x+dx,p.y)
                self.sent()
                time.sleep(.095)
            self.check()
            cursor=wt.POINT()
            if (not USER.GetCursorPos(ct.byref(cursor)) or abs(cursor.x-p.x)>2
                    or abs(cursor.y-p.y)>2):
                raise Blocked('鼠标位置变化，丢弃本次输入')
            return
        p=self.point((xy[0]-2,xy[1]))
        if not USER.SetCursorPos(p.x,p.y):
            raise Blocked("无法定位")
        # Unity updates its own pointer on a movement event, not on every cursor warp.
        self.sent()
        for delta in (3,-4,4,-3,3):
            self.check()
            self.ctrl.post_relative_move(delta,0).wait()
            self.sent()
            time.sleep(.055)
        time.sleep(.18)
        self.check()
        cursor=wt.POINT()
        USER.GetCursorPos(ct.byref(cursor))
        if abs(cursor.x-p.x-2)>5 or abs(cursor.y-p.y)>5:
            raise Blocked("鼠标位置变化，丢弃本次输入")

    def click(self, xy, verify, on_send=None):
        self.hover(xy)
        if not self.owns(xy) or not verify(self.frame()):
            raise Blocked("点击目标穿透或场景变化")
        self.check()
        if not self.owns(xy):
            raise Blocked("点击目标不在游戏")
        if on_send is not None:
            on_send()
        self.check()
        if not self.ctrl.post_click(int(xy[0]),int(xy[1])).wait().succeeded:
            raise Blocked("Maa 点击失败")
        self.sent()
        time.sleep(.48)

if __name__=="__main__":
    import sys
    dev=Device(sys.argv[1] if len(sys.argv)>1 else "FramePool")
    for _ in range(3):
        img=dev.frame()
        time.sleep(.15)
    print(dev.method,dev.front(),dev.origin,dev.size,img.shape, img.mean(),img[-100:].std())
    # The probe records only the bottom game strip, never the whole desktop.
    if img[-100:].std()>5:
        save(DATA/'probe'/f'{dev.method}.png',img[-235:])
