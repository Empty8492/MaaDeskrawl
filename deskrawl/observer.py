"""Local, input-disabled capture of two transparent Unity windows."""
from __future__ import annotations

import argparse
import json
import msvcrt
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import traceback

import cv2
import numpy as np
import psutil

from . import vision as vis
from .device import DATA, ROOT, Device, Blocked, USER, save
from .farm import stamp, write_atomic
from .lootreader import LootReader
from .tbh_log import TBHLog, visible_chests
from .sale_receipts import SaleReceipts


DIRECTORY=DATA/'observer'
GAMES={'Deskrawl':'deskrawl','TaskBarHero':'tbh'}


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return {}


def running():
    pid=read_json(DIRECTORY/'status.json').get('pid')
    if not isinstance(pid,int):return False
    try:
        proc=psutil.Process(pid)
        return proc.is_running() and 'deskrawl.observer' in proc.cmdline() and Path(proc.cwd()).resolve()==ROOT
    except (psutil.Error,OSError):
        return False


class Motion:
    def __init__(self):
        self.last=None
        self.changed=None

    def update(self,frame,now):
        h,w=frame.shape[:2]
        if h<250 or w<250:
            return '尺寸不支持'
        # Use only the battle strip. Notification changes must not mask a frozen hero.
        strip=frame[h-164:h-28,w//4:3*w//4]
        reduced=cv2.resize(strip,(192,44),interpolation=cv2.INTER_AREA)
        if (reduced.max(axis=2)>38).mean()<.012:
            return '未看到战斗区域'
        previous=self.last
        self.last=reduced
        if previous is None:
            self.changed=now
            return '正在核对画面'
        if (cv2.absdiff(previous,reduced).max(axis=2)>22).mean()>.018:
            self.changed=now
            return '画面活动中'
        if now-self.changed>90:
            return '画面停滞超过 90 秒'
        return '画面活动中' if now-self.changed<5 else '等待画面变化'


class Stream:
    """Own visual history for exactly one game. No Win32 input path."""
    def __init__(self,game):
        self.game=game
        self.motion=Motion()
        self.reader=TBHLog(observe_clipped_clears=True) if game=='TaskBarHero' else LootReader()
        self.state=dict(phase='等待画面',level=None,bag=None,loot=None,frames=0,
                        clears=0,obtained=0,visible_sales=0,sale_gold=0)
        self.first=True
        self.alarm=None
        self.sales=SaleReceipts(baseline_first=True) if game=='Deskrawl' else None
        self.last_clear=None
        self.slow=False
        self.last_bag=None
        self.chests=None
        self.card_observation=None

    def observe(self,im,now):
        record=self.state
        record['frames']+=1
        record['updated_at']=stamp()
        motion=self.motion.update(im,now)
        record['phase']=motion
        events=[]
        if self.game=='TaskBarHero':
            events=self.reader.update(im)
            chests=visible_chests(im)
            if self.card_observation==chests and self.chests!=chests:
                self.chests=chests
                record['chests']=list(chests)
                if chests:events.append(dict(kind='可见宝箱',detail='、'.join(chests)+' · 仅观察'))
            self.card_observation=chests
            for e in events:
                if e.get('level'):
                    record['level']=e['level']
                    self.last_clear=now
                    if not self.first:record['clears']+=1
                if e.get('loot'):
                    record['loot']=e['loot']
                    if not self.first:record['obtained']+=1
                if e['kind']=='背包已满':
                    record['bag']='已见满包提示'
            if self.last_clear is not None:
                slow=now-self.last_clear>300
                if slow and not self.slow:
                    events.append(dict(kind='提醒',detail='5 分钟未见新的通关提示，请检查当前关卡或提示可见性。'))
                self.slow=slow
            record['detail']=f"新增通关 {record['clears']} 次 · 获得 {record['obtained']} 条 · 最近 {record['loot'] or '—'}"
            if self.chests:record['detail']+='\n可见 '+'、'.join(self.chests)
            if self.slow:record['detail']='5 分钟未见通关提示 · 请检查游戏'
        elif im.shape[:2]==vis.SHAPE:
            from . import rift_vision as rift
            if rift.hud(im) or rift.win(im):
                record['level']=rift.RIFT
                record['phase']='裂隙 50 结算' if rift.win(im) else motion
            else:
                record['level']=None
                if vis.lava(im) and motion=='画面活动中':record['phase']='火山战斗画面活动中'
            if vis.combat_log(im) and vis.repeat(im):record['detail']='已看到原生重复关卡'
            else:record['detail']='独立窗口采集'
            bag=vis.bag(im)
            if bag and bag.count is not None and vis.counter(im,self.reader)==bag.count:
                record['bag']=f'{bag.count}/60'
                if self.last_bag!=bag.count:
                    events.append(dict(kind='背包',detail=record['bag']))
                self.last_bag=bag.count
            else:
                record['bag']=None
            for receipt in self.sales.update(im):
                if self.first:continue
                record['visible_sales']+=1
                record['sale_gold']+=receipt['gold']
                events.append(dict(kind='原生出售',detail=f"{receipt['name']} · {receipt['gold']} 金币",**receipt))
        else:
            record.update(phase='画面尺寸未标定',detail='仅读取窗口状态',bag=None)
        alarm=motion if motion in ('画面停滞超过 90 秒','未看到战斗区域','尺寸不支持') else None
        if alarm and alarm!=self.alarm:events.append(dict(kind='提醒',detail=alarm))
        self.alarm=alarm
        if self.first:
            for e in events:e.update(snapshot=True,kind='初见 · '+e['kind'])
            self.first=False
        return dict(record),events


def stream_worker(game,updates,stop):
    device=None
    stream=None
    fault=None
    while not stop.is_set():
        started=time.monotonic()
        try:
            if device is None:
                stream=Stream(game)
                device=Device(game=game,control=False)
                if device.control:raise RuntimeError('观察连接不允许输入')
            before=USER.GetForegroundWindow()
            im=device.frame()
            after=USER.GetForegroundWindow()
            info,events=stream.observe(im,started)
            info.update(hwnd=device.hwnd,size=list(im.shape[1::-1]))
            if info['frames']==1 or any(row['kind']=='通关' for row in events):
                # Only a rolling game strip, no screenshot of the desktop behind it.
                save(DIRECTORY/(game+'-latest.png'),im[-355:])
            if info['frames']%36==0:save(DIRECTORY/(game+'-current.png'),im[-355:])
            updates.put((game,info,events,before!=after))
            fault=None
            stop.wait(max(.02,.84-(time.monotonic()-started)))
        except Exception as exc:
            reason=str(exc) if isinstance(exc,Blocked) else type(exc).__name__
            if reason!=fault:
                traceback.print_exc()
                updates.put((game,dict(phase='连接暂停',updated_at=stamp(),detail=reason,hwnd=None),
                             [dict(kind='提醒',detail=reason)],False))
            fault=reason
            device=None
            stop.wait(5)


def append_event(path,record):
    with path.open('a',encoding='utf8') as f:
        f.write(json.dumps(record,ensure_ascii=False)+'\n')


def foreground_name(handle,state):
    return next((game for game,tag in GAMES.items()
                 if handle and state.get(tag,{}).get('hwnd')==handle),'其他')


def watch(limit=None):
    DIRECTORY.mkdir(parents=True,exist_ok=True)
    lease=(DIRECTORY/'watch.lock').open('a+b')
    lease.seek(0)
    try:msvcrt.locking(lease.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        lease.close()
        return
    (DIRECTORY/'STOP').unlink(missing_ok=True)
    (DIRECTORY/'no-focus').touch()
    cv2.setNumThreads(1)
    stop=threading.Event()
    updates=queue.Queue()
    state=dict(pid=os.getpid(),phase='独立观察 · 两个窗口均禁用输入',started_at=stamp(),
               frames=0,focus_switches=0,direct_switches=0,during_capture=0,
               samples=0,foreground='其他',deskrawl={},tbh={})
    start=time.monotonic()
    last=USER.GetForegroundWindow()
    previous=0
    log=DIRECTORY/'events.jsonl'
    workers=[]
    for game in GAMES:
        task=threading.Thread(target=stream_worker,args=(game,updates,stop),daemon=True)
        task.start()
        workers.append(task)
    try:
        while not (DIRECTORY/'STOP').exists():
            now=time.monotonic()
            if limit and now-start>=limit:break
            while not updates.empty():
                game,obs,events,changed=updates.get_nowait()
                state[GAMES[game]]=obs
                if obs.get('hwnd'):state['frames']+=1
                if changed:state['during_capture']+=1
                for row in events:
                    append_event(log,dict(when=stamp(),game=game,session=state['started_at'],**row))
            current=USER.GetForegroundWindow()
            state['samples']+=1
            state['foreground']=foreground_name(current,state)
            if last!=current:
                old=foreground_name(last,state)
                new=state['foreground']
                if old in GAMES and new in GAMES:state['direct_switches']+=1
                state['focus_switches']+=1
                append_event(log,dict(when=stamp(),game='观察器',kind='前台变化',detail=f'{old} → {new}'))
                last=current
            if now-previous>=1:
                state.update(updated_at=stamp(),seconds=round(now-start,1))
                write_atomic(DIRECTORY/'status.json',state)
                previous=now
            stop.wait(.08)
    finally:
        stop.set()
        for worker in workers:worker.join(2)
        state.update(updated_at=stamp(),phase='观察已停止')
        write_atomic(DIRECTORY/'status.json',state)
        lease.close()


def launch():
    DIRECTORY.mkdir(parents=True,exist_ok=True)
    if running():return
    with (DIRECTORY/'watch.log').open('ab') as out:
        subprocess.Popen([str(ROOT/'.venv/Scripts/python.exe'),'-B','-u','-X','utf8','-m','deskrawl.observer','watch'],
            cwd=ROOT,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['watch','start','stop','board'])
    parser.add_argument('--seconds',type=int)
    opts=parser.parse_args()
    if opts.action=='watch':watch(opts.seconds)
    elif opts.action=='stop':
        DIRECTORY.mkdir(parents=True,exist_ok=True)
        (DIRECTORY/'STOP').touch()
    else:
        if opts.action=='start' or not (DIRECTORY/'STOP').exists():
            launch()
        if opts.action=='board':
            from .dashboard import main
            main()
