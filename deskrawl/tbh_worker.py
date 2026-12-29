"""TBH automation driven by the shared two-game foreground scheduler."""
from pathlib import Path
from collections import Counter
from contextlib import closing
import sqlite3
import json
import os
import re
import time

import cv2

from .device import Blocked, DATA, save
from . import tbh_vision as V
from .tbh_log import TBHLog,visible_chests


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
        self.last_log=0.
        self.last_meter=0.
        self.s['route_needed']=True
        self.first_log=True
        self._mirror()
        self.harvest_session=self._control_session()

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
            self.persist(stage=stage,reason='')
        elif self.s['stage']=='full':
            self.persist(stage='deposit',visited=[],reason='')


    def intent(self,op,frame,**data):
        changes={'previous_harvest':None,'review_cards':[]} if op in ('腐蚀','存仓') else {}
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
        return 2 if self.s.get('route_needed') or self.s['stage']!='idle' else 0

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

    def scan_items(self):
        from .tbh_inventory import scan_bag
        from .tbh_harvest import save_snapshot
        tiles=[]
        cells=scan_bag(self.dev,snapshot=tiles)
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
        from .tbh_harvest import items_for,summary
        rows=items_for(self,pre,post,post_path)
        counts=Counter()
        for item in rows:
            if item['name']!='名称待核' and type(item['count']) is int:
                counts[item['name']]+=item['count']
        before=sum(pre[0])
        after=sum(post[0])
        detail=('背包净增 '+str(after-before)+' 格 · '+summary(rows)) if kind=='开箱' else '轮次间进包 · '+summary(rows)
        transition=dict(previous_harvest=post_path,harvest_session=self.harvest_session)
        unresolved=[r for r in rows if r['name']=='名称待核' or r['quality']=='待核']
        if unresolved:
            todo=list(self.s.get('review_cards') or [])
            todo.append(dict(key='tbh:'+kind+':'+pre_path,after=post_path,items=unresolved))
            transition['review_cards']=todo[-2:]
        if kind=='开箱':
            transition['stage']='corrode' if len(post[0])-after<=self.free_limit else 'idle'
        if rows or kind=='开箱':
            self.receipt(kind,detail,self.dev.frame(),transition=transition,
                         before=before,after=after,items=list(counts),count=after-before,
                         identified=dict(counts),unknown_slots=sum(i['name']=='名称待核' for i in rows),
                         loot_items=rows,loot_key='tbh:'+kind+':'+pre_path,
                         bag_before=pre_path,bag_after=post_path,observed_labels=list(logged))
        else:
            self.persist(**transition)
        return rows

    def check_native_loot(self,post_path,post):
        from .tbh_harvest import load_snapshot,review_unchanged
        review_unchanged(self,post)
        previous=self.s.get('previous_harvest')
        pre=load_snapshot(self.path,previous) if previous and self.s.get('harvest_session')==self.harvest_session else None
        if pre:
            self.reconcile_loot(pre,post,previous,post_path,'进包')
        else:self.persist(previous_harvest=post_path,harvest_session=self.harvest_session)

    def pickup(self):
        im=self.dev.frame()
        if not self.dev.front() or not V.battle(im):raise Blocked('等待 TBH 战斗窗口')
        pre_path,pre=self.scan_items()
        self.check_native_loot(pre_path,pre)
        baseline=pre[0]
        if any(baseline) and baseline.count(False)<=self.free_limit:
            self.persist(stage='corrode')
            return False
        before=self.dev.frame()
        chests=visible_chests(before)
        if not chests:
            self.phase('原生战斗','本次未见待开的宝箱')
            return True
        if not V.battle(before):raise Blocked('TBH 战斗窗口已变化')
        self.log.update(before)
        self.intent('开箱',before,chests=list(chests),bag=baseline.count(True),bag_snapshot=pre_path)
        self.dev.key('SPACE')
        self.state['pickup_sent_at']=time.time()
        found=[]
        chest_gone=False
        for delay in (.5,.6,.8,1.0):
            time.sleep(delay)
            im=self.dev.frame()
            found += [e['loot'] for e in self.log.update(im) if e.get('loot') and '宝箱' not in e['loot']]
            if not visible_chests(im):chest_gone=True
            if found and chest_gone:break
        post_path,post=self.scan_items()
        after=post[0]
        gained=after.count(True)-baseline.count(True)
        from .tbh_harvest import inventory_changes
        proof=inventory_changes(pre,post,self.log._reader) if gained==0 and not (found or chest_gone) else []
        if gained<0 or not (found or gained>0 or chest_gone or proof):
            return self.hold_at('空格已发出，等待可核实的开箱回执',self.dev.frame())
        self.reconcile_loot(pre,post,pre_path,post_path,logged=found)
        self.phase('开箱完成',self.s['last_receipt']['detail'])
        return True

    def act(self,pickup=False):
        from .tbh_actions import navigate,corrode,deposit,recover
        if self.hold or self.state.get('passive'):return False
        frame=self.dev.frame()
        stage=self.s['stage']
        if self.s.get('pending'):
            return recover(self,self.s['pending'],frame)
        if stage=='scan':
            path,pack=self.scan_items()
            self.check_native_loot(path,pack)
            cells=pack[0]
            self.persist(stage='corrode' if cells.count(False)<=self.free_limit else 'idle')
            return False
        if stage=='corrode':return corrode(self,frame)
        if stage=='close_result':
            from .tbh_cube import close_result
            return close_result(self,frame)
        if stage=='deposit':return deposit(self,frame)
        if pickup and self.state.get('chests') and V.battle(frame) and V.hero(frame) is not None:
            return self.pickup()
        if self.s.get('route_needed'):
            navigate(self,frame)
            return False
        if pickup:return self.pickup()
        return False
