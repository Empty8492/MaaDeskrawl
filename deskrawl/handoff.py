"""Identify a periodic TBH chest event using the two first-party visual streams."""
from datetime import datetime
import json
from pathlib import Path


def event_time(row):
    try:return datetime.fromisoformat(row['when']).timestamp()
    except (TypeError,ValueError,KeyError):return 0


def recent(path: Path):
    try:
        with path.open('rb') as f:
            end=f.seek(0,2)
            f.seek(max(0,end-512*1024))
            lines=f.readlines()
    except OSError:return []
    rows=[]
    for line in lines:
        try:r=json.loads(line)
        except (UnicodeError,ValueError):continue
        if isinstance(r,dict) and event_time(r)>0:rows.append(r)
    return rows


def periodic_chest(rows,now):
    """The latest foreground change must be Deskrawl -> TBH. Ignore manual switches.

    Require visible loot in the seconds following the switch, prior evidence
    of a chest card and a matching recurrence at a 15 minute interval.
    """
    changes=[(event_time(r),r['detail']) for r in rows
             if r.get('game')=='观察器' and r.get('kind')=='前台变化' and r.get('detail')]
    if not changes:return None
    at,transition=changes[-1]
    if transition!='Deskrawl → TaskBarHero' or not 50<=now-at<=300:return None
    cards=[event_time(r) for r in rows
           if r.get('game')=='TaskBarHero' and r.get('kind')=='可见宝箱']
    if not any(0<=at-t<=900 for t in cards):return None
    loot=[event_time(r) for r in rows if r.get('game')=='TaskBarHero' and
          r.get('kind')=='获得' and r.get('loot') and '宝箱' not in r['loot']]
    def opened(t):
        return any(0<=item-t<=8 for item in loot)
    if not opened(at):return None
    if not any(name.endswith('→ TaskBarHero') and opened(t) and
               any(abs((at-t)-n*900)<=8 for n in (1,2,3)) for t,name in changes[:-1]):
        return None
    return int(at)


def hand_back_once(farm):
    """Opt-in. Request focus once, never click an inert point or a covered window."""
    import time
    import psutil
    from .device import DATA, USER, idle_seconds, process_id
    from .farm import pause
    folder=DATA/'observer'
    if not (folder/'return-after-chest').exists():return False
    if (folder/'STOP').exists() or (DATA/'PAUSE').exists() or (DATA/'STOP').exists():return False
    if farm.session.get('pending_item') or farm.session.get('stage') in ('hold','native'):return False
    if idle_seconds()<50:return False
    try:
        view=json.loads((folder/'status.json').read_text(encoding='utf8'))
        if '停止' in view.get('phase','') or not psutil.pid_exists(view.get('pid',-1)):return False
        game=view['tbh']
        hwnd=game['hwnd']
        if not hwnd or view['foreground']!='TaskBarHero' or USER.GetForegroundWindow()!=hwnd:return False
        if not 0<=time.time()-datetime.fromisoformat(game['updated_at']).timestamp()<=5:return False
        if psutil.Process(process_id(hwnd)).name().lower()!='taskbarhero.exe':return False
        if view['deskrawl']['hwnd']!=farm.dev.hwnd:return False
        if not USER.IsWindowVisible(farm.dev.hwnd) or USER.IsIconic(farm.dev.hwnd):return False
        if process_id(farm.dev.hwnd)!=farm.dev.pid:return False
        event=periodic_chest(recent(folder/'events.jsonl'),time.time())
        if not event:return False
        marker=folder/'last-return'
        if marker.is_file() and marker.read_text(encoding='ascii')==str(event):return False
        if any((DATA/name).exists() for name in ('STOP','PAUSE')):return False
        marker.write_text(str(event),encoding='ascii')
        if USER.GetForegroundWindow()!=hwnd or idle_seconds()<50:return False
        if (folder/'STOP').exists() or any((DATA/name).exists() for name in ('STOP','PAUSE')):return False
        USER.SetForegroundWindow(farm.dev.hwnd)
        pause(.55)
        ok=farm.dev.front()
        farm.db.note('TBH 开箱后已交还灰 4，重新核验画面。' if ok else '系统未切换前台，本次不重试。')
        return ok
    except (OSError,KeyError,TypeError,ValueError,psutil.Error):
        return False
