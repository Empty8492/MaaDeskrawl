"""Local operator controls. No games are started, closed or restarted here."""
import json
import os
import time
import sys
import subprocess
from pathlib import Path
import psutil

BASE=Path(__file__).resolve().parents[1]
RUNTIME=BASE/'runtime'
STORAGE_VERSION='whitelist-single-1'

def archive_legacy_deposit(directory):
    """Archive a previous bulk deposit only on a later explicit, locked start."""
    path=directory/'session.json'
    if not path.is_file():return False
    session=json.loads(path.read_text(encoding='utf8'))
    if session.get('stage')!='deposit' or session.get('pending_item') or session.get('pending_deposit'):
        return False
    key=session.get('id')
    if (not isinstance(key,str) or len(key)!=32 or not all(c in '0123456789abcdef' for c in key)
        or not session.get('checking_pages') or not session.get('pre') or session.get('storage_version')):
        return False
    target=directory/'trips'/key/'manual-takeover.json'
    if target.exists() or not (target.parent/'store-1-after.png').is_file():
        return False
    path.rename(target)
    return True

def resume():
    if not active():return '助手未在运行。'
    try:
        data=json.loads((RUNTIME/'status.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return '当前版本未确认，保持暂停。'
    if data.get('storage_version')!=STORAGE_VERSION:
        return '旧版收存不能直接继续。请先停止旧版灰 4 助手，再启动新版。游戏不会关闭。'
    (RUNTIME/'PAUSE').unlink(missing_ok=True)
    return '已解除暂停，请切回灰 4。'

def active():
    try:
        data=json.loads((RUNTIME/'status.json').read_text(encoding='utf-8'))
        process=psutil.Process(int(data['pid']))
        return (process.is_running() and 'deskrawl.farm' in process.cmdline() and
                Path(process.cwd()).resolve()==BASE)
    except (OSError, KeyError, ValueError, psutil.Error):
        return False

def overflow_id(directory):
    """Only a completed warehouse-full handoff can be archived by the operator."""
    try:
        session=json.loads((directory/'session.json').read_text(encoding='utf-8'))
        key=session['id']
        if (session.get('stage')=='native' and session.get('no_space') is True
                and isinstance(key,str) and len(key)==32
                and all(ch in '0123456789abcdef' for ch in key)):
            return key
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None

def archive_overflow(directory, expected):
    # Called only under the worker lock, after an explicit "after-space" start.
    if not expected or overflow_id(directory)!=expected:
        raise ValueError('仓满记录已变化，已取消重新开始。')
    target=directory/'trips'/expected/'warehouse-full.json'
    target.parent.mkdir(exist_ok=True,parents=True)
    if target.exists():
        raise FileExistsError('该趟已有仓满存档，保留当前记录。')
    (directory/'session.json').rename(target)

def start(after_space=False):
    RUNTIME.mkdir(exist_ok=True)
    from . import automation
    if RUNTIME == BASE/'runtime' and automation.running():
        return '新版调度器已运行，请在看板操作灰 4 或裂隙。'
    if active():
        return '请先停止助手，确认仓库已腾出空间后再重新开始。' if after_space else '助手已经在运行。'
    key=overflow_id(RUNTIME)
    if after_space and not key:
        return '没有已完成的仓满记录，保留原进度。'
    if key and not after_space:
        return '上次仓库已满，仍不收存。手动整理好仓库后请使用「腾出仓位后重新刷灰4」。'
    marker=RUNTIME/'STOP'
    (RUNTIME/'PAUSE').unlink(missing_ok=True)
    if marker.exists():marker.unlink()
    tag=time.strftime('app-%Y%m%d-%H%M%S')
    with (RUNTIME/(tag+'.log')).open('ab') as out:
        arguments=[str(BASE/'.venv'/'Scripts'/'python.exe'),'-B','-X','utf8','-u','-m','deskrawl.farm','--start']
        if after_space:
            arguments.extend(['--after-space',key])
        child=subprocess.Popen(arguments,
            cwd=BASE,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
    for _ in range(30):
        if child.poll() is not None:
            return f'启动未完成，请检查 runtime/{tag}.log。'
        if active():
            return '助手已启动。请切回灰 4 窗口。'
        time.sleep(.2)
    return '正在连接游戏，可在「查看灰4记录」查看状态。'

def main():
    RUNTIME.mkdir(exist_ok=True)
    action=sys.argv[1]
    from . import automation
    if action in ('pause','stop','resume') and automation.running():
        print(automation.request(action+'-deskrawl')['message'])
        return
    if action=='start' and not active() and not overflow_id(RUNTIME):
        automation.save_settings(automation.ROOT, {'deskrawl_mode':'gray4'})
        print(automation.request('start-deskrawl')['message'])
        return
    if action=='stop':
        (RUNTIME/'STOP').touch()
        print('已请求停止助手，游戏继续运行。')
    elif action=='pause':
        (RUNTIME/'PAUSE').touch()
        print('已暂停输入。')
    elif action=='resume':print(resume())
    elif action in ('return-after-chest','manual-focus'):
        setting=RUNTIME/'observer'/'return-after-chest'
        setting.parent.mkdir(parents=True,exist_ok=True)
        if action=='return-after-chest':
            setting.touch()
            print('仅限检测到 TBH 定时开箱并空闲 50 秒后，尝试交回灰 4 一次。')
        else:
            setting.unlink(missing_ok=True)
            print('已启用手动切回灰 4。')
    elif action=='start':print(start())
    elif action=='after-space':print(start(after_space=True))
    else:raise ValueError('Unknown action')

if __name__=='__main__':
    main()
