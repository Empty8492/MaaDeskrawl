"""Local dashboard with optional read-only community market queries."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

from .board_data import BoardData
from .loot_icons import LootIcons

BASE = Path(__file__).resolve().parents[1]
UI = BASE / 'board-ui' / 'dist' / 'index.html'
WEB_CONSOLE = 'https://maa-deskrawl-live.empty8492.chatgpt.site'


def safe_cell(value):
    text = '' if value is None else str(value)
    if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t','\r','\n')):
        return "'" + text
    return text


class BoardAPI:
    """Explicit bridge. The page can never send a path or a shell command."""
    def __init__(self, directory: Path, *, readonly=False):
        self._dir = directory
        self._readonly = readonly
        self._lock = threading.RLock()
        self._games_lock = threading.Lock()
        self._games_status = {'busy': False}
        self._reader = BoardData(directory)
        self._art = LootIcons(directory)
        from .harvest_book import HarvestBook
        self._book=HarvestBook(directory,online=not readonly and directory.resolve()==(BASE/'runtime').resolve())
        self._icon_keys = None
        self._icons = {}
        self._prefs_path = directory / 'board-preferences.json'

    def snapshot(self, previous=''):
        local_games = self._local_games_status()
        with self._lock:
            data = self._reader.snapshot()
            data['local_games'] = local_games
            if not self._readonly and self._dir.resolve() == (BASE / 'runtime').resolve():
                # A paused worker can outlive its last fresh heartbeat.
                from . import control
                data['status']['worker_running'] = control.active()
            from .automation import snapshot as live_snapshot
            automation = live_snapshot(self._dir/'v2')
            data['automation'] = automation
            data['loot'] = self._book.snapshot(data)
            current = automation['deskrawl']
            if current.get('enabled'):
                data['status'] = dict(current, worker_running=True, active=True, stale=False,
                                      map=current.get('level') or ('神话裂隙 50' if current.get('mode')=='rift50' else '炼狱 · 灰烬之冠 4'))
                data['flags'].update(paused=current.get('paused',False),stop=False)
            revision = hashlib.sha256(json.dumps(data, ensure_ascii=False, allow_nan=False,
                                                 separators=(',', ':')).encode()).hexdigest()[:20]
            if previous == revision and self._icon_keys is not None:
                return {'revision': revision}
            names = {row.get('name') for row in [*data['items'], *data['sales']] if row.get('name')}
            if names != self._icon_keys:
                try:
                    self._icons = self._art.for_names(names)
                    self._icon_keys = names
                except Exception:
                    self._icons = {}
                    self._icon_keys = None
                    data['warnings'].append('部分物品缩略图暂不可用')
            data['icons'] = {**self._icons,**self._book.icons}
            data['readonly'] = self._readonly
            return {'revision': revision, 'data': data}

    def _can_control_local_games(self):
        return not self._readonly and self._dir.resolve() == (BASE / 'runtime').resolve()

    def _local_games_status(self):
        if not self._can_control_local_games():
            return {'enabled': False, 'busy': False}
        from . import web_controls, web_steam
        return {'enabled': True, **self._games_status, 'steam': web_steam.status(),
                'pending_restore': web_controls.pending_restore()}

    def _local_game_action(self, action):
        if not self._can_control_local_games():
            return {'ok': False, 'message': '当前处于只读预览'}
        if not self._games_lock.acquire(blocking=False):
            return {'ok': False, 'message': '本机已有游戏操作进行中'}
        result = {'ok': False, 'message': '未能确认操作结果，请检查本机游戏和 Steam'}
        self._games_status = {'busy': True, 'operation': action}
        try:
            from . import web_controls
            # Slow game and cloud verification has no dependency on the snapshot lock.
            with ThreadPoolExecutor(max_workers=1) as worker:
                result = worker.submit(web_controls.execute, action).result()
        except Exception:
            logging.warning('本机游戏操作结果未确认')
        finally:
            self._games_status = {'busy': False, 'operation': action, 'receipt': result}
            self._games_lock.release()
        return result

    def start_local_games(self):
        return self._local_game_action('games-start')

    def exit_local_games(self):
        return self._local_game_action('games-exit')

    def open_web_console(self):
        import webbrowser
        if not self._can_control_local_games():
            return {'ok': False, 'message': '当前处于只读预览'}
        try:
            if webbrowser.open_new_tab(WEB_CONSOLE):
                return {'ok': True, 'message': '已打开网页登录页'}
        except (OSError, webbrowser.Error):
            pass
        return {'ok': False, 'message': '无法打开浏览器'}

    @staticmethod
    def _validated_preferences(prefs):
        if not isinstance(prefs, dict):
            return {}
        keys = ('compact', 'quiet', 'collapsed')
        safe = {key: prefs[key] for key in keys if type(prefs.get(key)) is bool}
        if prefs.get('interval') in (2, 5, 15, 30):
            safe['interval'] = prefs['interval']
        if prefs.get('appearance') in ('light', 'dark', 'system'):
            safe['appearance'] = prefs['appearance']
        return safe

    def preferences(self):
        try:
            value=json.loads(self._prefs_path.read_text(encoding='utf8'))
            return self._validated_preferences(value)
        except (ValueError, OSError):
            return {}

    def save_preferences(self, prefs):
        if self._readonly or not isinstance(prefs,dict):return False
        safe = self._validated_preferences(prefs)
        with self._lock:
            self._dir.mkdir(parents=True,exist_ok=True)
            tmp=self._prefs_path.with_name(f'.board-preferences-{os.getpid()}.tmp')
            tmp.write_text(json.dumps(safe,ensure_ascii=False),encoding='utf8')
            tmp.replace(self._prefs_path)
        return True

    def save_automation(self, values):
        if self._readonly or self._dir.resolve() != (BASE/'runtime').resolve():
            return {'ok':False,'message':'当前处于只读预览'}
        from .automation import save_settings
        try:
            return save_settings(self._dir/'v2',values)
        except (OSError,ValueError) as exc:
            return {'ok':False,'message':str(exc)}

    def refresh_market_all(self):
        if self._readonly or not self._book.prices.online:
            return {"ok":False,"message":"只读预览不联网"}
        with self._lock:
            return self._book.refresh_all()

    def refresh_market(self,ids):
        if self._readonly or not self._book.prices.online:
            return {"ok":False,"message":"只读预览不联网"}
        with self._lock:
            return self._book.refresh(ids)

    def loot_evidence(self,row_id):
        with self._lock:
            return self._book.evidence(row_id)

    def open_market(self,row_id):
        import webbrowser
        if self._readonly or not self._book.prices.online or not isinstance(row_id,str):
            return {"ok":False,"message":"只读预览不打开外部网页"}
        with self._lock:
            target=self._book.targets.get(row_id)
            link=self._book.prices.display(target)["url"] if target else None
        if not link or not link.startswith("https://steamcommunity.com/market/"):
            return {"ok":False,"message":"未匹配到市场物品"}
        try:
            if webbrowser.open_new_tab(link):
                return {"ok":True,"message":"已打开 Steam 社区市场"}
        except (OSError,webbrowser.Error):
            pass
        return {"ok":False,"message":"请检查默认浏览器设置"}

    def export_csv(self, label, rows):
        if self._readonly:return {'ok':False,'message':'当前处于只读预览'}
        if not isinstance(rows,list) or not rows or not all(isinstance(row,list) for row in rows):
            return {'ok':False,'message':'没有可以导出的记录'}
        labels={'items':'物品账本','sales':'出售实绩','runs':'实战记录','trips':'回城汇总','loot':'双游收获',
                'tbh':'TBH观测','preview':'出售预览','pickups':'进包通知','totals':'入包统计','automation':'助手执行记录',
                'throne':'挂机王座战报'}
        if label not in labels:return {'ok':False,'message':'无法确认导出类型'}
        folder=self._dir/'exports'
        folder.mkdir(parents=True,exist_ok=True)
        filename=labels[label]+'-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.csv'
        with (folder/filename).open('x',newline='',encoding='utf-8-sig') as stream:
            out=csv.writer(stream)
            out.writerows([safe_cell(v) for v in row] for row in rows)
        return {'ok':True,'message':f'已导出 {len(rows)-1} 行到本地导出目录','filename':filename}

    def open_exports(self):
        if self._readonly:return False
        path=self._dir/'exports'
        path.mkdir(exist_ok=True,parents=True)
        os.startfile(str(path))
        return True

    def request(self, action):
        """Called only by an explicit, confirmed control in the desktop window."""
        if self._readonly or self._dir.resolve() != (BASE/'runtime').resolve():
            return {'ok':False,'message':'当前处于只读预览'}
        with self._lock:
            from . import control, automation
            if action in automation.VALID:
                return automation.request(action)
            if action == 'stop-observer':
                target=self._dir/'observer'
                target.mkdir(parents=True,exist_ok=True)
                (target/'STOP').touch()
                return {'ok':True,'message':'已请求停止双窗口观察，灰 4 收存状态保持不变'}
            if action == 'start-observer':
                from .observer import launch, running
                if running():return {'ok':False,'message':'观察器正在运行或等待退出'}
                launch()
                return {'ok':True,'message':'已请求开启只读观察'}
            if action == 'start-gray':
                message=control.start()
                return {'ok':message.startswith(('助手已启动','正在连接游戏')),'message':message}
            if action not in ('pause-gray','resume-gray','stop-gray'):
                return {'ok':False,'message':'未知操作'}
            if not control.active():
                return {'ok':False,'message':'灰 4 助手未运行'}
            if action == 'resume-gray':
                result=control.resume()
                return {'ok':result.startswith('已解除'),'message':result}
            pause=action=='pause-gray'
            (self._dir/('PAUSE' if pause else 'STOP')).touch()
            return {'ok':True,'message':'已请求暂停灰 4 输入' if pause else '已请求停止灰 4 助手，游戏继续运行'}


def _appearance_background(appearance):
    dark = appearance == 'dark'
    if appearance == 'system':
        try:
            import winreg
            key = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
                dark = winreg.QueryValueEx(settings, 'AppsUseLightTheme')[0] == 0
        except (ImportError, OSError):
            pass
    return '#18181b' if dark else '#f5f5f7'


def open_board(*, readonly=False, hidden=False, on_start=None):
    import webview
    if not UI.is_file():raise FileNotFoundError(UI)
    # WebView2 NavigateToString also counts URI encoding overhead. The built
    # file is self-contained and a file URI requires no loopback listener.
    api=BoardAPI(BASE/'runtime',readonly=readonly)
    appearance = api.preferences().get('appearance', 'system')
    url = f'{UI.resolve().as_uri()}#appearance={appearance}'
    title='MaaDeskrawl  ·  挂机看板'
    window=webview.create_window(title,url=url,js_api=api,width=1320,height=872,
                                 min_size=(710,520),background_color=_appearance_background(appearance),
                                 hidden=hidden,text_select=True)
    webview.start(on_start,window if on_start else None,gui='edgechromium',private_mode=True,debug=False)


def main():
    try:
        open_board()
    except Exception:
        logging.exception('新版看板加载失败，使用兼容看板')
        from .dashboard import legacy_main
        legacy_main()


if __name__=='__main__':
    main()
