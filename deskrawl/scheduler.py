"""Joint visual workload. Each game's capture and OCR remain on a single owner thread."""
from __future__ import annotations
import os
import time
import threading
import traceback
import cv2
from .automation import ROOT, DUAL_GAMES, GAMES, Journal, config, atomic, locked, read, stamp
from .device import Device, Blocked, USER, idle_seconds, save
from . import focus
from .focus import Lease, FocusUnavailable
from .tbh_inventory import ScanDrift

EXE = {"deskrawl":"Deskrawl","tbh":"TaskBarHero","throne":"AFKThrone"}


def due_at(c, game, timer):
    """The cadence is anchored to actual completion, never catch up more than once."""
    if game=="throne":
        return None  # AFK Throne schedules game events through its worker.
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
    if game=="tbh":
        from .tbh_worker import TBHWorker
        return TBHWorker(dev,emit)
    if game=="throne":
        from .throne_worker import ThroneWorker
        return ThroneWorker(dev,emit)
    raise ValueError(f"未知游戏 · {game}")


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
        self.close()
        self.dev=self.worker=None
        self.sign=sign
        self.state={}
        self.task=None
        self.hold=False
        self.failed=0
        self.error=""
        self.last_notice=None
        self.not_before=0

    def close(self):
        if self.worker and hasattr(self.worker,"close"):
            self.worker.close()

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
        if game=="deskrawl" and entry.get("chest_request"):
            from .chest_job import start
            result=None
            with locked(ROOT):
                fresh=config(ROOT)
                wanted=fresh[game]
                if (wanted.get("chest_request")==entry["chest_request"] and wanted["enabled"]
                        and not wanted["paused"] and wanted["session"]==entry["session"]
                        and fresh["settings"]["deskrawl_mode"]=="gray4"):
                    result=start(self.worker,entry["chest_request"])
                    wanted.pop("chest_request")
                    atomic(ROOT/"config.json",fresh)
            if result:
                self.emit("仓库开箱",result)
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
        self.error=""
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
                elif (acting and self.game=="tbh" and self.worker
                      and (isinstance(exc,ScanDrift) or str(exc)=="滚动位置不属于当前游戏")
                      and (not self.worker.s.get("pending") or (
                            self.worker.s["pending"].get("operation")=="开箱"
                            and self.worker.s["pending"].get("bag_snapshot")))
                      and not self.worker.s.get("fill_sent") and self.worker.s.get("stage") in ("idle","scan")):
                    # Preflight or a saved post-Space receipt can be rescanned.
                    # Recovery never replays Space or changes an item transaction.
                    self.error=str(exc)+" · 稍后重新扫描"
                    self.not_before=time.monotonic()+30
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
        self.close()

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


class ThroneStream(Stream):
    """Observe AFK Throne without acquiring input. Only its opt-in jobs can request a lease."""

    def __init__(self, runner):
        super().__init__(runner, "throne")
        self.mode = None
        self.options = {}
        self.rebind_at = 0

    def close(self):
        try:
            super().close()
        finally:
            if self.dev is not None:
                self.dev.close()

    def reset(self, sign):
        super().reset(sign)
        self.rebind_at = 0
        self.pending = False

    def matches(self, settings):
        if self.mode not in ("daily", "push") or self.mode != settings["throne_mode"]:
            return False
        if not self.options or any(settings[k] != value for k,value in self.options.items()):
            return False
        if any(settings[k] for k in ("throne_audit", "throne_eggs", "throne_collect", "throne_forge")):
            return True
        return (self.mode=="push" and settings["throne_skills"] and settings["throne_skill_once"]>0
                and settings["throne_skill_daily"]>0 and bool(settings["throne_skill_allow"]))

    def scan(self, c):
        entry = c["throne"]
        settings = c["settings"]
        sign = (entry["session"], entry.get("resume_token"))
        mode = settings["throne_mode"]
        if sign != self.sign or self.mode != mode:
            self.reset(sign)
        self.mode = mode
        if not entry["enabled"] or entry["paused"]:
            self.task = None
            if self.dev is not None:
                # Closing the panel connection must not acknowledge an incident.
                prior_hold = self.hold
                self.reset(sign)
                self.hold = prior_hold
            return .25
        if self.hold or time.monotonic() < self.rebind_at:
            self.task = None
            return .5
        self.options = {key:value for key,value in settings.items() if key.startswith("throne_")}
        try:
            if self.dev is None:
                from .throne_device import ThroneDevice
                self.dev = ThroneDevice(control=mode != "observe", guard=self.runner.lease)
            if self.worker is None:
                self.worker = worker_for("throne", self.dev, self.emit)
            self.worker.configure(settings, entry["session"])
            self.worker.observe(self.dev.frame(), mode)
        except Blocked as exc:
            # Re-enumerate HWNDs on this capture thread after a missing, minimized or resized window.
            self.close()
            self.dev = self.worker = None
            self.task = None
            self.rebind_at = time.monotonic() + 3
            self.error = str(exc)
            self.state.update(phase="等待有效画面", mode=mode, next_at=None, next_kind=None, frame_stale=True)
            self.notice(self.error)
            return .5
        self.scan_count += 1
        self.error = ""
        self.state = dict(self.worker.state)
        self.hold = bool(self.state.get("hold"))
        if self.hold:
            self.notice(self.state.get("detail") or "王座操作结果待核")
        if not self.matches(settings) or self.hold or time.monotonic() < self.not_before or not self.worker.priority():
            self.task = None
        else:
            # Preserve FIFO order while a due check waits for user idle or a higher-priority game.
            self.task = self.task or (1, self.state.get("next_at") or time.time())
        return .65

    def act(self):
        scheduled = self.task
        self.task = None
        if (not scheduled or self.mode == "observe" or self.worker is None or
                not self.worker.priority() or not self.runner.allowed(self.dev)):
            return
        self.runner.lease.take(self.dev)
        self.runner.journal.record("throne", "前台核验", "取得王座任务输入权限", mode=self.mode)
        self.worker.act(False)
        self.state = dict(self.worker.state)
        self.failed = 0
        self.error = ""
        self.last_notice = None
        self.not_before = time.monotonic() + .6

    def after_blocked(self, reason):
        self.hold = True
        self.error = reason

    def view(self, c):
        state = dict(self.state)
        wanted = c["throne"]
        state.update(scans=self.scan_count, hold=self.hold, updated_at=stamp())
        if not wanted["enabled"] or wanted["paused"] or self.hold or c["settings"]["throne_mode"]=="observe":
            state.update(next_at=None, next_kind=None)
        if self.error:
            state["detail"] = self.error
        return state


class Scheduler:
    def __init__(self, ensure_observer=None):
        self.shutdown=threading.Event()
        self.interrupt=threading.Event()
        self.journal=Journal(ROOT)
        self.lease=Lease(self.allowed,release_allowed=self.release_allowed)
        self.system_wait=set()
        self.system_check_at=0
        self.streams={g:Stream(self,g) for g in DUAL_GAMES}
        self.streams["throne"]=ThroneStream(self)
        self.ensure_observer=ensure_observer
        self.dual_observing=False
        self.active=None
        self.opened=False
        self.started=stamp()
        self.dispatched=None
        self.throne_dispatch=None
        self.wait_until=0
        self.cycle=set()
        self.batch_since=0
        self.batch_policy=None
        self.previous=None
        self.released=0

    @staticmethod
    def input_policy(settings):
        return settings['focus'],settings['idle_seconds']

    @staticmethod
    def throne_intent(c):
        entry=c["throne"]
        return (entry["session"], entry.get("resume_token"),
                {key:value for key,value in c["settings"].items() if key.startswith("throne_")})

    def release_allowed(self):
        """Do not steal focus back after a stop, pause, or change of session."""
        if self.shutdown.is_set() or self.interrupt.is_set():return False
        if USER.GetAsyncKeyState(0x7B)&0x8001:
            self.interrupt.set()
            return False
        try:
            c=config(ROOT)
            if not c['settings']['restore'] or self.batch_policy!=self.input_policy(c['settings']):
                return False
            for name in self.cycle:
                entry=c[name]
                stream=self.streams[name]
                if (not entry['enabled'] or entry['paused']
                        or stream.sign!=(entry['session'],entry.get('resume_token'))
                        or c['settings'][name+'_mode']!=stream.mode
                        or (name=="throne" and self.throne_dispatch!=self.throne_intent(c))):
                    return False
            return True
        except (ValueError,OSError):
            return False

    def allowed(self,dev):
        if not dev or self.shutdown.is_set() or self.interrupt.is_set():return False
        if USER.GetAsyncKeyState(0x7B)&0x8001:
            self.interrupt.set()
            return False
        s=self.active
        if not s or s.dev is not dev:return False
        try:
            c=config(ROOT)
            e=c[s.game]
            if self.batch_policy!=self.input_policy(c["settings"]):return False
            if s.game=="throne" and (not s.matches(c["settings"]) or self.throne_dispatch!=self.throne_intent(c)):
                return False
            return (e['enabled'] and not e['paused'] and e["session"]==s.sign[0] and
                    e.get("resume_token")==s.sign[1] and c["settings"][s.game+"_mode"]==s.mode)
        except (ValueError,OSError):
            return False

    def publish(self,c,**extra):
        data={g:s.view(c) for g,s in self.streams.items()}
        for game in self.system_wait:
            if c[game]["enabled"] and not c[game]["paused"] and not data[game].get("hold"):
                data[game].update(phase="等待系统对话框",detail="请手动处理系统弹窗，关闭后空闲时自动继续")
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
        self.throne_dispatch=None
        self.cycle.clear()
        self.batch_policy=None
        self.released=time.monotonic()

    def wait_for_system_dialog(self,tasks,now):
        """Keep due work intact, and report once per blocked game, not on every scan."""
        if self.system_wait and now<self.system_check_at:
            return True
        if not self.system_wait and not tasks:
            return False
        # Lease.begin/take/check also check immediately, including while switching.
        if now<self.system_check_at:
            return False
        self.system_check_at=now+1
        if focus.system_dialog_open():
            if self.opened:
                self.lease.interrupted=True
                self.release()
            for game in tasks.keys()-self.system_wait:
                self.journal.record(game,"等待前台","系统对话框仍可见，保留待处理任务，不发送键鼠")
                self.system_wait.add(game)
            return True
        if self.system_wait:
            for game in self.system_wait:
                self.journal.record(game,"前台恢复","系统对话框已消失，重新核对空闲时间和游戏现场")
                self.streams[game].not_before=0
            self.system_wait.clear()
        return False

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
               (g not in self.cycle or s.task[0]>1)
               and (g!="throne" or s.matches(settings))}
        if self.wait_for_system_dialog(tasks,now):return
        name=choose(tasks,self.previous)
        if not name:
            if self.opened:self.release()
            return
        if now<self.wait_until:return
        if not self.opened:
            if self.lease.idle_for()<settings['idle_seconds']:return
            handles=[dev.hwnd for s in self.streams.values() if (dev:=s.dev) is not None]
            if settings['focus']=='games':
                # Include the other game's window even if only one assistant is running.
                for game in DUAL_GAMES:
                    hwnd=USER.FindWindowW("UnityWndClass",EXE[game])
                    if hwnd:handles.append(hwnd)
                from .throne_device import throne_handles
                try:
                    handles.extend(throne_handles())
                except (OSError, Blocked):
                    pass  # The other eligible game windows can still authorize this batch.
            try:self.lease.begin(handles,settings)
            except Blocked:
                self.wait_until=now+.6
                return
            self.batch_since=now
            self.batch_policy=self.input_policy(settings)
            self.opened=True
        s=self.active=self.streams[name]
        if name=="throne":
            self.throne_dispatch=self.throne_intent(c)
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
                        affected=[g for g in GAMES if c[g]["enabled"]]
                        for g in GAMES:c[g].update(enabled=False,paused=False)
                        atomic(ROOT/"config.json",c)
                    for game in affected:
                        self.journal.record(game,"紧急停止","F12 已停止所有输入")
                    break
                c=config(ROOT)
                dual_enabled=any(c[g]["enabled"] for g in DUAL_GAMES)
                if dual_enabled and not self.dual_observing and self.ensure_observer:
                    self.ensure_observer()
                self.dual_observing=dual_enabled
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
        Scheduler(ensure_observer=observer.launch).loop()
    finally:
        lease.close()


if __name__=="__main__":
    main()
