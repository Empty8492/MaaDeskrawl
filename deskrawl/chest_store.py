"""Native backpack-to-storage operation. Never issue 'take all'."""
from uuid import uuid4

import cv2
import numpy as np

from . import itemcheck, protected_bag, stash, town, vision as vis
from .chest_withdraw import same_art
from .device import Blocked,save
from .farm import pause
from .rift_receipt import saved


def protected(frame, prefix=5):
    """Verify the original protected layout again on every bank frame."""
    if prefix==1:
        return protected_bag.first_potion(frame)
    if not vis.near(frame,"safeitems",477,745,5,.92):
        return False
    for index in range(4):
        x,y=itemcheck.point(index)
        if not vis.near(frame,f"locked{index}",x+9,y-22,3,.80):
            return False
    return vis.near(frame,"starter-potion",671,747,4,.85)


def button(frame, prefix=5):
    if not town.storage(frame) or not protected(frame,prefix):
        return None
    take, left=vis.locate(frame,"take",(978,1012,1080,1059))
    store, right=vis.locate(frame,"store",(1074,1012,1176,1059))
    if (take<.86 or store<.86 or not left or not right or not 90<=right[0]-left[0]<=100
            or abs(left[1]-right[1])>3 or abs(right[0]-1124)>3 or abs(right[1]-1035)>3):
        return None
    return right


def _grid(frame):
    return vis.scan_grid(frame,499,767)


def locked(frame, slot):
    return protected_bag.locked(frame,slot)


def protected_only(frame, expected, prefix=5):
    """A lock can occur anywhere, not just in the four starter slots."""
    bag=_grid(frame)
    return (protected(frame,prefix) and bag.count==expected and bag.occupied[:prefix]==list(range(prefix))
            and all(locked(frame,i) for i in bag.occupied[prefix:]))


def _clear_baseline(tile,right):
    # The bottom strokes of every counter reach this band. Pale artwork
    # above it can extend horizontally across several digit positions.
    band=tile[35:43,:right].astype(np.int16)
    return (band.shape==(8,right,3) and
            not np.any((band.min(2)>120)&(np.ptp(band,axis=2)<40)))


def _transfer_quantity(tile,reader):
    value=stash._quantity(tile,reader)
    if value is None and _clear_baseline(tile,44):
        # This is only for a newly occupied destination and its source.
        # A merge into an existing stack still requires two readable numbers.
        return 1
    return value


def _stack_quantity(tile,reader):
    # Adjacent numerals can merge into one connected component. Read the
    # entire neutral-coloured number, including the leading digit, twice.
    patch=tile[26:42,1:44].astype(np.int16)
    lo,hi=patch.min(2),patch.max(2)
    images=[]
    for threshold in (150,175):
        white=(lo>threshold)&(hi-lo<30)
        ys,xs=np.where(white)
        if (len(xs)<40 or not 37<=xs.max()<=42 or not 26<=np.ptp(xs)<=31
                or np.ptp(ys)<10):
            return stash._quantity(tile,reader)
        strip=white[:,xs.min():].astype(np.uint8)*255
        images.append(np.pad(cv2.resize(strip,None,fx=3,fy=3,interpolation=cv2.INTER_CUBIC),
                             ((5,5),(7,7))))
    values=[v for v,score in reader._ocr(images)
            if score>=.97 and len(v)==3 and v.isdecimal() and not v.startswith("0")]
    if values:
        return int(values[0]) if len(values)==2 and values[0]==values[1] else None
    if _clear_baseline(tile,31):
        single=stash._quantity(tile,reader)
        if single is not None and 2<=single<=9:
            return single
    return None


def _changes(a,b,reader):
    before,after=stash.warehouse_grid(a),stash.warehouse_grid(b)
    if before.count is None or after.count is None:
        raise Blocked("仓库转移前后格位不清晰")
    result=[]
    for i in range(50):
        if not after.cells[i]:
            if before.cells[i]:
                raise Blocked("入库时检测到仓库原格移出，停止操作")
            continue
        first,last=(stash._tile(im,after.point(i)) for im in (a,b))
        if not before.cells[i]:
            result.append((last,_transfer_quantity(last,reader),i))
            continue
        if cv2.absdiff(first,last).mean()<=.75:
            continue
        if not same_art(first,last):
            raise Blocked("仓库原有图标变化，保留操作记录")
        if cv2.absdiff(first[25:43,10:44],last[25:43,10:44]).mean()<=1.5:
            continue
        n,m=_stack_quantity(first,reader),_stack_quantity(last,reader)
        if n is None or m is None or m<=n:
            raise Blocked("仓库堆叠增量待核")
        result.append((last,m-n,i))
    return result


def _aligned(source, target, stacked):
    # The two grids have a 46.5 px pitch. Only receipts may use this
    # subpixel comparison. It is never an authorization to move an item.
    a,b=(cv2.GaussianBlur(im,(9,9),1.8) for im in (source,target))
    end=24 if stacked else 39
    ref=a[5:end,5:40]
    if ref.std()<14:
        return False
    for dx in (0,-.5,.5,-1,1):
        for dy in (0,-.5,.5,-1,1):
            patch=cv2.getRectSubPix(b,(35,end-5),(22+dx,(end+4)/2+dy))
            if (cv2.absdiff(ref,patch).mean() < (6.5 if stacked else 5.5)
                    and cv2.matchTemplate(ref,patch,cv2.TM_CCOEFF_NORMED)[0,0] >
                    (.985 if stacked else .955)):
                return True
    return False


def _match(before,slots,changes,reader,stacked=()):
    """Every source, including identical items, must have a measured destination."""
    if len(slots)!=len(changes):
        return None
    # Greedy removal can leave the last of several identical chests without
    # its only valid match. Reassign earlier matches along augmenting paths.
    cache={}
    owners={}
    def compatible(slot,i):
        target,n,page,pos=changes[i]
        if (slot,i) not in cache:
            tile,units=inputs[slot]
            cache[slot,i]=(type(units) is int and units>0 and n==units and (same_art(tile,target)
                             or _aligned(tile,target,(page,pos) in stacked)))
        return cache[slot,i]
    def assign(slot,seen):
        for i in sorted(range(len(changes)),key=owners.__contains__):
            if i in seen or not compatible(slot,i):
                continue
            seen.add(i)
            if i not in owners or assign(owners[i],seen):
                owners[i]=slot
                return True
        return False
    inputs={}
    for slot in slots:
        tile=stash._tile(before,itemcheck.point(slot))
        inputs[slot]=(tile,_transfer_quantity(tile,reader))
        if not assign(slot,set()):
            return None
    return [dict(slot=slot+1,page=changes[i][2],destination=changes[i][3]+1,units=changes[i][1])
            for i,slot in sorted(owners.items(),key=lambda pair:pair[1])]


def _saved_pages(f,after,label,pages):
    """Recheck a complete capture after the operator has left the bank. No input."""
    result={}
    for page in pages:
        im=stash._with_page(after,f.evidence,label,int(page))
        if im is None or town.page(im)!=int(page):
            raise Blocked("缺少已核实页签的存后截图")
        observed=town.page_count(im,f.reader)
        if type(observed) is not int or stash.warehouse_grid(im).count!=observed:
            raise Blocked("存后仓页独立计数与网格不符")
        result[page]=observed
    return result


def settle(f,ctx,*,from_evidence=False):
    s=f.session
    intent=ctx.get("intent") or {}
    if intent.get("kind")!="store_all" or s.get("chest_job") is not ctx:
        raise Blocked("找不到本批全部存入记录")
    label=intent["label"]
    before=saved(f,label+"-before")
    prefix=protected_bag.receipt_prefix(intent)
    if from_evidence:
        after=saved(f,label+"-after")
        info=town.read_storage(after,f.reader)
        if not info:
            raise Blocked("未核实存后仓库与背包画面")
    else:
        after,info=f.stash.stable_bank()
        if (info["page"]!=intent["page"] and str(info["page"]) in intent["pages"]
                and protected(after,prefix) and info["bag"]<intent["before_count"]):
            # A foreground handoff may have interrupted the cross-page scan.
            f.stash.change_page(intent["page"])
            after,info=f.stash.stable_bank()
    bag0,bag1=_grid(before),_grid(after)
    if (not protected(before,prefix) or not protected(after,prefix) or bag0.count!=intent["before_count"]
            or info["page"]!=intent["page"] or not bag1.count or bag1.count>=bag0.count
            or info["bag"]!=bag1.count
            or not set(bag1.occupied).issubset(bag0.occupied)
            or not itemcheck.previous_intact(before,after,bag1.cells,bag1.cells,None)):
        raise Blocked("全部存入后未核实空格和保护物品，不再点击")
    removed=sorted(set(bag0.occupied)-set(bag1.occupied))
    if min(removed)<prefix or any(locked(before,i) for i in removed):
        raise Blocked("随身保护格发生变化，保留现场")
    if any(locked(before,i)!=locked(after,i) for i in bag1.occupied if i>=prefix):
        raise Blocked("剩余背包物品的锁定状态发生变化，保留现场")
    if not from_evidence:
        f.evidence_frame(label+"-after",after)
    pages=intent["pages"]
    new_pages=dict(pages)
    active=str(info["page"])
    changes=[(t,n,int(active),i) for t,n,i in _changes(before,after,f.reader)]
    stacked={(int(active),i) for i in stash.warehouse_grid(before).occupied}
    moves=_match(before,removed,changes,f.reader,stacked)
    snapshots=dict(s["stash_snapshots"])
    if moves:
        save(f.evidence/f"{label}-page{active}.png",after[625:1068,965:1474])
        snapshots[active]=label
        new_pages[active]=info["occupied"]
    else:
        # A material may have merged into a different page.
        if from_evidence:
            new_pages=_saved_pages(f,after,label,pages)
        else:
            new_pages=f.stash.available_pages(info,label)
            f.stash.change_page(intent["page"])
        if set(pages)!=set(new_pages) or set(pages)!=set(snapshots):
            raise Blocked("跨页存入计数不完整")
        changes=[]
        for page in pages:
            a=stash._with_page(before,f.evidence,snapshots[page],int(page))
            b=stash._with_page(after,f.evidence,label,int(page))
            if a is None or b is None:
                raise Blocked("缺少跨页入库画面")
            if page==active and not stash._same_page(after,b):
                raise Blocked("存后仓页与首次收据不一致")
            if (stash.warehouse_grid(a).count!=pages[page]
                    or stash.warehouse_grid(b).count!=new_pages[page]):
                raise Blocked("仓页格数与前后证据不符")
            stacked.update((int(page),i) for i in stash.warehouse_grid(a).occupied)
            changes.extend((t,n,int(page),i) for t,n,i in _changes(a,b,f.reader))
        moves=_match(before,removed,changes,f.reader,stacked)
        snapshots=dict.fromkeys(new_pages,label)
    if not moves:
        raise Blocked("未能逐格对应仓库接收记录，不重复全部存入")
    return dict(label=label,before_count=bag0.count,after_count=bag1.count,removed=removed,
                pages_before=pages,pages_after=new_pages,moves=moves,snapshots=snapshots)


def run(f,ctx):
    s=f.session
    if (s.get('stage')!='warehouse_chests' or s.get('chest_job') is not ctx or not ctx.get("active")
            or ctx.get("intent") or ctx.get("pending_boxes") or not ctx.get("allow_store_all")
            or any(s.get(k) for k in ("pending_item","pending_deposit","navigation_intent","pickup_intent"))):
        raise Blocked("尚有未完成的交易，未全部存入")
    frame,info=f.stash.stable_bank()
    prefix=protected_bag.prefix(s)
    pos=button(frame,prefix)
    grid=_grid(frame)
    page=str(info["page"])
    if (not pos or grid.count!=f.last_count or grid.count<=prefix or grid.occupied[:prefix]!=list(range(prefix))
            or info["occupied"]!=s["stash_pages"].get(page) or info["occupied"]>=50):
        raise Blocked("未确认全部存入方向、可用仓页或背包保护格")
    label="boxes-store-"+uuid4().hex
    f.evidence_frame(label+"-before",frame)
    def unchanged(current):
        other=town.read_storage(current,f.reader)
        return (button(current,prefix)==pos and other==info and _grid(current).cells==grid.cells
                and itemcheck.previous_intact(frame,current,grid.cells,grid.cells,None)
                and all(locked(frame,i)==locked(current,i) for i in grid.occupied[prefix:])
                and stash._same_page(frame,current))
    def commit():
        ctx["intent"]=dict(kind="store_all",label=label,page=info["page"],
                           pages=dict(s["stash_pages"]),before_count=grid.count,protected_prefix=prefix)
        f.persist()
    f.dev.click(pos,unchanged,commit)
    pause(1.05)
    return settle(f,ctx)
