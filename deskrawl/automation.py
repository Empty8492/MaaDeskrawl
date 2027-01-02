"""Persistence, operator intent and history shared by the board and the input scheduler."""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import contextmanager, closing
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import threading
import time
from uuid import uuid4
import msvcrt
import psutil

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE / "runtime" / "v2"
DUAL_GAMES = ("deskrawl", "tbh")
GAMES = (*DUAL_GAMES, "throne")
TARGETS = {**{game: (game,) for game in GAMES}, "both": DUAL_GAMES, "all": GAMES}
MODES = {"deskrawl":("gray4","rift50"),"tbh":("plague20","torment39"),
         "throne":("observe","daily","push")}
THRONE_SKILLS = ("狂战士/旋风斧", "狂战士/战吼", "圣光祭司/圣光束缚", "圣光祭司/圣光鼓舞",
                 "赤焰法师/龙破炎波", "赤焰法师/炽光击阵", "暗夜游侠/穿刺重箭", "暗夜游侠/疾风连射",
                 "冰霜法师/冰霜新星", "冰霜法师/寒冰牢笼")
DEFAULTS = dict(deskrawl_minutes=10, deskrawl_auto_chests=False, tbh_minutes=10, tbh_auto_corrode=False,
                immediate=True, tbh_free=14,
                idle_seconds=50, focus="global", restore=True, notify=True,
                deskrawl_mode="rift50", tbh_mode="plague20", throne_mode="observe",
                throne_minutes=10, throne_free=10, throne_audit=False, throne_eggs=False,
                throne_collect=False, throne_forge=False, throne_skills=False, throne_skill_once=0,
                throne_skill_daily=0, throne_gold_floor=0, throne_skill_allow=[])
RANGES = {"deskrawl_minutes":(1,1440),"tbh_minutes":(1,1440),"tbh_free":(1,105),"idle_seconds":(0,3600),
          "throne_minutes":(1,1440), "throne_free":(0,200)}
CHOICES = {"focus":("global","games"), **{g+"_mode":m for g,m in MODES.items()}}
CHEST_ACTION = "warehouse-chests-deskrawl"
VALID = {action+"-"+target for action in ("start","pause","resume","stop") for target in TARGETS} | {CHEST_ACTION}


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def throne_frame_stale(state, now=None):
    if state.get("frame_stale"):
        return True
    try:
        seen=datetime.fromisoformat(state["last_frame_at"]).timestamp()
        age=(time.time() if now is None else now)-seen
        return age < -3 or age > 30
    except (KeyError,TypeError,ValueError,OverflowError,OSError):
        return True


def atomic(path, record):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name("."+path.name+"."+uuid4().hex+".tmp")
    tmp.write_text(json.dumps(record,ensure_ascii=False,allow_nan=False),encoding="utf8")
    for retry in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if retry==5: raise
            time.sleep(.025)


def read(path):
    try:
        v=json.loads(path.read_text(encoding="utf8"))
        return v if isinstance(v,dict) else {}
    except (OSError,ValueError):
        return {}


@contextmanager
def locked(folder):
    folder.mkdir(exist_ok=True,parents=True)
    with (folder/"config.lock").open("a+b") as f:
        f.seek(0)
        msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
        yield


def normalized(raw):
    if not isinstance(raw,dict):
        raise ValueError("设置格式不正确")
    out=dict(DEFAULTS, throne_skill_allow=[])
    for key,value in raw.items():
        if key not in DEFAULTS:continue
        if key in CHOICES:
            valid=value in CHOICES[key]
        elif key in RANGES:
            low,high=RANGES[key]
            valid=type(value) is int and low<=value<=high
        elif key in ("throne_skill_once", "throne_skill_daily", "throne_gold_floor"):
            valid=type(value) is int and value>=0
        elif key=="throne_skill_allow":
            valid=isinstance(value,list) and all(item in THRONE_SKILLS for item in value)
            if valid:
                value=list(dict.fromkeys(value))
        else:
            valid=type(value) is bool
        if not valid:raise ValueError(f"配置无效 · {key}")
        out[key]=value
    return out


def config(folder):
    path=folder/"config.json"
    c=read(path)
    if not c and path.exists():
        # A Windows reader may briefly lose access while another process
        # replaces the file. Never substitute cached input permission.
        for delay in (.01,.025,.05):
            time.sleep(delay)
            c=read(path)
            if c:break
        if not c:raise ValueError("自动化设置不可读，暂停输入")
    c["settings"]=normalized(c.get("settings",{}))
    for game in GAMES:
        c.setdefault(game,dict(enabled=False,paused=False,session=""))
    return c


def save_settings(folder,values):
    with locked(folder):
        c=config(folder)
        if not isinstance(values,dict):raise ValueError("设置格式不正确")
        c["settings"]=normalized({**c["settings"],**values})
        atomic(folder/"config.json",c)
    return {"ok":True,"message":"助手设置已保存"}


def running(folder=ROOT):
    pid=read(folder/"status.json").get("pid")
    if type(pid) is not int or pid<=0:return False
    try:
        proc=psutil.Process(pid)
        return proc.is_running() and "deskrawl.scheduler" in proc.cmdline() and Path(proc.cwd()).resolve()==BASE
    except (psutil.Error,OSError):
        return False

def change(c,action,active=False):
    if action not in VALID:raise ValueError("无效操作")
    if action==CHEST_ACTION:
        entry=c["deskrawl"]
        if not active or not entry["enabled"] or entry["paused"] or c["settings"]["deskrawl_mode"]!="gray4":
            raise ValueError("请先启动桌破灰 4，待战斗画面稳定后再清理仓库")
        if entry.get("chest_request"):
            raise ValueError("已排队清理仓库宝箱")
        entry["chest_request"]=uuid4().hex
        return c
    verb,who=action.split("-")
    games=TARGETS[who]
    now=time.time()
    for name in games:
        current=c[name]
        if verb=="start":
            if not current["enabled"]:
                current.pop('resume_token',None)
                current.pop('resumed',None)
                current.update(enabled=True,paused=False,session=uuid4().hex,started=now)
            elif current.get('paused') and len(games)==1:
                raise ValueError("该游戏已暂停，请使用继续")
        elif verb=="stop":
            current.pop("chest_request",None)
            current.update(enabled=False,paused=False)
        elif current["enabled"]:
            current["paused"]=verb=="pause"
            if verb=="resume":current["resume_token"]=uuid4().hex
        elif len(games)==1:
            raise ValueError("该助手尚未启动")
    return c


def request(action, *, guard=None, keep_session=False):
    from . import control
    try:
        if action not in VALID:raise ValueError("无效操作")
        with locked(ROOT):
            c=config(ROOT)
            live=running()
            if guard is not None:
                guard(c,live)
            if keep_session:
                game=action.removeprefix("start-")
                if guard is None or game not in GAMES:
                    raise ValueError("继续原会话需要核实交接")
                old=c[game]
                if (old["enabled"] or old["paused"] or not old.get("session")
                        or type(old.get("started")) not in (int,float)
                        or (game!="throne" and old.get("resume_token")!=old.get("resumed"))):
                    raise ValueError("上一会话仍需核实")
            if action!=CHEST_ACTION:
                target_games=TARGETS[action.split("-")[1]]
                if (live and "throne" in target_games and action.startswith(("start-", "resume-"))
                        and "throne" not in read(ROOT/"status.json")):
                    raise ValueError("当前调度器为双游旧版，请停止旧助手后启动新版调度器")
            if not live and action.startswith(("start-","resume-")):
                if control.active():raise ValueError("旧版灰 4 助手仍在运行，请先停止旧助手")
                if action.startswith("start-"):
                    for g in target_games:
                        if c[g]["paused"]:
                            # A stopped process cannot be resumed implicitly with stale intent.
                            c[g]["enabled"]=False
                # A new launch must not silently resume an unrelated crashed worker.
                for g in GAMES:
                    if g not in target_games and c[g]["enabled"]:c[g]["paused"]=True
            if action==CHEST_ACTION:
                status=read(ROOT/"status.json").get("deskrawl",{})
                route=read(ROOT/"deskrawl"/"route.json")
                trip=read(ROOT/"deskrawl"/"gray4.json")
                if (route.get("session_mode")!="gray4" or route.get("target")!="gray4"
                        or trip.get("stage")!="farm" or status.get("hold") or status.get("passive")
                        or (trip.get("chest_job") or {}).get("active")):
                    raise ValueError("请等桌破回到灰 4 战斗，再开始清理仓库宝箱")
            if keep_session:
                old.update(enabled=True,paused=False)
            else:
                change(c,action,live)
            atomic(ROOT/"config.json",c)
            if action==CHEST_ACTION:
                return {"ok":True,"message":"已排队清理仓库宝箱，等待空闲后回城"}
            if action.startswith(("start-","resume-")) and not live:
                with (ROOT/"worker.log").open("ab") as log:
                    process=subprocess.Popen([str(BASE/".venv/Scripts/python.exe"),"-B","-X","utf8","-u","-m","deskrawl.scheduler"],
                        cwd=BASE,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
                for _ in range(60):
                    if process.poll() is not None:raise ValueError("调度器未启动，请查看运行日志")
                    if running():break
                    time.sleep(.1)
                else:raise ValueError("调度器启动尚未确认")
        return {"ok":True,"message":{"start":"已提交启动请求","pause":"已请求暂停输入","stop":"已请求停止助手，游戏继续运行","resume":"已请求重新核验并继续"}[action.split("-")[0]]}
    except (ValueError,OSError) as exc:
        return {"ok":False,"message":str(exc)}


def history(folder,limit=1500):
    file=folder/"events.sqlite3"
    if not file.is_file():return []
    try:
        import contextlib
        with contextlib.closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro",uri=True,timeout=.2)) as db:
            return [json.loads(r[0]) for r in db.execute("SELECT payload FROM events ORDER BY id DESC LIMIT ?",(limit,))]
    except (sqlite3.Error,ValueError,OSError):
        return []


def _journal_busy(error):
    code = getattr(error, "sqlite_errorcode", 0) & 0xff
    return code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


class Journal:
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(exist_ok=True, parents=True)
        self._outbox = folder / "events-pending"
        self._pending = deque(sorted(self._outbox.glob("*.json")))
        self._lock = threading.Lock()
        self._schema_ready = False
        try:
            self._write()
        except sqlite3.OperationalError as error:
            if not _journal_busy(error):
                raise
        if self._pending:
            self._start_replay()

    def _write(self, line=None, delivery_key=None):
        # The context commits inside the guarded operation and rolls back on a busy commit.
        with closing(sqlite3.connect(self.folder / "events.sqlite3", timeout=.05)) as db, db:
            if not self._schema_ready:
                db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
            if delivery_key is not None:
                # The delivery marker commits with the event so replay can survive an exit before unlink.
                db.execute("CREATE TABLE IF NOT EXISTS journal_deliveries(delivery_key TEXT PRIMARY KEY) WITHOUT ROWID")
                inserted = db.execute(
                    "INSERT INTO journal_deliveries(delivery_key) VALUES (?) ON CONFLICT(delivery_key) DO NOTHING",
                    (delivery_key,),
                ).rowcount
                if not inserted:
                    line = None
            if line is not None:
                db.execute("INSERT INTO events(payload) VALUES (?)", (line,))
        self._schema_ready = True

    def _start_replay(self):
        threading.Thread(target=self._replay, name="event-journal-replay", daemon=True).start()

    def _defer(self, line, delivery_key):
        path = self._outbox / f"{time.time_ns()}-{uuid4().hex}.json"
        atomic(path, dict(line=line, delivery_key=delivery_key or f"pending:{path.stem}"))
        self._pending.append(path)
        if len(self._pending) == 1:
            self._start_replay()

    def _replay(self):
        reported = False
        while True:
            with self._lock:
                path = self._pending[0]
            try:
                event = json.loads(path.read_text(encoding="utf8"))
                self._write(event["line"], event["delivery_key"])
                path.unlink(missing_ok=True)
            except FileNotFoundError:
                # Another Journal may already have delivered and removed this file.
                pass
            except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as error:
                if not reported and not _journal_busy(error):
                    logging.getLogger(__name__).warning("事件记录暂无法写入 %s · %s", path.name, error)
                    reported = True
                time.sleep(.2)
                continue

            reported = False
            with self._lock:
                self._pending.popleft()
                if not self._pending:
                    return

    def record(self, game, kind, detail, **fields):
        payload = dict(fields, when=stamp(), game=game, kind=str(kind), detail=str(detail))
        line = json.dumps(payload, ensure_ascii=False, allow_nan=False, default=str)
        # TBH may retry the same receipt before it is visible in SQLite.
        loot_key = fields.get("loot_key")
        delivery_key = f"loot:{loot_key}" if game == "tbh" and isinstance(loot_key, str) and loot_key else None
        with self._lock:
            defer = bool(self._pending)
            if not defer:
                try:
                    self._write(line, delivery_key)
                except sqlite3.OperationalError as error:
                    if not _journal_busy(error):
                        raise
                    defer = True
            if defer:
                self._defer(line, delivery_key)
        print(line, flush=True)


def snapshot(folder):
    from .throne_ledger import snapshot as throne_book
    state=read(folder/"status.json")
    try:
        c=config(folder)
    except ValueError:
        c=normalized({})
        return {"settings":c,"events":history(folder),
                **{g:{"enabled":False,"phase":"配置读取异常"} for g in DUAL_GAMES},
                "throne":{"enabled":False,"phase":"配置读取异常","book":throne_book(folder)}}
    result={"settings":c["settings"],"events":history(folder)}
    live=running(folder)
    try:
        stale=time.time()-datetime.fromisoformat(state["updated_at"]).timestamp()>12
    except (KeyError,ValueError,TypeError):
        stale=True
    for g in GAMES:
        worker=state.get(g,{})
        wanted=c[g]
        active=live and wanted["enabled"]
        paused=bool(active and (wanted["paused"] or worker.get("hold")))
        current=dict(worker,enabled=active,paused=paused,stale=not active or stale)
        if not active:
            current.update(phase="已停止" if not wanted["enabled"] else "未连接",next_at=None)
        elif paused:
            current.update(phase="需核对" if worker.get("hold") else "已暂停",next_at=None)
        result[g]=current
    result["throne"]["book"]=throne_book(folder)
    result["throne"]["frame_stale"]=not result["throne"]["enabled"] or throne_frame_stale(result["throne"])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=sorted(VALID))
    response=request(parser.parse_args().action)
    print(response["message"])
    raise SystemExit(0 if response["ok"] else 1)
