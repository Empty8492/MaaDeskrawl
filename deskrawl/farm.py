"""Single foreground loop. It keeps no reference to game objects, only visual records."""
from __future__ import annotations
from contextvars import ContextVar
import argparse
from datetime import datetime
import json
import os
import sys
import time
import traceback
import uuid
from pathlib import Path
import msvcrt
import cv2
import numpy as np

from .device import DATA, USER, Device, Blocked, save
from .control import STORAGE_VERSION
from . import daily_chests, vision as vis
from .ledger import Ledger
from .lootreader import LootReader
from .mapnav import analyze
from .runreader import RunReader

TARGET='炼狱 · 灰烬之冠 4'

def pickup_observations(app):
    """Capture the log during a single Space press while the seven rows scroll."""
    frames=[]
    for delay in (.08,.19,.28):
        pause(delay)
        frames.append(app.frame())
    return frames

def stamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')

def write_atomic(file,obj):
    tmp=file.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    for _ in range(5):
        try:
            tmp.replace(file)
            return
        except PermissionError:
            time.sleep(.1)
    tmp.replace(file)

def lock():
    DATA.mkdir(exist_ok=True)
    guard=(DATA/'active.lock').open('a+b')
    guard.seek(0)
    msvcrt.locking(guard.fileno(),msvcrt.LK_NBLCK,1)
    return guard

# V2 owns an independent pause/stop guard for both games.
action_guard = ContextVar('deskrawl_action_guard', default=None)

def stopped():
    guard = action_guard.get()
    if guard is not None:
        guard()
        return False
    return (DATA/'STOP').exists() or bool(USER.GetAsyncKeyState(0x7B)&0x8001)

def pause(seconds):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        if stopped(): raise KeyboardInterrupt
        time.sleep(max(0,min(.2,until-time.monotonic())))

def game_only(frame):
    if frame.shape[:2]!=vis.SHAPE:return False
    if frame[:200,:190].mean()<4:return True
    # The left comparison card can reach the top-left corner for long weapons.
    # Keep both an independent dark area and an identified inventory edge.
    return (frame[:180,-155:].mean()<4 and
            (vis.near(frame,'bagfoot',812,1028,5,.74) or vis.near(frame,'bagfoot',1547,990,5,.78)))

class Farm:
    def __init__(self,device,ledger,*,statefile=None):
        self.dev=device
        self.db=ledger
        self.reader=LootReader()
        self.started=stamp()
        self.last_count=None
        self.last_grid=None
        self.last_pick=float("-inf")
        self.last_log_check=-99
        self.phase=None
        self.trusted=False
        self.passive=False
        self.stash=None
        self.statefile=statefile or DATA/'session.json'
        self.session=json.loads(self.statefile.read_text(encoding='utf-8')) if self.statefile.exists() else {}
        self.session.setdefault('id',uuid.uuid4().hex)
        self.session.setdefault('start',time.time())
        self.session.setdefault('used',None)
        self.session.setdefault('stage','farm')
        self.passive=self.session['stage']=='native'
        self.last_count=self.session['used']
        self.evidence=DATA/'trips'/self.session['id']
        self.evidence.mkdir(exist_ok=True,parents=True)
        self.persist()
        self.runreader=RunReader(self.reader)
        self.last_frame=None
        self.last_good=time.monotonic()
        self.last_confirmed=0

    def persist(self):
        self.session['used']=self.last_count
        write_atomic(self.statefile,self.session)

    def status(self,phase,detail=''):
        if self.phase!=phase:
            self.db.event("phase",dict(phase=phase,detail=detail))
            self.phase=phase
        write_atomic(DATA/'status.json',dict(pid=os.getpid(),updated_at=stamp(),
            started_at=self.started,phase=phase,detail=detail,map=TARGET,bag_used=self.last_count,
            capacity=60,trips=self.db.trips(),passive=self.passive,stage=self.session['stage'],
            storage_version=STORAGE_VERSION))

    def evidence_frame(self,label,frame):
        if not game_only(frame):raise Blocked("未能确认独立游戏画面")
        save(self.evidence/(label+'.png'),frame)

    def frame(self):
        if stopped():raise KeyboardInterrupt
        if not self.dev.front():raise Blocked("等待 Deskrawl 回到前台")
        frame=self.dev.frame()
        if not game_only(frame):raise Blocked("游戏画面尺寸或背景异常")
        return frame

    def check_map(self):
        im=self.frame()
        state=analyze(im)
        if not state['map']:
            if not vis.lava(im) or vis.overlay(im):raise Blocked("等待火山战斗画面")
            self.dev.key('M')
            pause(.7)
            im=self.frame()
            state=analyze(im)
        if not state['map'] or not state['hero4'] or not state['inferno']:
            self.evidence_frame('unmatched-map',im)
            raise Blocked("世界地图未显示炼狱灰 4 头像")
        self.evidence_frame("reentered-map" if self.session['stage']=='arrival' else "confirmed-map",im)
        self.dev.key('M')
        pause(.68)
        im=self.frame()
        if not vis.lava(im) or vis.overlay(im):raise Blocked("地图关闭未确认")
        self.trusted=True
        self.last_confirmed=time.monotonic()
        self.db.event("map-confirmed",{'map':TARGET, 'trip':self.session['id']})

    def battlefield(self,frame):
        return vis.lava(frame)

    def read_bag(self,frame):
        return frame,vis.bag(frame)

    def before_pickup(self,frame,grid,count):
        pass

    def after_pickup_key(self):
        pass

    def pickup(self,frame,before,count):
        im=self.frame()
        if not vis.role(im) or not self.battlefield(im) or vis.overlay(im):return
        im,g=self.read_bag(im)
        if g is None or g.count!=count or g.cells!=before.cells:return
        self.before_pickup(im,before,count)
        self.dev.key('SPACE')
        self.last_pick=time.monotonic()
        self.after_pickup_key()
        intermediate=pickup_observations(self)
        observed=intermediate[-1]
        after=observed
        after,grid=self.read_bag(after)
        if grid is None or grid.count is None or vis.counter(after,self.reader)!=grid.count:
            pause(.42)
            after=self.frame()
            after,grid=self.read_bag(after)
            if grid is None or grid.count is None or vis.counter(after,self.reader)!=grid.count:return
        if grid.count<count:return
        self.record_harvest(im,after,observed=observed,log_frames=[im,*intermediate,after])
        self.last_frame=after
        self.last_grid=grid
        self.last_count=grid.count
        self.persist()

    def harvest_rows(self,before,after,*,raw_before=None,observed=None,shifted=False,
                     replacement=None,label=None,log_frames=None):
        from . import desk_harvest as harvest, merchant
        initial=before if raw_before is None else raw_before
        display=after if observed is None else observed
        label=label or (self.session.get("pickup_intent") or {}).get("label") or "observed-"+uuid.uuid4().hex
        evidence=label+"-after.png"
        # Freeze the pickup frame before a detail card obscures its banners.
        # Never overwrite the existing intent-before screenshot.
        if not (self.evidence/(label+"-before.png")).exists():
            self.evidence_frame(label+"-before",initial)
        self.evidence_frame(label+"-after",display)
        from .right_bag import view_of
        normalized=lambda f: view_of(f) if shifted else f
        if not np.array_equal(normalized(display)[736:1068,462:956],after[736:1068,462:956]):
            # stable_bag can remove a healing overlay using later frames.
            save(self.evidence/(label+"-stable-bag.png"),after[736:1068,462:956])
        if replacement is not None:
            # The legacy free-chest flow can reuse the original cell. This
            # path has a separate receipt and cannot use pickup slot semantics.
            return harvest.reconcile(before,after,self.reader,raw_before=initial,observed=display,
                                     evidence=evidence,replacement=replacement)
        crops=[harvest.log_panel(frame) for frame in (log_frames or [initial,display])]
        metadata={"version":1,"frames":[],"allow_log_only":log_frames is not None}
        for i,crop in enumerate(crops):
            name=f"{label}-log-{i}.png" if crop is not None else None
            if name is not None:
                save(self.evidence/name,crop)
            metadata["frames"].append(name)
        audit={}
        rows=harvest.reconcile_log(before,after,self.reader,crops,raw_before=initial,
                                   observed=display,evidence=evidence,audit=audit,
                                   allow_log_only=metadata["allow_log_only"])
        write_atomic(self.evidence/(label+"-log.json"),dict(metadata,report=audit))
        return rows

    def hover_harvest_detail(self,slot,expected,after,*,shifted,label):
        from . import desk_harvest as harvest, merchant
        from .itemcheck import point, icon
        from .town import right_panel
        pos=merchant.shop_point(slot) if shifted else point(slot)
        normalize=merchant.translated if shifted else lambda frame:frame
        park=merchant.SHOP_PARK if shifted else merchant.PARK
        self.dev.check()
        current=self.frame()
        if (merchant.shop(current) or right_panel(current) or
                not (merchant.shifted_bag(current) if shifted else vis.role(current))):
            return None
        a,b=icon(normalize(current),slot),icon(after,slot)
        # The transparent Unity surface reports the underlying window until
        # the cursor enters the bag. Hover only, then verify ownership before
        # reading a card. All clicks keep their separate, stricter checks.
        if cv2.absdiff(a[:17],b[:17]).mean()>4:
            return None
        try:
            self.dev.hover(pos)
            pause(.4)
            self.dev.check()
            shot=self.frame()
            if merchant.shop(shot) or right_panel(shot) or not self.dev.owns(pos):
                return None
            view=normalize(shot)
            filename=f"{label}-slot-{slot+1}.png"
            save(self.evidence/filename,view)
            identity=harvest.card_identity(view,slot,self.reader,expected)
            if identity:
                return (*identity,filename)
        finally:
            self.dev.check()
            self.dev.hover(park)
            pause(.12)
        return None

    def refine_held(self,batch_key,slot1,expected_name):
        """Read one identifiable item already in the open game bag, under a lease."""
        from . import merchant
        from .desk_harvest import RARITY_UNKNOWN, UNKNOWN
        from .itemcheck import origin
        if type(slot1) is not int or not 1<=slot1<=60:
            return None
        s=self.session
        if (s.get("stage")!="farm" or s.get("new_slots",{}).get(str(slot1-1))!=batch_key
                or s.get("pending_item") or s.get("pending_deposit")):
            return None
        raw=self.frame()
        right=merchant.shifted_bag(raw)
        if not (right or vis.role(raw)) or merchant.shop(raw):
            return None
        view=merchant.translated(raw) if right else raw
        if not origin(self,slot1-1,view,shop=right):
            return None
        if expected_name==UNKNOWN:
            expected_name=None
        detail=self.hover_harvest_detail(slot1-1,expected_name,view,shifted=right,label=batch_key+"-review")
        if not detail:return None
        name,quality,kind,full,path=detail
        if (expected_name and name!=expected_name) or quality==RARITY_UNKNOWN:
            return None
        return {"name":name,"slot":slot1,"quality":quality,"kind":kind,"kind_label":full,
                "quality_verified":True,"evidence":path,"recognition":"复核本趟原格详情"}

    def refine_pending_held(self,limit=2,exclude_key=None):
        from .desk_harvest import UNKNOWN, RARITY_UNKNOWN, known_type
        from .device import Blocked
        if not callable(getattr(type(self.db),"refine_item",None)) or self.session.get("stage")!="farm":
            return
        sources=self.session.get("new_slots",{})
        tried=0
        if not sources:return
        keys=tuple(set(sources.values()))
        marks=",".join("?" for _ in keys)
        sql=f"SELECT batch_key,items FROM loot_batches WHERE trip_id IS NULL AND batch_key IN ({marks}) ORDER BY id"
        for key,items in self.db._db.execute(sql,keys).fetchall():
            if key==exclude_key:
                continue
            for row in json.loads(items):
                slot=row.get("slot")
                if (type(slot) is not int or sources.get(str(slot-1))!=key or
                        row.get("quality_verified") or
                        (row.get("name")!=UNKNOWN and row.get("quality")!=RARITY_UNKNOWN
                         and known_type(row.get("name",""))!="装备")):continue
                if tried>=limit:return
                tried+=1
                try:
                    result=self.refine_held(key,slot,row["name"])
                except Blocked:
                    return
                if result:self.db.refine_item(key,slot,result)

    def record_harvest(self,before,after,*,raw_before=None,observed=None,shifted=False,log_frames=None):
        old,new=(vis.scan_grid(f,499,767) for f in (before,after))
        if old.count is None or new.count is None or new.count<old.count:return []
        items=self.harvest_rows(before,after,raw_before=raw_before,observed=observed,
                                shifted=shifted,log_frames=log_frames)
        if items:
            self.add_batch(old.count,new.count,items,after,vis.new_slots(old,new),
                           prior=before,shifted=shifted,accounted=True)
        return items

    def by_hover(self,grid,added,news):
        """Read missing names without selecting or moving inventory items."""
        from .stash_policy import read_stash_card
        from .stash import _tile, _quantity
        named=[]
        sequence=uuid.uuid4().hex[:12]
        for slot in added:
            try:
                im=self.frame()
                if not self.battlefield(im):break
                if not vis.role(im) or vis.overlay(im):
                    # The previous item's comparison card can cover the role title.
                    self.dev.hover((452,929));pause(.24);im=self.frame()
                    if not self.battlefield(im) or not vis.role(im) or vis.overlay(im):break
                point=grid.point(slot)
                if not self.dev.owns(point):continue
                self.dev.hover(point)
                pause(.27)
                card=self.frame()
                x,y=point
                label=f"pickup-title-{sequence}-{slot+1}.png"
                save(self.evidence/label,card[max(0,y-840):y+20,max(0,x-235):x+235])
                title=self.reader.title(card,point)
                proof=read_stash_card(card,slot,self.reader)
                if proof and proof.name:title=proof.name
                if title and not any(c in title for c in ['[',']','×','，']):
                    quantity=_quantity(_tile(im,point),self.reader)
                    named.append({'name':title,'slot':slot+1,'quality':'待核','count':quantity,'evidence':label})
            except Blocked:
                # A partial batch remains usable if the foreground changed.
                break
        if named or added:
            try:self.dev.hover((452,929));pause(.3)
            except Blocked:pass
        for row in named:
            match=next((v for v in news if v['name']==row['name']),None)
            if match is not None:
                news.remove(match)
                quantity=row['count']
                row.update(match)
                if quantity is not None:row['count']=quantity
        return (named+news)[:len(added)]

    def add_batch(self,old,used,items,img,slots,prior=None,stack_changes=None,*,
                  shifted=False,accounted=False):
        if used<old or (used==old and not (accounted and items)):return
        if accounted:
            stack_changes={str(r["slot"]):r["count"] for r in items if r.get("stacked")}
            if prior is not None and any(r.get("source") in ("游戏日志","背包差异") for r in items):
                from .desk_harvest import changes
                stack_changes={str(i+1):n for i,(stacked,n) in changes(prior,img,self.reader).items() if stacked}
        intent=self.session.get("pickup_intent")
        key=f"{self.session['id']}-{self.session.get('batch',0)}-{old}-{used}"
        if intent and intent.get("batch_key"):
            key=intent["batch_key"]
        elif (self.evidence/(key+'-bag.png')).exists():
            # Emptying a chest may produce the same occupancy transition twice.
            key=f"{self.session['id']}-{uuid.uuid4().int}-{old}-{used}"
        if intent:
            intent["batch_key"]=key
            self.persist()
        if not accounted and len(items)>used-old and not (stack_changes and
                all(i.get('count')==1 for i in items) and
                len(items)==used-old+sum(stack_changes.values())):
            items=[]  # Never assign older still-visible toasts to a new batch.
        if not accounted and len(items)<used-old:
            items=items+[dict(name="名称待核",quality="新增占格",count=used-old-len(items))]
        save(self.evidence/(key+'-bag.png'),img[736:1068,462:956])
        save(self.evidence/(key+'-banners.png'),img[520:918,:233])
        entry=dict(before=old,after=used,items=items,slots=slots,trip=self.session['id'])
        if stack_changes:entry['stack_increases']=stack_changes
        if accounted:
            entry["receipt_version"]=2
            if intent:entry["evidence"]=intent["label"]+"-after.png"
        recorded=self.db.event("pickup",entry,key)
        self.db.loot(items,key)
        # Only an empty-to-occupied transition observed on this trip can be sold.
        # Preserve the original crop for the final comparison at the merchant.
        from .itemcheck import previous_intact
        previous=vis.scan_grid(prior,499,767) if prior is not None else None
        current=vis.scan_grid(img,499,767)
        if (previous is not None and previous.count==old and current.count==used
                and vis.new_slots(previous,current)==slots and len(slots)==used-old
                and previous_intact(prior,img,previous.cells,current.cells)):
            for slot in slots:
                self.session.setdefault('new_slots',{})[str(slot)]=key
            from .itemcheck import CHESTS
            if recorded and self.session['stage']=='farm':
                # Only hover a box identified in THIS pickup. Guessing which
                # cell belongs to an unplaced log line checks the whole bag.
                boxes={it["slot"]-1 for it in items if it.get("name") in CHESTS
                       and type(it.get("slot")) is int and not it.get("stacked")}
                if boxes and daily_chests.enabled():
                    self.session.setdefault('chest_check',[]).extend(int(i) for i in slots if i in boxes)
        elif slots:
            self.db.note('新物品来源未完全核实，仅入账，不开箱或出售该批。')
        self.last_count=used
        self.persist()
        return key

    def pick_due(self):
        return time.monotonic()-self.last_pick>600

    def step(self):
        if (self.session.get('pending_item') or self.session.get('pending_deposit')) and self.session['stage'] not in ('hold','native'):
            if self.stash is not None:
                return self.stash.hold('上次物品操作结果未确认，不重发')
            raise Blocked('待核实物品操作')
        if self.session['stage']!='farm':
            if self.stash is None:raise Blocked("等待接入收存流程")
            return self.stash.step()
        if not self.trusted or time.monotonic()-self.last_confirmed>900:self.check_map()
        im=self.frame()
        if not self.battlefield(im) or vis.overlay(im):
            self.status('等待战斗画面','等待原生重复关卡完成切场')
            return
        if not vis.combat_log(im):
            if im[380:690:5,210:390:5].mean()>6:raise Blocked("未知左侧面板")
            self.dev.key('C')
            pause(.8)
            im=self.frame()
            if not vis.combat_log(im):raise Blocked("未看到战斗日志")
        if not vis.repeat(im):raise Blocked("重复关卡状态不明")
        if self.session.get('mode')!='rift50' and time.monotonic()-self.last_log_check>2.5:
            self.last_log_check=time.monotonic()
            for rec in self.runreader.update(im):
                self.db.event('run',rec)
        if not vis.role(im):
            if im[355:707:4,540:892:4].mean()>6:raise Blocked("背包被遮挡")
            self.dev.key('I')
            pause(.7)
            im=self.frame()
        im,g=self.read_bag(im)
        if not g or g.count is None or vis.counter(im,self.reader)!=g.count:
            self.status('复核背包','等待物品格与容量数字一致')
            if time.monotonic()-self.last_good>40:
                self.evidence_frame('check-bag',im)
            return
        self.last_good=time.monotonic()
        if self.last_count is None:
            self.last_count=g.count
            self.session['initial']=g.count
            self.session['baseline']=g.occupied
            self.session['protected_baseline']=g.occupied
            self.persist()
            self.evidence_frame('start',im)
        elif 'baseline' not in self.session and g.count==self.session.get('initial') and not self.session.get('new_slots'):
            self.session['baseline']=g.occupied
            self.session.setdefault('protected_baseline',g.occupied)
            self.persist()
            self.evidence_frame('start',im)
        if self.last_frame is not None and self.last_grid is not None and g.count>=self.last_count:
            from .desk_harvest import changes as inventory_changes
            if inventory_changes(self.last_frame,im,self.reader):
                self.record_harvest(self.last_frame,im)
        elif g.count>self.last_count:
            self.add_batch(self.last_count,g.count,[],im,vis.new_slots(self.last_grid,g))
        if g.count<self.last_count:
            raise Blocked("战斗中背包容量意外减少，等待核实")
        self.last_frame=im
        self.last_grid=g
        self.status('裂隙 50 自动战斗' if self.session.get('mode')=='rift50' else '灰 4 自动战斗',f'原生重复关卡 · {self.last_count}/60 · 自动收取')
        if daily_chests.pending(self):
            from .merchant import process_new_chests
            self.status('核对本趟免费宝箱','只开新进包且已确认免费、未锁定、数量明确的普通、银色和金色宝箱')
            process_new_chests(self)
            return
        explicit=(DATA/'settle-request')
        if explicit.is_file() and explicit.read_text(encoding='utf8')==self.session['id'] and g.count<60:
            explicit.unlink(missing_ok=True)
            if self.stash and self.session.get('new_slots') and g.count>self.session['initial']:
                self.evidence_frame('requested-return',im)
                self.stash.advance('full',trial=True,requested_size=g.count)
                self.db.note('提前回城测试 · 已记录本趟进包格，先卖后存')
                return
        if g.count==60:
            pause(.8)
            frame=self.frame();other=vis.bag(frame)
            if other and other.count==60 and vis.counter(frame,self.reader)==60:
                self.evidence_frame("full",frame)
                self.session['stage']='full'
                self.persist()
                self.db.note("已核实背包 60/60，准备回城")
            return
        if self.pick_due():
            self.pickup(im,g,g.count)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--collect-only',action='store_true',help='拾取至满包后退出，不做入库')
    parser.add_argument('--start',action='store_true',help='由用户重新开始已停止的助手')
    parser.add_argument('--after-space',metavar='ID',help='手动腾出仓位后，从灰 4 新开一趟')
    args=parser.parse_args()
    guard=lock()
    if args.after_space:
        from .control import archive_overflow
        archive_overflow(DATA,args.after_space)
    elif args.start:
        from .control import archive_legacy_deposit
        archive_legacy_deposit(DATA)
    if args.start:(DATA/'STOP').unlink(missing_ok=True)
    if stopped():return
    db=Ledger(DATA)
    farm=None
    try:
        dev=Device(control=True)
        farm=Farm(dev,db)
        if not args.collect_only:
            from .town import Town
            farm.stash=Town(farm)
        farm.status("检查灰 4","识别地图和角色所在节点")
        db.note("纯视觉助手已启动 · 不改变游戏掉落筛选")
        failures=0
        while not stopped():
            if args.collect_only and (farm.session['stage']!='farm' or (DATA/'HANDOFF').exists()):
                farm.status('等待收存接管')
                break
            try:
                if (DATA/'PAUSE').exists():
                    farm.status('已暂停','可在工具目录手动恢复')
                    farm.trusted=False
                    pause(1)
                    continue
                if farm.session['stage'] not in ('native','hold') and not dev.front():
                    farm.trusted=False
                    if (DATA/'observer'/'no-focus').exists():
                        from .handoff import hand_back_once
                        if not hand_back_once(farm):
                            raise Blocked("双游戏模式 · 等待手动切回 Deskrawl")
                    if not dev.resume_idle():raise Blocked("已失焦，仅在空闲且能确认游戏目标时恢复")
                    farm.db.note("已恢复 Deskrawl 前台，将重新识别画面")
                farm.step()
                failures=0
                pause(.75)
            except Blocked as exc:
                failures+=1
                if failures==1:db.note('暂停输入 · '+str(exc))
                farm.status('暂停输入',str(exc))
                if not dev.front():farm.trusted=False
                pause(3 if failures<6 else 12)
        if stopped():farm.status('已停止')
    except KeyboardInterrupt:
        if farm:farm.status('已停止')
    except Exception as exc:
        db.note('异常停止 · '+str(exc))
        if farm:farm.status('异常停止',str(exc))
        traceback.print_exc()
        raise
    finally:
        db.close()
        guard.close()

if __name__=='__main__':
    main()
