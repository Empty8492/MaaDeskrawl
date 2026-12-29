"""Read-only Steam Community Market prices, isolated from game controls."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import json
from pathlib import Path
import re
import threading
import time
from urllib import parse, request
from urllib.error import HTTPError

from .automation import atomic, read
from .market_catalog import APPS, EQUIPMENT, UNKNOWN, catalog, known_version, norm, tbh_classification

STEAM = "https://steamcommunity.com/market/"
RETRY = 5 * 60
THRESHOLD_FEN = 21
GRADES = {"普通":"Common","罕见":"Uncommon","稀有":"Rare","传奇":"Legendary",
          "不朽":"Immortal","至宝":"Arcana","超凡":"Beyond","天界":"Celestial",
          "神圣":"Divine","宇宙":"Cosmic"}


@lru_cache(maxsize=1)
def desk_index():
    groups={"黑雾":"black","远古神圣":"ancient","神圣":"divine",
            "宏伟":"grand","符文套装":"set"}
    return {name:{(groups.get(v.grade,"rein" if v.group=="缰绳" else "material"),v.market_hash)
                  for v in entries}
            for name,entries in catalog("deskrawl").by_name.items()}


@dataclass(frozen=True)
class Target:
    app: int
    term: str
    exact: str = ""
    grade: str = ""
    reason: str = ""
    variant: str = ""

    @property
    def eligible(self):
        return bool(self.exact and not self.reason and known_version(self.app,self.exact))

    @property
    def key(self):
        return json.dumps([self.app,self.exact],ensure_ascii=False)

    def link(self, resolved=""):
        name=resolved or self.exact
        if name:
            return STEAM+f"listings/{self.app}/"+parse.quote(name,safe="")
        if self.term:
            return STEAM+"search?"+parse.urlencode({"appid":self.app,"q":self.term})
        return None


def target_for(row):
    """Never construct a price request from a guessed translation or grade."""
    game=row["game"]
    app=APPS[game]
    name=norm(row.get("name"))
    quality=norm(row.get("quality")).removesuffix("级")
    if row.get("excluded_from_stats") or row.get("marketable") is False or row.get("bound") is True:
        return Target(app,"",reason="不参与查价")
    if not name or "待核" in name or "未识别" in name:
        return Target(app,"",reason="名称待核")
    if game=="deskrawl":
        entries=desk_index().get(name,set())
        for kind,market in entries:
            if (kind=="material" and quality in UNKNOWN|{"传奇","传说"} or
                    kind=="black" and quality.startswith("黑雾") or
                    kind=="ancient" and quality=="远古神圣" or
                    kind=="divine" and quality in ("神圣","神圣传奇","神圣传说") or
                    kind=="rein" and quality in ("传说","传奇") or
                    kind=="grand" and ("宏伟" in name or quality=="宏伟") or
                    kind=="set" and quality in UNKNOWN|{"套装符文","符文套装","套装"}):
                return Target(app,market,exact=market)
        return Target(app,"",reason="品质待核" if entries and quality in UNKNOWN else "不在市场目录")

    group,quality,skip=tbh_classification(name,quality,row.get("kind"))
    if skip:
        return Target(app,"",reason="不参与查价")
    versions=catalog(game).by_name.get(name,())
    if not versions:
        return Target(app,"",reason="不在市场目录")
    if quality in UNKNOWN:
        return Target(app,"",reason="品质待核")
    matches={v.market_hash for v in versions if v.grade==quality}
    if not matches:
        return Target(app,"",reason="不在市场目录")
    if group not in EQUIPMENT:
        if len(matches)!=1:
            return Target(app,"",reason="版本待核")
        market=matches.pop()
        return Target(app,market,exact=market)
    grade=GRADES.get(quality)
    if not grade:
        return Target(app,"",reason="品质待核")
    bases={n.partition(" ("+grade+")")[0] for n in matches}
    if len(bases)!=1:
        return Target(app,"",reason="版本待核")
    base=bases.pop()
    suffix=row.get("market_variant")
    variant=suffix if suffix in ("A","B","C") else ""
    candidate=Target(app,base,grade=grade,variant=variant)
    name=choose_hash(candidate,matches)
    return Target(app,base,exact=name or "",grade=grade,variant=variant,
                  reason="" if name else "版本待核")


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def get_bytes(url, limit):
    if not url.startswith(STEAM):
        raise ValueError("invalid steam endpoint")
    req=request.Request(url,headers={"User-Agent":"MaaDeskrawl/2.0 (local price lookup)",
                                     "Accept-Language":"zh-CN,zh;q=0.9"})
    with request.build_opener(NoRedirect).open(req,timeout=8) as result:
        payload=result.read(limit+1)
        if len(payload)>limit:
            raise ValueError("market response too large")
        return payload


def parse_search(raw,app,term):
    # Public Steam search embeds localized filter and listing data in its HTML.
    script=re.search(rb'<script[^>]*\bid="valve-ssr-data"[^>]*>(.*?)</script>',raw,re.S)
    if not script:
        raise ValueError("market page unavailable")
    root=json.loads(script[1])
    queries=json.loads(root["renderContext"]["queryData"])["queries"]
    for q in queries:
        key=q.get("queryKey",[])
        if len(key)<2 or key[0]!="market_search":
            continue
        if key[1].get("appid")!=app or key[1].get("strQuery")!=term:
            continue
        page=q["state"]["data"]["pages"][0]
        if page.get("eResult")!=1 or page.get("start")!=0 or page.get("total_count")!=len(page["results"]):
            raise ValueError("incomplete listing set")
        names=set()
        for item in page["results"]:
            asset=item.get("asset_description",{})
            if asset.get("appid")==app and asset.get("market_hash_name")==item["strHash"]:
                names.add(item["strHash"])
        return sorted(names)
    raise ValueError("wrong listing query")


def choose_hash(target, names):
    if target.exact and not target.grade:
        return target.exact if target.exact in names else None
    base=f"{target.term} ({target.grade})"
    valid={n for n in names if (n==base or re.fullmatch(re.escape(base)+r" [A-Z]",n))}
    if target.variant:
        valid &= {base+" "+target.variant}
    if len(valid)==1:
        return valid.pop()
    return None


def price_cny(payload):
    response=json.loads(payload)
    if response.get("success") is not True:
        raise ValueError("Steam did not confirm price")
    value=response.get("lowest_price")
    if not value:
        return None
    m=re.fullmatch(r"(?:¥|￥|CNY)\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)",str(value))
    if not m:
        raise ValueError("unexpected price format")
    return "¥"+m[1]


def price_fen(price):
    """Compare the lowest price per unit in integer CNY fen."""
    match=re.fullmatch(r"¥([0-9]+(?:,[0-9]{3})*)(?:\.([0-9]{1,2}))?",str(price or ""))
    if not match:
        return None
    return int(match[1].replace(",",""))*100+int((match[2] or "").ljust(2,"0"))


def _time_label(ts):
    if not ts:
        return None
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


class Prices:
    """One initial pass per dashboard session, then explicit updates only."""

    def __init__(self,directory,online=False):
        self.online=online
        self.path=Path(directory)/"v2"/"market-cny.json"
        self.lock=threading.RLock()
        self.entries={}
        self.pending=set()
        self.completed=set()
        self.thread=None
        self.deadline=0
        self.cooldown=0
        self.started=False
        self.total=self.failed=0
        cached=read(self.path)
        # Preserve known CNY quotes from the old five-field key format. Never
        # transfer an amount to another app, grade or version.
        if cached.get("currency")=="CNY" and isinstance(cached.get("entries"),dict):
            for key,entry in cached["entries"].items():
                try:
                    parts=json.loads(key)
                    if not isinstance(parts,list) or len(parts) not in (2,5):
                        continue
                    app=parts[0]
                    market=entry["hash"]
                    if not known_version(app,market) or (len(parts)==2 and parts[1]!=market):
                        continue
                    canonical=Target(app,market,exact=market).key
                    if entry["at"]>=self.entries.get(canonical,{}).get("at",0):
                        self.entries[canonical]=entry
                except (TypeError,ValueError,KeyError):
                    continue
        self.updated_at=max((e["at"] for e in self.entries.values()),default=0)

    def _get(self,url,limit):
        time.sleep(max(0,self.deadline-time.monotonic()))
        self.deadline=time.monotonic()+3
        return get_bytes(url,limit)

    def _lookup(self,t):
        if not t.eligible:
            raise ValueError("当前市场目录无匹配版本")
        name=t.exact
        url=STEAM+"priceoverview/?"+parse.urlencode(
            dict(appid=t.app,currency=23,market_hash_name=name,country="CN"))
        value=price_cny(self._get(url,32_000))
        return dict(hash=name,price=value,at=time.time(),state="priced" if value else "unlisted")

    def update(self,targets,*,startup=False):
        """Capture the scope once. New receipts cannot extend a running batch."""
        with self.lock:
            if not self.online or (startup and self.started):
                return 0
            if startup:
                self.started=True
            if self.pending or self.cooldown>time.monotonic():
                return 0
            unique={t.key:t for t in targets if t.eligible}
            if not unique:
                return 0
            self.pending=set(unique)
            self.total=len(unique)
            self.failed=0
            self.thread=threading.Thread(target=self._run,args=(tuple(unique.values()),),
                                         daemon=True,name="steam-market-readonly")
            self.thread.start()
            return self.total

    def status(self):
        with self.lock:
            return dict(running=bool(self.pending),total=self.total,
                        done=self.total-len(self.pending),failed=self.failed,
                        limited=time.monotonic()<self.cooldown,updated_at=_time_label(self.updated_at))

    def _run(self,targets):
        limited=False
        for t in targets:
            try:
                if limited:
                    result=None
                else:
                    result=self._lookup(t)
            except Exception as exc:
                if isinstance(exc,HTTPError) and exc.code in (429,403):
                    limited=True
                result=None
            with self.lock:
                if limited:
                    self.cooldown=time.monotonic()+RETRY
                if result is None:
                    self.failed+=1
                    result=dict(self.entries.get(t.key,{}))
                    result.update(hash=t.exact,failed=time.time())
                    if not result.get("price"):
                        result["state"]="error"
                else:
                    self.updated_at=result["at"]
                self.entries[t.key]=result
                self.completed.add(t.key)
                self.pending.discard(t.key)
                # Save each successful step even if the window closes early.
                if not limited or not self.pending:
                    try:
                        atomic(self.path,{"currency":"CNY","entries":self.entries})
                    except OSError:
                        pass

    def display(self,t):
        """Pure read. No timer, cache miss or dashboard poll initiates a request."""
        if not t.eligible:
            return dict(state="excluded",eligible=False,label=t.reason or "不在市场目录",
                        hash=None,url=None,updated_at=None,price=None,price_fen=None,above_threshold=False)
        with self.lock:
            e=self.entries.get(t.key,{})
            pending=t.key in self.pending
            current=not self.online or t.key in self.completed
        state=e.get("state","unknown")
        if e.get("price") and (not current or e.get("failed")):
            state="stale"
        elif not e.get("price") and pending:
            state="pending"
        elif not current:
            state="unknown"
        label={"priced":"最低挂售","stale":"缓存价","pending":"查询中","unlisted":"暂无挂单",
               "error":"更新失败","unknown":"待更新"}.get(state,"待核")
        ts=e.get("at") or e.get("failed")
        price=e.get("price") if state in ("priced","stale") else None
        cents=price_fen(price) if state=="priced" else None
        return dict(state=state,label=label,eligible=True,price=price,hash=t.exact,
                    price_fen=cents,above_threshold=cents is not None and cents>THRESHOLD_FEN,
                    url=t.link(),updated_at=_time_label(ts))
