"""Resolve newly acquired gear at the town merchant before entering storage."""
from __future__ import annotations
from contextlib import nullcontext
import json
import time
import cv2
import numpy as np

from . import daily_chests, vision as vis
from .device import DATA, Blocked, save, wt, ct, USER
from .farm import stamp, pause, write_atomic
from .itemcheck import Card, point, icon, same_icon, inspect, origin, CHESTS, previous_intact

SALE=DATA/'sale'
PARK=(703,356)
SHOP_PARK=(1441,322)

def shop(f):
    return f.shape[:2]==vis.SHAPE and all(vis.near(f,key,x,y,4,.82) for key,x,y in [
        ('shop-frame',829,1017),('shop-sell',1075,984),('shop-controls',758,947),('bagfoot',1547,990)])

def shifted_bag(f):
    return (vis.near(f,'bagfoot',1547,990,5,.78) and
            vis.near(f,'role',1406,304,6,.82))

def translated(f):
    if not vis.near(f,'bagfoot',1547,990,5,.78):raise Blocked('未确认右侧背包')
    out=np.zeros_like(f)
    out[38:,:1185]=f[:1030,735:]
    return out

def normalized(f):
    if not shop(f):raise Blocked('未确认回购栏、出售区及商店背包')
    return translated(f)

def shop_point(slot):
    x,y=point(slot)
    return x+735,y-38

def balance(app,f):
    import re
    if not shop(f):return None
    crop=f[996:1017,1238:1320].max(2)
    (v,confidence),=app.reader._ocr([cv2.resize(crop,None,fx=2,fy=2)])
    if confidence>.94 and re.fullmatch(r'\d{1,3}(?:,\d{3}){1,3}',v):return int(v.replace(',',''))
    votes=[]
    for scale,method in ((2,cv2.INTER_CUBIC),(3,cv2.INTER_CUBIC),(3,cv2.INTER_LANCZOS4)):
        (alt,score),=app.reader._ocr([cv2.resize(crop,None,fx=scale,fy=scale,interpolation=method)])
        if score>.94 and re.fullmatch(r'\d{1,3}(?:,\d{3}){1,3}',alt):
            votes.append(int(alt.replace(',','')))
    if len(votes)>=2 and len(set(votes))==1:return votes[0]
    return None

def show(app,phase,detail,rows):
    SALE.mkdir(exist_ok=True)
    write_atomic(SALE/'preview.json',dict(updated_at=stamp(),trip=app.session['id'],
        phase=phase,detail=detail,items=rows,
        blocker_count=sum(row.get('blocker') is True or row.get('decision')=='暂缓入库' for row in rows)))

def park(app,in_shop=False):
    app.dev.hover(SHOP_PARK if in_shop else PARK)
    pause(.36)
    return app.frame()

def grid(app,f):
    g=vis.scan_grid(f,499,767)
    if not vis.role(f) or g.count is None or vis.counter(f,app.reader)!=g.count:
        raise Blocked('未能确认背包网格及容量')
    return g

def _verified_card(app,frame,slot):
    if not _job_drop(app,slot):
        return inspect(frame,slot,app.reader)
    card=inspect(frame,slot,app.reader,warehouse_drop=True)
    if card.decision!="可出售":
        from .chest_offer import inspect as read_offer
        return read_offer(frame,slot,app.reader) or card
    return card


def reviewing_bag(session):
    job=session.get('chest_job') or {}
    return (session.get('stage')=='warehouse_chests' and job.get('active')
            and job.get('step')=='review' and not job.get('intent')
            and not any(session.get(k) for k in ('pending_item','pending_deposit','pickup_intent','navigation_intent')))


def read_slot(app,slot,f,in_shop=False,shifted=False):
    moved=in_shop or shifted
    transform=normalized if in_shop else translated
    if not origin(app,slot,transform(f) if moved else f,shop=moved):
        return Card('原有物品或发生移位','待核','保留','未确认本趟新增格')
    pos=shop_point(slot) if moved else point(slot)
    if not app.dev.owns(pos):
        pause(.45)
        app.dev.check()
        if not app.dev.owns(pos):
            return Card('格位被遮挡','待核','保留','其他窗口遮挡了目标，不移动或点击此格')
    app.dev.hover(pos)
    pause(.32)
    view=app.frame()
    if (shifted and not in_shop and reviewing_bag(app.session)
            and not vis.near(view,'bagfoot',1547,990,5,.78)):
        # A comparison may cover the entire footer. Do not interpret the
        # equipped item as the hovered one or grant any sale/salvage proof.
        app.evidence_frame(f"comparison-covered-{slot+1}",view)
        fresh=park(app,True)
        if not shifted_bag(fresh) or shop(fresh):
            raise Blocked('移开对比卡后未确认原背包')
        restored=translated(fresh)
        bag=grid(app,restored)
        if (bag.count!=app.last_count or slot not in bag.occupied
                or not origin(app,slot,restored,shop=True)):
            raise Blocked('对比卡收起后原格或来源变化')
        return Card('名称待核','待核','保留','对比卡遮挡背包，不参与分解')
    actual=transform(view) if moved else view
    card=_verified_card(app,actual,slot)
    if not in_shop and (not card.inside or not daily_chests.enabled()):
        from .stash_policy import read_stash_card,stash_category,SEALED_CHEST
        proof=read_stash_card(actual,slot,app.reader)
        category=stash_category(proof.name,proof.quality) if proof else None
        if category and (category!=SEALED_CHEST or not daily_chests.enabled()):
            card=proof
    x,y=pos
    label='offer' if in_shop else 'bag'
    save(app.evidence/f"review-{app.session.get('batch',0)}-{slot+1}-{label}.png",
         view[max(0,y-800):y+19,x-194:x+194])
    key=app.session.get('new_slots',{}).get(str(slot),'')
    if '-opened-' in key and not _job_drop(app,slot):
        source=next((chest for chest in app.session.get('opened',[]) if chest['key']==key),{})
        hits=[i for i in source.get('items',[]) if i.get('name')==card.name and i.get('count')==1]
        if len(hits)!=1:
            return Card(card.name,card.quality,'保留','与开箱横幅未能唯一对应')
    return card

def _job_drop(app,slot):
    s=app.session
    job=s.get('chest_job') or {}
    source=job.get("drops",{}).get(str(slot))
    return bool(s.get("stage")=="warehouse_chests" and job.get("active")
                and source and source==s.get("new_slots",{}).get(str(slot))
                and source.startswith(s.get("id","")+"-opened-"))


def saleable_drop(card,action):
    from .itemcheck import PARTS,GRADE,protected_equipment
    return (card.action==action and card.decision=="可出售" and card.price>0
            and card.quality[:2] in GRADE and card.quality[2:] in PARTS and not card.inside
            and not protected_equipment(card.name,card.quality,warehouse_drop=True))


def right_once(app,slot,card,operation,context,*,shifted=False):
    """The only right mouse input. A prior intent is never replayed."""
    s=app.session
    if s.get('pending_item'):raise Blocked('上次物品操作未取得回执')
    if operation=='开箱':
        if card.name not in CHESTS or card.action!='使用' or not card.inside or card.price:
            raise Blocked('只允许本趟普通免费箱')
        if not daily_chests.enabled():
            raise Blocked('宝箱自动开启已关闭')
    elif operation=='出售':
        if app.session.get("stage")=="warehouse_chests":
            raise Blocked("仓库整理仅允许按商店筛选一键出售，普通传奇交给分解面板")
        elif not single_legendary(card,'出售'):
            raise Blocked('逐件售出仅允许未锁定的普通角色传奇')
    else:raise ValueError(operation)
    sale=operation=='出售'
    def norm(view):
        if sale:return normalized(view)
        return translated(view) if shifted else view
    moved=sale or shifted
    xy=shop_point(slot) if moved else point(slot)
    pre=park(app,moved)
    g=grid(app,norm(pre))
    if slot not in g.occupied or g.count!=app.last_count or not origin(app,slot,norm(pre),shop=moved) or not context(pre):
        raise Blocked('原格、数量或商品面板已变化')
    if sale and (balance(app,pre) is None or not vis.near(pre,'shop-crown',926,421,4,.87)
                 or not vis.near(pre,'buy-back',936,844,4,.85)):
        raise Blocked('商店或金币未确认')
    if operation=='开箱' and 60-g.count<card.inside:
        raise Blocked('开箱预留格不足')
    app.dev.hover(xy)
    pause(.36)
    im=app.frame()
    if not context(im) or _verified_card(app,norm(im),slot)!=card or not app.dev.owns(xy):
        raise Blocked('物品详情再次核对不符')
    serial=s.get('action_seq',0)+1
    key=s['id']+f'-op-{serial}'
    app.evidence_frame(key+'-grid',pre)
    app.evidence_frame(key+'-before',im)
    fresh=app.frame()
    if not context(fresh) or not same_icon(icon(norm(im),slot),icon(norm(fresh),slot)) or _verified_card(app,norm(fresh),slot)!=card:
        raise Blocked('确认前物品变动')
    target=app.dev.point(xy)
    p=wt.POINT()
    USER.GetCursorPos(ct.byref(p))
    if abs(target.x-p.x)>4 or abs(target.y-p.y)>4:raise Blocked('用户移动了指针')
    with nullcontext(True) if sale else daily_chests.permit_click() as allowed:
        if not allowed:
            return None
        s.update(action_seq=serial,pending_item=dict(operation=operation,target=card.row(slot),key=key,
                                                   before_cells=list(g.cells),shifted=shifted))
        app.persist()
        app.dev.check()
        if (DATA/('DISABLE_SALES' if sale else 'DISABLE_CHESTS')).exists():raise Blocked('该项物品操作已停用')
        USER.GetCursorPos(ct.byref(p))
        if not app.dev.owns(xy) or abs(target.x-p.x)>4 or abs(target.y-p.y)>4:
            raise Blocked('物品格失去窗口归属')
        if not app.dev.ctrl.post_click(*xy,contact=1).wait().succeeded:
            raise Blocked('物品操作执行结果未知，不重发')
    app.dev.sent()
    pause(.85)
    after=app.frame()
    app.evidence_frame(key+'-after',after)
    return pre,after,key


def confirm_open(app,post,action_key):
    """The chest can be replaced in the same cell. Never infer failure from count alone."""
    s=app.session
    pending=s['pending_item']
    if pending['operation']!='开箱' or action_key!=pending['key']:raise Blocked('开箱回执无法对应')
    row=pending['target']
    slot=row['slot']-1
    before=cv2.imdecode(np.fromfile(app.evidence/(action_key+'-before.png'),np.uint8),1)
    start=cv2.imdecode(np.fromfile(app.evidence/(s['new_slots'][str(slot)]+'-bag.png'),np.uint8),1)
    shifted=pending.get('shifted',False)
    raw=park(app,shifted)
    app.evidence_frame(action_key+'-result',raw)
    current=translated(raw) if shifted else raw
    post_bag=translated(post) if shifted else post
    g=grid(app,current)
    pause(.31)
    clean=translated(app.frame()) if shifted else app.frame()
    if (not same_icon(icon(current,slot),icon(clean,slot)) or grid(app,clean).cells!=g.cells or
            cv2.matchTemplate(icon(current,slot),icon(post_bag,slot),cv2.TM_CCOEFF_NORMED)[0,0]<.80 or
            same_icon(icon(start,slot,True),icon(current,slot))):
        raise Blocked('开箱原格未确认变化，不重复使用')
    new=app.reader.read(post)
    for old in app.reader.read(before):
        if old in new:new.remove(old)
    if not new or not app.last_count-1<=g.count<=app.last_count-1+row['inside']:
        raise Blocked('开箱提示或格数待核，停止后续物品操作')
    # Additional loot may occupy a free slot. Only an unambiguous changed
    # slot is considered for sale, never an existing stack or a moved item.
    key=s['id']+f"-opened-{s['action_seq']}"
    save(app.evidence/(key+'-bag.png'),current[736:1068,462:956])
    save(app.evidence/(key+'-banners.png'),post[520:918,:233])
    new_cells=[]
    if g.cells[slot]==1:new_cells.append(slot)
    if pending.get('before_cells'):
        new_cells.extend(i for i,old in enumerate(pending['before_cells']) if old==0 and g.cells[i]==1)
    if len(new_cells)>row['inside']:raise Blocked('开箱伴随非预期变化')
    original_raw=cv2.imdecode(np.fromfile(app.evidence/(action_key+'-grid.png'),np.uint8),1)
    original=translated(original_raw) if shifted else original_raw
    reliable=previous_intact(original,current,pending.get('before_cells',[]),g.cells,slot)
    source_key=s['new_slots'].get(str(slot))
    # The gameplay receipt above governs provenance. The statistical
    # receipt also accounts for consumables merging into existing stacks.
    if callable(getattr(type(app),"harvest_rows",None)):
        rows=app.harvest_rows(original,current,raw_before=original_raw,observed=post,
                              shifted=shifted,replacement=slot,label=key)
    else:
        rows=new
    if not rows:
        rows=[{"name":"名称待核","quality":"品质待核","kind":"待核","count":None,
               "verified":False,"stacked":False,"evidence":action_key+"-after.png"}]
    entry=dict(before=app.last_count,after=g.count,items=rows,slots=new_cells,
               trip=s['id'],source=row['name'],source_key=source_key,source_slot=slot+1,
               receipt_version=2,evidence=action_key+'-after.png')
    stacks={str(item['slot']):item['count'] for item in rows if item.get('stacked')}
    if stacks:
        entry['stack_increases']=stacks
    app.db.event('pickup',entry,key)
    app.db.loot(rows,key)
    s['new_slots'].pop(str(slot),None)
    if reliable and len(new)==len(new_cells)==row['inside']:
        for i in new_cells:s['new_slots'][str(i)]=key
    else:
        app.db.note('开箱后物品未能逐一对应，保留本批。')
        if not reliable:s['new_slots']={}
    app.db.note('开箱已确认 · '+row['name']+' → '+'、'.join(i['name'] for i in rows))
    s.setdefault('opened',[]).append(dict(key=key,name=row['name'],items=new,harvest=rows))
    app.last_count=g.count
    s.pop('pending_item')
    app.persist()
    return current


def sale_result(before,after,slot,old_gold,new_gold,card):
    if old_gold is None or new_gold is None or card.price<=0:return False
    if before.count is None or after.count is None:return False
    expected=list(before.cells)
    if expected[slot]!=1:return False
    expected[slot]=0
    return tuple(expected)==after.cells and new_gold-old_gold==card.price


def confirm_sale(app,pre,key):
    s=app.session
    pending=s['pending_item']
    if pending['operation']!='出售' or key!=pending['key']:raise Blocked('出售回执无法对应')
    row=pending['target']
    card=Card(**{k:row[k] for k in Card.__dataclass_fields__})
    slot=row['slot']-1
    current=park(app,True)
    before=grid(app,normalized(pre))
    after=grid(app,normalized(current))
    old=balance(app,pre)
    new=balance(app,current)
    if not sale_result(before,after,slot,old,new,card):
        raise Blocked('原格或金币变化与售价不符，保留商店现场，不重卖')
    pause(.4)
    final=app.frame()
    if grid(app,normalized(final)).cells!=after.cells or balance(app,final)!=new:
        raise Blocked('出售回执复核不一致，不重卖')
    app.evidence_frame(key+'-result',final)
    event=dict(when=stamp(),trip=s['id'],name=card.name,slot=slot+1,quality=card.quality,
               gold=card.price,kind='商店出售',key=key,before=old,after=new,
               source_key=s['new_slots'][str(slot)])
    if getattr(app,'mode',None) in ('gray4','rift50'):
        event.update(mode=app.mode,map='神话裂隙 50 层' if app.mode=='rift50' else '炼狱 · 灰烬之冠 4')
    if app.db.event('merchant_sale',event,key):
        SALE.mkdir(exist_ok=True)
        with (SALE/'transactions.jsonl').open('a',encoding='utf8') as sink:
            sink.write(json.dumps(event,ensure_ascii=False)+'\n')
        app.db.note(f"商店出售 · {card.name}（{card.quality}） · +{card.price} 金币 · 第 {slot+1} 格已空")
    s.setdefault('sold',[]).append(event)
    s['new_slots'].pop(str(slot),None)
    s.pop('pending_item')
    app.last_count=after.count
    app.persist()
    return final

def trade_menu(f):
    if _market_menu(f) is not None:
        return True
    return _winter_menu(f)


def _market_menu(f):
    """Find the two menu rows below the title. Never reuse a winter click here."""
    from .town import market_vault
    vault=market_vault(f)
    if not vault:
        return None
    x=vault[0]-539
    if x<50 or not vis.near(f,'trade-leave',x-19,846,5,.81):
        return None
    title=f[799:816,x-34:x+34].astype(np.int16)
    b,g,r=cv2.split(title)
    ink=(r>156)&(r>g+20)&(g>b+32)
    l,t,width,height=cv2.boundingRect(ink.astype(np.uint8))
    if not (39<=width<=48 and 11<=height<=17 and abs(l+width/2-34)<4):
        return None
    return (x,832)


def _market_trade_verified(f,point,reader):
    if _market_menu(f)!=point:
        return False
    x,_=point
    rows=[cv2.resize(cv2.cvtColor(f[y:y+22,x-34:x+34],cv2.COLOR_BGR2GRAY),None,fx=3,fy=3)
          for y in (795,819,845)]
    labels=reader._ocr(rows)
    return len(labels)==3 and all(word==expected and conf>=.96 for (word,conf),expected in
                                  zip(labels,("老奶奶","交易","离开")))


def _winter_menu(f):
    if not (vis.near(f,'merchant-name',598,795,6,.87)
            and vis.near(f,'trade-leave',623,844,6,.81)):
        return False
    if vis.near(f,'trade-entry',622,819,6,.70):
        return True
    # Hover changes the white text to gold over a translucent roof.
    # Match both unaffected strokes and the gold tint at the same point.
    patch=f[815:845,618:666]
    b,g,r=cv2.split(patch.astype(np.int16))
    if not 87<=np.count_nonzero((r>114)&(g>91)&(b+40<g))<=250:
        return False
    t=vis.template('trade-entry')
    hits=[cv2.minMaxLoc(cv2.matchTemplate(patch[:,:,i],t[:,:,i],cv2.TM_CCOEFF_NORMED))
          for i in (1,2)]
    return all(score>=.86 and abs(x-4)<=2 and abs(y-4)<=2 for _,score,_,(x,y) in hits) and hits[0][3]==hits[1][3]


def _grocer_hover(frame, point, reader):
    x, y = point
    if vis.locate(frame, 'grocer', (x - 116, y - 143, x + 105, y - 8))[0] > .83:
        return True

    # The old template includes the scenery behind the tooltip. Isolate the
    # two lines at their calibrated offsets before reading either of them.
    name = frame[y - 83:y - 59, x - 57:x + 52].astype(np.int16)
    role = frame[y - 59:y - 37, x - 40:x + 33].astype(np.int16)
    if name.shape != (24, 109, 3) or role.shape != (22, 73, 3):
        return False
    white = np.where(np.ptp(name, axis=2) <= 38,
                     np.clip((name.min(axis=2) - 115) * 2, 0, 255), 0).astype(np.uint8)
    blue, green, red = cv2.split(role)
    orange = np.clip((red - blue) * 2, 0, 255).astype(np.uint8)
    role_ink = orange >= 90
    orange_hue = (red - green >= 22) & (green - blue >= 15)
    name_x, name_y, name_width, name_height = cv2.boundingRect((white >= 90).astype(np.uint8))
    if 43<=name_width<=50 and 12<=name_height<=18 and abs(name_x+name_width/2-54)<=3:
        from .town import market_vault
        vault=market_vault(frame)
        if not vault or point!=(vault[0]-535,vault[1]-10):
            return False
        # The non-winter grocer's shorter name sits over the awning.
        # Exclude the warm wooden post outside the orange role caption.
        line=orange[:20,7:67]
        rx,ry,rw,rh=cv2.boundingRect((line>=90).astype(np.uint8))
        if not (50<=rw<=59 and 12<=rh<=17 and abs(rx+rw/2-30)<=3 and
                20<=24+ry-name_y<=26):
            return False
        crops=[cv2.resize(np.pad(glyphs,((3,3),(4,4))),None,fx=2,fy=2,
                          interpolation=cv2.INTER_CUBIC) for glyphs in (white[:,25:82],line)]
        (who,a),(job,b)=reader._ocr(crops)
        return who=="老奶奶" and job=="杂货商人" and min(a,b)>=.98
    role_x, role_y, role_width, role_height = cv2.boundingRect(role_ink.astype(np.uint8))
    if not (87 <= name_width <= 100 and 12 <= name_height <= 18
            and 48 <= role_width <= 60 and 11 <= role_height <= 17):
        return False
    name_center = name_x + name_width / 2 - 57
    role_center = role_x + role_width / 2 - 40
    if (abs(name_center - role_center) > 4 or not 20 <= 24 + role_y - name_y <= 26
            or np.count_nonzero(role_ink & orange_hue) < .85 * np.count_nonzero(role_ink)):
        return False

    crops = [cv2.resize(np.pad(line, ((2, 3), (4, 5))), None, fx=2, fy=2,
                        interpolation=cv2.INTER_CUBIC) for line in (white, orange)]
    (name_text, name_score), (role_text, role_score) = reader._ocr(crops)
    return (name_text == '商人英格丽德' and name_score >= .98
            and role_text == '杂货商人' and role_score >= .98)


def enter_shop(app):
    from .town import roof, market_vault
    v=app.frame()
    if shop(v):return
    if not trade_menu(v):
        p=roof(v)
        if p is None or vis.role(v):raise Blocked('未确认雪城交易入口')
        # The open-air market has a wider gap between the vault and
        # the grocer. A projected position never authorizes a click.
        xy=(p[0]-535,p[1]-10) if market_vault(v)==p else (p[0]-445,p[1]+6)
        def vendor(f):
            return roof(f)==p and _grocer_hover(f,xy,app.reader)
        app.dev.hover(xy)
        pause(.3)
        if not vendor(app.frame()):raise Blocked('未确认杂货商人悬停名称')
        app.dev.click(xy,vendor)
        for _ in range(16):
            pause(.28)
            if trade_menu(app.frame()):break
        else:
            app.evidence_frame("unverified-merchant-menu",app.frame())
            raise Blocked('未见杂货商的交易菜单')
    current=app.frame()
    target=_market_menu(current)
    if target is not None:
        def verify_menu(view):
            return _market_trade_verified(view,target,app.reader)
        if not verify_menu(current):
            raise Blocked("集市商人菜单三行文字未核实")
        app.dev.click(target,verify_menu)
    else:
        if not _winter_menu(current):
            raise Blocked("交易菜单已变化")
        app.dev.click((642,830),_winter_menu)
    pause(.8)
    if not shop(app.frame()):raise Blocked('商店回购栏与背包未就绪')


def opened_context(f):
    # "Use" must appear on the item itself. The shop overlay and storage
    # inventory layout are specifically excluded.
    from .town import right_panel
    return (not shop(f) and not right_panel(f) and
            vis.near(f,'bagfoot',812,1028,5,.74) and not vis.overlay(f))


def collect_chest(app,slot,card,shifted=False):
    def context(f):
        if not shifted:return opened_context(f)
        return not shop(f) and not trade_menu(f) and vis.near(f,'bagfoot',1547,990,5,.78)
    receipt=right_once(app,slot,card,'开箱',context,shifted=shifted)
    if receipt is None:
        return
    _,after,key=receipt
    confirm_open(app,after,key)
    app.last_grid=None
    app.last_frame=None


def process_new_chests(app):
    """Use newly acquired free chests while there is space, before returning to town."""
    if not daily_chests.pending(app):
        return
    s=app.session
    pending=s.get('chest_check',[])
    if not pending:return
    if getattr(app,"mode",None) in ("gray4","rift50"):
        from .chest_burst import field_boxes
        return field_boxes(app)
    for slot in list(pending):
        if not daily_chests.pending(app):
            return
        f=park(app)
        if not app.battlefield(f) or not vis.repeat(f) or grid(app,f).count!=app.last_count:
            raise Blocked('开箱前需重新确认战斗与背包')
        card=read_slot(app,slot,f)
        if card.inside and card.inside<=60-app.last_count:
            collect_chest(app,slot,card)
        pending.remove(slot)
        app.persist()
    park(app)


def summary_rows(app,rows):
    result=[dict(page='背包',slot=r.get('slot','整批'),name=r['name'],quality=r['quality'],
        decision='已出售',reason=f"原格已空 · +{r['gold']} 金币") for r in app.session.get('sold',[])]
    return result+list(rows.values())


def single_legendary(card,action):
    from .itemcheck import PARTS
    return (card.action==action and card.decision=='可出售' and card.price>0
            and card.quality[:2] in ('传奇','传说') and card.quality[2:] in PARTS)


def plan_storage(session,rows):
    """Explicit positives only. A failed sale or a skipped slot is not permission to store."""
    from .stash_policy import stash_category,SEALED_CHEST
    result={}
    for i,row in rows.items():
        source=session.get('new_slots',{}).get(str(i))
        category=stash_category(row.get('name'),row.get('quality'))
        if row.get('name')=='炼狱头骨':
            row.update(decision='保留',reason='保留随身入场资源',blocker=False)
            continue
        action = row.get('action')
        gold_bar = (row.get('name'), row.get('quality'), action) == ('金条', '传奇商品', '标记为锁定')
        if category==SEALED_CHEST:
            # The number of items inside only matters when opening a chest.
            # Require an unlocked, identified item from this trip instead.
            allowed=(not daily_chests.enabled() and action=='使用'
                     and i not in session.get('protected_baseline',[])
                     and i not in session.get('baseline',[])
                     and (row.get('reason')==category or
                          (row.get('reason')=='普通免费宝箱 · 仅允许使用一次' and row.get('inside'))))
        else:
            allowed=(row.get('reason')==category and not row.get('inside')
                     and (action in ('装备','使用','拆分堆叠') or gold_bar))
        if category and source and row.get('decision')=='保留' and allowed:
            result[str(i)]={'name':row['name'],'quality':row['quality'],'source_key':source}
            row.update(reason='准入 · '+category,blocker=False)
        else:
            reason=row.get('reason','无明确白名单证据')
            if row.get('decision')=='可出售':reason='未取得售出回执，不允许入库'
            row.update(decision='暂缓入库',reason=reason,blocker=True)
    return result


def reviewed_chests(app):
    """Build a preflight list from this batch's saved pre-click inspections.

    No sale or opening is planned. Origin, icon, lock state and bank action are
    checked again by the live single-item deposit path.
    """
    from .stash_policy import mythic_card,sealed_chest_card
    s=app.session
    done={(r.get("source_key"),r.get("source_slot")) for r in s.get("receipts",[])}
    rows={}
    for key,source in s.get("new_slots",{}).items():
        if (not key.isdecimal() or not 0<=int(key)<60 or not source
                or (source,None) in done or (source,int(key)+1) in done
                or not source.startswith(s["id"]+"-") or "-opened-" in source):
            continue
        slot=int(key)
        path=app.evidence/f"review-{s.get('batch',0)}-{slot+1}-bag.png"
        if not path.is_file() or not path.stat().st_size:
            continue
        crop=cv2.imdecode(np.fromfile(path,np.uint8),1)
        if crop is None or crop.shape[1]!=388 or crop.shape[0]<320:
            continue
        card=mythic_card(crop,194,crop.shape[0]-19,app.reader,bank=False)
        if not card and not daily_chests.enabled():
            card=sealed_chest_card(crop,194,crop.shape[0]-19,app.reader,bank=False)
        if card:
            rows[slot]=card.row(slot)
    return plan_storage(s,rows)


def scan(app,shifted=False):
    rows={}
    candidates={}
    first=park(app,shifted)
    current=grid(app,translated(first) if shifted else first)
    for index in current.occupied:
        if str(index) not in app.session.get('new_slots',{}):
            if index not in app.session.get('baseline',[]):
                rows[index]=Card('未确认来源','待核','暂缓入库','无法证明本趟新增，不出售也不存入').row(index)
            continue
        f=park(app,shifted)
        g=grid(app,translated(f) if shifted else f)
        if g.count!=app.last_count:raise Blocked('核对时背包数量发生变化')
        if index not in g.occupied:continue
        card=read_slot(app,index,f,shifted=shifted)
        if card.inside and 60-g.count>=card.inside and daily_chests.enabled():
            collect_chest(app,index,card,shifted)
            return None,None
        if single_legendary(card,'装备'):
            candidates[index]=card
        rows[index]=card.row(index)
        if card.decision=='可出售' and index not in candidates:
            rows[index].update(decision='暂缓入库',reason='未确认批量成交，不逐件补卖低档装备')
        if (len(rows)%6)==1:
            app.status('回城 · 逐格核验',f"已检查 {len(rows)} 格，仅核对本趟新增物品")
            show(app,'检查本趟新增物品','未锁定且没有特殊标记的普通到传奇装备才可出售。',summary_rows(app,rows))
    return rows,candidates


def matching_offer(original,offer):
    return (single_legendary(original,'装备') and single_legendary(offer,'出售')
            and original.price==offer.price
            and original.name==offer.name and original.quality==offer.quality)


def _settle(town,frame):
    from .town import roof
    app=town.app
    s=app.session
    if s.get('pending_item') or s.get('pending_deposit'):raise Blocked('上次交易回执不确定，禁止重试')
    s['stash_plan']={}
    s['merchant_checked']=False
    app.persist()
    from .bulk_sale import generation_id
    generation=generation_id(s)
    if (s.get('new_slots') and generation not in s.get('bulk_checked',[])
            and not (DATA/'DISABLE_SALES').exists()):
        from .bulk_sale import run as bulk_sell
        from .bag_audit import replay,matches_counter
        proof=None
        audit_frame=None
        if (getattr(app,'mode',None) in ('gray4','rift50') and not shop(frame)
                and not trade_menu(frame) and not shifted_bag(frame)
                and s.get('baseline')==list(range(5)) and not s.get('sold') and not s.get('opened')):
            if roof(frame) and not vis.role(frame) and not vis.overlay(frame):
                app.dev.key('I')
                pause(.75)
                frame=app.frame()
            if vis.role(frame):
                frame=park(app)
                proof=replay(app,frame)
                if proof:
                    audit_frame=frame
                    app.evidence_frame('bulk-audit-'+generation,frame)
        if not proof and s.get('receipts') and getattr(app,'mode',None) in ('gray4','rift50'):
            # The merchant can shift the bag to the right. Use only the last
            # verified receipt and compare every slot to the live shop.
            from .rift_receipt import saved
            latest=s['receipts'][-1]
            if latest.get('after',{}).get('bag')==app.last_count and latest.get('destination'):
                audit_frame=saved(app,latest['label']+'-after')
                proof=replay(app,audit_frame)
        if not shop(frame) and (vis.role(frame) or shifted_bag(frame)):
            app.dev.key('I')
            pause(.78)
        enter_shop(app)
        if getattr(app,'mode',None) in ('gray4','rift50'):
            from .bulk_sale import eligible_baseline
            check=park(app,True)
            check_bag=normalized(check)
            current=grid(app,check_bag)
            all_traced=all(index<5 or origin(app,index,check_bag,shop=True) for index in current.occupied)
            if not all_traced and proof and matches_counter(audit_frame,check_bag):
                all_traced=True
                s['bulk_sources']=proof
                app.persist()
            if not eligible_baseline(s,check,current.occupied) or not all_traced:
                if generation not in s.setdefault('bulk_skipped',[]):
                    s['bulk_skipped'].append(generation)
                s.setdefault('bulk_checked',[]).append(generation)
                message='未能逐格核实来源或保护状态，已跳过一键出售。仅核验本趟普通传奇和白名单入库。'
                app.db.note(message)
                app.owner.emit('提醒',message,mode=app.mode)
                app.persist()
            else:bulk_sell(app)
        else:bulk_sell(app)
        frame=app.frame()
    if shop(frame) or trade_menu(frame):
        # Resume only after a positively identified, non-modal shop screen.
        if shop(frame):
            frame=park(app,True)
            if not (shop(frame) and vis.near(frame,'shop-crown',926,421,4,.87)):
                raise Blocked('商店状态未确认')
        app.dev.key('ESC')
        pause(.8)
        frame=app.frame()
    if vis.near(frame,'bagfoot',812,1028,5,.74) and not vis.role(frame):
        frame=park(app)
        if not vis.role(frame):raise Blocked('未确认无遮挡的城镇背包')
    if not vis.role(frame) and not shifted_bag(frame):
        if not roof(frame) or shop(frame) or vis.lava(frame):raise Blocked('尚未确认回城后的背包位置')
        app.dev.key('I')
        pause(.8)
        frame=app.frame()
    shifted=shifted_bag(frame)
    if shop(frame):raise Blocked('交易面板仍未关闭')
    for _ in range(61):
        rows,candidates=scan(app,shifted)
        if rows is not None:break
    else:raise Blocked('开箱次数超限')
    # A chest opened with newly freed space may create a distinct sale batch.
    if (generation_id(s)!=generation and not (DATA/'DISABLE_SALES').exists()
            and any(row.get('quality','')[:2] in {'优秀','稀有','普通'}
                    and row.get('action')=='装备' and row.get('price',0)>0
                    for row in rows.values())):
        return
    show(app,'一键出售后复核','只单卖普通角色传奇。传奇仆从装备按白名单存放。',summary_rows(app,rows))
    final_bag=park(app,shifted)
    if grid(app,translated(final_bag) if shifted else final_bag).count!=app.last_count:
        raise Blocked('交易前格数不符')
    app.dev.key('I')
    pause(.7)
    sold_before=len(s.get('sold',[]))
    if candidates and not (DATA/'DISABLE_SALES').exists():
        enter_shop(app)
        for slot in sorted(candidates,reverse=True):
            app.status('先卖后存',f"商店核对第 {slot+1} 格 · {candidates[slot].name}")
            base=park(app,True)
            offer=read_slot(app,slot,base,True)
            if not matching_offer(candidates[slot],offer):
                rows[slot].update(decision='暂缓入库',reason=offer.reason if offer.name=='格位被遮挡'
                                  else '商店与原背包证据未完全一致')
                continue
            pre,_,key=right_once(app,slot,offer,'出售',shop)
            confirm_sale(app,pre,key)
            del rows[slot]
            show(app,'商店成交复核','已售物品仅在原格腾空且金币增量等于售价后记账。',summary_rows(app,rows))
        if not shop(park(app,True)):raise Blocked('商店状态变化')
        app.dev.key('ESC')
        pause(.8)
    if not roof(app.frame()):raise Blocked('未确认从商店返回雪城')
    if (len(s.get('sold',[]))>sold_before and any(r.get('inside') for r in rows.values())
            and daily_chests.enabled()):
        # First pass can start with 60/60. Space freed by selling is now safe
        # to use for a second pass over only the remaining acquired chests.
        app.db.note('出售已腾出空格，入库前复查本趟免费箱。')
        return
    plan=plan_storage(s,rows)
    show(app,'白名单逐件入库',f'本趟准入 {len(plan)} 格，其余未售出物品留在背包。',summary_rows(app,rows))
    town.advance('town',merchant_checked=True,stash_plan=plan)


def settle(town,frame):
    try:
        _settle(town,frame)
    except Blocked as exc:
        if not town.dev.front():raise
        if getattr(town.app,'statefile',None)==DATA/'session.json' and (DATA/'PAUSE').exists() and not town.s.get('pending_item'):raise
        town.hold(str(exc))
