"""Read-only projections for the private web dashboard."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3
from threading import Lock
import time

from . import automation
from .board_data import BoardData
from .harvest_book import MAP, UNKNOWN, _tbh_rows, row_for
from .market_quotes import Prices, target_for


GAMES = automation.GAMES
PHASES = {
    "灰 4 · 战斗", "灰 4 · 原生战斗", "裂隙 50 · 战斗", "裂隙 50 · 核对传送门",
    "瘟疫 20 · 战斗", "折磨 3-9 · 战斗", "仓满 · 原生战斗", "原生战斗",
    "拾取结果待核", "滚动检查背包", "等待复扫背包", "核对上方系统日志",
    "核对开箱前日志", "已按空格", "开箱完成", "背包整理", "检测到战斗中断",
    "重返裂隙 50", "旅行前整理", "旅行前补收", "已离开瘟疫之地", "等待观察",
    "核实手动恢复的地图", "等待核实手动恢复的地图", "观察战场", "复核战场",
    "战场部分可见", "等待有效画面", "等待系统对话框", "王座整理", "王座核账",
    "王座育蛋", "王座收取", "王座补收", "王座战报", "王座技能",
}
EVENT_DETAILS = {
    "通关": "已记录通关", "战败": "已记录战败", "开箱": "已核对开箱回执",
    "进包": "已记录背包变动", "拾取检查": "已结束本轮收取检查",
    "入库": "已记录入库", "全部存入": "已核对整包入库", "回城整理": "开始回城整理",
    "入库整理": "开始入库整理", "回城出售": "已记录回城出售", "分解": "已记录分解",
    "进门": "已核实传送门", "恢复成功": "已恢复地图", "仓储停收": "仓储已满，收取暂停",
    "需核对现场": "请到电脑端核对游戏画面", "暂停": "操作已暂停",
    "紧急停止": "已停止全部助手输入", "腐蚀": "已记录腐蚀",
    "装备合成": "已记录装备合成", "破壳": "已记录孵化", "补窝": "已记录补窝",
    "补收": "已核对跟班收取",
}
LOOT_LABEL = re.compile(r"[\u3400-\u9fffA-Za-z0-9 ·+()（）'’·-]{1,64}")
THRONE_LEVEL = re.compile(r"(?:(?:简单|普通|困难|噩梦|地狱|折磨)\d* )?\d{1,3}-(?:[1-9]|10)")
TBH_LEVEL = re.compile(r"折磨(?:\s*瘟疫之地\s*20|\s*[1-9]\d?-[1-9]\d?)")
UNITS = {"件", "个", "枚", "份", "只", "颗", "张", "把", "瓶", "块", "组"}
RECEIPT_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError)


def _time(value):
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).astimezone()
        except (OSError, OverflowError, ValueError):
            pass
    return None


def _epoch(value):
    if type(value) in (int, float) and 0 < value < 253402300800:
        return value
    if parsed := _time(value):
        return parsed.timestamp()
    return None


def _quantity(value, minimum=0):
    return value if type(value) is int and minimum <= value < 2**53 else None


def _label(value, fallback):
    if (isinstance(value, str) and LOOT_LABEL.fullmatch(value)
            and any(char.isalpha() for char in value)
            and not re.search(r"账号|帳號|密码|口令|[A-Za-z0-9]{24}", value)):
        return value
    return fallback


def _level(game, value):
    if not isinstance(value, str):
        return None
    if game == "deskrawl":
        return value if value in (MAP["gray4"], MAP["rift50"]) else None
    if game == "tbh":
        return value if TBH_LEVEL.fullmatch(value) else None
    return value if THRONE_LEVEL.fullmatch(value) else None


def state(directory: Path) -> dict:
    """Read the heartbeat and operator intent without opening any history databases."""
    folder = Path(directory) / "v2"
    current = automation.read(folder / "status.json")
    now = datetime.now().astimezone()
    updated = _time(current.get("updated_at"))
    fresh = updated is not None and -3 <= (now - updated).total_seconds() <= 12
    live = bool(fresh and automation.running(folder))
    owner = current.get("owner")
    owner = owner if live and owner in GAMES else None
    try:
        config = automation.config(folder)
    except (OSError, ValueError, TypeError):
        config = {}

    games = []
    for game in GAMES:
        worker = current.get(game)
        worker = worker if isinstance(worker, dict) else {}
        wanted = config.get(game)
        wanted = wanted if isinstance(wanted, dict) else {}
        requested = wanted.get("enabled") is True
        enabled = bool(live and requested and worker)
        hold = worker.get("hold") is True
        paused = enabled and (wanted.get("paused") is True or hold)
        frame_ok = fresh and (game != "throne" or not automation.throne_frame_stale(worker, now=now.timestamp()))
        phase = worker.get("phase")
        detail = ""
        if not config:
            phase = "配置读取异常"
        elif not enabled:
            phase = "未连接" if requested else "已停止"
        elif hold:
            phase = "需核对"
        elif paused:
            phase = "已暂停"
        elif not frame_ok:
            phase = "等待有效画面"
        elif not isinstance(phase, str) or phase not in PHASES:
            phase = "运行中"
        if hold:
            detail = "请到电脑端核对现场"
        elif phase == "等待系统对话框":
            detail = "请到电脑端处理系统对话框"
        elif worker.get("passive") is True and enabled:
            detail = "助手暂不收取，游戏继续战斗"
        elif enabled and not paused and phase in {"灰 4 · 战斗", "裂隙 50 · 战斗", "瘟疫 20 · 战斗", "折磨 3-9 · 战斗"}:
            detail = "等待定时收取"

        used = _quantity(worker.get("bag_used")) if frame_ok else None
        capacity = _quantity(worker.get("capacity"), 1) if frame_ok else None
        if capacity is not None and used is not None and used > capacity:
            used = None
        extra = ""
        if frame_ok and game == "tbh" and (pollution := _quantity(worker.get("pollution"))) is not None:
            extra = f"污染度 {pollution}"
        if frame_ok and game == "throne":
            follower = _quantity(worker.get("follower"))
            limit = _quantity(worker.get("follower_capacity"), 1)
            if follower is not None and limit is not None and follower <= limit:
                extra = f"跟班 {follower}/{limit}"

        games.append(dict(
            id=game, enabled=enabled, paused=paused, hold=hold, phase=phase, detail=detail,
            level=_level(game, worker.get("level")) if frame_ok else None, used=used, capacity=capacity,
            nextAt=_epoch(worker.get("next_at")) if enabled and not paused and frame_ok else None,
            lastAt=_epoch(worker.get("last_result_at" if game == "throne" else "last_pick")),
            extra=extra,
        ))
    return dict(updatedAt=(updated or now).isoformat(timespec="seconds"), scheduler=live, owner=owner, games=games)


def _connect(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.2)


def _events(folder, coarse_date):
    with closing(_connect(folder / "events.sqlite3")) as db:
        rows = db.execute(
            """SELECT id,payload FROM events
            WHERE json_valid(payload)
              AND substr(json_extract(payload,'$.when'),1,10) >= ?
              AND json_extract(payload,'$.kind') IN (
                  '通关','战败','开箱','进包','进包复核','拾取检查','入库','全部存入',
                  '回城整理','入库整理','回城出售','分解','进门','恢复成功','仓储停收',
                  '需核对现场','暂停','紧急停止','腐蚀','装备合成','破壳','补窝','补收')
            ORDER BY id DESC""",
            (coarse_date,),
        )
        return [(identity, json.loads(payload)) for identity, payload in rows]


def _throne(folder, start, coarse_date):
    with closing(_connect(folder / "throne" / "ledger.sqlite3")) as db:
        db.execute("BEGIN")
        runs = [dict(when=at, kind=kind, level=level, gold=gold) for at, kind, level, gold in db.execute(
            "SELECT ended,kind,level,gold FROM runs WHERE baseline=0 AND ended>=?",
            (start.astimezone(timezone.utc).isoformat(timespec="seconds"),),
        )]
        loot = []
        for seen, kind, payload in db.execute(
            "SELECT when_seen,kind,data FROM loot WHERE substr(when_seen,1,10)>=? AND kind IN "
            "('获得','材料净增','进包')",
            (coarse_date,),
        ):
            row = json.loads(payload)
            if not row.get("baseline"):
                loot.append({**row, "kind": kind, "when": row.get("minute") or seen})
        return runs, loot


def _public_loot(game, row, when):
    name = _label(row.get("name"), "名称待核")
    count = _quantity(row.get("count"), 1)
    quality = _label(row.get("quality"), "品质待核")
    unit = row.get("unit")
    checked = name not in UNKNOWN and count is not None and row.get("verified") is True
    return dict(game=game, name=name, quality=quality, count=count, unit=unit if isinstance(unit, str) and unit in UNITS else "件",
                verified=checked, at=when.isoformat(timespec="seconds"))


def _event(game, kind, when, row):
    detail = EVENT_DETAILS[kind]
    if kind in ("通关", "战败"):
        mode = row.get("mode")
        default = MAP.get(mode) if isinstance(mode, str) else None
        level = _level(game, row.get("level") or row.get("map") or default)
        if level:
            detail = level
    return dict(game=game, kind=kind, detail=detail, at=when.isoformat(timespec="seconds"))


class _Reader:
    def __init__(self, directory):
        self.directory = directory
        self.folder = directory / "v2"
        self.board = BoardData(directory)
        self.lock = Lock()
        self.cached = None
        self.refreshed = 0.0

    def history(self, now):
        with self.lock:
            if (self.cached is None or self.cached[0] != now.date()
                    or time.monotonic() - self.refreshed >= 4):
                self.cached = now.date(), self._history(now)
                self.refreshed = time.monotonic()
            return deepcopy(self.cached[1])

    def _history(self, now):
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        first = datetime.fromtimestamp(current_hour.timestamp() - 23 * 3600).astimezone()
        today = datetime.combine(now.date(), datetime.min.time()).astimezone()
        start = min(first, today, key=datetime.timestamp)
        coarse_date = (start.astimezone(timezone.utc) - timedelta(days=1)).date().isoformat()

        board = self.board.snapshot()
        desk_known = self.directory.joinpath("ledger.sqlite3").is_file() and "灰 4 账本暂时无法读取" not in board["warnings"]
        observer_known = self.directory.joinpath("observer/events.jsonl").is_file() and "观测或出售日志暂时无法读取" not in board["warnings"]
        try:
            journal = _events(self.folder, coarse_date)
            review = automation.read(self.folder / "harvest-review.json")
            tbh_loot = [row for row, _ in _tbh_rows(journal, review)]
        except RECEIPT_ERRORS:
            tbh_loot, journal = None, None
        try:
            throne_runs, throne_receipts = _throne(self.folder, start, coarse_date)
        except RECEIPT_ERRORS:
            throne_runs, throne_receipts = None, None

        tbh_clears = [row for row in board["tbh"] if row["kind"] == "通关" and not row.get("snapshot")]
        if not observer_known and journal is not None:
            tbh_clears = [row for _, row in journal if row.get("game") == "tbh" and row.get("kind") == "通关"]
        tbh_wins = tbh_clears if observer_known or tbh_clears else None

        runs = {
            "deskrawl": [dict(row, kind=row["result"]) for row in board["runs"] if row.get("result") in ("通关", "战败")] if desk_known else None,
            "tbh": tbh_wins,
            "throne": throne_runs,
        }
        receipts = {
            "deskrawl": [row_for(row, "deskrawl", row["when"], row.get("mode"), row["batch"], 0, "进包")
                         for row in board["items"] if self._in_window(row.get("when"), start, now)] if desk_known else None,
            "tbh": tbh_loot,
            "throne": [row for row in throne_receipts if row["kind"] != "进包"] if throne_receipts is not None else None,
        }
        collections = {
            "deskrawl": board["pickups"] if desk_known else None,
            "tbh": self._tbh_collections(journal),
            "throne": [row for row in throne_receipts if row["kind"] == "进包"] if throne_receipts is not None else None,
        }

        metrics, timeline, latest_loot = {}, [], []
        first_second = first.timestamp()
        trend = [
            dict(at=datetime.fromtimestamp(first_second + i * 3600).astimezone().isoformat(timespec="seconds"), games={})
            for i in range(24)
        ]
        prices = Prices(self.directory, online=False)
        quotes = {}
        for game in GAMES:
            game_runs = runs[game]
            game_loot = receipts[game]
            pickups = collections[game]
            stats = dict(wins=0 if game_runs is not None else None, pickups=0 if pickups is not None else None,
                         items=0 if game_loot is not None else None, pending=0 if game_loot is not None else None,
                         gold=None, goldKnownRuns=0 if game_runs is not None else None)
            for point in trend:
                point["games"][game] = dict(wins=stats["wins"], items=stats["items"])
            if game == "throne":
                stats.update(collectedItems=stats["pickups"], collectionPending=stats["pickups"])
                for point in trend:
                    point["games"][game]["collectedItems"] = stats["collectedItems"]
            else:
                stats.update(marketValueFen=None, marketPricedItems=0 if game_loot is not None else None)

            for row, when in self._dated(game_runs, start, now):
                kind = row["kind"]
                point = self._bucket(trend, game, first_second, when)
                timeline.append(_event(game, kind, when, row))
                if kind != "通关":
                    continue
                if point is not None:
                    point["wins"] += 1
                if when.date() == now.date():
                    stats["wins"] += 1
                    if (gold := _quantity(row.get("gold"))) is not None:
                        stats["gold"] = (stats["gold"] or 0) + gold
                        stats["goldKnownRuns"] += 1

            for row, when in self._dated(pickups, start, now):
                today_row = when.date() == now.date()
                if today_row:
                    stats["pickups"] += 1
                if game == "throne":
                    if row.get("verified") is True and (count := _quantity(row.get("count"), 1)) is not None:
                        if today_row:
                            stats["collectedItems"] += count
                        if (point := self._bucket(trend, game, first_second, when)) is not None:
                            point["collectedItems"] += count
                    elif today_row:
                        stats["collectionPending"] += 1

            for row, when in self._dated(game_loot, start, now):
                if row.get("excluded_from_stats"):
                    continue
                public = _public_loot(game, row, when)
                latest_loot.append(public)
                today_row = when.date() == now.date()
                if not public["verified"]:
                    if today_row:
                        stats["pending"] += 1
                    continue
                count = public["count"]
                if (point := self._bucket(trend, game, first_second, when)) is not None:
                    point["items"] += count
                if today_row:
                    stats["items"] += count
                    if game != "throne":
                        target = target_for(row)
                        if target not in quotes:
                            quotes[target] = prices.display(target)
                        price = quotes[target]
                        if price["state"] == "priced" and (fen := _quantity(price["price_fen"], 1)) is not None:
                            stats["marketPricedItems"] += count
                            stats["marketValueFen"] = (stats["marketValueFen"] or 0) + count * fen
            metrics[game] = stats

        seen = set()
        for identity, row in journal or ():
            game, kind = row.get("game"), row.get("kind")
            if game not in GAMES or kind not in EVENT_DETAILS or kind in ("通关", "战败"):
                continue
            if kind == "拾取检查" and "before" in row:
                # The scheduler also records this worker-level empty receipt.
                continue
            key = (game, kind, row.get("loot_key") or identity)
            if key not in seen and (when := self._in_window(row.get("when"), start, now)):
                seen.add(key)
                timeline.append(_event(game, kind, when, row))

        return dict(metrics=metrics, loot=sorted(latest_loot, key=lambda r: _epoch(r["at"]), reverse=True)[:60],
                    events=sorted(timeline, key=lambda r: _epoch(r["at"]), reverse=True)[:60], trend=trend)

    @staticmethod
    def _in_window(value, start, end):
        when = _time(value)
        return when if when is not None and start.timestamp() <= when.timestamp() <= end.timestamp() else None

    @classmethod
    def _dated(cls, rows, start, end):
        for row in rows or ():
            if when := cls._in_window(row.get("when"), start, end):
                yield row, when

    @staticmethod
    def _bucket(trend, game, first_second, when):
        index = int((when.timestamp() - first_second) // 3600)
        return trend[index]["games"][game] if 0 <= index < len(trend) else None

    @staticmethod
    def _tbh_collections(journal):
        if journal is None:
            return None
        seen = set()
        result = []
        for identity, row in journal:
            key = row.get("loot_key") or row.get("evidence") or identity
            if row.get("game") == "tbh" and row.get("kind") == "开箱" and key not in seen:
                seen.add(key)
                result.append(row)
        return result


@lru_cache(maxsize=4)
def _reader(directory):
    return _Reader(directory)


def snapshot(directory: Path) -> dict:
    """Return live state and bounded, locally verified game accounting."""
    directory = Path(directory).resolve()
    current = state(directory)
    history = _reader(directory).history(datetime.now().astimezone())
    for game in current["games"]:
        game.update(history["metrics"][game["id"]])
    return dict(**current, loot=history["loot"], events=history["events"], trend=history["trend"])
