"""Persistence, operator intent and history shared by the board and the input scheduler."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
from uuid import uuid4
import msvcrt
import psutil

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE / "runtime" / "v2"
GAMES = ("deskrawl","tbh")
MODES = {"deskrawl":("gray4","rift50"),"tbh":("plague20","torment39")}
DEFAULTS = dict(deskrawl_minutes=10, deskrawl_auto_chests=False, tbh_minutes=10, tbh_auto_corrode=False,
                immediate=True, tbh_free=14,
                idle_seconds=50, focus="global", restore=True, notify=True,
                deskrawl_mode="rift50", tbh_mode="plague20")
RANGES = {"deskrawl_minutes":(1,1440),"tbh_minutes":(1,1440),"tbh_free":(1,105),"idle_seconds":(0,3600)}
CHOICES = {"focus":("global","games"), **{g+"_mode":m for g,m in MODES.items()}}
CHEST_ACTION = "warehouse-chests-deskrawl"
VALID = {action+"-"+game for action in ("start","pause","resume","stop") for game in (*GAMES,"both")} | {CHEST_ACTION}


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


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
    out=dict(DEFAULTS)
    for key,value in raw.items():
        if key not in DEFAULTS:continue
        if key in CHOICES:
            valid=value in CHOICES[key]
        elif key in RANGES:
            low,high=RANGES[key]
            valid=type(value) is int and low<=value<=high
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
    return {"ok":True,"message":"双游戏设置已保存"}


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
    games=GAMES if who=="both" else (who,)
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
        elif who!="both":
            raise ValueError("该助手尚未启动")
    return c


def request(action):
    from . import control
    try:
        if action not in VALID:raise ValueError("无效操作")
        with locked(ROOT):
            c=config(ROOT)
            live=running()
            if not live and action.startswith(("start-","resume-")):
                if control.active():raise ValueError("旧版灰 4 助手仍在运行，请先停止旧助手")
                if action.startswith("start-"):
                    for g in GAMES:
                        if action in ("start-both","start-"+g) and c[g]["paused"]:
                            # A stopped process cannot be resumed implicitly with stale intent.
                            c[g]["enabled"]=False
                # A new launch must not silently resume an unrelated crashed worker.
                target=action.split("-")[1]
                for g in GAMES:
                    if target not in ("both",g) and c[g]["enabled"]:c[g]["paused"]=True
            if action==CHEST_ACTION:
                status=read(ROOT/"status.json").get("deskrawl",{})
                route=read(ROOT/"deskrawl"/"route.json")
                trip=read(ROOT/"deskrawl"/"gray4.json")
                if (route.get("session_mode")!="gray4" or route.get("target")!="gray4"
                        or trip.get("stage")!="farm" or status.get("hold") or status.get("passive")
                        or (trip.get("chest_job") or {}).get("active")):
                    raise ValueError("请等桌破回到灰 4 战斗，再开始清理仓库宝箱")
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


class Journal:
    def __init__(self, folder):
        self.folder=folder
        folder.mkdir(exist_ok=True,parents=True)
        with closing(sqlite3.connect(folder/"events.sqlite3")) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")

    def record(self,game,kind,detail,**fields):
        payload=dict(fields,when=stamp(),game=game,kind=str(kind),detail=str(detail))
        line=json.dumps(payload,ensure_ascii=False,allow_nan=False,default=str)
        with closing(sqlite3.connect(self.folder/"events.sqlite3",timeout=3)) as db, db:
            db.execute("INSERT INTO events(payload) VALUES (?)",(line,))
        print(line,flush=True)


def snapshot(folder):
    state=read(folder/"status.json")
    try:
        c=config(folder)
    except ValueError:
        c=normalized({})
        return {"settings":c,"events":history(folder),**{g:{"enabled":False,"phase":"配置读取异常"} for g in GAMES}}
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
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=sorted(VALID))
    response=request(parser.parse_args().action)
    print(response["message"])
    raise SystemExit(0 if response["ok"] else 1)
