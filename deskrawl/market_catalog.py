"""Local Steam listing names and pickup policy. No network or game input."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import unicodedata

APPS = {"deskrawl": 4623570, "tbh": 3678970}
FOLDER = Path(__file__).resolve().parents[1] / "assets" / "market"
LOW = frozenset(("普通", "罕见", "稀有"))
UNKNOWN = frozenset(("", "未知", "品质待核", "品级待核", "待核", "未识别"))
EQUIPMENT = frozenset(("装备", "饰品"))


def norm(text):
    return "".join(unicodedata.normalize("NFKC", str(text or "")).split())


@dataclass(frozen=True)
class Listing:
    group: str
    grade: str
    market_hash: str


@dataclass(frozen=True)
class Catalog:
    by_name: dict[str, tuple[Listing, ...]]
    hashes: frozenset[str]
    accessories: frozenset[str]
    checked: str


@lru_cache(maxsize=2)
def catalog(game):
    """Require a complete, app-specific manifest before enabling online quotes."""
    try:
        data = json.loads((FOLDER / (game + ".json")).read_text("utf8"))
        if (data["schema"] != 1 or data["appid"] != APPS[game] or not data["count"]
                or data["count"] != len(data["items"])):
            raise ValueError("wrong catalog")
        index = defaultdict(list)
        seen = set()
        for name, group, grade, market in data["items"]:
            if (not all(isinstance(s, str) and s.strip() for s in (name, group, grade, market))
                    or len(market) > 150 or market in seen):
                raise ValueError("invalid version")
            seen.add(market)
            index[norm(name)].append(Listing(group, grade, market))
        return Catalog({k: tuple(v) for k, v in index.items()}, frozenset(seen),
                       frozenset(map(norm, data.get("accessories", []))), data["checked"])
    except (OSError, KeyError, TypeError, ValueError):
        return Catalog({}, frozenset(), frozenset(), "")


def known_version(app, market_hash):
    return any(app == appid and market_hash in catalog(game).hashes for game, appid in APPS.items())


def tbh_classification(name, quality, kind):
    """Use exact type labels only. An engraving socket does not make a weapon a material."""
    book = catalog("tbh")
    key = norm(name)
    versions = book.by_name.get(key, ())
    groups = {v.group for v in versions}
    if key in book.accessories:
        group = "饰品"
    elif len(groups) == 1:
        group = next(iter(groups))
    elif kind in ("护符", "护身符", "耳环", "戒指", "护腕", "饰品"):
        group = "饰品"
    elif kind in ("雕刻", "雕刻材料"):
        group = "雕刻材料"
    else:
        group = kind
    grade = norm(quality).removesuffix("级")
    # Do not infer a gear grade from the versions currently listed. A
    # material can have a fixed grade, or multiple distinct grade variants.
    if group not in EQUIPMENT and grade in UNKNOWN and len(versions) == 1:
        grade = versions[0].grade
    reason = ""
    if group in ("饰品", "雕刻材料") and grade in LOW:
        reason = f"TBH 低级{group}（{grade}），不统计、不查价"
    return group, grade, reason
