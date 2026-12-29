"""Joint visual workload. Each game's capture and OCR remain on a single owner thread."""
from __future__ import annotations
import os
import time
import threading
import traceback
import cv2
from .automation import ROOT, GAMES, Journal, config, atomic, locked, read, stamp
from .device import Device, Blocked, USER, idle_seconds, save
from .focus import Lease, FocusUnavailable

EXE = {"deskrawl":"Deskrawl","tbh":"TaskBarHero"}


def due_at(c, game, timer):
    """The cadence is anchored to actual completion, never catch up more than once."""
    state=c[game]
    if not state["enabled"] or state["paused"]:return None
    settings=c["settings"]
    interval=60 * settings[game+"_minutes"]
    if timer.get("session")==state.get("session") and timer.get("last_pick"):
        return timer["last_pick"]+interval
    return state["started"]+(0 if settings["immediate"] else interval)


def choose(tasks,preferred=None):
    """Urgent return/transactions precede ordinary pickups, FIFO for matching tasks."""
    if not tasks:return None
    return max(tasks,key=lambda g:(tasks[g][0],int(g==preferred and tasks[g][0]>1),-tasks[g][1]))


def worker_for(game,dev,emit):
    if game=="deskrawl":
        from .rift_worker import DeskWorker
        return DeskWorker(dev,emit)
    from .tbh_worker import TBHWorker
    return TBHWorker(dev,emit)


class Stream(threading.Thread):
    def __init__(self,runner,game):
        super().__init__(name="visual-"+game,daemon=True)
        self.runner,self.game=runner,game
        self.dev=self.worker=None
        self.timerfile=ROOT/(game+"-timer.json")
        self.timer=read(self.timerfile)
        self.sign=None
        self.state={}
        self.request=threading.Event()
        self.done=threading.Event()
        self.done.set()
        self.task=None
        self.pending=False
        self.error=""
        self.hold=False
        self.not_before=0
        self.last_notice=None
        self.failed=0
        self.scan_count=0

    def emit(self,kind,detail="",**fields):
        fields.setdefault("mode",(self.worker.state if self.worker else {}).get("mode"))
        self.runner.journal.record(self.game,kind,detail,**fields)
        if self.game=="deskrawl" and kind=="切图" and fields.get("mode")=="gray4":
            with locked(ROOT):
                c=config(ROOT)
                if c[self.game]["session"]==self.sign[0] and c["settings"]["deskrawl_mode"]=="rift50":
                    c["settings"]["deskrawl_mode"]="gray4"
                    atomic(ROOT/"config.json",c)
                    self.mode="gray4"

    def notice(self,text):
        if self.last_notice!=text:
            self.last_notice=text
            self.emit("提醒",text)

    def complete(self):
        self.timer={"session":self.sign[0],"last_pick":time.time()}
        atomic(self.timerfile,self.timer)

    def reset(self,sign):
        if self.worker and hasattr(self.worker,"close"):
            self.worker.close()
        self.dev=self.worker=None
        self.sign=sign
        self.state={}
        self.task=None
        self.hold=False
        self.failed=0
        self.error=""
        self.last_notice=None
        self.not_before=0

    def scan(self,c):
        game=self.game
        entry=c[game]
        settings=c["settings"]
        sign=(entry["session"],entry.get("resume_token"))
        if sign!=self.sign:self.reset(sign)
        if not entry["enabled"] or entry["paused"]:
            self.task=None
            return .25
        if self.hold:
            # A user may already be farming gray 4 manually after a
            # pre-click bank failure. Re-open only this read-only check.
            if (game!="deskrawl" or settings["deskrawl_mode"]!="gray4"
                    or self.mode=="gray4" or not self.worker or not self.worker.can_rejoin_gray()):
                self.task=None
                return .25
            self.hold=False
            self.failed=0
            self.error=""
        if self.dev is None:
            self.dev=Device(game=EXE[game],control=True,guard=self.runner.lease)
        if self.worker is None:
            self.worker=worker_for(game,self.dev,self.emit)
            if entry.get("resume_token") and hasattr(self.worker,"resume"):
                # Consume a resume instruction exactly once, even after restart.
                with locked(ROOT):
                    fresh=config(ROOT)
                    if (fresh[game].get("resume_token")==entry["resume_token"] and
                            fresh[game].get("resumed")!=entry["resume_token"]):
                        fresh[game]["resumed"]=entry["resume_token"]
                        atomic(ROOT/"config.json",fresh)
                        self.worker.resume()
        if game=="tbh":self.worker.free_limit=settings["tbh_free"]
        self.mode=settings[game+"_mode"]
        self.worker.observe(self.dev.frame(),self.mode)
        self.scan_count+=1
        self.state=dict(self.worker.state)
        self.hold=bool(self.state.get("hold"))
        if self.hold or self.state.get("passive"):
            self.task=None
            if self.hold:self.notice(self.state.get("detail") or "需要核对现场")
            return .75
        due=due_at(c,game,self.timer)
        self.pending=due is not None and due<=time.time()
        if game=="deskrawl":
            farm=getattr(self.worker,"farm",None)
            if farm and farm.session.get("stage")!="farm":
                self.pending=False
        priority=max(int(self.worker.priority()),int(self.pending))
        if priority and time.monotonic()>=self.not_before:
            self.task=(priority,due or time.time())
        else:self.task=None
        return .095 if game=="deskrawl" else .68

    def act(self):
        self.task=None
        batch=self.runner.lease
        if not self.runner.allowed(self.dev):return
        batch.take(self.dev)
        if not self.runner.cycle or self.runner.previous!=self.game:
            self.runner.journal.record(self.game,"前台核验","取得输入权限",pickup=self.pending)
        if self.pending:
            save(ROOT/"evidence"/(self.game+"-pickup-before.png"),self.dev.frame())
        started=time.time()
        consumed=False
        try:
            consumed=self.worker.act(self.pending)
        finally:
            # A key was delivered even when the result screen was interrupted.
            actual=self.worker.state.get("pickup_sent_at") or 0
            if (self.pending and consumed) or actual>=started:
                self.complete()
        if consumed and self.pending:
            self.emit("拾取检查","本轮定时任务已处理")
            save(ROOT/"evidence"/(self.game+"-pickup-after.png"),self.dev.frame())
        self.state=dict(self.worker.state)
        self.failed=0
        self.error=""
        self.last_notice=None
        if not consumed and self.pending and not self.worker.priority():
            self.not_before=time.monotonic()+4
        pending=getattr(self.worker,"s",{}).get("pending")
        if self.game=="tbh" and pending and pending.get("operation")=="进场":
            self.not_before=time.monotonic()+5

    def after_blocked(self,reason):
        """Keep recoverable navigation on the queue. Never retry transactions."""
        if self.game=="deskrawl" and self.worker and self.runner.allowed(self.dev):
            try:
                if self.worker.recover_interruption(reason):
                    self.failed=0
                    self.hold=False
                    self.not_before=time.monotonic()+.5
                    return
            except Exception:
                traceback.print_exc()
        self.hold=True
        try:save(ROOT/"evidence"/(self.game+"-hold.png"),self.dev.frame())
        except (OSError,Blocked):pass

    def run(self):
        while not self.runner.shutdown.is_set():
            acting=self.request.is_set()
            wait=.15
            try:
                if acting:
                    self.act()
                wait=self.scan(config(ROOT))
            except FocusUnavailable as exc:
                self.task=None
                self.error=str(exc)
                self.not_before=time.monotonic()+30
                self.notice(self.error)
                wait=.2
            except Blocked as exc:
                self.task=None
                self.error=str(exc)
                if self.runner.lease.interrupted or (self.dev and not self.runner.allowed(self.dev)):
                    self.not_before=time.monotonic()+2
                elif acting:
                    self.not_before=time.monotonic()+6
                    self.failed+=1
                    if self.failed>=3:
                        self.after_blocked(str(exc))
                if self.worker:
                    self.state=dict(self.worker.state)
                    self.hold|=bool(self.state.get("hold"))
                self.notice(self.error)
                wait=.5 if acting else 2
            except KeyboardInterrupt:
                self.runner.interrupt.set()
                self.task=None
            except Exception as exc:
                self.task=None
                self.hold=True
                self.error="需要核对 · "+str(exc)
                traceback.print_exc()
                self.notice(self.error)
                wait=1
            finally:
                if acting:
                    self.request.clear()
                    self.done.set()
            self.request.wait(wait)
        if self.worker and hasattr(self.worker,"close"):
            self.worker.close()

    def view(self,c):
        state=dict(self.state)
        if self.worker:state.update(self.worker.state.copy())
        state.update(scans=self.scan_count,hold=self.hold or state.get("hold",False),updated_at=stamp(),
                     next_at=None if self.hold or state.get("passive") else due_at(c,self.game,self.timer),
                     last_pick=self.timer.get("last_pick"))
        if self.error:
            state["detail"]=self.error
        elif self.task and self.done.is_set() and not state.get("hold"):
            state["detail"]="已到期 · 等待空闲或前台权限" if self.pending else state.get("detail","")
        return state

class Scheduler:
    def __init__(self):
        self.shutdown=threading.Event()
        self.interrupt=threading.Event()
        self.journal=Journal(ROOT)
        self.lease=Lease(self.allowed)
        self.streams={g:Stream(self,g) for g in GAMES}
        self.active=None
        self.opened=False
        self.started=stamp()
        self.dispatched=None
        self.wait_until=0
        self.cycle=set()
        self.batch_since=0
        self.previous=None
        self.released=0

    def allowed(self,dev):
        if not dev or self.shutdown.is_set() or self.interrupt.is_set():return False
        if USER.GetAsyncKeyState(0x7B)&0x8000:
            self.interrupt.set()
            return False
        s=self.active
        if not s or s.dev is not dev:return False
        try:
            c=config(ROOT)
            e=c[s.game]
            return (e['enabled'] and not e['paused'] and e["session"]==s.sign[0] and
                    e.get("resume_token")==s.sign[1] and c["settings"][s.game+"_mode"]==s.mode)
        except (ValueError,OSError):
            return False

    def publish(self,c,**extra):
        data={g:s.view(c) for g,s in self.streams.items()}
        data.update(pid=os.getpid(),started_at=self.started,updated_at=stamp(),
                    owner=self.active.game if self.active else None)
        data.update(extra)
        atomic(ROOT/"status.json",data)

    def release(self):
        if self.opened:
            acquired=self.lease.owner is not None
            restored=self.lease.finish()
            if acquired:self.journal.record(self.previous or "deskrawl","释放键鼠",
                                "已恢复原窗口" if restored else "未恢复 · 手动接管、窗口已变更或未开启恢复",
                                restored=restored)
        self.active=None
        self.opened=False
        self.previous=None
        self.cycle.clear()
        self.released=time.monotonic()

    def tick(self,c):
        now=time.monotonic()
        if self.active:
            if not self.active.done.is_set():return
            self.previous=self.active.game
            self.cycle.add(self.previous)
            self.active=None
            if self.lease.interrupted or not self.lease.quiet():
                self.release()
                return
        settings=c["settings"]
        tasks={g:s.task for g,s in self.streams.items()
               if s.task and c[g]["enabled"] and not c[g]["paused"] and not s.hold and
               (g not in self.cycle or s.task[0]>1)}
        name=choose(tasks,self.previous)
        if not name:
            if self.opened:self.release()
            return
        if now<self.wait_until:return
        if not self.opened:
            if self.lease.idle_for()<settings['idle_seconds']:return
            handles=[s.dev.hwnd for s in self.streams.values() if s.dev]
            if settings['focus']=='games':
                # Include the other game's window even if only one assistant is running.
                for title in EXE.values():
                    hwnd=USER.FindWindowW("UnityWndClass",title)
                    if hwnd:handles.append(hwnd)
            try:self.lease.begin(handles,settings)
            except Blocked:
                self.wait_until=now+.6
                return
            self.batch_since=now
            self.opened=True
        s=self.active=self.streams[name]
        s.done.clear()
        s.request.set()

    def loop(self):
        c=config(ROOT)
        self.publish(c)
        for s in self.streams.values():s.start()
        last=0
        try:
            while True:
                if USER.GetAsyncKeyState(0x7B)&0x8001 or self.interrupt.is_set():
                    with locked(ROOT):
                        c=config(ROOT)
                        for g in GAMES:c[g].update(enabled=False,paused=False)
                        atomic(ROOT/"config.json",c)
                    self.journal.record("deskrawl","紧急停止","F12 已停止所有输入")
                    break
                c=config(ROOT)
                if not any(c[g]['enabled'] for g in GAMES):
                    if not self.active or self.active.done.is_set():break
                if time.monotonic()-last>=.8:
                    self.publish(c)
                    last=time.monotonic()
                self.tick(c)
                time.sleep(.04)
        finally:
            self.shutdown.set()
            for s in self.streams.values():
                s.request.set()
                s.join(8)
            if self.opened and not self.interrupt.is_set():self.release()
            self.publish(c,pid=None,owner=None)


def main():
    from .farm import lock
    from . import observer
    cv2.setNumThreads(1)
    lease=lock()
    try:
        if not observer.running():observer.launch()
        Scheduler().loop()
    finally:
        lease.close()


if __name__=="__main__":
    main()
