"""Read-only reconciliation of Deskrawl inventory receipts.

Keep count changes, banner colours and tooltip rarity as separate observations.
No result from this module authorises a sale, chest use or storage transfer.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import json
import re
import cv2
import numpy as np

from . import vision as vis
from .itemcheck import PARTS, icon, point
from .logitems import gains
from .lootreader import LootReader
from .stash import _quantity, _tile
from .stash_policy import _compact, _footers, _header, _header_rows, _ocr, _valid_name


UNKNOWN = "名称待核"
RARITY_UNKNOWN = "品质待核"
_COLORS = {"白色":"普通","蓝色":"优秀","黄色":"稀有","橙色":"传奇"}
_TYPES = {"equipment":"装备","gem":"材料","material":"材料","chest":"宝箱","rune":"符文"}
_RARITIES = {0:"普通",1:"优秀",2:"稀有",3:"传奇",4:"神圣"}
_GRADE = re.compile(r"^(黑雾(?:远古)?(?:神圣|传奇|传说)?|远古(?:神圣|传奇|传说)|神圣(?:传奇|传说)?|普通|优秀|稀有|传奇|传说|宏伟)(.*)$")
_DETAIL_TYPES = PARTS | {"仆从装备","装备","消耗品","宝箱","缰绳","宝石","符文","套装符文","符文套装",
                        "材料","制作材料","合成材料","商品","锻造材料","强化材料","道具","其他"}
_COMMODITY = {"材料","合成材料","制作材料","商品","宝石","消耗品","锻造材料","强化材料"}


def bundled_catalog():
    """Collect only names and categories backed by bundled artwork and market data."""
    from .market_catalog import catalog as market
    indexed=defaultdict(set)
    for name,versions in market("deskrawl").by_name.items():
        for item in versions:
            # A market version cannot establish the grade of an equipped item.
            grade=item.grade if item.group=="材料" else RARITY_UNKNOWN
            indexed[_compact(name)].add((item.group,grade))
    for name,grade in (("普通宝箱","普通"),("银色宝箱","优秀"),("金色宝箱","稀有"),("神话宝箱","稀有")):
        indexed[name].add(("宝箱",grade))
    path=Path(__file__).resolve().parents[1]/"assets"/"toasts"/"cn.json"
    for _,label in json.loads(path.read_text(encoding="utf8")):
        name=_compact(label)
        if name in indexed:
            continue
        if name.startswith("抛光的") and name.endswith("菱形"):
            indexed[name].add(("材料","普通"))
        elif name.endswith("之缰"):
            indexed[name].add(("缰绳",RARITY_UNKNOWN))
        else:
            indexed[name].add(("装备",RARITY_UNKNOWN))
    return dict(indexed)


@lru_cache(maxsize=1)
def catalog():
    """An optional local index; a name never determines an equipment variant."""
    path=Path(__file__).resolve().parents[1]/"references"/"Deskrawl-Assistant"/"data"/"loot-item-ui.json"
    try:
        records=json.loads(path.read_text(encoding="utf8"))["items"].values()
    except (FileNotFoundError, ValueError, KeyError, OSError):
        return bundled_catalog()
    indexed=defaultdict(set)
    for row in records:
        indexed[_compact(row["name"])].add((_TYPES.get(row.get("kind"),"其他"),
                                            _RARITIES.get(row.get("rarity"),RARITY_UNKNOWN)))
    return dict(indexed)


def known_type(name):
    entries=catalog().get(_compact(name),())
    types={kind for kind,_ in entries}
    return types.pop() if len(types)==1 else "待核"


def quantity(frame, slot, reader):
    """Only treat an empty digit area as one when even '1' cannot fit there."""
    tile=_tile(frame,point(slot))
    q=_quantity(tile,reader)
    if q is not None:
        return q
    corner=tile[26:40,31:43].astype(np.int16)
    white=(corner.min(2)>128)&(np.ptp(corner,axis=2)<28)
    return 1 if white.sum()<5 else None


def _faded_glow(before,after,shift):
    """Check the vertical fade over textured equipment, without masking digits."""
    if before.shape!=(16,19,3) or shift[:2].any():
        return False
    # The tint can make a pale part of the artwork neutral. It should not
    # create a bright white core or move the underlying blue-channel edges.
    if any(tile.min(2).max()>=210 for tile in (before,after)):
        return False
    blue,green,red=cv2.split(shift)
    if blue.min() < -16 or np.mean((green>=2)&(red>=2))<.75:
        return False
    a,b=before[:,:,0],after[:,:,0]
    if min(a.std(),b.std())<10 or cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)[0,0]<.995:
        return False
    # Different base colours attenuate red and green by different amounts.
    # Both must show the same broad increase toward the lower edge.
    return all(np.corrcoef(np.arange(16),channel.mean(1))[0,1]>.93 for channel in (green,red))


def _gold_glow_only(before,after):
    """A pulsing gold tint changes the white mask without drawing digits."""
    shift=after.astype(np.int16)-before.astype(np.int16)
    if shift[:,:,2].sum()<0:
        shift=-shift
    blue,green,red=cv2.split(shift)
    def edge_only(a,b):
        # A blue equipment border can cross the neutral threshold along
        # both bottom scanlines. No bright stroke may extend above it.
        return (a.shape==(16,19,3) and a.min(2).max()<145 and b.min(2).max()<=130
                and a[:-2].min(2).max()<=130 and np.all((a[-2:].min(2)>130).sum(1)>=17))
    # Require a broad tint with opposite colour shifts across the entire
    # corner. Even a partial white stroke breaks this condition.
    return (blue.max()<=0 and blue.min()<=-2 and green.min()>=0 and red.min()>=0
            and (np.all(np.abs(red-green)<=2+np.maximum(red,green)//10)
                 or _faded_glow(before,after,shift)
                 or (np.abs(red-green).max()<=6 and
                     (edge_only(before,after) or edge_only(after,before))))
            and np.count_nonzero(red>=8)>=40)


def changes(before, after, reader, replacement=None):
    old,new=(vis.scan_grid(f,499,767) for f in (before,after))
    if old.count is None or new.count is None:
        return {}
    if any(old.cells[s] and not new.cells[s] and s!=replacement for s in old.occupied):
        return {}
    result={}
    for s in new.occupied:
        if not old.cells[s] or s==replacement:
            result[s]=(False,quantity(after,s,reader))
            continue
        a,b=icon(before,s),icon(after,s)
        if cv2.absdiff(a[:17],b[:17]).mean()>3:
            continue
        x,y=(_tile(f,point(s))[25:41,25:44] for f in (before,after))
        def digits(tile):
            return (tile.min(2)>130)&(np.ptp(tile.astype(np.int16),axis=2)<30)
        if np.count_nonzero(digits(x)^digits(y))<6:
            continue
        q0,q1=(quantity(f,s,reader) for f in (before,after))
        if q0 is not None and q1 is not None and q1>q0:
            result[s]=(True,q1-q0)
        elif (q0 is None or q1 is None) and not _gold_glow_only(x,y):
            result[s]=(True,None)
    return result


def card_identity(frame,slot,reader,expected=None):
    """Use the header above the hovered slot. No click or lock requirement."""
    x,y=point(slot)
    candidates=set()
    for l,r,b in _footers(frame,x,y):
        proof=_header(frame,l,r,b,reader,slot)
        if proof:
            candidates.add(proof)
            continue
        # Try additional crops for short titles and grade lines. Accept a
        # complete known item type; a partial grade such as 普通护 stays pending.
        for top in _header_rows(frame,l,r,b):
            name, check = _ocr(reader,[frame[top+9:top+44,l+55:r-16],
                                       frame[top+12:top+46,l+47:r-29]])
            title=reader.title(frame,(x,y))
            votes=[v for v in (name,check,_compact(title or "")) if _valid_name(v)]
            confirmed=None
            if expected:
                target=_compact(expected)
                if target in votes or (len(target)>=4 and any(
                    v.replace("屑","肩").replace("之对护胫","之刃护胫")==target for v in votes)):
                    confirmed=expected
            elif votes:
                frequent,frequency=Counter(votes).most_common(1)[0]
                if frequency>=2:
                    confirmed=frequent
            if not confirmed:
                continue
            kinds=_ocr(reader,[frame[top+54:top+83,l+85:r-18],
                               frame[top+58:top+80,l+88:l+221],
                               frame[top+55:top+81,l+86:l+251],
                               frame[top+35:top+57,l+90:r-30]])
            valid={kind for kind in kinds if (m:=_GRADE.fullmatch(kind)) and m[2] in _DETAIL_TYPES}
            if len(valid)==1:
                candidates.add((confirmed,valid.pop()))
    if len(candidates)!=1:
        return None
    name,kind=candidates.pop()
    grade=_GRADE.fullmatch(kind)
    if grade is None:
        return name,RARITY_UNKNOWN,known_type(name),kind
    rarity,part=grade.groups()
    category=("装备" if part in PARTS|{"装备","仆从装备"} else
              "材料" if part in _COMMODITY else
              "宝箱" if part=="宝箱" else "符文" if "符文" in part else "其他")
    return name,rarity,category,kind


def _fresh(rows,previous):
    signature=lambda r:(_compact(r["name"]),r.get("count",1))
    earlier=Counter(map(signature,previous))
    result=[]
    for row in rows:
        key=signature(row)
        if earlier[key]:
            earlier[key]-=1
        else:
            result.append(row)
    return result


def _icon_error(chip, tile):
    """Compare the toast illustration to the slot at the two native UI scales."""
    center=chip[5:-5,5:-5]
    backdrop=chip[5:-5,:3].mean(axis=1)[:,None,:]
    mask=(np.max(np.abs(center.astype(np.float32)-backdrop),axis=2)>25).astype(np.uint8)
    mask=cv2.erode(mask,np.ones((2,2),np.uint8))
    n=int(mask.sum())
    if n<15:
        return float("inf")
    best=float("inf")
    for width in (29,30,31,32,33,34,35,36):
        scaled=cv2.resize(tile,(width,width),interpolation=cv2.INTER_AREA)
        err=cv2.matchTemplate(scaled,center,cv2.TM_SQDIFF,mask=mask).min()
        if np.isfinite(err):
            best=min(best,max(0,float(err)))
    return float(np.sqrt(best/(n*3)))


def normalized(frame):
    from .rift_vision import login_bag, login_bag_view
    if login_bag(frame):
        return login_bag_view(frame)
    from .merchant import translated, shifted_bag
    if shifted_bag(frame):
        return translated(frame)
    return frame


def log_panel(frame):
    """Keep just the native-size log panel from a game frame for batch replay."""
    from .runreader import _log_panel
    panel=_log_panel(frame)
    if panel is not None:
        return panel.copy()
    score,center=vis.locate(frame,"logtitle")
    if score<.92 or center is None:
        return None
    left,top=center[0]-161,center[1]-24
    if min(left,top)<0:
        return None
    from .chest_log import visible
    crop=frame[top:top+233,left:left+304]
    return crop.copy() if crop.shape[:2]==(233,304) and visible(crop) else None


def reconcile_log(before,after,reader,logs,*,raw_before,observed,evidence,audit=None,
                  allow_log_only=True):
    """Use new log names/counts once and independently check their bag deltas.

    The log doesn't include slot numbers. A slot is attached only when its
    quantity and either an independent toast/icon or a unique log match agree.
    """
    from .chest_log import read_batch, pickup_tail
    report={} if audit is None else audit
    delta=changes(before,after,reader)
    if not all((g:=vis.scan_grid(f,499,767)).count is not None and g.count==vis.counter(f,reader)
               for f in (before,after)):
        return []
    messages=read_batch(logs,reader,report)
    # A scheduled pickup can have a log receipt while a small stack increment
    # is invisible. Keep it as an unplaced gain; never invent a new sale slot.
    if not delta and not (allow_log_only and messages):
        return []
    confirmed={}
    if (not messages and len(delta)==5 and report.get("baseline") and
            report.get("gaps")==len(logs)-1):
        tail=pickup_tail(logs,reader)
        if tail:
            icons=reconcile(before,after,reader,raw_before=raw_before,observed=observed,evidence=evidence)
            def identities(rows):
                return Counter((i["name"],i["color"],i["count"]) for i in rows)
            # A partial match cannot explain a missed scroll. The log supplies
            # the quantities, even if the stack badge alone was unreadable.
            if ({i["slot"]-1 for i in icons}==set(delta)
                    and all(i.get("recognition")=="获得提示及格位图标" for i in icons)
                    and all(i["count"]==(delta[i["slot"]-1][1] or 1) for i in icons)
                    and identities(icons)==identities(tail)):
                messages=tail
                confirmed={i["slot"]-1:i for i in icons}
                report.update(complete=True,appended_rows=5,gaps=0,confirmed_by_icons=True)
    remaining=Counter()
    for row in messages:
        remaining[(row['name'],row['color'])]+=row['count']
    by_name=defaultdict(list)
    for identity in remaining:
        by_name[identity[0]].append(identity)
    fixed={slot:(i["name"],i["color"]) for slot,i in confirmed.items()}
    if not fixed and remaining and len(delta)>1 and len(remaining)>1:
        # Only use a retained banner's *icon association*. Its name/count is
        # never an additional record, and a stale toast cannot introduce loot.
        for item in reconcile(before,after,reader,raw_before=raw_before,observed=observed,evidence=evidence):
            if item.get("recognition")!="获得提示及格位图标":
                continue
            identities=by_name.get(item.get("name"),[])
            consistent=[pair for pair in identities if pair[1]==item.get("color")]
            if len(consistent)==1:
                fixed[item['slot']-1]=consistent[0]
    if (len(remaining)==1 and report.get("complete")
            and all(type(n) is int for _,n in delta.values())
            and sum(n for _,n in delta.values())==sum(remaining.values())):
        fixed=dict.fromkeys(delta,next(iter(remaining)))

    def row(name,colour,count,slot=None,stacked=None,how="游戏新增获得日志"):
        kind=known_type(name) if name!=UNKNOWN else "待核"
        grade=_COLORS.get(colour,RARITY_UNKNOWN)
        exact=kind in ("材料","宝箱") and catalog().get(_compact(name))=={(kind,grade)}
        return dict(name=name,count=count,slot=slot,stacked=stacked,color=colour,
                    quality=grade,quality_verified=exact,quality_source="日志文字颜色" if colour else None,
                    kind=kind,verified=name!=UNKNOWN and count is not None,evidence=evidence,
                    recognition=how,source="游戏日志" if name!=UNKNOWN else "背包差异")

    accounted=set()
    rows=[]
    expected=Counter()
    for slot,ident in fixed.items():
        n=confirmed[slot]["count"] if confirmed else delta[slot][1]
        if type(n) is int:
            expected[ident]+=n
    # Conflicting quantities leave the entire identity's slot assignment pending.
    for slot,ident in sorted(fixed.items()):
        stacked,n=delta[slot]
        if confirmed:
            n=confirmed[slot]["count"]
        if type(n) is int and expected[ident]<=remaining[ident]:
            rows.append(row(*ident,n,slot+1,stacked,"新增日志与背包格对应"))
            accounted.add(slot)
    for r in rows:
        remaining[(r["name"],r["color"])]-=r["count"]
    for (name,colour),amount in remaining.items():
        if amount>0:
            rows.append(row(name,colour,amount))

    unknown={i:change for i,change in delta.items() if i not in accounted}
    named_without_slot=sum(remaining.values())
    if named_without_slot==0:
        rows.extend(row(UNKNOWN,None,n,i+1,stacked,"背包变化，缺少对应获得日志")
                    for i,(stacked,n) in unknown.items())
    else:
        minimum=sum(n if type(n) is int else 1 for _,n in unknown.values())
        shortfall=minimum-named_without_slot
        if shortfall>0:
            rows.append(row(UNKNOWN,None,shortfall,how="背包增量超过已读日志，格位待核"))
        if any(n is None for _,n in unknown.values()):
            report["unresolved_stack_counts"]=True
    report["observed_slots"]={str(i+1):{"stacked":stacked,"count":n} for i,(stacked,n) in delta.items()}
    report["named_units"]=sum(r["count"]for r in messages)
    if all(type(n) is int for _,n in delta.values()):
        report["bag_units"]=sum(n for _,n in delta.values())
        report["quantity_gap"]=report["bag_units"]-report["named_units"]
        if report["quantity_gap"]:
            report["complete"]=False
        if report["quantity_gap"]<0:
            for r in rows:
                if r["slot"] is None:
                    r.update(verified=False,recognition="新增获得日志，背包增量不符待核")
    for r in rows:
        r["bag_slot_verified"]=r.get("slot") is not None
    return rows


def _credible_name(name, log_names, exact):
    if not name or name in {"获得","名称待核","已装备","宝箱待核"}:
        return False
    if name.count("(")!=name.count(")") or name.count("（")!=name.count("）"):
        return False
    return bool(exact or _compact(name) in catalog() or name in log_names)


def reconcile(before,after,reader,*,raw_before=None,observed=None,detail=None,
              evidence=None,replacement=None):
    """One entry per visually changed slot. Input grids use left-side coordinates.

    'detail' optionally returns (title, rarity, item kind, full label, evidence)
    for the requested zero-based slot. Only hover unresolved items and gear.
    """
    if not all(vis.scan_grid(f,499,767).count==vis.counter(f,reader)
               for f in (before,after)):
        return []
    slots=changes(before,after,reader,replacement)
    if not slots:
        return []
    first=before if raw_before is None else raw_before
    toast=after if observed is None else observed
    rows=reader.read(toast,include_evidence=True,positions=True)
    initial=reader.read(first,include_evidence=True)
    messages=_fresh(rows,initial)
    log=gains(first,toast,reader)
    log_names={r["name"] for r in log}
    # A new combat-log row proves a repeated identical toast is fresh.
    multiplicities=Counter((_compact(r["name"]),r.get("count",1)) for r in messages)
    for row in log:
        k=(_compact(row["name"]),row.get("count",1))
        if multiplicities[k]:
            multiplicities[k]-=1
        else:
            available=next((r for r in rows if (_compact(r["name"]),r.get("count",1))==k
                            and r not in messages),None)
            if available:
                messages.append(available)
    by_name=defaultdict(list)
    for msg in messages:
        n=msg["name"]
        if _credible_name(n,log_names,msg.get("visual_confirmation") or msg.get("ocr_agreement")):
            y=msg["banner_y"]
            chip=toast[y-17:y+18,178:213]
            if chip.shape==(35,35,3):
                by_name[n].append((msg,chip))
    matches={}
    for s in slots:
        scores=sorted((min(_icon_error(chip,_tile(after,point(s))) for _,chip in images),n)
                      for n,images in by_name.items())
        if scores and scores[0][0]<41 and (len(scores)==1 or scores[1][0]-scores[0][0]>11):
            matches[s]=scores[0][1]
    # Do not assign more slots a name than there are observed units of it.
    for n in set(matches.values()):
        matching=[s for s,name in matches.items() if name==n]
        if sum(slots[s][1] or 1 for s in matching)>sum(msg["count"] for msg,_ in by_name[n]):
            for s in matching:
                del matches[s]
    results=[]
    for s,(stacked,count) in slots.items():
        name=matches.get(s,UNKNOWN)
        replacement_proof=(s==replacement and len(slots)==1 and len(messages)==1
                           and _credible_name(messages[0]["name"],log_names,
                                              messages[0].get("visual_confirmation") or
                                              messages[0].get("ocr_agreement")))
        if name==UNKNOWN and replacement_proof:
            name=messages[0]["name"]
        color=by_name[name][0][0].get("quality") if name in by_name else None
        kind=known_type(name)
        quality=RARITY_UNKNOWN
        quality_source=None
        kind_label=None
        origin="格数变化"
        evidence_path=evidence
        if name!=UNKNOWN:
            origin="宝箱原格替换及获得提示" if replacement_proof and s not in matches else "获得提示及格位图标"
        if kind in ("材料","宝箱"):
            grade=_COLORS.get(color)
            if catalog().get(_compact(name))=={(kind,grade)}:
                quality=grade
                quality_source="获得提示颜色与物品资料匹配"
        if detail and (kind in ("装备","待核","符文","其他") or quality==RARITY_UNKNOWN):
            read=detail(s,name if name!=UNKNOWN else None)
            if read:
                title,grade,category,full,path=read
                if title and (name==UNKNOWN or _compact(title)==_compact(name)):
                    name,quality,kind=title,grade,category
                    quality_source="格位详情" if grade!=RARITY_UNKNOWN else None
                    kind_label=full
                    evidence_path=path or evidence
                    origin="格位详情"
        if name==UNKNOWN:
            # A single named acquired item in a single new cell can also be
            # confirmed by the *new* log row and the toast when an icon is clipped.
            if len(slots)==1 and len(log)==1 and len(messages)==1:
                msg=messages[0]
                if log[0]["name"]==msg["name"] and _credible_name(msg["name"],log_names,False):
                    name,color,kind,origin=msg["name"],msg.get("quality"),known_type(msg["name"]),"新增日志与获得提示"
        if count is None and name in by_name:
            related=[slot for slot,title in matches.items() if title==name]
            if related==[s] and len(by_name[name])==1:
                count=by_name[name][0][0]["count"]
        results.append(dict(name=name,quality=quality,count=count,slot=s+1,kind=kind,
                            stacked=stacked,verified=name!=UNKNOWN and count is not None,
                            quality_verified=quality!=RARITY_UNKNOWN,quality_source=quality_source,
                            kind_label=kind_label,color=color,evidence=evidence_path,recognition=origin))
    return results


def replay_pickup(before_path,after_path,reader=None):
    """Read a captured Space receipt without issuing input or updating any files."""
    pre,post=(cv2.imdecode(np.fromfile(p,np.uint8),cv2.IMREAD_COLOR)
              for p in (before_path,after_path))
    if any(f is None or f.shape[:2] != vis.SHAPE for f in (pre,post)):
        raise ValueError("拾取前后截图无效")
    reader=reader or LootReader()
    file=Path(after_path)
    prefix=file.stem.removesuffix("-after")
    after=normalized(post)
    correction=file.parent/(prefix+"-stable-bag.png")
    if correction.is_file():
        crop=cv2.imdecode(np.fromfile(correction,np.uint8),cv2.IMREAD_COLOR)
        if crop is not None and crop.shape==(332,494,3):
            after=after.copy()
            after[736:1068,462:956]=crop
    manifest=file.parent/(prefix+"-log.json")
    if manifest.is_file():
        record=json.loads(manifest.read_text(encoding="utf8"))
        sequence=[]
        for i,name in enumerate(record.get("frames",[])):
            p=file.parent/f"{prefix}-log-{i}.png"
            sequence.append(cv2.imdecode(np.fromfile(p,np.uint8),1)
                            if name==p.name and p.is_file() else None)
        return reconcile_log(normalized(pre),after,reader,sequence,raw_before=pre,
                             observed=post,evidence=file.name,allow_log_only=record.get("allow_log_only",True))
    def detail(slot,expected):
        path=file.parent/(prefix+f"-slot-{slot+1}.png")
        if not path.is_file():return None
        frame=cv2.imdecode(np.fromfile(path,np.uint8),cv2.IMREAD_COLOR)
        if frame is None or frame.shape!=after.shape:return None
        result=card_identity(frame,slot,reader,expected)
        return (*result,path.name) if result else None
    return reconcile(normalized(pre),after,reader,raw_before=pre,observed=post,detail=detail,
                     evidence=file.name)
