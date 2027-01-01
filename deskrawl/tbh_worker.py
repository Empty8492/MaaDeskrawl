"""TBH automation driven by the shared two-game foreground scheduler."""
from pathlib import Path
from collections import Counter
from contextlib import closing
from datetime import datetime
import sqlite3
import json
import os
import re
import time

import cv2

from .device import Blocked, DATA, save
from . import automation, tbh_vision as V
from .tbh_log import TBHLog, visible_chests, records_panel, log_evidence


_PICKUP_LOG_WINDOW = 8
_RECEIPT_LOG_WINDOW = 45


class TBHWorker:
    def __init__(self,dev,emit,directory=None):
        self.dev,self.emit=dev,emit
        self.path=Path(directory or DATA/'v2'/'tbh')
        self.path.mkdir(parents=True,exist_ok=True)
        self.file=self.path/'progress.json'
        self.s={'target':'plague20','stage':'idle','route_needed':True}
        if self.file.exists():
            try:self.s.update(json.loads(self.file.read_text(encoding='utf-8')))
            except (OSError,ValueError):self.s.update(stage='hold',reason='TBH 进度文件读取失败')
        self.state={'phase':'等待观察','detail':'','mode':self.s.get('actual'),
                    'pollution':self.s.get('pollution'),'pollution_at':self.s.get('pollution_at'),'level':self.s.get('level'),
                    'bag_used':None,'capacity':None,'passive':False,'hold':False}
        saved_bag=self.s.get('bag_snapshot',{})
        if isinstance(saved_bag,dict) and type(saved_bag.get('capacity')) is int and type(saved_bag.get('bag_used')) is int:
            self.state.update({key:saved_bag.get(key) for key in ('bag_used','capacity','bag_at')})
        self.free_limit=14
        self.text=V.PanelText()
        self.log=TBHLog()
        self.loot_log=TBHLog()
        self.loot_log._reader=self.log._reader
        self.last_loot_frame=0.
        self.last_log=0.
        self.last_meter=0.
        self.reveal_after_route=False
        self.s['route_needed']=True
        self.first_log=True
        self._mirror()
        self.harvest_session=self._control_session()
        if self.s.get('log_session')!=self.harvest_session:
            self.persist(log_session=self.harvest_session,native_log_rows=[],log_checkpoint=None)

    @property
    def auto_corrode(self):
        # The board saves this separately from the worker's progress file.
        # Do not inherit permission from a queued job or a previous session.
        settings = automation.config(self.path.parent)['settings']
        return settings.get('tbh_auto_corrode') is True

    def cleanup_transition(self, used, capacity):
        """Choose once per complete scan. A deposit already in progress stays a deposit."""
        if not used or capacity - used > self.free_limit:
            return {'stage': 'idle'}
        return dict(stage='corrode' if self.auto_corrode else 'deposit', visited=[], tab_edges=[])

    def _control_session(self):
        try:
            cfg=json.loads((self.path.parent/'config.json').read_text(encoding='utf8'))['tbh']
            return [cfg['session'],cfg.get('resume_token')]
        except (KeyError,OSError,ValueError):
            return None

    def _mirror(self):
        self.hold=self.s['stage']=='hold'
        self.state.update(hold=self.hold,passive=self.s['stage']=='full')
        if self.hold or self.state['passive']:
            self.state.update(phase='需核对现场' if self.hold else '仓满 · 原生战斗',
                              detail=self.s.get('reason',''))

    def persist(self,**fields):
        self.s.update(fields)
        temp=self.file.with_suffix('.tmp')
        temp.write_text(json.dumps(self.s,ensure_ascii=False),encoding='utf8')
        os.replace(temp,self.file)
        self._mirror()

    def phase(self,name,detail=''):
        self.state.update(phase=name,detail=detail)

    def evidence(self,name,im):
        file=self.path/'evidence'/f'{time.time_ns()}-{name}.png'
        save(file,im)
        return str(file.relative_to(self.path))

    def hold_at(self,why,frame=None):
        fields={'stage':'hold','reason':why}
        if frame is not None:fields['evidence']=self.evidence('hold',frame)
        self.persist(**fields)
        self.emit('需核对现场',why)
        return False

    def resume(self):
        """Operator requested a fresh visual reconciliation after pause."""
        if self.s['stage']=='hold':
            op=(self.s.get('pending') or {}).get('operation')
            stage={'腐蚀':'corrode','存仓':'deposit'}.get(op,'idle')
            if not op and self.s.get('result_next_stage'):
                stage='close_result'
            elif not op and self.s.get('fill_sent'):
                stage='corrode'
            elif not op and self.s.get('reason')=='切换魔方配方前未确认九格为空':
                stage='scan'
            self.persist(stage=stage,reason='')
        elif self.s['stage']=='full':
            self.persist(stage='deposit',visited=[],reason='')


    def intent(self,op,frame,**data):
        changes={'previous_harvest':None,'review_cards':[],'native_log_rows':[],'log_checkpoint':None} if op in ('腐蚀','存仓') else {}
        self.persist(pending=dict(operation=op,when=time.time(),evidence=self.evidence(op+'-before',frame),**data),**changes)

    def receipt(self,kind,detail,frame,transition=None,**fields):
        after=self.evidence(kind+'-after',frame)
        receipt=dict(operation=kind,detail=detail,evidence=after,**fields)
        changes=dict(transition or {})
        if fields.get('loot_key'):
            # Commit the receipt and the next baseline together, then deliver.
            changes['harvest_outbox']={'kind':kind,'detail':detail,'evidence':after,**fields}
            self.persist(pending=None,last_receipt=receipt,**changes)
            self.flush_harvest()
        else:
            self.persist(pending=None,last_receipt=receipt,**changes)
            self.emit(kind,detail,evidence=after,**fields)

    def flush_harvest(self):
        event=self.s.get('harvest_outbox')
        if not event:return
        db=self.path.parent/'events.sqlite3'
        sent=False
        if db.is_file():
            with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as con:
                sent=bool(con.execute("select 1 from events where json_extract(payload,'$.loot_key')=? limit 1",
                                      (event['loot_key'],)).fetchone())
        if not sent:
            self.emit(event['kind'],event['detail'],**{k:v for k,v in event.items() if k not in ('kind','detail')})
        self.persist(harvest_outbox=None)

    def observe(self,frame,mode):
        if mode not in ('plague20','torment39'):return
        self.flush_harvest()
        self.capture_loot(frame)
        if self.s.get('configured')!=mode:
            self.persist(configured=mode,target=mode,route_needed=True)
        self.state['chests']=list(visible_chests(frame))
        if time.monotonic()-self.last_meter>=5:
            self.last_meter=time.monotonic()
            from .tbh_route import native_plague,flagged
            p=V.locate(frame,'plague-level-label')
            meter=native_plague(self,frame) if p else None
            if not meter and V.locate(frame,'cube-title'):
                from .tbh_cube import cube_balance
                value=cube_balance(self,frame)
                if value is not None:
                    self.state.update(pollution=value,pollution_at=time.time())
                    if value!=self.s.get('pollution'):
                        self.persist(pollution=value,pollution_at=self.state['pollution_at'])
            if meter:
                self.state['pollution']=meter[0]
                self.state['pollution_at']=time.time()
                if self.s.get('pollution')!=meter[0]:
                    self.persist(pollution=meter[0],pollution_at=self.state['pollution_at'])
                if meter[0]==0 and self.s.get('target')=='plague20':
                    self.fallback('传送门污染度为 0')
                elif V.locate(frame,'torment-selected') and V.locate(frame,'plague20-selected') and flagged(frame,p):
                    if self.s.get('route_needed') and self.s.get('target')=='plague20':
                        self.reveal_after_route=True
                    self.set_actual('plague20','折磨瘟疫之地 20')
            if self.s['stage']=='idle' and not self.s.get('route_needed'):
                self.phase('瘟疫 20 · 战斗' if self.s.get('actual')=='plague20' else '折磨 3-9 · 战斗',
                           '可见宝箱：'+'、'.join(self.state['chests']) if self.state['chests'] else '等待定时拾取')
        if time.monotonic()-self.last_log>=1.5:
            self.last_log=time.monotonic()
            events=self.log.update(frame)
            if self.first_log:
                self.first_log=False
                events=[]
            for e in events:
                detail=e.get('detail','')
                if e.get('level'):
                    level=e['level']
                    self.state['level']=level
                    if '折磨' in level and re.search(r'瘟疫之地\s*20$',level):
                        self.set_actual('plague20',level)
                    elif self.s.get('actual')=='plague20' and '瘟疫' not in level:
                        if self.s.get('target')=='plague20' and not self.s.get('route_needed'):
                            # An observed return to an ordinary stage can precede
                            # our next portal balance read. Keep the requested
                            # fallback until the next completed cleanup.
                            self.persist(actual=None,target='torment39',route_needed=True)
                            self.emit('切图原因','已从瘟疫战场退回普通区域，前往折磨 3-9，污染度待核')
                        else:self.persist(actual=None,route_needed=True)
                        self.state['mode']=None
                        self.phase('已离开瘟疫之地','核对折磨 3-9')
                    elif re.search(r'(?<!\d)3\s*[-－]\s*9(?!\d)',level) and self.s.get('torment_verified'):
                        self.set_actual('torment39',level)
                if '污染度' in detail and any(w in detail for w in ('不足','耗尽','归零')):
                    self.fallback(detail)
                if e['kind']=='背包已满' and self.s['stage']=='idle':
                    self.persist(stage='scan')
        self._mirror()

    def fallback(self,note):
        if self.s.get('target')=='torment39':return
        self.persist(target='torment39',route_needed=True)
        self.emit('切图','污染度不足，切换折磨 3-9。'+note)

    def set_actual(self,mode,level):
        self.state.update(mode=mode,level=level)
        if mode!=self.s.get('actual') or self.s.get('route_needed') and mode==self.s.get('target'):
            previous=self.s.get('actual')
            self.persist(actual=mode,level=level,route_needed=mode!=self.s.get('target'))
            if previous!=mode:
                self.emit('切图','已核实 '+level,mode=mode,previous=previous)

    def priority(self):
        if self.s.get('pending') and not self.hold:return 2
        if self.hold or self.s['stage']=='full':return 0
        return 2 if self.s.get('route_needed') or self.s['stage']!='idle' or self.reveal_after_route else 0

    def click_tpl(self,name,frame=None,guard=lambda f: True,on_send=None):
        f=self.dev.frame() if frame is None else frame
        if name in ('cube','bankbutton'):
            o=V.hero(f)
            if o is None:raise Blocked('无法定位英雄工具栏')
            p=V.offset(o,(636 if name=='cube' else 453,803))
            def target(im):
                return V.hero(im)==o and V.near(im,name+'-core',p,4,.93) and guard(im)
            if not target(f):raise Blocked('工具栏入口未确认')
            self.dev.click(p,target,on_send)
            return
        p=V.locate(f,name)
        if name=='cube-close' and V.locate(f,'cube-title'):
            p=V.offset(V.locate(f,'cube-title'),(164,0))
        if not p or not guard(f):raise Blocked('未确认 TBH '+name+' 控件')
        if name=='bankbutton':
            # Hover can cover the top of the chest icon with the 仓库 label.
            ok=lambda im: bool(guard(im)) and (V.near(im,name,p) or V.bank_toolbar_glyph(im,p))
        else:
            ok=lambda im: bool(guard(im)) and V.near(im,name,p)
        self.dev.click(p,ok,on_send)

    def click_word(self,word,panel_guard,callback=None,source=None):
        x,y=word.x,word.y
        f=self.dev.frame() if source is None else source
        box=f[max(0,y-10):y+11,max(0,x-22):x+23].copy()
        def same(im):
            area=im[max(0,y-10):y+11,max(0,x-22):x+23]
            if area.shape!=box.shape or not panel_guard(im):return False
            return cv2.matchTemplate(area,box,cv2.TM_CCOEFF_NORMED)[0,0]>=.88
        self.dev.click((x,y),same,callback)

    def capture_loot(self,frame,force=False,*,receipt=False,final_receipt=False):
        """Track new records from a saved viewport or contiguous compact messages."""
        from .tbh_log_batch import acquisition
        now=time.monotonic()
        if not force and now-self.last_loot_frame<.16:return
        self.last_loot_frame=now
        if self.s['stage'] not in ('idle','scan'):return
        pending=self.s.get('pending')
        wall=time.time()
        checkpoint=(pending if pending else self.s).get('log_checkpoint') or {}
        previous=checkpoint.get('keys')
        late = False
        if pending:
            sent_at = pending.get('sent_at')
            if pending.get('operation') != '开箱' or not pending.get('log_capture') or not sent_at:
                return
            age = wall - sent_at
            if age < 0:
                return
            timeout = _RECEIPT_LOG_WINDOW if receipt or final_receipt else _PICKUP_LOG_WINDOW
            late = age > timeout
            if late and (not final_receipt or not previous):
                return
        view=self.loot_log.harvest_view(frame)
        keys,events=self.loot_log.harvest_window(view,previous,rebase=not pending,minimum_overlap=2 if late else 1)
        if keys is None:
            if previous:return
            events=self.loot_log.fresh(frame,now,view)
        elif keys==previous:
            return checkpoint
        rows=[acquisition(e) for e in events if not pending or e.get('channel')=='系统']
        rows=[r for r in rows if r]
        if late:
            # A slow bag scan may delay reading the log, but the receipts must
            # still belong to the original opening window and its visible suffix.
            minutes = {datetime.fromtimestamp(sent_at + offset).strftime('%H:%M')
                       for offset in (0, _RECEIPT_LOG_WINDOW)}
            if not rows or any(row.get('records_time') not in minutes for row in rows):
                return
        if not rows and keys is None:return
        proof=self.evidence('获得日志' if rows else '日志基线',log_evidence(frame))
        for row in rows:
            row.update(evidence=proof,when=wall)
            if checkpoint.get('evidence'):
                row['log_before']=checkpoint['evidence']
        changes={}
        if keys is not None:
            checkpoint={'keys':keys,'evidence':proof}
            changes['log_checkpoint']=checkpoint
        if pending:
            pending={**pending,'log_rows':pending.get('log_rows',[])+rows}
            if keys is not None:pending['log_checkpoint']=checkpoint
            if rows:pending['log_after']=proof
            self.persist(pending=pending,**changes)
        else:
            self.persist(native_log_rows=self.s.get('native_log_rows',[])+rows,**changes)
        return checkpoint if keys is not None else None

    def scan_items(self):
        from .tbh_inventory import scan_bag
        from .tbh_harvest import save_snapshot
        tiles=[]
        cells=scan_bag(self.dev,snapshot=tiles,observe=self.capture_loot)
        path=save_snapshot(self,cells,tiles)
        bag=dict(bag_used=cells.count(True),capacity=len(cells),bag_at=time.time())
        self.state.update(bag)
        self.persist(bag_snapshot=bag)
        return path,(cells,tiles)

    def bag(self):
        path,pack=self.scan_items()
        cells=pack[0]
        if not any(cells) and self.s.get('stage') in ('deposit','full'):
            self.persist(previous_harvest=path,harvest_session=self.harvest_session)
        return cells

    def reconcile_loot(self,pre,post,pre_path,post_path,kind='开箱',logged=()):
        from .tbh_log_batch import reconcile
        from .tbh_harvest import summary
        rows,deltas=reconcile(self,pre,post,post_path,logged)
        counts=Counter()
        for item in rows:
            if item['name']!='名称待核' and type(item['count']) is int:
                counts[item['name']]+=item['count']
        before=sum(pre[0]) if pre is not None else None
        after=sum(post[0])
        if kind=='开箱':
            prefix='背包净增 '+str(after-before)+' 格' if before is not None else '按新增系统日志入账，净增格数待核'
        else:
            prefix='轮次间进包'
        detail=prefix+' · '+summary(rows)
        transition=dict(previous_harvest=post_path,harvest_session=self.harvest_session,review_cards=[])
        # A new whole-bag baseline closes the preceding collection window.
        transition['native_log_rows']=[]
        if kind=='开箱':
            transition.update(self.cleanup_transition(after, len(post[0])))
        if rows or kind=='开箱':
            pending=self.s.get('pending') or {}
            self.receipt(kind,detail,self.dev.frame(),transition=transition,
                         before=before,after=after,items=list(counts),count=after-before if before is not None else None,
                         identified=dict(counts),unknown_slots=sum(i['name']=='名称待核' for i in rows),
                         loot_items=rows,loot_key='tbh:'+kind+':'+(pre_path or post_path),
                         bag_before=pre_path,bag_after=post_path,inventory_deltas=deltas,
                         observed_labels=[r['name'] for r in logged],log_rows=list(logged),
                         log_before=pending.get('log_before'),log_after=pending.get('log_after'),
                         pre_space_logs=pending.get('pre_space_logs',[]))
        else:
            self.persist(**transition)
        return rows

    def check_native_loot(self,post_path,post):
        from .tbh_harvest import load_snapshot
        previous=self.s.get('previous_harvest')
        pre=load_snapshot(self.path,previous) if previous and self.s.get('harvest_session')==self.harvest_session else None
        if pre or self.s.get('native_log_rows'):
            self.reconcile_loot(pre,post,previous if pre else None,post_path,'进包',self.s.get('native_log_rows',[]))
        else:self.persist(previous_harvest=post_path,harvest_session=self.harvest_session,native_log_rows=[],review_cards=[])

    def reveal_log(self, frame):
        """Fold the hero panel, including a settled bank left open after a deposit."""
        if records_panel(frame) or V.hero(frame) is None:
            return frame
        bank=V.bank(frame)
        def can_fold(im):
            if V.hero(im) is None or V.bank(im)!=bank:return False
            if bank is None:return True
            # Never hide a transfer, a loaded cube or an unresolved dialog.
            from .tbh_actions import deposit_direction
            from .tbh_cube import result_box
            if self.s.get('stage') not in ('idle','scan') or self.s.get('fill_sent') or self.s.get('result_next_stage'):
                return False
            pending=self.s.get('pending')
            if pending and (pending.get('operation')!='开箱' or not pending.get('sent_at')):
                return False
            return (V.battle(im) and deposit_direction(im,bank)
                    and not V.locate(im,'cube-title') and result_box(im) is None)
        h,w=frame.shape[:2]
        point=V.locate(frame,'panels-collapse',(0,h-230,w,h),.97)
        if not point or V.locate(frame,'panels-expand',(0,h-230,w,h),.97):
            return frame
        if bank is not None and not can_fold(frame):return frame
        self.dev.click(point,lambda f: can_fold(f) and V.near(f,'panels-collapse',point,4,.97))
        frame=self.dev.frame()
        for _ in range(3):
            if V.hero(frame) is None or records_panel(frame):break
            time.sleep(.1)
            frame=self.dev.frame()
        return frame

    def _scan_native_loot(self):
        # A stack near the top may change while we scan the bottom or unfold
        # the log. Keep the previous baseline and the new rows until a full
        # scan starts after those gains. No Space or deposit on this turn.
        known=len(self.s.get('native_log_rows',[]))
        path,pack=self.scan_items()
        frame=self.reveal_log(self.dev.frame())
        checkpoint=self.capture_loot(frame,force=True)
        if len(self.s.get('native_log_rows',[]))>known:
            self.phase('等待复扫背包','扫包期间新增获得日志，保留原基线复核')
            return None
        self.check_native_loot(path,pack)
        return path,pack,frame,checkpoint

    def pickup(self):
        im=self.dev.frame()
        if not self.dev.front() or not V.battle(im):raise Blocked('等待 TBH 战斗窗口')
        self.phase('滚动检查背包','核对完整背包和底部扩容格')
        scanned=self._scan_native_loot()
        if scanned is None:return False
        pre_path,pre,before,before_checkpoint=scanned
        baseline=pre[0]
        cleanup = self.cleanup_transition(baseline.count(True), len(baseline))
        if cleanup['stage'] != 'idle':
            self.persist(**cleanup)
            return False
        if not visible_chests(before):
            self.phase('原生战斗','本次未见待开的宝箱')
            return True
        if not V.battle(before):raise Blocked('TBH 战斗窗口已变化')
        from .tbh_log import transparent_records_panel
        panel=records_panel(before) or transparent_records_panel(before)
        self.phase('核对上方系统日志' if panel else '核对战斗消息','检查宝箱与开箱前的日志')
        latest=self.dev.frame()
        latest_chests=visible_chests(latest)
        if (not V.battle(latest) or not latest_chests
                or (panel and not (records_panel(latest) or transparent_records_panel(latest)))):
            return False
        checkpoint=self.capture_loot(latest,force=True)
        if self.s.get('native_log_rows'):
            # A native gain appeared after the bag baseline was closed. Reconcile
            # it against a new full scan before attributing any delta to Space.
            self.phase('等待复扫背包','开箱前日志新增原生进包，待核对整包')
            return False
        if before_checkpoint is not None and checkpoint is None:
            self.phase('核对开箱前日志','最新帧未确认系统日志，等待画面恢复')
            return False
        self.intent('开箱',latest,chests=list(latest_chests),bag=baseline.count(True),bag_snapshot=pre_path,
                    log_source='RECORDS' if checkpoint or panel else 'HUD',
                    log_checkpoint=checkpoint,log_before=checkpoint.get('evidence') if checkpoint else None,
                    log_capture=True,log_rows=[])
        try:
            self.dev.key('SPACE')
        except Blocked as exc:
            if pressed_at:=getattr(exc,'key_down_at',None):
                self._record_space(pressed_at)
            elif getattr(exc,'key_not_dispatched',False) is True:
                # Explicit pre-dispatch rejection only. Missing timestamps
                # after a crash or uncertain delivery still require review.
                self.persist(pending=None)
            raise
        self._record_space(time.time())
        self.phase('已按空格','读取系统日志的新增物品，随后复扫背包')
        # Keep reading the full burst after the first item and after cards
        # disappear. Multiple equal consecutive compact rows can look identical.
        end=time.monotonic()+4
        while time.monotonic()<end:
            time.sleep(.14)
            im=self.dev.frame()
            self.capture_loot(im,force=True)
        post_path,post=self.scan_items()
        after_log=self.reveal_log(self.dev.frame())
        self.capture_loot(after_log,force=True,final_receipt=True)
        found=self.s['pending'].get('log_rows',[])
        after=post[0]
        gained=after.count(True)-baseline.count(True)
        from .tbh_harvest import inventory_changes
        proof=inventory_changes(pre,post,self.log._reader) if gained==0 and not found else []
        if gained<0 or not (found or gained>0 or proof):
            return self.hold_at('空格已发出，等待可核实的开箱回执',self.dev.frame())
        self.reconcile_loot(pre,post,pre_path,post_path,logged=found)
        self.phase('开箱完成',self.s['last_receipt']['detail'])
        return True

    def _record_space(self,pressed_at):
        self.state['pickup_sent_at']=pressed_at
        self.persist(pending={**self.s['pending'],'sent_at':pressed_at})

    def act(self,pickup=False):
        from .tbh_actions import navigate,corrode,deposit,recover
        if self.hold or self.state.get('passive'):return False
        frame=self.dev.frame()
        stage=self.s['stage']
        if pending:=self.s.get('pending'):
            if (pending.get('operation')=='开箱' and pending.get('sent_at')
                    and 0<=time.time()-pending['sent_at']<=_RECEIPT_LOG_WINDOW and V.battle(frame)):
                frame=self.reveal_log(frame)
                self.capture_loot(frame,force=True,receipt=True)
            return recover(self,self.s['pending'],frame)
        from .tbh_cube import close_result,recover_result,result_box
        if stage=='close_result' or self.s.get('result_next_stage'):
            return close_result(self,frame)
        if result_box(frame) is not None:
            return recover_result(self,frame)
        if stage=='scan':
            scanned=self._scan_native_loot()
            if scanned is None:return False
            cells=scanned[1][0]
            self.persist(**self.cleanup_transition(cells.count(True), len(cells)))
            return False
        if stage=='corrode':
            if self.auto_corrode:
                return corrode(self,frame)
            # A queued batch from an older version must not start after opt-out.
            # A loaded cube cannot be counted as part of the backpack.
            if self.s.get('fill_sent') and not (
                    V.locate(frame,'cube-title') and V.locate(frame,'cube-empty')):
                return self.hold_at('自动腐蚀已关闭，魔方投料尚未确认清空，未提交腐蚀', frame)
            self.persist(stage='deposit',visited=[],tab_edges=[],fill_sent=False,fill_before=None)
            stage='deposit'
        if stage=='deposit':
            self.phase('背包整理','核对仓页和存入方向')
            return deposit(self,frame)
        if self.reveal_after_route and not self.s.get('route_needed'):
            # Observation can verify the portal before the next navigation
            # turn. Only the foreground worker may fold the hero overlay.
            self.reveal_after_route=False
            if self.s.get('actual')==self.s.get('target') and V.battle(frame):
                self.capture_loot(self.reveal_log(frame),force=True)
            return False
        if pickup and self.state.get('chests') and V.battle(frame) and V.hero(frame) is not None:
            return self.pickup()
        if self.s.get('route_needed'):
            navigate(self,frame)
            self.reveal_after_route=True
            return False
        if pickup:return self.pickup()
        return False
