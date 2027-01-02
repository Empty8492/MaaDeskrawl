"""Single-use warehouse runs, driven only by the existing foreground lease."""
import shutil
import time
from uuid import uuid4

import cv2
import numpy as np

from . import vision as vis, combat_recovery, rift_vision as rv, stash, town
from .device import Blocked, DATA, save
from . import merchant, protected_bag, rift_receipt
from .farm import pause

STAGE="warehouse_chests"
BUSY=("pending_item","pending_deposit","navigation_intent","pickup_intent","chest_check")
COUNTERS=("taken","opened","sold","salvaged","stored","skipped","batch")


def unresolved(session,j):
    held=set()
    for entry in j.get("skips",[]):
        slot=entry.get("slot")
        if entry["reason"].startswith(("无法确认可开启","该箱所需")):
            held.add(("box",entry["page"],slot))
        else:
            source=session.get("new_slots",{}).get(str(slot))
            if source and source==entry.get("source"):
                held.add(("item",source,slot))
    return len(held)


def publish(w):
    f=w.farm
    j=f.session["chest_job"]
    if j.get("active"):
        sales=f.session.get("sold",[])[j.get("sales_offset",0):]
        j.update(skipped=unresolved(f.session,j),
                 sold=sum(item.get("count",1) for item in sales),
                 stored=sum(r.get("freed",1) for r in f.session.get("receipts",[])[j.get("store_offset",0):]))
    w.state["chest_job"]={k:j.get(k) for k in ("active","phase","page","detail",*COUNTERS)}
    if f.session["stage"]==STAGE:
        w.state.update(phase=j["phase"],detail=j["detail"],bag_used=f.last_count,
                       hold=False,passive=False,level="维尔达克之城" if j.get("town") else "炼狱 · 灰烬之冠 4")


def start(w,token):
    f=w.farm
    s=f.session
    if ((s.get("chest_job") or {}).get("id")==token or (s.get("chest_job") or {}).get("active")):
        return "已接收该仓库任务，未重复提交"
    if (w.target!="gray4" or f.mode!="gray4" or s.get("stage")!="farm" or f.passive
            or any(s.get(k) for k in BUSY) or w.state.get("hold") or s.get("stash_plan")
            or (DATA/"DISABLE_CHESTS").exists()):
        return "当前有其他操作，未开始清理"
    j=dict(id=token,active=True,step="return",phase="准备清理仓库",page=0,
           detail="核对灰 4 后回城",pending_boxes=[],drops={},offers={},skips=[],
           sales_offset=len(s.get("sold",[])),store_offset=len(s.get("receipts",[])),**dict.fromkeys(COUNTERS,0))
    f.stash.advance(STAGE,chest_job=j)
    publish(w)
    return j["detail"]


def start_daily(w):
    """Run the same cleanup at a verified normal gray/rift town return."""
    f=w.farm
    s=f.session
    if (s.get("stage")!="sell" or not s.get("returned") or f.mode not in ("gray4","rift50")
            or any(s.get(k) for k in BUSY[:-1]) or (s.get("chest_job") or {}).get("active")
            or (DATA/"DISABLE_SALES").exists()):
        raise Blocked("回城整理前存在待核操作或出售已停用")
    j=dict(id=uuid4().hex,active=True,daily=True,town=True,step="bulk",phase="商店一键出售",
           detail="只选装备 · 普通、优秀、稀有",pending_boxes=[],bulk_equipment=True,
           drops=dict(s.get("new_slots",{})),offers={},reviewed=[],skips=[],settling=True,
           sales_offset=len(s.get("sold",[])),store_offset=len(s.get("receipts",[])),
           **dict.fromkeys(COUNTERS,0))
    j["batch"]=1
    if protected_bag.started_with_potion_only(f):
        j["potion_only"]=True
    s.pop("stash_pages",None)
    s.pop("stash_snapshots",None)
    f.stash.advance(STAGE,chest_job=j,stash_plan={})
    publish(w)


def move(w,step,phase,detail="",**updates):
    f=w.farm
    f.session["chest_job"].update(step=step,phase=phase,detail=detail,**updates)
    f.persist()
    publish(w)


class Bank(town.Town):
    def advance(self,to,**updates):
        if to=="bank":
            daily=self.app.session["chest_job"].get("daily")
            move(self.app.owner,"bank","核对回城入库" if daily else "核对仓库宝箱")
        else:
            raise Blocked("无法确认储物箱已打开")



def fits(free,boxes,spec):
    """A chest remains in its slot until opened. Reserve its full content first."""
    if type(free) is not int or not 2<=free<=60 or len(boxes)>=free//2:
        return False
    costs=[b.get("inside") for b in [*boxes,spec]]
    return (all(type(n) is int and 1<=n<=9 for n in costs)
            and sum(costs)+1<=free)


def skip(f,reason,slot=None,*,count=True):
    j=f.session["chest_job"]
    if count:
        j["skipped"]+=1
    j["skips"].append(dict(reason=reason,page=j["page"],slot=slot,batch=j["batch"],
                           source=f.session.get("new_slots",{}).get(str(slot))))
    f.persist()


def _pages(w,frame,info):
    from .chest_withdraw import candidate_groups
    f=w.farm
    s=f.session
    j=s["chest_job"]
    prefix="boxes-"+j["id"]
    pages=f.stash.available_pages(info,prefix)
    likely,others=[],[]
    for p in (() if j.get("daily") else pages):
        image=stash._with_page(frame,f.evidence,prefix,int(p))
        if image is None or stash.warehouse_grid(image).count!=pages[p]:
            raise Blocked("仓库占格与页码不一致")
        group,remaining=candidate_groups(image,f.evidence)
        likely.extend([[int(p),i] for i in group])
        others.extend([[int(p),i] for i in remaining])
    s["stash_pages"]=pages
    s["stash_snapshots"]=dict.fromkeys(pages,prefix)
    j.update(queue=likely+others,likely=likely,total=len(likely)+len(others),pages=len(pages))
    if j.get("daily"):
        w.emit("仓库检查",f"已核实 {len(pages)} 页，准备存入背包物品",job=j["id"])
    else:
        w.emit("仓库开箱",f"核实 {len(pages)} 页，优先检查 {len(likely)} 个疑似宝箱",job=j["id"])
    f.persist()


def restore_pages(w,frame):
    # Town.do_town invalidates its last counters on opening a bank. The
    # batch retains its page images, updated after each verified transfer.
    f=w.farm
    s=f.session
    j=s['chest_job']
    if 'queue' not in j or s.get('stash_pages'):
        return
    pages={}
    for key,prefix in s.get('stash_snapshots',{}).items():
        image=stash._with_page(frame,f.evidence,prefix,int(key))
        if image is None:
            raise Blocked("仓页基准图缺失")
        pages[key]=stash.warehouse_grid(image).count
    active=town.page(frame)
    if (not active or len(pages)!=j["pages"] or None in pages.values()
            or pages.get(str(active))!=stash.warehouse_grid(frame).count):
        raise Blocked("重新打开储物箱后仓页占用发生变化")
    s["stash_pages"]=pages
    f.persist()


def recheck_skipped(w):
    """Retry only unsubmitted inspections which now pass the full card reader."""
    from . import chest_withdraw as take
    f=w.farm
    j=f.session['chest_job']
    for row in list(j['skips']):
        if (row['reason']!="无法确认可开启箱型、费用、锁定状态或内含数量"
                or row.get("checked") or row['batch']>=j['batch']):
            continue
        page,slot=row['page'],row['slot']
        path=f.evidence/f"box-check-{page}-{slot}.png"
        row["checked"]=True
        if not path.is_file() or path.stat().st_size<1:
            continue
        image=cv2.imdecode(np.fromfile(path,np.uint8),1)
        if not take.inspect_card(image,slot,f.reader):
            continue
        if [page,slot] not in j['queue']:
            j['queue'].insert(0,[page,slot])
            j["skips"].remove(row)
            j["skipped"]-=1
    j["rechecked_at"]=j["batch"]
    f.persist()


def _stable(w):
    f=w.farm
    frame,info=f.stash.stable_bank()
    if f.last_count is None:
        f.last_count=info["bag"]
        f.persist()
    if info["bag"]!=f.last_count:
        raise Blocked("仓储整理前后背包占格不符")
    return frame,info


def _begin_batch(w,frame):
    f=w.farm
    j=f.session["chest_job"]
    free=60-f.last_count
    if not j["queue"] or free<2:
        return _leave_bank(w,frame,"仓库已检查完毕" if not j["queue"] else "空位不足两格，剩余宝箱保留")
    for key in ("allow_store_all","isolating","isolated","smith_selected","menu_selected",
                "salvage_bag_proof","expected","closed_salvage","inert"):
        j.pop(key,None)
    move(w,"look","查找仓库宝箱",f"背包剩 {free} 格，本批最多取 {free//2} 箱",
         free=free,batch=j["batch"]+1,offers={},drops={},reviewed=[],log_attempted=False)


def _leave_bank(w,frame,detail):
    if not town.storage(frame) or not town.storage(w.farm.frame()):
        raise Blocked("未核实仓库面板")
    move(w,"leave","返回裂隙 50" if w.target=="rift50" else "返回灰 4",detail,close_unsent=True)


def _finish_batch(w,frame):
    f=w.farm
    j=f.session["chest_job"]
    if not j["pending_boxes"]:
        return _leave_bank(w,frame,"未发现可安全取出的剩余宝箱")
    if not town.storage(frame) or not town.storage(f.frame()):
        raise Blocked("取箱后仓库界面未恢复")
    move(w,"prepare","准备开箱",f"本批已取 {len(j['pending_boxes'])} 箱")
    w.dev.key("ESC")
    pause(.82)


def _take_receipt(w,result):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    page,slot=j["queue"][0]
    label=result["label"]
    if (result["page"]!=page or result["slot"]!=slot or result["before"]["bag"]!=f.last_count
            or result["after"]["bag"]!=f.last_count+1 or result["bag_slot"] not in range(60)
            or not fits(j["free"],j["pending_boxes"],result)):
        raise Blocked("取箱回执无法与原仓页、格位和批次对应")
    after=rift_receipt.saved(f,label+"-after")
    save(f.evidence/f"{label}-page{page}.png",after[625:1068,965:1474])
    s["stash_snapshots"][str(page)]=label
    s["stash_pages"][str(page)]=result["after"]["occupied"]
    f.db.event("warehouse_withdraw",dict(trip=s["id"],job=j["id"],**result),label)
    j["pending_boxes"].append(result)
    j["taken"]+=1
    j["queue"].pop(0)
    j.pop("intent",None)
    f.last_count=result["after"]["bag"]
    move(w,"look","核对取箱",f"{result['name']} · 第 {page} 页第 {slot+1} 格 → 背包第 {result['bag_slot']+1} 格")


def _look(w,frame):
    from . import chest_withdraw as take, chest_open
    f=w.farm
    s=f.session
    j=s["chest_job"]
    todo=j["queue"]
    boxes=j["pending_boxes"]
    if not town.storage(frame):
        if town.right_panel(frame) or take._page(frame):
            # A warehouse tooltip can cover the title after a pause.
            # Relocate the pointer only. Full panel proof is still required.
            w.dev.hover(town.PARK)
            pause(.37)
            if not town.storage(f.frame()):
                raise Blocked("等待物品卡移开后核对储物箱")
            return
        raise Blocked("等待储物箱面板")
    restore_pages(w,frame)
    if not boxes and j.get("rechecked_at")!=j["batch"]:
        recheck_skipped(w)
    if not todo or len(boxes)>=j["free"]//2:
        return _finish_batch(w,frame)
    page,slot=todo[0]
    if town.page(frame)!=page:
        f.stash.change_page(page)
        w.dev.hover(town.PARK)
        pause(.25)
        return
    grid=stash.warehouse_grid(frame)
    if grid.count!=s["stash_pages"][str(page)] or grid.cells[slot]!=1:
        raise Blocked("仓库内容变化，未按过期格位取物")
    pos=grid.point(slot)
    j["page"]=page
    w.dev.hover(pos)
    pause(.30)
    hovering=f.frame()
    if not w.dev.owns(pos):
        raise Blocked("悬停格被其他窗口遮挡")
    spec=take.inspect_card(hovering,slot,f.reader)
    w.dev.hover(town.PARK)
    pause(.18)
    if (DATA/"DISABLE_CHESTS").exists():
        raise Blocked("开箱已停用，未取出下一箱")
    if not spec or not chest_open.supports(spec):
        if spec or [page,slot] in j.get("likely",[]):
            f.evidence_frame(f"box-check-{page}-{slot}",hovering)
            skip(f,"无法确认可开启箱型、费用、锁定状态或内含数量",slot)
        todo.pop(0)
        move(w,"look","检查仓库物品",f"第 {page} 页 · 还需核验 {len(todo)} 格")
        return
    if not fits(j["free"],boxes,spec):
        if not boxes:
            todo.pop(0)
            skip(f,"该箱所需空格超过当前背包余量",slot)
            return
        return _finish_batch(w,f.frame())
    result=take.withdraw(f.stash,slot,spec,j)
    _take_receipt(w,result)


def _open_receipt(w,result):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    box=j["pending_boxes"][0]
    if (box["label"]!=result["source_label"] or result["before_count"]!=f.last_count
            or result["bag_slot"]!=box["bag_slot"]
            or not f.last_count-1<=result["after_count"]<=f.last_count-1+box["inside"]):
        raise Blocked("开箱与取出来源不匹配")
    key=s["id"]+"-opened-"+str(s.get("action_seq",0)+1)
    src=f.evidence/(result["label"]+"-bag.png")
    if not src.is_file():
        raise Blocked("缺少开箱后背包凭据")
    shutil.copyfile(src,f.evidence/(key+"-bag.png"))
    rows=result["items"]
    slots=result["loot_slots"]
    if (len(set(slots))!=len(slots) or any(type(i) is not int or not 0<=i<60 for i in slots)
            or len(slots)>box["inside"]):
        raise Blocked("开箱新增格待复核")
    f.db.event("pickup",dict(trip=s["id"],before=f.last_count,after=result["after_count"],
        items=rows,slots=slots,source=box["name"],source_key=box["label"],source_slot=box["bag_slot"]+1,
        receipt_version=2,evidence=result["label"]+"-after.png",job=j["id"]),key)
    f.db.loot(rows,key)
    s.setdefault("opened",[]).append(dict(key=key,name=box["name"],items=result.get("banner_items",[]),harvest=rows))
    s["action_seq"]=s.get("action_seq",0)+1
    if result["shifted"]:
        s.setdefault("right_sources",[]).append(key)
    for i in slots:
        s.setdefault("new_slots",{})[str(i)]=key
        j["drops"][str(i)]=key
    j["pending_boxes"].pop(0)
    j["opened"]+=1
    j.pop("intent",None)
    f.last_count=result["after_count"]
    names="、".join(r.get("name") or "待核" for r in rows)
    move(w,"open","开启仓库宝箱",f"{box['name']} · {names or '物品名称待核'}")
    w.emit("仓库开箱",j["detail"],job=j["id"],mode=f.mode,receipt=key)

def _burst_receipt(w,result):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    count=result["sent"]
    batch=j["pending_boxes"][:count]
    if (not batch or [row["label"]for row in batch]!=result["source_labels"]
            or result["before_count"]!=f.last_count):
        raise Blocked("本批开箱记录与取仓来源不一致")
    serial=s.get("action_seq",0)+1
    key=s["id"]+"-opened-"+str(serial)
    save(f.evidence/(key+"-bag.png"),result["after"][736:1068,462:956])
    slots=result["loot_slots"]
    rows=result["items"]
    event=dict(trip=s["id"],job=j["id"],items=rows,slots=slots,before=f.last_count,
               after=result["after_count"],receipt_version=2,evidence=result["label"]+"-after.png",
               source="仓库宝箱",source_keys=result["source_labels"],boxes=count,expected=result['expected'])
    f.db.event("pickup",event,key)
    f.db.loot(rows,key)
    s.setdefault("opened",[]).append(dict(key=key,name="仓库宝箱",count=count,items=rows,harvest=rows))
    s["action_seq"]=serial
    if result["shifted"]:
        s.setdefault("right_sources",[]).append(key)
    for slot in slots:
        s.setdefault("new_slots",{})[str(slot)]=key
        j["drops"][str(slot)]=key
    j["opened"]+=count
    del j["pending_boxes"][:count]
    j.pop("intent")
    f.last_count=result["after_count"]
    detail=f"连开 {count} 箱 · "+"、".join(r["name"] for r in rows)
    move(w,"open","批量开箱完成",detail)
    w.emit("仓库开箱",detail,job=j["id"],mode=f.mode,receipt=key,count=count)


def _refilled_slots(s,j):
    """Only the just-collected replacements of verified, vacated chest slots."""
    if (not s.get("ground_checked") or s.get("stage")!=STAGE or s.get("mode")!="gray4"
            or not s.get("returned") or not s.get("merchant_checked") or s.get("used")!=60
            or not j.get("daily") or not j.get("active") or j.get("step")!="bulk"
            or j.get("batch")!=1 or not j.get("bulk_equipment") or not j.get("town")
            or any(j.get(k) for k in ("pending_boxes","intent","opened","stored","sold","taken",
                                      "salvaged","reviewed","offers","allow_store_all"))
            or any(s.get(k) for k in (*BUSY,"bag_rearranged","field_burst","sold","bulk_checked",
                                      "stash_plan","gate_recheck","no_space"))
            or not combat_recovery._prior_chest_receipts(s,j)):
        return {}
    records=s["receipts"]
    last=records[-1].get("after") or {}
    used=last.get("bag")
    if (type(used) is not int or not 0<used<60 or used!=s.get("after")
            or s.get("ground_receipts")!=len(records) or type(s.get("batch")) is not int):
        return {}
    source=f"{s['id']}-{s['batch']}-{used}-60"
    vacant={str(row["source_slot"]-1) for row in records}
    picks={k:v for k,v in s["new_slots"].items() if v==source}
    if (len(picks)!=60-used or not picks.keys()<=vacant or
            any(j.get("drops",{}).get(k)!=source or int(k) in s.get("protected_baseline",[]) for k in picks)):
        return {}
    return picks


def _bulk(w):
    from . import bulk_sale, daily_chests
    f=w.farm
    j=f.session["chest_job"]
    s=f.session
    frame=f.frame()
    if (w.target=="gray4" and f.mode=="gray4" and f.last_count==60 and not daily_chests.enabled()
            and (picks:=_refilled_slots(s,j)) and combat_recovery.clear_town(frame)
            and not merchant.trade_menu(frame)):
        # No second sale. Each chest must still pass origin, lock, hover
        # and warehouse checks in deposit_sealed before it can be transferred.
        move(w,"town","核对地面新收宝箱","按本次拾取逐格核对，保留其余物品",
             sealed_only=True,drops=picks)
        return
    if merchant.shop(frame):
        try:
            bulk_sale.run(f)
        except Blocked as exc:
            if (str(exc)!=bulk_sale.UNVERIFIED_BASELINE or f.mode!='gray4'
                    or not combat_recovery._unsubmitted_switch(w,str(exc))
                    or not s.get('new_slots') or daily_chests.enabled()):
                raise
            # A refused first preflight is not a sale receipt. The only
            # permitted fallback is a separate inspection of new chests.
            move(w,'after_bulk','保留原有背包','未提交出售，只核对新捡的整箱',sealed_only=True)
            w.emit('提醒','保护格未满足一键出售条件，跳过出售和分解，仅核验本趟宝箱',mode=f.mode)
            return
        if s.get("pending_item") or bulk_sale.generation_id(s) not in s.get("bulk_checked",[]):
            raise Blocked("一键出售回执待核")
        # Only the surviving, positively traced items can proceed to a
        # legendary sale or a deposit. Old inventory never enters this set.
        j["drops"]={k:v for k,v in j["drops"].items() if s.get("new_slots",{}).get(k)==v}
        move(w,"after_bulk","已核对一键出售","仅复核剩余传奇和入库物品")
        return
    if vis.role(frame) or merchant.shifted_bag(frame):
        w.dev.key("I")
        pause(.61)
        return
    if vis.combat_log(frame):
        w.dev.key("C")
        pause(.57)
        return
    merchant.enter_shop(f)


def _after_bulk(w,frame):
    f=w.farm
    j=f.session["chest_job"]
    if merchant.shop(frame):
        w.dev.key("ESC")
        pause(.8)
        return
    if not combat_recovery.clear_town(frame):
        raise Blocked("等待商店交易结束")
    if j.get('sealed_only'):
        return move(w,'town','核对未开宝箱','仅逐件存入，保留其他物品')
    _review_prior_drops(f)
    move(w,"review" if j["drops"] else "town","核对剩余物品",allow_store_all=not bool(j["drops"]))


def _bag(w):
    from . import merchant
    f=w.farm
    raw=f.frame()
    if town.storage(raw) or merchant.shop(raw):
        raise Blocked("尚未离开仓库或商店")
    if not (vis.role(raw) or merchant.shifted_bag(raw)):
        # A comparison tooltip can conceal the role name and left header.
        if vis.near(raw,"bagfoot",1547,990,5,.78):
            raw=merchant.park(f,True)
        elif vis.near(raw,"bagfoot",812,1028,5,.74):
            raw=merchant.park(f)
        elif combat_recovery.clear_town(raw):
            w.dev.key("I")
            pause(.8)
            raw=f.frame()
        elif merchant.reviewing_bag(f.session):
            # A tall comparison can cover the title and the footer together.
            # Move off the item, then require the normal bag checks below.
            raw=merchant.park(f,True)
    shifted=merchant.shifted_bag(raw)
    if not shifted and not vis.role(raw):
        raise Blocked("未确认雪城的普通背包")
    before=merchant.park(f,shifted)
    grid=merchant.grid(f,merchant.translated(before) if shifted else before)
    if grid.count!=f.last_count:
        raise Blocked("本批开箱前后背包格数不符")
    return shifted,before


def _review_prior_drops(f):
    """Revisit unresolved items only once, using the durable per-job receipt."""
    s=f.session
    j=s['chest_job']
    if j.get('prior_batch_review')==j['batch']:
        return
    # A new slot number alone is not a source: that slot may have been
    # emptied or reused since the previous batch.
    reviewed=j.setdefault("reviewed_sources",[])
    for key,source in s.get('new_slots',{}).items():
        if key in j['drops'] or not source.startswith(s['id']+'-opened-'):
            continue
        # The card reader version is part of this non-transactional retry.
        # Keep pre-click skips eligible after a parser upgrade, but never
        # revisit a source already confirmed sold or deposited.
        token="card3/"+source+"/"+key
        if token in reviewed:
            continue
        observed=f.db.pickup_for(source)
        if not observed:
            continue
        if (observed.get("job")!=j["id"] or observed.get("trip")!=s["id"]
                or int(key) not in observed.get("slots",[])):
            continue
        j["drops"][key]=source
        reviewed.append(token)
    j["prior_batch_review"]=j["batch"]
    f.persist()


def _ready_for_salvage(f,raw,shifted):
    s=f.session
    j=s["chest_job"]
    view=merchant.translated(raw) if shifted else raw
    grid=merchant.grid(f,view)
    expected=sorted(int(k) for k in j["offers"])
    prefix=protected_bag.prefix(s)
    protected=set(range(prefix))
    if protected.intersection(expected):
        return False
    if prefix==1 and (not protected_bag.first_potion(view)
                      or any(protected_bag.locked(view,i) for i in expected)):
        return False
    other=set(grid.occupied)-protected-set(expected)
    # A full-bag button is only safe if all non-target items have been
    # identified as non-equipment, or removed to the warehouse beforehand.
    if (not expected or grid.count!=f.last_count or not set(expected).issubset(grid.occupied)
            or not other.issubset(set(j.get("inert",[]))) or protected-set(grid.occupied)):
        return False
    if not all(j["drops"].get(str(i))==s.get("new_slots",{}).get(str(i))
               and j["drops"].get(str(i)) for i in expected):
        return False
    proof="legend-proof-"+uuid4().hex
    f.evidence_frame(proof,raw)
    j.update(salvage_bag_proof=proof,expected=expected)
    f.persist()
    return True


def _review(w):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    _review_prior_drops(f)
    shifted,before=_bag(w)
    remaining=[k for k in j["drops"] if k not in j["reviewed"]]
    if not remaining:
        matched=_ready_for_salvage(f,before,shifted)
        w.dev.key("I")
        pause(.65)
        if matched:
            move(w,"salvage","核实分解面板",f"待分解 {len(j['expected'])} 件普通角色传奇")
        elif j["offers"] and s.get("stash_plan") and not j.get("isolated"):
            move(w,"town","先保护特殊装备",isolating=True)
        else:
            if j["offers"]:
                w.emit("分解待核","有未能排除的保护物品，本批跳过分解，保留入库",job=j["id"])
            s["stash_plan"]={}
            move(w,"town","存放剩余物品",allow_store_all=True)
        return
    key=remaining[0]
    slot=int(key)
    if s.get("new_slots",{}).get(key)!=j["drops"].get(key):
        raise Blocked("本批物品与原格不符")
    card=merchant.read_slot(f,slot,before,shifted=shifted)
    # Confirming equipment eligibility is independent of log-based bookkeeping.
    if merchant.single_legendary(card,"装备") and merchant.saleable_drop(card,"装备"):
        j["offers"][key]=card.row(slot)
    else:
        plan=merchant.plan_storage(s,{slot:card.row(slot)})
        if key in plan:
            s["stash_plan"][key]=plan[key]
        if card.quality.endswith(("材料","宝石","商品","消耗品","宝箱")):
            j.setdefault("inert",[]).append(slot)
    j["reviewed"].append(key)
    move(w,"review","只核对分解范围",f"背包第 {slot+1} 格 · {card.name} · {card.quality}")


def _salvage_receipt(w,result):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    if sorted(result["removed"])!=j["expected"] or result["before_count"]!=f.last_count:
        raise Blocked("分解回执原格与预期不一致")
    for slot in result["removed"]:
        s["new_slots"].pop(str(slot),None)
    names=[j["offers"][str(i)]["name"] for i in result["removed"]]
    record=dict(**result,trip=s["id"],job=j["id"],names=names)
    f.db.event("salvage",record,result["label"])
    s.setdefault("salvaged",[]).append(record)
    j["salvaged"]=j.get("salvaged",0)+len(names)
    j.pop("intent")
    f.last_count=result["after_count"]
    move(w,"after_salvage","核对分解结果",f"已分解 {len(names)} 件普通传奇")
    w.emit("批量分解","、".join(names),job=j["id"],count=len(names))


def _salvage(w):
    from . import chest_salvage, chest_route
    f=w.farm
    j=f.session["chest_job"]
    try:
        if not chest_route.enter(f,j):
            return
    except chest_route.SmithNotFound as err:
        if j.get("intent") or j.get("smith_selected"):
            raise
        f.session["stash_plan"]={}
        w.emit("分解待核",str(err),job=j["id"])
        move(w,"town","保留未分解物品",str(err),allow_store_all=True)
        return
    _salvage_receipt(w,chest_salvage.run(f,j,j["expected"]))


def _after_salvage(w,frame):
    from . import chest_salvage
    f=w.farm
    j=f.session["chest_job"]
    if chest_salvage.is_panel(frame,f.reader):
        if j.get("closed_salvage"):
            raise Blocked("分解窗口仍在，等待关闭")
        j["closed_salvage"]=True
        f.persist()
        w.dev.key("ESC")
        pause(.7)
        return
    if not combat_recovery.clear_town(frame):
        raise Blocked("未核实分解后回到城镇")
    f.session["stash_plan"]={}
    move(w,"town","存放分解材料和剩余物品",allow_store_all=True)


def _store_receipt(w,result):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    if result["before_count"]!=f.last_count:
        raise Blocked("全部存入回执与原始背包计数不符")
    count=len(result["removed"])
    rec=dict(label=result["label"],trip=s["id"],job=j["id"],freed=count,
             before={"bag":f.last_count},after={"bag":result["after_count"]},
             pages_before=result["pages_before"],pages_after=result["pages_after"],
             increase=sum(result["pages_after"].values())-sum(result["pages_before"].values()),
             units=(sum(entry["units"] for entry in result["moves"])
                    if all(type(e["units"]) is int for e in result["moves"]) else None),
             moves=result["moves"])
    f.db.event("store",rec,result["label"])
    for slot in result["removed"]:
        s.get("new_slots",{}).pop(str(slot),None)
    s.setdefault("receipts",[]).append(rec)
    s["stash_pages"]=result["pages_after"]
    s["stash_snapshots"]=result["snapshots"]
    j.pop("intent")
    f.last_count=result["after_count"]
    move(w,"bank","已核实入库",f"本次腾出 {count} 格")
    w.emit("全部存入",f"背包减少 {count} 格，现有 {f.last_count}/60",job=j["id"],count=count)


def _store_remaining(w,frame,info):
    from . import chest_store
    f=w.farm
    s=f.session
    j=s["chest_job"]
    pages=s["stash_pages"]
    candidates=[int(p) for p,n in pages.items() if n<50]
    if not candidates:
        if not town.confirmed_full(pages):
            raise Blocked("未确认全部仓页容量，保留物品")
        s.update(no_space=True,bag_blocked=True)
        w.fallback("仓库已满，停止整理后回灰 4")
        return _leave_bank(w,frame,"仓库已满，停止收存")
    target=min(candidates,key=lambda p:pages[str(p)])
    current=info["page"]
    if current!=target and (str(current) not in pages or 50-info["occupied"]<info["bag"]-protected_bag.prefix(s)):
        f.stash.change_page(target)
        return
    _store_receipt(w,chest_store.run(f,j))


def _store(w,frame,info):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    key=next(iter(s["stash_plan"]))
    if not j.get("isolating") or j["drops"].get(key)!=s.get("new_slots",{}).get(key):
        raise Blocked("临时保护计划与物品原格不一致")
    open_pages=[int(p) for p,used in s["stash_pages"].items() if used<50]
    if not open_pages:
        j["queue"].clear()
        s["stash_plan"].clear()
        return _leave_bank(w,frame,"仓库已满，未放入的物品留在背包")
    if info["page"] not in open_pages:
        f.stash.change_page(open_pages[0])
        return
    if s["stash_pages"][str(info["page"])]!=info["occupied"]:
        raise Blocked("开箱整理期间仓页数量发生变化")
    skipped=len(s.get("stash_skipped",[]))
    stash._one(f.stash,frame,info,int(key),s["stash_plan"][key])
    if len(s.get("stash_skipped",[]))>skipped:
        skip(f,s["stash_skipped"][-1]["reason"],int(key))
    move(w,"bank","开箱产物入库",f"还需核验 {len(s['stash_plan'])} 格")


def _sealed_bank(w,frame,info):
    """No bulk transfer, withdrawal or salvage after a refused sale."""
    from . import daily_chests
    from .stash_policy import SEALED_CHEST, stash_category
    f=w.farm
    s=f.session
    j=s['chest_job']
    if (not j.get('daily') or not j.get('active') or j.get('step')!='bank'
            or f.mode!='gray4' or not s.get('returned') or j.get('allow_store_all')
            or j.get('intent') or j.get('pending_boxes') or j.get('queue')
            or any(s.get(k) for k in (*BUSY,'bag_rearranged','field_burst'))):
        raise Blocked('未满足单独存放本趟宝箱的条件')
    pages=s['stash_pages']
    free=[int(p) for p,n in pages.items() if n<50]
    keys=[k for k,v in j['drops'].items() if k not in j['reviewed']
          and v and s.get('new_slots',{}).get(k)==v]
    if not keys or not free or daily_chests.enabled():
        if f.last_count==60:
            s['bag_blocked']=True
        return _leave_bank(w,frame,'结束整箱入库，其他物品保留')
    if info['page'] not in free:
        return f.stash.change_page(free[0])
    key=keys[0]
    slot=int(key)
    if s.get('stash_plan'):
        entry=stash.planned(s,slot,stash_category)
        if (not entry or set(s['stash_plan'])!={key}
                or stash_category(entry['name'],entry['quality']) not in
                (SEALED_CHEST,'神话宝箱原样入库')):
            raise Blocked('未确认原宝箱计划')
        stash._one(f.stash,frame,info,slot,entry)
    else:
        stash.deposit_sealed(f.stash,frame,info,slot)
    j['reviewed'].append(key)
    move(w,'bank','本趟宝箱逐件入库',f'已核对 {len(j["reviewed"])} 格')


def _resume_closed_bank(w,frame):
    """Recover a closed UI after a verified deposit, never repeat a transfer."""
    f=w.farm
    s=f.session
    j=s["chest_job"]
    records=s.get("receipts") or []
    if (not j.get("daily") or not j.get("sealed_only") or not j.get("active")
            or j.get("step")!="bank" or f.mode!="gray4" or w.target!="gray4"
            or not records or not s.get("returned") or not s.get("stash_pages")
            or any(s.get(k) for k in (*BUSY,"stash_plan","field_burst","bag_rearranged"))
            or any(j.get(k) for k in ("intent","pending_boxes","queue","allow_store_all"))
            or j.get("reopened_at_count")==len(records)
            or not isinstance(records[-1],dict)):
        return False
    last=records[-1].get("after") or {}
    if (last.get("bag")!=f.last_count or f.last_count!=s.get("used")
            or last.get("occupied")!=s["stash_pages"].get(str(last.get("page")))
            or last.get("page") not in range(1,9) or type(last.get("occupied")) is not int):
        return False
    def anchor(im):
        if (town.right_panel(im) or merchant.shop(im) or merchant.trade_menu(im)
                or not combat_recovery.clear_town(im)):
            return None
        return town.market_vault(im)
    point=anchor(frame)
    if not point:
        return False
    pause(.4)
    if anchor(f.frame())!=point:
        raise Blocked("仓库关闭后集市画面变化，等待复核")
    move(w,"town","重新定位储物箱","保留已核入库凭据，重新核对仓页",reopened_at_count=len(records))
    return True


def _enter_bank(w):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    frame,info=_stable(w)
    prefix=protected_bag.prefix(s)
    if prefix==1 and not protected_bag.first_potion(frame):
        raise Blocked("首格锁定药品未核实，保留仓库现场")
    restore_pages(w,frame)
    if "queue" not in j:
        _pages(w,frame,info)
        frame,info=_stable(w)
        if prefix==1 and not protected_bag.first_potion(frame):
            raise Blocked("换页后首格锁定药品待核")
    if j.get('sealed_only'):
        return _sealed_bank(w,frame,info)
    if s.get("stash_plan"):
        return _store(w,frame,info)
    if j.pop("isolating",False):
        j["isolated"]=True
        w.dev.key("ESC")
        pause(.8)
        return move(w,"review","复核保护后的传奇分解范围")
    if j.get("allow_store_all") and info["bag"]>prefix:
        from .chest_store import protected_only
        if not protected_only(frame,info["bag"],prefix):
            return _store_remaining(w,frame,info)
    if j.pop("settling",False):
        w.emit("入库整理" if j.get("daily") else "开箱整理",
               f"第 {j['batch']} 批完成，背包 {info['bag']}/60",job=j["id"])
    _begin_batch(w,frame)


def _pending(w):
    f=w.farm
    s=f.session
    j=s["chest_job"]
    if s.get("pending_item") or s.get("pending_deposit"):
        rift_receipt.confirm(f)
        return True
    intent=j.get("intent")
    if not intent:
        return False
    if intent.get("kind")=="withdraw":
        from .chest_withdraw import reconcile
        _take_receipt(w,reconcile(f.stash,j))
    elif intent.get("kind")=="salvage":
        from .chest_salvage import settle
        _salvage_receipt(w,settle(f,j))
    elif intent.get("kind")=="store_all":
        from .chest_store import settle
        _store_receipt(w,settle(f,j))
    elif intent.get("kind")=="burst":
        from .chest_burst import settle
        _burst_receipt(w,settle(f,j))
    elif intent.get("kind")=="open":
        from .chest_open import recover_open
        _open_receipt(w,recover_open(f.stash,j))
    else:
        raise Blocked("待核实的仓库操作类型未知")
    return True


def step(w,frame):
    from . import chest_burst
    f=w.farm
    s=f.session
    j=s["chest_job"]
    phase=j["step"]
    if not j.get("active") or (not j.get("daily") and (w.target!="gray4" or f.mode!="gray4")):
        raise Blocked("清理期间目标已改变")
    if _pending(w):
        return False
    if phase=="return":
        frame=w._dismiss_inventory(frame)
        if not f.battlefield(frame) or vis.overlay(frame) or rv.hud(frame):
            raise Blocked("等待灰 4 战场回城")
        f.check_map()
        move(w,"wait","正在回城",sent=time.time())
        w.dev.key("R")
    elif phase=="wait":
        if combat_recovery.clear_town(frame):
            move(w,"town","定位储物箱",town=True)
        elif time.time()-j["sent"]>25:
            raise Blocked("回城未确认，未重复按 R")
        else:
            pause(.5)
    elif phase=="town":
        Bank(f).do_town(frame)
    elif phase=="bank":
        if not _resume_closed_bank(w,frame):
            _enter_bank(w)
    elif phase=="look":
        _look(w,frame)
    elif phase=="prepare":
        _bag(w)
        move(w,"open","核实本批箱子")
    elif phase=="open":
        if j["pending_boxes"]:
            _burst_receipt(w,chest_burst.run(f,j))
        else:
            s["stash_plan"]={}
            move(w,"bulk","商店一键出售","只选装备 · 普通、优秀、稀有",settling=True,bulk_equipment=True)
    elif phase=="bulk":
        _bulk(w)
    elif phase=="after_bulk":
        _after_bulk(w,frame)
    elif phase=="review":
        _review(w)
    elif phase=="salvage":
        _salvage(w)
    elif phase=="after_salvage":
        _after_salvage(w,frame)
    elif phase=="shop":
        # Do not replay a pending legacy single-item sale.
        move(w,"bulk","核实商店筛选",bulk_equipment=True)
    elif phase=="leave":
        if not combat_recovery.clear_town(frame):
            if j.get("close_unsent") is not True or not town.storage(frame) or not town.storage(f.frame()):
                raise Blocked("等待关闭仓库，未确认城镇画面")
            w.dev.check()
            # An error in key() can also mean the key went down. Persist first.
            j.pop("close_unsent")
            f.persist()
            w.dev.key("ESC")
            pause(.8)
            return False
        j.pop("close_unsent",None)
        j.update(active=False,phase="仓库整理结束")
        s.pop("stash_pages",None)
        s.pop("stash_snapshots",None)
        s.pop("repack_map_closed",None)
        f.stash.advance("map",returned=True,route_only=not j.get("daily",False),pans=0,
                        merchant_checked=True,stash_reviewed=True,after=f.last_count)
        w.emit("回城整理" if j.get("daily") else "仓库开箱",
               f"已开 {j['opened']} 箱，出售 {j['sold']}，分解 {j.get('salvaged',0)}，入库 {j['stored']}",
               job=j["id"])
    else:
        raise Blocked("仓库任务步骤待核实")
    return False
