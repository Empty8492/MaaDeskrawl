"""Unified dashboard rows. Game observer toasts never add to receipt totals."""
from __future__ import annotations

import base64
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from .automation import read
from .market_catalog import catalog as market_catalog, EQUIPMENT, tbh_classification
from .market_quotes import Prices, target_for, norm

MAP = {"gray4":"炼狱 · 灰烬之冠 4", "rift50":"神话裂隙 50 层",
       "plague20":"折磨瘟疫之地 20","torment39":"折磨 3-9"}
UNKNOWN = {"","待核","名称待核","未知","未识别","品质待核","新增占格","品级待核","其他"}
TBH_EQUIPMENT = re.compile(r"头盔|护甲|铠甲|靴|手套|弩|手斧|斧|之剑|护身符|法杖|权杖|之弓|之杖|盾|护腕|耳环|戒指|宝珠|箭$")
TBH_MATERIAL = re.compile(r"石|碎片|锭|钻石|矿|孢子|果|鳞片|圣物|材料")


def _file_stamp(path):
    try:
        st=path.stat()
        return st.st_size,st.st_mtime_ns
    except FileNotFoundError:
        return None


def _identity(game, raw):
    """A title colour alone cannot disambiguate ancient and ordinary gear."""
    name=str(raw.get("name") or "").strip()
    if name in UNKNOWN:
        name="名称待核"
    quality=str(raw.get("quality") or "").strip()
    color=raw.get("color")
    if quality.endswith("色"):
        color=quality
        quality=""
    if quality in UNKNOWN:
        quality=""
    kind=raw.get("kind")
    if game=="deskrawl":
        from .desk_harvest import catalog,known_type
        if not kind or kind in UNKNOWN:
            kind=known_type(name)
        entries=catalog().get(norm(name),set())
        if not quality and len(entries)==1:
            category,grade=next(iter(entries))
            if category in ("材料","宝箱") and grade not in UNKNOWN:
                quality=grade
            elif category=="符文" and "宏伟" in name:
                quality="宏伟"
            elif category=="装备" and grade in ("普通","优秀","稀有") and (
                    color=={"普通":"白色","优秀":"蓝色","稀有":"黄色"}[grade]):
                quality=grade
        if not kind or kind in UNKNOWN:
            if "符文" in name:kind="符文"
            elif "宝箱" in name:kind="宝箱"
            elif name.endswith(("之缰","缰绳")):kind="缰绳"
            elif re.search("头箍|弓|手套|护手|护肩|护甲|胸甲|腰带|吊坠|指环|之戒|头盔|护腿|之靴",name):kind="装备"
    elif not kind or kind in UNKNOWN:
        if TBH_MATERIAL.search(name):kind="材料"
        elif "宝箱" in name:kind="宝箱"
        elif TBH_EQUIPMENT.search(name):kind="装备"
    if raw.get("quality_verified") is False and kind=="装备":
        quality=""
    return name,kind or "待核",quality or "品质待核",color


def row_for(raw,game,when,mode,batch,idx,source,area=None):
    name,kind,quality,color=_identity(game,raw)
    count=raw.get("count")
    if type(count) is not int or count<1 or raw.get("quality")=="新增占格":
        count=None
    slot=raw.get("slot")
    if type(slot) is not int or not 1<=slot<=(104 if game=="tbh" else 60):
        slot=None
    details=[]
    excluded=""
    category=kind
    inferred=False
    if game=="tbh":
        category,grade,excluded=tbh_classification(name,quality,kind)
        if category not in UNKNOWN:
            if category in EQUIPMENT:
                kind=category
            elif category.endswith("材料") or category=="灵魂石":
                kind="材料"
        if quality in UNKNOWN and grade not in UNKNOWN:
            inferred=True
            quality=grade
            details.append("品级来自唯一匹配的市场材料类型")
    checked=(count is not None and quality not in UNKNOWN and name not in UNKNOWN
             and raw.get("verified") is not False and not inferred)
    if raw.get("recognition"):
        details.append(raw["recognition"])
    if raw.get("note"):
        details.append(raw["note"])
    if name=="名称待核":
        details.append("名称未核实")
    if count is None:
        details.append("数量未核实")
    if quality in UNKNOWN:
        details.append("缺少确切品质")
    if raw.get("unknown_slots") or raw.get("occupied_slots"):
        details.append(f"占用 {raw.get('unknown_slots') or raw.get('occupied_slots')} 格")
    if raw.get("stacked") is True:
        details.append("仅计堆叠新增数量")
    if raw.get("stacked") is None:
        details.append("旧记录未区分堆叠")
    return dict(id=raw.get("id") if game=="deskrawl" else f"tbh:{batch}.{idx}",
                batch=batch,game=game,when=when,mode=mode,map=area or MAP.get(mode,"关卡待核"),
                name=name,kind=kind,quality=quality,color=color,count=count,slot=slot,
                stacked=raw.get("stacked") is True,verified=checked,source=source,
                market_group=category,excluded_from_stats=bool(excluded),exclusion_reason=excluded,
                bound=raw.get("bound") is True,marketable=raw.get("marketable") is not False,
                market_variant=raw.get("market_variant") if raw.get("market_variant") in ("A","B","C") else None,
                note=" · ".join(details),evidence=False)


def _proof(root,rel):
    # Accept filenames from known receipt folders, never an arbitrary client path.
    if not isinstance(rel,str) or not rel or len(rel)>280:
        return None
    path=Path(rel.replace("\\","/"))
    if path.is_absolute() or path.drive or any(p in (".","..") or ":" in p for p in path.parts):
        return None
    if path.suffix.lower()!=".png":
        return None
    try:
        file=(root/path).resolve()
        if file.is_relative_to(root.resolve()) and file.is_file() and file.stat().st_size<10_000_000:
            return file
    except (OSError,ValueError):
        pass
    return None


def _tbh_rows(events,review):
    from .tbh_harvest import legacy_rows
    seen=set()
    cards={}
    # Events arrive newest-first. A review amends identity only, and can
    # never contribute another gain or change the original amount.
    for eid,evt in events:
        if evt.get("game")=="tbh" and evt.get("kind")=="进包复核":
            card=evt.get("card") or {}
            if (isinstance(card,dict) and evt.get("review_key") and type(card.get("slot")) is int
                    and card.get("name","") not in UNKNOWN and card.get("quality","") not in UNKNOWN):
                cards.setdefault((evt["review_key"],card["slot"]),card)
            continue
        if evt.get("game")!="tbh" or (evt.get("kind")!="开箱" and not evt.get("loot_items")):
            continue
        # SQLite id is stable for historic operations lacking a capture ID.
        batch=evt.get("loot_key") or evt.get("evidence") or "legacy-"+str(eid)
        if batch in seen:
            continue
        seen.add(batch)
        when=evt.get("when")
        if not when:
            continue
        reviewed=review.get("receipts",{}).get(batch)
        entries=reviewed if reviewed is not None else legacy_rows(evt)
        for i,item in enumerate(entries or []):
            if not isinstance(item,dict):
                continue
            card=cards.get((batch,item.get("slot")))
            if (card and item.get("icon") and item.get("icon")==card.get("icon")
                    and item.get("name") in ("名称待核",card["name"])
                    and item.get("quality") in UNKNOWN):
                item={**item,**{k:card[k] for k in ("name","quality","kind","evidence") if card.get(k)},
                      "verified":True,"recognition":"同一格位与图标复核物品卡"}
            source="轮间进包" if evt.get("kind")=="进包" else "定时开箱"
            raw=row_for(item,"tbh",when,evt.get("mode"),batch,i,source)
            raw["_icon"]=item.get("icon")
            yield raw,item.get("evidence") or evt.get("evidence")
    for item in review.get("extra",[]):
        batch=item["key"]
        if batch in seen:
            continue
        seen.add(batch)
        row=row_for(item,"tbh",item["when"],item.get("mode"),batch,0,"轮间进包")
        row["_icon"]=item.get("icon")
        yield row,item.get("evidence")


def _icon_data(root,rel):
    if not rel:
        return None
    src=_proof(root,rel)
    if not src:
        return None
    try:
        data=src.read_bytes() if src.stat().st_size<18000 else b""
        # Only 45x45 inventory thumbnails, never a full game capture.
        if (data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16]==b"IHDR"
                and data[16:24]==b"\x00\x00\x00-\x00\x00\x00-"):
            return "data:image/png;base64,"+base64.b64encode(data).decode("ascii")
    except OSError:
        pass
    return None


class HarvestBook:
    def __init__(self,folder,online=False):
        self.folder=folder
        self.prices=Prices(folder,online=online)
        self.files={}
        self.targets={}
        self.icons={}
        self._version=None
        self._items=None
        self._rows=[]

    def _build(self,items):
        db_path=self.folder/"v2/events.sqlite3"
        path=self.folder/"v2/harvest-review.json"
        stamp=tuple(_file_stamp(p) for p in (db_path,db_path.with_suffix(".sqlite3-wal"),path))
        if stamp==self._version and items is self._items:
            return
        rows=[]
        files={}
        icons={}
        for raw in items:
            batch=raw["batch"]
            item=row_for(raw,"deskrawl",raw["when"],raw.get("mode","gray4"),batch,
                         0,raw.get("source") or "进背包",raw.get("map"))
            trip=batch.partition("-")[0]
            if re.fullmatch("[a-f0-9]{32}",trip):
                folder=self.folder/"trips"/trip
                proof=(_proof(folder,raw.get("evidence"))
                       or _proof(folder,batch+"-banners.png") or _proof(folder,batch+"-bag.png"))
                if proof:
                    files[item["id"]]=proof
            rows.append(item)
        review=read(path)
        if db_path.is_file():
            with closing(sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.5)) as db:
                records=db.execute("""SELECT id,payload FROM events
                    WHERE json_valid(payload) AND json_extract(payload,'$.game')='tbh'
                    AND json_extract(payload,'$.kind') IN ('开箱','进包','进包复核') ORDER BY id DESC""")
                for item,rel in _tbh_rows(((i,json.loads(p)) for i,p in records),review):
                    root=self.folder/"v2/tbh"
                    proof=_proof(root,rel)
                    icon=item.pop("_icon",None)
                    if icon and item["name"] not in UNKNOWN and item["quality"] not in UNKNOWN:
                        key="tbh:"+item["name"]+":"+item["quality"]
                        if key not in icons and len(icons)<96:
                            encoded=_icon_data(root,icon)
                            if encoded:
                                icons[key]=encoded
                    if proof:
                        files[item["id"]]=proof
                    rows.append(item)
        rows.sort(key=lambda row:row["when"] or "",reverse=True)
        for row in rows:
            row["evidence"]=row["id"] in files
        self.targets={row["id"]:target_for(row) for row in rows}
        self._rows,self.files,self._version,self._items=rows,files,stamp,items
        self.icons=icons

    def snapshot(self,data):
        if not all(market_catalog(game).checked for game in ("deskrawl","tbh")):
            data["warnings"].append("本地市场目录不完整，已跳过对应游戏的查价")
        try:
            self._build(data["items"])
            self.prices.update(self.targets.values(),startup=True)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
            data["warnings"].append("收获记录暂时无法更新，已保留上一次结果")
        data['market_update']=self.prices.status()
        quotes={}
        result=[]
        for row in self._rows:
            target=self.targets[row["id"]]
            if target not in quotes:
                quotes[target]=self.prices.display(target)
            result.append({**row,"market":quotes[target]})
        return result

    def refresh(self,ids):
        if not isinstance(ids,list) or not ids or len(ids)>30 or any(not isinstance(i,str) for i in ids):
            return {"ok":False,"message":"每次可刷新 1 至 30 条收获"}
        return self._refresh(self.targets[i] for i in ids if i in self.targets)

    def refresh_all(self):
        return self._refresh(self.targets.values())

    def _refresh(self,targets):
        status=self.prices.status()
        if status["running"]:
            return {"ok":False,"message":"正在更新价格，请等待本轮完成"}
        if status["limited"]:
            return {"ok":False,"message":"Steam 暂时限制请求，请稍后手动更新"}
        queued=self.prices.update(targets)
        if not queued:
            return {"ok":False,"message":"没有能精确匹配的市场版本"}
        return {"ok":True,"message":f"正在更新 {queued} 个市场版本"}

    def evidence(self, row_id):
        src=self.files.get(row_id) if isinstance(row_id,str) else None
        if src:
            try:
                data=src.read_bytes()
                if len(data)<10_000_000 and data.startswith(b"\x89PNG\r\n\x1a\n"):
                    return {"ok":True,"image":"data:image/png;base64,"+base64.b64encode(data).decode("ascii")}
            except OSError:
                pass
        return {"ok":False,"message":"没有可读取的本地物品截图"}
