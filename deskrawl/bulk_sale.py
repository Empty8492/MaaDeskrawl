"""Equipment-only NPC sale. The warehouse has no bulk operation."""
from __future__ import annotations

import json
import cv2
import numpy as np

from . import itemcheck, protected_bag, vision as vis
from .device import DATA, Blocked
from .farm import pause, stamp
from .itemcheck import icon, point

SELL=(1107,998)
UNVERIFIED_BASELINE='背包存在未经授权的原有物品，一键出售已停用'

def generation_id(s):
    return f"{s.get('batch',0)}.{len(s.get('opened',[]))}"


def selections(frame,anchor=(779,977),scale=1.0):
    """Read individual ticks. The consumable setting must show its empty box."""
    ticks=[]
    for dx,dy in [(0,0),(0,15),(139,1),(139,16),(139,31)]:
        x,y=anchor[0]+round(dx*scale),anchor[1]+round(dy*scale)
        p=frame[y-6:y+7,x-6:x+7]
        if p.shape!=(13,13,3):return None
        h,s,v=cv2.split(cv2.cvtColor(p,cv2.COLOR_BGR2HSV))
        green=int(((h>28)&(h<58)&(s>84)&(v>102)).sum())
        if green>=17:
            ticks.append(True)
        elif green==0 and p[2:11,2:11].mean()<43 and v.max()>100 and v.mean()>36:
            ticks.append(False)
        else:
            return None
    return tuple(ticks)


def ready(frame):
    from .merchant import shop
    return bool(shop(frame) and vis.near(frame,'buy-back',936,844,3,.86)
                and vis.near(frame,'shop-crown',926,421,3,.88)
                and vis.near(frame,'sale-checks',750,945,2,.95)
                and vis.near(frame,'sale-active',1086,985,3,.77)
                and selections(frame)==(True,False,True,True,True))


def protected_loadout(f, prefix=5):
    if prefix==1:
        return protected_bag.first_potion(f,right=True)
    return (vis.near(f,'safeitems',1212,708,4,.85)
            and all(vis.near(f,f'locked{i}',point(i)[0]+744,point(i)[1]-60,2,.93)
                    for i in range(4))
            and vis.near(f,'starter-potion',1406,709,3,.96))


def eligible_baseline(session,frame,occupied):
    if not protected_loadout(frame):return False
    if not set(range(5)).issubset(occupied):return False
    # The filter covers the whole bag. An old, unprotected item anywhere
    # is a reason to skip the click even if an individual new item is known.
    if session.get('protected_baseline')!=list(range(5)):
        return False
    return not session.get('bag_rearranged',False)


def changed_slots(pre,post,g0,g1,money0,money1,prefix=5):
    if None in (g0.count,g1.count,money0,money1):return None
    lost=set(g0.occupied)-set(g1.occupied)
    if (set(g1.occupied)-set(g0.occupied) or any(i<prefix for i in lost)
            or g0.count-g1.count!=len(lost)):return None
    if prefix==1 and (any(protected_bag.locked(pre,i) for i in lost)
            or any(protected_bag.locked(pre,i)!=protected_bag.locked(post,i) for i in g1.occupied)):
        return None
    if (lost and money1<=money0) or (not lost and money1!=money0):return None
    for slot in g1.occupied:
        if cv2.absdiff(icon(pre,slot)[:17],icon(post,slot)[:17]).mean()>4:return None
    return sorted(lost)


def warehouse_batch(s,frame,occupied):
    """The warehouse task uses the native equipment-only filter for the whole bag."""
    j=s.get('chest_job') or {}
    prefix=protected_bag.prefix(s)
    if prefix==1 and any(not s.get('new_slots',{}).get(str(i)) for i in occupied if i):
        return False
    return bool(s.get('stage')=='warehouse_chests' and s.get('mode') in ('gray4','rift50')
                and j.get('active') and j.get('step')=='bulk' and j.get('bulk_equipment')
                and (j.get('opened') or j.get('daily')) and not j.get('pending_boxes') and not j.get('intent')
                and not any(s.get(k) for k in ('pending_item','pending_deposit','navigation_intent','pickup_intent'))
                and not s.get('bag_rearranged') and set(range(prefix)).issubset(occupied)
                and protected_loadout(frame,prefix) and ready(frame))


def run(app):
    from .merchant import SALE, balance, grid, normalized, park
    s=app.session
    if s.get('pending_item') or s.get('pending_deposit'):raise Blocked('存在待复核交易，禁止一键出售')
    generation=generation_id(s)
    if generation in s.get('bulk_checked',[]):return
    first=park(app,True)
    if not ready(first):
        raise Blocked('商店筛选未确认。只勾选装备和普通、优秀、稀有，消耗品必须取消勾选')
    pre=normalized(first)
    g0=grid(app,pre)
    prefix=protected_bag.prefix(s)
    if not (warehouse_batch(s,first,g0.occupied) if s.get('stage')=='warehouse_chests'
            else eligible_baseline(s,first,g0.occupied)):
        raise Blocked(UNVERIFIED_BASELINE)
    if prefix==1 and not all(itemcheck.origin(app,i,pre,shop=True) for i in g0.occupied if i):
        raise Blocked('未逐格核实本趟拾取来源，不执行一键出售')
    money0=balance(app,first)
    if money0 is None or g0.count!=app.last_count:raise Blocked('一键出售前金币或背包容量无法核实')
    key=f"{s['id']}-bulk-{generation}"
    app.evidence_frame(key+'-before',first)

    def unchanged(f):
        if not ready(f) or balance(app,f)!=money0 or not protected_loadout(f,prefix):return False
        current=normalized(f)
        return changed_slots(pre,current,g0,grid(app,current),money0,money0,prefix)==[]

    def intent():
        from .device import USER,ct,wt
        p=wt.POINT()
        expected=app.dev.point(SELL)
        if (not USER.GetCursorPos(ct.byref(p)) or abs(p.x-expected.x)>4
                or abs(p.y-expected.y)>4 or not app.dev.owns(SELL)):
            raise Blocked('鼠标位置或窗口归属已变，不出售')
        if (DATA/'DISABLE_SALES').exists():raise Blocked('已停用商店出售')
        s['pending_item']=dict(operation='一键出售',key=key,before=money0,before_cells=list(g0.cells),
                               protected_prefix=prefix)
        app.persist()

    app.status('商店一键出售','仅装备 · 普通、优秀、稀有 · 不含消耗品')
    # Device.click checks the clicked window and refreshes the decision image.
    app.dev.click(SELL,unchanged,intent)
    pause(1.25)
    confirm_batch(app,key,generation,pre,g0,money0)


def confirm_batch(app,key,generation,pre,g0,money0,*,recovery=False):
    """Read the two result frames. No sale click is sent in this function."""
    from .merchant import SALE, balance, grid, normalized, park
    s=app.session
    prefix=protected_bag.receipt_prefix(s.get('pending_item') or {})
    if prefix==1 and not protected_bag.first_potion(pre):
        raise Blocked('出售前凭证中的首格锁定药品未核实')
    result=None
    for _ in range(3):
        after=park(app,True)
        if not ready(after) or not protected_loadout(after,prefix):
            raise Blocked('出售后弹窗或筛选变化，保留现场，不再次点击')
        money=balance(app,after)
        g1=grid(app,normalized(after))
        removed=changed_slots(pre,normalized(after),g0,g1,money0,money,prefix)
        if removed is None:raise Blocked('一键出售回执异常，原格或余额待核，不重发')
        if result==(removed,money):break
        result=(removed,money)
        pause(.5)
    else:raise Blocked('一键出售回执未稳定，不重发')
    if recovery and not removed:raise Blocked('出售后格位未变，无法证实已成交，保持暂停')
    app.evidence_frame(key+'-after',after)
    if removed:
        sources={str(i+1):s.get('new_slots',{}).get(str(i)) or
                 s.get('bulk_sources',{}).get(str(i)) for i in removed}
        event=dict(key=key,when=stamp(),trip=s['id'],kind='商店批量出售',
                   name=f'普通／优秀／稀有装备 ×{len(removed)}',quality='普通至稀有',
                   count=len(removed),slots=[i+1 for i in removed],source_keys=sources,
                   gold=money-money0,before=money0,after=money)
        if getattr(app,'mode',None) in ('gray4','rift50'):
            event.update(mode=app.mode,map='神话裂隙 50 层' if app.mode=='rift50' else '炼狱 · 灰烬之冠 4')
        if app.db.event('merchant_bulk',event,key):
            SALE.mkdir(exist_ok=True)
            with (SALE/'transactions.jsonl').open('a',encoding='utf8') as file:
                file.write(json.dumps(event,ensure_ascii=False)+'\n')
            app.db.note(f"商店一键出售 · {len(removed)} 件装备 · 实收 {money-money0} 金币")
        for slot in removed:s.get('new_slots',{}).pop(str(slot),None)
        s.setdefault('sold',[]).append(event)
    else:
        app.db.note('未观察到批量成交，不重复提交。只核验剩余传奇装备。')
    s.setdefault('bulk_checked',[]).append(generation)
    app.last_count=g1.count
    s.pop('pending_item')
    app.persist()
