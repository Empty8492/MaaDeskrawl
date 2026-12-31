"""Identify the native legendary salvage panel and reconcile a single batch."""
from __future__ import annotations

import re
from uuid import uuid4

import cv2
import numpy as np

from . import bulk_sale, itemcheck, merchant, protected_bag, stash, vision
from .chest_withdraw import same_art
from .device import Blocked
from .farm import pause


# Coordinates on the operator's panel photograph. The role title and footer
# measure the actual offset in a full, native-resolution client capture.
_LEGENDARY_LABEL = "分解所有传奇"
_LEGENDARY_ROW = (210, 500, 436, 536)
_TEXT = (
    ((285, 218, 363, 262), "分解"),
    ((248, 367, 389, 398), "分解所有普通"),
    ((248, 412, 389, 444), "分解所有优秀"),
    ((248, 456, 389, 489), "分解所有稀有"),
    ((248, 500, 389, 536), _LEGENDARY_LABEL),
    ((177, 577, 281, 609), "分解结果"),
)


def _offset(frame):
    if not isinstance(frame, np.ndarray) or frame.shape != (*vision.SHAPE, 3) or frame.dtype != np.uint8:
        return None
    if not merchant.shifted_bag(frame):
        return None
    score, title = vision.locate(frame, "role", (1397, 296, 1498, 347))
    if score < .86 or title is None:
        return None
    dx, dy = title[0] - 770, title[1] - 71
    if not vision.near(frame, "bagfoot", dx + 872, dy + 743, 4, .77):
        return None
    return dx, dy


def _region(frame, offset, area):
    dx, dy = offset
    l, t, r, b = area
    return frame[t+dy:b+dy, l+dx:r+dx]


def point(frame, reader):
    """Return the centre of the active legendary button on the identified panel."""
    offset = _offset(frame)
    if offset is None:
        return None
    b,g,r = cv2.split(_region(frame, offset, (331,505,369,533)).astype(np.int16))
    if np.count_nonzero((r>145)&(g>67)&(r>g+36)&(b<80)) < 38:
        return None

    # Read across the button interior. Extra glyphs outside the ordinary
    # label's calibrated extent can be missed by OCR on the narrower crop.
    full_row = _region(frame, offset, _LEGENDARY_ROW)
    brightness = full_row.max(axis=2)
    text_line = brightness[507 - _LEGENDARY_ROW[1]:532 - _LEGENDARY_ROW[1]]
    left = 268 - _LEGENDARY_ROW[0]
    right = 376 - _LEGENDARY_ROW[0]
    if np.count_nonzero(text_line[:, :left] >= 145) + np.count_nonzero(text_line[:, right:] >= 145) > 4:
        return None

    crops = [_region(frame,offset,area) for area,_ in _TEXT]
    legend = crops[4]
    images = [cv2.resize(c.max(2),None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC) for c in crops]
    images.append(cv2.resize(cv2.cvtColor(legend,cv2.COLOR_BGR2GRAY),None,fx=3,fy=3,interpolation=cv2.INTER_CUBIC))
    images.append(cv2.resize(brightness, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
    images.append(cv2.resize(cv2.cvtColor(full_row, cv2.COLOR_BGR2GRAY), None, fx=3, fy=3,
                             interpolation=cv2.INTER_CUBIC))
    readings = reader._ocr(images)
    expected = [word for _,word in _TEXT] + [_LEGENDARY_LABEL] * 3
    if len(readings)!=len(expected) or not all("".join(text.split()) == word and confidence >= .91
                                               for (text,confidence),word in zip(readings,expected)):
        return None
    return 322+offset[0], 519+offset[1]


def is_panel(frame, reader):
    return point(frame,reader) is not None


def _aligned(frame, name, x, y, minimum):
    ref=vision.template(name)
    h,w=ref.shape[:2]
    zone=frame[y-4:y+h+5,x-4:x+w+5]
    def smooth(a):
        return cv2.GaussianBlur(a,(3,3),.8)
    return cv2.minMaxLoc(cv2.matchTemplate(smooth(zone),smooth(ref),cv2.TM_CCOEFF_NORMED))[1]>=minimum


def _protected(frame, prefix=5):
    if prefix==1:
        return protected_bag.first_potion(frame,right=True)
    return bulk_sale.protected_loadout(frame) or (
        _aligned(frame,"safeitems",1212,708,.92) and _aligned(frame,"starter-potion",1406,709,.94)
        and all(_aligned(frame,f"locked{i}",itemcheck.point(i)[0]+744,itemcheck.point(i)[1]-60,.90)
                for i in range(4))
    )


def _counter(frame, reader):
    normalized=merchant.translated(frame)
    grid=vision.scan_grid(normalized,499,767)
    if grid.count is None or grid.count != vision.counter(normalized,reader):
        raise Blocked("分解面板背包容量与格位不符")
    return normalized,grid


def _unchanged(a, b, cells):
    return all(cv2.absdiff(stash._tile(a,itemcheck.point(i)),stash._tile(b,itemcheck.point(i))).mean() <= 2
               for i,occupied in enumerate(cells) if occupied)


def _read_file(f, label, suffix):
    if not isinstance(label,str) or not re.fullmatch(r"[\w.-]{1,150}",label) or ".." in label:
        raise Blocked("分解记录缺少可核实的截图编号")
    path=f.evidence/(label+suffix+".png")
    if not path.is_file() or not path.stat().st_size:
        raise Blocked("未找到分解的原始证据截图")
    raw=cv2.imdecode(np.fromfile(path,np.uint8),1)
    if raw is None or raw.shape!=(*vision.SHAPE,3):
        raise Blocked("分解的原始证据尺寸异常")
    return raw


def _sources(f, ctx, before, slots):
    proof=ctx.get("salvage_bag_proof")
    if proof:
        original=_read_file(f,proof,"")
        source=merchant.translated(original) if merchant.shifted_bag(original) else original
        old,new=(vision.scan_grid(frame,499,767) for frame in (source,before))
        if (old.count is None or old.cells != new.cells or not all(
                same_art(stash._tile(source,itemcheck.point(i)),stash._tile(before,itemcheck.point(i)))
                for i in new.occupied)):
            return False
        if protected_bag.prefix(f.session)==1 and any(
                protected_bag.locked(source,i)!=protected_bag.locked(before,i) for i in old.occupied):
            return False
    for i in slots:
        key=f.session.get("new_slots",{}).get(str(i))
        if not key:
            if not proof:
                return False
            continue
        if not re.fullmatch(re.escape(f.session["id"])+r"-(?:\d+-\d+-\d+|opened-\d+)",key):
            return False
        if itemcheck.origin(f,i,before,shop=True):
            continue
        path=f.evidence/(key+"-bag.png")
        if not path.is_file():
            return False
        old=cv2.imdecode(np.fromfile(path,np.uint8),1)
        if old is None or old.shape[:2]!=(332,494):
            return False
        x,y=itemcheck.point(i)
        if not same_art(stash._tile(old,(x-462,y-736)),stash._tile(before,(x,y))):
            return False
    return True


def _slots(values,prefix=5):
    if not isinstance(values,(list,tuple,set,frozenset)):
        raise Blocked("等待本批普通传奇原格清单")
    if not values or not all(type(i) is int and prefix<=i<60 for i in values) or len(set(values)) != len(values):
        raise Blocked("待分解背包格清单为空、重复或包含保护格")
    return sorted(values)


def _context(f,ctx):
    s=f.session
    return (s.get("stage")=="warehouse_chests" and s.get("chest_job") is ctx and ctx.get("active")
            and not ctx.get("pending_boxes") and not any(s.get(k) for k in (
                "pending_item","pending_deposit","navigation_intent","pickup_intent"))
            and not s.get("bag_rearranged"))


def run(f,ctx,expected_slots):
    """Dispatch a single native batch after the caller classified the full bag."""
    if not _context(f,ctx) or ctx.get("intent"):
        raise Blocked("还有开箱、交易或分解待核")
    prefix=protected_bag.prefix(f.session)
    slots=_slots(expected_slots,prefix)
    first=f.frame()
    button=point(first,f.reader)
    if button is None or not _protected(first,prefix):
        raise Blocked("分解按钮或已锁定装备与自动药品待核")
    before,grid=_counter(first,f.reader)
    if (f.last_count!=grid.count or not all(grid.cells[i]==1 for i in [*range(prefix),*slots])
            or (prefix==1 and any(protected_bag.locked(before,i) for i in slots))
            or not _sources(f,ctx,before,slots)):
        raise Blocked("分解前背包与已核实的普通传奇原格不符")
    label="legend-salvage-"+uuid4().hex

    def same(raw):
        if point(raw,f.reader)!=button or not _protected(raw,prefix):
            return False
        live,new=_counter(raw,f.reader)
        if prefix==1 and any(protected_bag.locked(live,i) for i in slots):
            return False
        return new.cells==grid.cells and _unchanged(before,live,grid.cells)

    def remember():
        if not _context(f,ctx) or ctx.get("intent") or not stash._present(f,button):
            raise Blocked("分解前指针或操作状态变化")
        f.evidence_frame(label+"-before",first)
        ctx["intent"]=dict(kind="salvage",label=label,slots=slots,before_count=grid.count,protected_prefix=prefix)
        f.persist()

    f.dev.click(button,same,remember)
    pause(.65)
    return settle(f,ctx)


def _changes(before,after,expected,reader):
    old,new=(vision.scan_grid(frame,499,767) for frame in (before,after))
    expected=set(expected)
    if old.count is None or new.count is None or not expected.issubset(old.occupied):
        return None
    new_slots=[]
    increases=[]
    for i,(was,now) in enumerate(zip(old.cells,new.cells)):
        pos=itemcheck.point(i)
        a,b=(stash._tile(frame,pos) for frame in (before,after))
        if i in expected:
            if now and same_art(a,b):
                return None
            if now:
                new_slots.append(i)
        elif was:
            if not now or not same_art(a,b):
                return None
            if cv2.absdiff(a[25:43,10:44],b[25:43,10:44]).mean()>1.5:
                q0,q1=stash._quantity(a,reader),stash._quantity(b,reader)
                if q0 is None or q1 is None or q1<=q0:
                    return None
                increases.append((i,q1-q0))
        elif now:
            new_slots.append(i)
    if new.count!=old.count-len(expected)+len(new_slots):
        return None
    return sorted(expected),new_slots,increases


def _result_change(before,after):
    offset=_offset(after)
    if not offset or offset!=_offset(before):
        return False
    area=(175,609,468,728)
    old,new=(_region(frame,offset,area) for frame in (before,after))
    delta=cv2.absdiff(old,new).max(2)
    return np.count_nonzero(delta>45)>=125 and delta.mean()>1.1


def settle(f,ctx):
    """Read the already-submitted batch. This function never dispatches input."""
    intent=ctx.get("intent") or {}
    label=intent.get("label")
    if (not _context(f,ctx) or intent.get("kind")!="salvage" or not isinstance(label,str)
            or not re.fullmatch(r"legend-salvage-[0-9a-f]{32}",label)):
        raise Blocked("等待可核实的分解操作记录")
    prefix=protected_bag.receipt_prefix(intent)
    slots=_slots(intent.get("slots"),prefix)
    original=_read_file(f,label,"-before")
    before,grid=_counter(original,f.reader)
    if (point(original,f.reader) is None or grid.count!=intent.get("before_count")
            or (prefix==1 and (not _protected(original,prefix) or any(protected_bag.locked(before,i) for i in slots)))):
        raise Blocked("分解前面板或容量待核")
    previous=None
    for _ in range(3):
        raw=f.frame()
        if point(raw,f.reader) is None or not _protected(raw,prefix):
            f.evidence_frame(label+"-unsettled",raw)
            raise Blocked("等待分解结果面板或确认提示，保留原回执")
        after,latest=_counter(raw,f.reader)
        if prefix==1 and any(protected_bag.locked(before,i)!=protected_bag.locked(after,i)
                             for i in grid.occupied if i not in slots):
            raise Blocked("分解后剩余物品的锁定状态变化，保留回执")
        changes=_changes(before,after,slots,f.reader)
        if changes is None:
            pause(.30)
            continue
        gone,added,increases=changes
        if not (added or increases or _result_change(original,raw)):
            pause(.30)
            continue
        if previous is not None and previous[0]==changes and _unchanged(previous[1],after,latest.cells):
            f.evidence_frame(label+"-after",raw)
            materials=[dict(name="名称待核",slot=i+1,count=stash._quantity(stash._tile(after,itemcheck.point(i)),f.reader),
                            stacked=False) for i in added]
            materials.extend(dict(name="名称待核",slot=i+1,count=n,stacked=True) for i,n in increases)
            return dict(label=label,before_count=grid.count,after_count=latest.count,removed=gone,
                        material_slots=added,materials=materials,materials_verified=False)
        previous=changes,after
        pause(.30)
    f.evidence_frame(label+"-unsettled",f.frame())
    raise Blocked("分解后未能确认全部预期原格与材料变化，等待结果回执")
