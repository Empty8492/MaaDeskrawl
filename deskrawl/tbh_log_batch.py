"""Reconcile newly visible acquisition messages with whole-bag deltas."""
from collections import defaultdict
from contextlib import closing
import json
import re
import sqlite3
import unicodedata

import cv2
import numpy as np

from .tbh_harvest import QUALITIES, UNKNOWN, inventory_changes, same_art, valid_name


_CHEST_NOTICE = re.compile(r".*宝箱(?:\s*\([^()]*\)?)?")


def _chest_notice(name):
    return _CHEST_NOTICE.fullmatch(unicodedata.normalize("NFKC", name).strip()) is not None


def acquisition(event):
    if event.get("kind")!="获得" or not isinstance(event.get("loot"),str):
        return None
    name=unicodedata.normalize("NFKC",event["loot"]).strip()
    match=re.search(r"\s*[×xX*]\s*([1-9]\d{0,6})\s*$",name)
    quantity=int(match[1]) if match else None
    if match:name=name[:match.start()].strip()
    grade=event.get("quality") if event.get("quality") in QUALITIES else UNKNOWN
    variant=re.fullmatch(r"[【\[]([^】\]]+)[】\]]\s*(.+)",name)
    if variant and variant[1] in QUALITIES:
        grade,name=variant[1],variant[2]
    if _chest_notice(name) or not valid_name(name) or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9·()\- ]{2,50}",name):
        return None
    item = dict(name=name, count=quantity, quality=grade, channel=event.get("channel"))
    if "records_time" in event:
        item["records_time"] = event["records_time"]
    return item


def _references(root,names):
    """Use only previously verified item cards and their matching tile evidence."""
    folder=(root/"evidence").resolve()
    file=root.parent/"events.sqlite3"
    result=defaultdict(list)
    if not file.is_file() or not names:return result
    try:
        with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
            records=db.execute("""SELECT payload FROM events WHERE json_extract(payload,'$.game')='tbh'
                AND json_type(payload,'$.loot_items')='array' ORDER BY id DESC LIMIT 192""")
            for (payload,) in records:
                for r in json.loads(payload).get("loot_items",[]):
                    n=r.get("name"); grade=r.get("quality")
                    if (not valid_name(n) or grade not in QUALITIES or not r.get("verified")
                            or not isinstance(r.get("evidence"),str) or not isinstance(r.get("icon"),str)):
                        continue
                    card=(root/r["evidence"]).resolve()
                    icon=(root/r["icon"]).resolve()
                    if (card.parent!=folder or icon.parent!=folder or "-物品卡-" not in card.name
                            or "-物品图标-" not in icon.name or not card.is_file() or not icon.is_file()):
                        continue
                    key=(n,grade,r.get("kind",UNKNOWN))
                    if len(result[key])>=3:continue
                    tile=cv2.imdecode(np.fromfile(icon,np.uint8),1)
                    if tile is not None and tile.shape==(45,45,3):
                        if not any(np.array_equal(tile,t) for t in result[key]):
                            result[key].append(tile)
    except (OSError,ValueError,sqlite3.Error,cv2.error):
        return result
    return result


def _row(name,quality,count,evidence,note,**extra):
    return dict(name=name,quality=quality,count=count,kind=extra.pop("kind",UNKNOWN),
                slot=extra.pop("slot",None),stacked=extra.pop("stacked",None),
                verified=name!="名称待核" and quality!=UNKNOWN and count is not None,
                evidence=evidence,recognition=note,**extra)


def _pending_log_item(name,events,path,note):
    grades={e.get("quality",UNKNOWN) for e in events}
    quality=next(iter(grades)) if len(grades)==1 else UNKNOWN
    return _row(name,quality,None,events[0].get("evidence") or path,note,log_occurrences=len(events))


def reconcile(w,pre,post,path,logs):
    """A named log row and an anonymous changed slot are not two gains."""
    deltas=inventory_changes(pre,post,w.log._reader) if pre is not None else []
    notes=defaultdict(list)
    for item in logs:
        if isinstance(item,dict) and isinstance(item.get("name"),str) and item["name"] and not _chest_notice(item["name"]):
            notes[item["name"]].append(item)
    if not deltas:
        rows=[]
        for name,events in notes.items():
            if pre is None and all(e.get("records_time") for e in events):
                from .harvest_book import TBH_EQUIPMENT
                for grade in dict.fromkeys(e.get("quality",UNKNOWN) for e in events):
                    same=[e for e in events if e.get("quality",UNKNOWN)==grade]
                    # Each equipment entry is one item. Stacked materials may
                    # have no visible number and cannot be inferred from rows.
                    count=None
                    if all(type(e.get("count")) is int for e in same):
                        count=sum(e["count"] for e in same)
                    elif TBH_EQUIPMENT.search(name):
                        count=len(same)
                    rows.append(_row(name,grade,count,same[0].get("evidence") or path,
                                     "系统日志新增，背包格位待核",log_occurrences=len(same)))
                continue
            rows.append(_pending_log_item(name,events,path,"日志已见，进包数量待核"))
        return rows,[]
    refs=_references(w.path,set(notes))
    rows=[]; used=set()
    groups=defaultdict(list)
    for d in deltas:
        tile=post[1][d["slot"]-1]
        labels={key for key,examples in refs.items() if any(same_art(tile,t) for t in examples)}
        names={key[0] for key in labels}
        # A known different item with the same drawing makes slot identity
        # ambiguous, even when only one of the two appeared in the live log.
        if len(names)==1 and names.issubset(notes):
            name=next(iter(names))
        elif not names and len(deltas)==len(notes)==1:
            name=next(iter(notes))
        else:
            continue
        qualities={key[1] for key in labels}
        kinds={key[2] for key in labels}
        groups[name].append((d, next(iter(qualities)) if len(qualities)==1 else UNKNOWN,
                              next(iter(kinds)) if len(kinds)==1 else UNKNOWN))
    for name,hits in groups.items():
        logs_for=notes[name]
        minimum=sum(e.get("count") or 1 for e in logs_for)
        explicit=all(type(e.get("count")) is int for e in logs_for)
        known=[d["count"] for d,_,_ in hits if type(d["count"]) is int]
        total=sum(known)
        printed={e.get("quality") for e in logs_for if e.get("quality") in QUALITIES}
        if (len(known)==len(hits) and total<minimum) or (explicit and total>minimum):
            reason="日志件数与整包差值冲突"
            rows.append(_pending_log_item(name,logs_for,path,reason))
            for d,_,_ in hits:
                used.add(d["slot"])
                rows.append(_row("名称待核",UNKNOWN,d["count"],path,reason,slot=d["slot"],stacked=d["stacked"]))
            del notes[name]
            continue
        if len(printed)>1 or printed and any(q!=UNKNOWN and q not in printed for _,q,_ in hits):continue
        for d,quality,kind in hits:
            used.add(d["slot"])
            qty=d["count"]
            if len(hits)==1:
                if quality==UNKNOWN and len(printed)==1:quality=next(iter(printed))
                if qty is None and explicit:qty=minimum
            row=_row(name,quality,qty,logs_for[0].get("evidence") or path,"新增获得日志与整包差值核对",
                     slot=d["slot"],stacked=d["stacked"],kind=kind)
            row["icon"]=w.evidence("物品图标-"+str(d["slot"]),post[1][d["slot"]-1])
            rows.append(row)
        del notes[name]
    left=[d for d in deltas if d["slot"] not in used]
    confirmed=sum(d["count"] for d in left if type(d["count"]) is int)
    all_known=all(type(d["count"]) is int for d in left)
    if not notes or (all_known and sum(e.get("count") or 1 for events in notes.values() for e in events)>confirmed):
        for name,events in notes.items():
            rows.append(_pending_log_item(name,events,path,"日志件数超出剩余背包增量"))
        for d in left:
            rows.append(_row("名称待核",UNKNOWN,d["count"],path,"背包差值已记录，新增日志与格位无法对应",
                             slot=d["slot"],stacked=d["stacked"]))
        return rows,deltas
    observed=0
    for name,events in notes.items():
        for grade in dict.fromkeys(e.get("quality",UNKNOWN) for e in events):
            entries=[e for e in events if e.get("quality",UNKNOWN)==grade]
            qty=sum(e.get("count") or 1 for e in entries)
            observed+=qty
            rows.append(_row(name,grade,qty,entries[0].get("evidence") or path,
                             "游戏新增获得日志，格位待核",log_occurrences=len(entries)))
    if confirmed>observed or not all_known:
        rows.append(_row("名称待核",UNKNOWN,confirmed-observed if all_known else None,path,
                         "可见日志尚未覆盖的背包增量",unmatched_slots=[d["slot"] for d in left]))
    return rows,deltas
