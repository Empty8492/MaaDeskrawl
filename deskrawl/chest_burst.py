"""Burst-use a pre-authorised batch; reconcile one inventory diff and the log at the end."""
from contextlib import nullcontext
from uuid import uuid4

import cv2

from . import chest_open as boxes, daily_chests, desk_harvest, itemcheck, merchant, stash, town, vision
from .device import Blocked, DATA
from .farm import pause


def _safe_bag(raw,shifted):
    # The hovered card may cover the usual modal detector. The bank controls,
    # merchant, wrong-side footer or a different screen still disallow input.
    if (town.right_panel(raw) or merchant.shop(raw) or merchant.trade_menu(raw)
            or vision.lava(raw) or town.channel(raw)):
        return False
    if vision.near(raw,"take",990,1021,4,.82) and vision.near(raw,"store",1087,1022,4,.77):
        return False
    return (vision.near(raw,"bagfoot",1547,990,5,.78) if shifted
            else vision.near(raw,"bagfoot",812,1028,5,.74))



def _field_frame(f,shifted,park=True):
    if park:
        merchant.park(f,shifted)
    if shifted:
        from .right_bag import stable
        return stable(f)
    a=f.frame()
    pause(.20)
    b=f.frame()
    if not all(f.battlefield(im) and vision.role(im) and vision.repeat(im)
               and not vision.overlay(im) for im in (a,b)):
        raise Blocked("未能确认战斗背包和日志")
    first,last=merchant.grid(f,a),merchant.grid(f,b)
    if first.cells!=last.cells:
        raise Blocked("战场背包有变化，未继续开箱")
    return b,b,last


def _snapshot(f,ctx,shifted):
    return _field_frame(f,shifted) if ctx.get("field") else boxes._stable(f,shifted,True)


def _target(f,ctx,raw,shifted):
    if not ctx.get("field"):
        return _safe_bag(raw,shifted)
    from . import rift_vision
    if merchant.shop(raw) or town.right_panel(raw) or rift_vision.win(raw) or town.channel(raw):
        return False
    if shifted:
        return (vision.near(raw,"bagfoot",1547,990,5,.78) and not town.roof(raw)
                and vision.repeat(raw))
    return f.battlefield(raw) and vision.near(raw,"bagfoot",812,1028,5,.74) and vision.repeat(raw)


def field_boxes(f,*,shifted=False):
    """Approve only this pickup's free chests. Read the log once per group."""
    if not daily_chests.pending(f):
        return
    s=f.session
    ctx=s.get("field_burst")
    if ctx and ctx.get("intent"):
        result=settle(f,ctx)
    else:
        requested=[]
        used=0
        for i in list(dict.fromkeys(s.get("chest_check",[]))):
            if not daily_chests.pending(f):
                return
            raw,current,grid=_field_frame(f,shifted)
            if grid.count!=f.last_count or str(i) not in s.get("new_slots",{}):
                raise Blocked("免费箱的原格或背包占用未确认")
            card=merchant.read_slot(f,i,raw,shifted=shifted)
            if (card.name in itemcheck.CHESTS and card.action=="使用" and not card.price
                    and card.inside and used+card.inside<=60-grid.count):
                requested.append(dict(bag_slot=i,name=card.name,quality=card.quality,
                                      inside=card.inside,label=s["new_slots"][str(i)]))
                used+=card.inside-1
            else:
                s["chest_check"].remove(i)
        if not requested:
            s.pop("field_burst",None)
            f.persist()
            return
        ctx=dict(field=True,active=True,pending_boxes=requested)
        s["field_burst"]=ctx
        f.persist()
        result=run(f,ctx)
        if result is None:
            return
    opened=ctx["pending_boxes"][:result["sent"]]
    key=s["id"]+"-opened-"+str(s.get("action_seq",0)+1)
    from .device import save
    save(f.evidence/(key+"-bag.png"),result["after"][736:1068,462:956])
    slots=result["loot_slots"]
    rows=result["items"]
    f.db.event("pickup",dict(trip=s["id"],before=f.last_count,after=result["after_count"],
            items=rows,slots=slots,source="本趟免费宝箱",source_keys=result["source_labels"],
            receipt_version=2,boxes=len(opened),evidence=result["label"]+"-after.png"),key)
    f.db.loot(rows,key)
    for spec in opened:
        i=spec["bag_slot"]
        s["new_slots"].pop(str(i),None)
        if i in s.get("chest_check",[]):
            s["chest_check"].remove(i)
    for slot in slots:
        s["new_slots"][str(slot)]=key
    if result["shifted"]:
        s.setdefault("right_sources",[]).append(key)
    s.setdefault("opened",[]).append(dict(key=key,name="本趟免费宝箱",items=rows,harvest=rows,count=len(opened)))
    s["action_seq"]=s.get("action_seq",0)+1
    f.last_count=result["after_count"]
    f.last_grid=f.last_frame=None
    s.pop("field_burst",None)
    f.persist()
    daily_chests.pending(f)


def _verify_sources(f,ctx,before,grid):
    requested=ctx["pending_boxes"]
    slots=[row["bag_slot"] for row in requested]
    if ctx.get("field"):
        if (not slots or len(slots)!=len(set(slots)) or grid.count!=f.last_count
                or sum(row["inside"]-1 for row in requested)+1>60-grid.count):
            raise Blocked("本轮免费箱占用不符")
        for spec in requested:
            i=spec["bag_slot"]
            if (spec["name"] not in itemcheck.CHESTS or not boxes.supports(spec)
                    or spec["label"]!=f.session.get("new_slots",{}).get(str(i))
                    or not itemcheck.origin(f,i,before,shop=ctx["shifted"])):
                raise Blocked("本轮免费箱与收取记录不符")
        return slots
    if (not slots or len(set(slots))!=len(slots) or not all(boxes.supports(row) for row in requested)
            or grid.count!=f.last_count or len(slots)>ctx['free']//2
            or sum(row['inside'] for row in requested)+1>60-grid.count+len(slots)):
        raise Blocked("开箱前背包容量或来源不匹配")
    for spec in requested:
        slot=spec["bag_slot"]
        pos=itemcheck.point(slot)
        source=boxes._load(f,spec["label"]+"-after")
        if (grid.cells[slot]!=1 or not town.storage(source) or
                vision.scan_grid(source,499,767).cells[slot]!=1 or
                not stash._same_item(stash._tile(source,pos),stash._tile(before,pos))):
            raise Blocked("本批箱子原格与取仓画面不符，未开始连开")
    return slots


def run(f,ctx):
    field=bool(ctx.get("field"))
    if field and not daily_chests.pending(f):
        return None
    if (not ctx.get('active') or ctx.get('intent') or f.session.get('field_burst' if ctx.get("field") else 'chest_job') is not ctx
            or any(f.session.get(k) for k in ('pending_item','pending_deposit','navigation_intent','pickup_intent'))
            or (DATA/'DISABLE_CHESTS').exists()):
        raise Blocked('尚有未核实操作或开箱已停用')
    dev=f.dev
    first=f.frame()
    shifted=merchant.shifted_bag(first)
    if not ctx.get("field") and not vision.combat_log(first) and _safe_bag(first,shifted):
        if not ctx.get("log_attempted") and first[385:670:5,210:390:5].mean()<=6:
            ctx['log_attempted']=True
            f.persist()
            dev.key("C")
            pause(.57)
            first=f.frame()
            shifted=merchant.shifted_bag(first)
    ctx["shifted"]=shifted
    original,before,grid=_snapshot(f,ctx,shifted)
    slots=_verify_sources(f,ctx,before,grid)
    label="chest-burst-"+uuid4().hex
    f.evidence_frame(label+"-before",original)
    intent=dict(kind="burst",label=label,shifted=shifted,before_count=grid.count,
                boxes=list(ctx["pending_boxes"]),sent=0)
    ctx["intent"]=intent
    f.persist()
    shots=[]
    # No OCR or result handling in the input loop. Verify only pointer target,
    # window ownership and the pre-approved chest at this exact slot.
    try:
        for slot in slots:
            pos=itemcheck.point(slot)
            xy=merchant.shop_point(slot) if shifted else pos
            dev.hover(xy)
            shot=f.frame()
            if (not _target(f,ctx,shot,shifted) or not stash._present(f,xy) or
                    not boxes._hovered_art(stash._tile(before,pos),
                                           stash._tile(boxes._normalize(shot,shifted),pos))):
                raise Blocked("待开宝箱原格被遮挡，停止本批输入")
            dev.check()
            # The operator can turn off automatic opening during a burst.
            # Settle the sent prefix only; never send another click on resume.
            with daily_chests.permit_click() if field else nullcontext(True) as allowed:
                if not allowed:
                    if intent["sent"]:
                        break
                    daily_chests.pending(f)
                    return None
                if (DATA/"DISABLE_CHESTS").exists():
                    raise Blocked("开箱已停用")
                intent["sent"]+=1
                f.persist()
                if not stash._present(f,xy) or not dev.ctrl.post_click(*xy,contact=1).wait().succeeded:
                    raise Blocked('批量开箱结果待核')
            dev.sent()
            pause(.32)
            shots.append(f.frame())
    finally:
        for i,frame in enumerate(shots):
            f.evidence_frame(f"{label}-log-{i}",frame)
    return settle(f,ctx)


def _history(frames,reader,expected):
    from .chest_log import read_batch
    log=read_batch(frames,reader)
    if len(log)>expected:
        log=[]
    return log


def settle(f,ctx):
    intent=ctx["intent"]
    sent=intent["sent"]
    if (intent["kind"]!="burst" or not 0<=sent<=len(intent["boxes"])
            or intent["boxes"]!=ctx["pending_boxes"]):
        raise Blocked("开箱批次与原始凭证不一致")
    if not sent:
        ctx.pop("intent")
        f.persist()
        raise Blocked("未发出开箱操作，等待原格恢复")
    label=intent["label"]
    shifted=intent['shifted']
    original=boxes._load(f,label+"-before")
    before=boxes._normalize(original,shifted)
    final,after,grid=_snapshot(f,ctx,shifted)
    initial=vision.scan_grid(before,499,767)
    subset=intent["boxes"][:sent]
    source={box["bag_slot"] for box in subset}
    expected=sum(box["inside"] for box in subset)
    if (initial.count!=intent["before_count"] or len(source)!=sent or
            not initial.count-sent<=grid.count<=initial.count-sent+expected):
        raise Blocked("整批开箱后背包占格不符，不重复使用")
    for slot in initial.occupied:
        pos=itemcheck.point(slot)
        if slot in source:
            if grid.cells[slot] and stash._same_item(stash._tile(before,pos),stash._tile(after,pos)):
                raise Blocked("有箱子未确认消耗，不重复点击")
        elif not grid.cells[slot] or cv2.absdiff(itemcheck.icon(before,slot)[:17],itemcheck.icon(after,slot)[:17]).mean()>3:
            raise Blocked("开箱后旧物品发生移位，保留现场")
    slots=[i for i in grid.occupied if i in source or not initial.cells[i]]
    if len(slots)>expected:
        raise Blocked("开箱新增格与箱内件数不一致")
    f.evidence_frame(label+"-after",final)
    frames=[original]
    for i in range(sent):
        suffix=f"{label}-log-{i}"
        if (f.evidence/(suffix+".png")).is_file():
            frames.append(boxes._load(f,suffix))
    frames.append(final)
    log=_history(frames,f.reader,expected)
    rows=[]
    for r in log:
        color=r.get("color") or r.get("quality","")
        name=r["name"]
        rows.append(dict(name=name,kind=desk_harvest.known_type(name),color=color,
                         quality=desk_harvest._COLORS.get(color,"品质待核"),
                         quality_verified=False,count=r.get("count",1),verified=True,
                         recognition="游戏日志",source="游戏日志",evidence=label+"-after.png"))
    missing=max(len(slots)-len(rows),int(sum((r.get("count") or 0) for r in rows)<expected))
    for _ in range(missing):
        rows.append(dict(name="名称待核",count=None,quality="品质待核",kind="待核",verified=False))
    return dict(label=label,sent=sent,expected=expected,before_count=initial.count,
                after_count=grid.count,loot_slots=slots,items=rows,after=after,
                shifted=shifted,source_labels=[r["label"]for r in subset])
