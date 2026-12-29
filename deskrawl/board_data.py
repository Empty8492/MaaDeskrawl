"""Read-only data for the local game dashboard. All event times retain their year and zone."""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict
from datetime import datetime
import json
from math import isfinite
from pathlib import Path
import sqlite3
from threading import RLock

from . import dashboard as old
from .ledger import _items_text, _report


def _pick(data, keys):
    return {key: _json_value(data[key]) for key in keys.split() if key in data}


def _json_value(value):
    if isinstance(value, dict):
        return {key: _json_value(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(child) for child in value]
    if type(value) is float and not isfinite(value):
        return None
    return value


def _time(value):
    parsed = old._timestamp(value)
    return parsed.isoformat() if parsed is not None else None


def _safe_number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def _signature(path):
    try:
        info = path.stat()
        return info.st_ino, info.st_size, info.st_mtime_ns
    except FileNotFoundError:
        return None


class _Journal:
    """Retain complete JSONL rows and retry an incomplete last line on the next append."""

    def __init__(self, path):
        self.path = path
        self.stamp = None
        self.offset = 0
        self.tail = b""
        self.rows = []

    def read(self):
        stamp = _signature(self.path)
        if stamp == self.stamp:
            return self.rows
        if stamp is None:
            self.__init__(self.path)
            return self.rows
        with self.path.open("rb") as file:
            append = self.stamp and stamp[0] == self.stamp[0] and stamp[1] > self.stamp[1]
            if append:
                file.seek(self.offset - len(self.tail))
                append = file.read(len(self.tail)) == self.tail
            rows = self.rows.copy() if append else []
            file.seek(self.offset if append else 0)
            offset = file.tell()
            for line in file:
                if not line.endswith(b"\n"):
                    break
                offset = file.tell()
                try:
                    row = json.loads(line.decode("utf-8-sig"))
                except (ValueError, UnicodeError):
                    continue
                if isinstance(row, dict) and _time(row.get("when")):
                    rows.append(row)
            file.seek(max(0, offset - 64))
            self.tail = file.read(offset - file.tell())
        self.stamp, self.offset, self.rows = stamp, offset, rows
        return rows


def _sale(row):
    if row.get("kind") == "原生出售":
        if row.get("game") != "Deskrawl":
            return None
    elif row.get("kind") not in old.SHOP_SALE_KINDS:
        return None
    name = row.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    slots = old._bulk_sale_slots(row) if row["kind"] == "商店批量出售" else ()
    count = (len(slots) or None) if row["kind"] == "商店批量出售" else 1
    return {
        **_pick(row, "mode map"),
        "when": _time(row["when"]), "kind": row["kind"], "name": name,
        "quality": row.get("quality"), "count": count, "gold": old._known_count(row.get("gold")),
        "slot": "、".join(str(index + 1) for index in slots) if slots else old._visible(row.get("slot")),
        "trip": row.get("trip"), "key": row.get("key"),
    }


def _observations(rows):
    events = []
    for row in reversed(rows):
        if row.get("game") != "TaskBarHero" or not isinstance(row.get("detail"), str) or not isinstance(row.get("kind"), str):
            continue
        event = _pick(row, "when kind detail duration level loot snapshot session")
        event["when"] = _time(row["when"])
        if "duration" in event:
            event["duration"] = _safe_number(event["duration"])
        if event["kind"].endswith("获得") and old._tbh_loot(event.get("loot") or event["detail"]) == "名称待核":
            event.update(loot="名称待核", detail="名称待核")
        events.append(event)
    return events


def _heartbeat(raw, now, stopped, observer=False):
    fields = ("started_at updated_at phase frames seconds samples focus_switches direct_switches foreground"
              if observer else "started_at updated_at phase detail map bag_used capacity trips passive stage")
    result = _pick(raw, fields)
    age = old._observation_age(raw, now)
    result["stale"] = age is None or age > 30
    phase = raw.get("phase", "")
    ended = any(word in str(phase) for word in ("停止", "退出", "结束"))
    has_pid = type(raw.get("pid")) is int and raw["pid"] > 0
    result["active"] = bool(has_pid and not stopped and not ended and not result["stale"])
    if observer:
        for key in ("deskrawl", "tbh"):
            source = old._game_status(raw, key)
            game = _pick(source, "phase level bag loot frames clears obtained visible_sales sale_gold updated_at detail chests")
            game_age = old._observation_age(source, now)
            game["stale"] = not result["active"] or game_age is None or game_age > 30
            if key == "tbh" and old._tbh_loot(game.get("loot")) == "名称待核":
                game["detail"] = str(game.get("detail", "")).replace(game["loot"], "名称待核")
                game["loot"] = "名称待核"
            result[key] = game
    return result


def _empty_ledger():
    return {"items": [], "runs": [], "trips": [], "pickups": [], "stats": {
        **asdict(old.PickupStats()), "completed_trips": 0,
    }}


def _attach_equipment_cards(db, batches):
    """Use later confirmed store/sale cards without rewriting the original receipt."""
    from .desk_harvest import _GRADE, PARTS
    lookup={k:rows for k,_,rows,_ in batches}
    for kind,body in db.execute("SELECT kind,data FROM events WHERE kind IN ('store','merchant_sale')"):
        evt=json.loads(body)
        key=evt.get("source_key")
        pos=evt.get("source_slot") if kind=="store" else evt.get("slot")
        match=_GRADE.fullmatch(evt.get("quality") or "")
        if (not match or match[2] not in PARTS | {"仆从装备"}
                or key not in lookup or type(pos) is not int or not 1<=pos<=60):
            continue
        if kind=="store" and (not evt.get("destination") or evt.get("increase")!=1):
            continue
        candidates=[r for r in lookup[key] if r.get("name")==evt.get("name") and r.get("count")==1
                    and r.get("slot") in (None,pos) and not r.get("stacked")]
        if len(candidates)!=1:
            continue
        row=candidates[0]
        if kind=="merchant_sale" and row.get("disposition")!="商店售出":
            continue
        if row.get("quality_verified") or row.get("quality") not in (
                "白色","蓝色","黄色","橙色","紫色","红色","品质待核","待核",None):
            continue
        row.update(color=row.get("color") or row.get("quality"),quality=match[1],
                   kind="装备",slot=pos,quality_verified=True,verified=True,
                   recognition="同一批次的"+("入库" if kind=="store" else "商店")+"物品卡")


def _read_ledger(directory):
    path = directory / "ledger.sqlite3"
    if not path.is_file():
        return _empty_ledger()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
        db.execute("PRAGMA query_only = ON")
        db.execute("BEGIN")
        trip_rows = db.execute("SELECT id, trip_key, completed_at, summary, report FROM trips ORDER BY id DESC").fetchall()
        corrections = old.reviewed_names(directory)
        origins = {}
        for ref, payload in db.execute("SELECT event_key, data FROM events WHERE kind='pickup'"):
            item_event=json.loads(payload)
            if isinstance(item_event,dict):
                origins[ref]=_pick(item_event, "map mode source")
        batches, fixed = [], set()
        for key, when, payload, trip in db.execute(
                "SELECT batch_key, created_at, items, trip_id FROM loot_batches ORDER BY id DESC"):
            items = json.loads(payload)
            for item in items:
                corrected = corrections.get((key, item.get("name")))
                if corrected:
                    item["name"] = corrected
                    fixed.add(key)
            batches.append((key, _time(when), items, trip))
        fixed.update(old._apply_item_dispositions(db, batches))
        _attach_equipment_cards(db, batches)
        partials, partial_keys = old._warehouse_full_reports(db, directory, {row[1] for row in trip_rows}, batches)
        runs = []
        for row_id, when, payload in db.execute("SELECT id, created_at, data FROM events WHERE kind='run' ORDER BY id DESC"):
            data = json.loads(payload)
            run = {key: None if data.get(key) == old.MISSING else _json_value(data.get(key))
                   for key in ("map", "result", "wave", "duration", "exp", "gold", "loot", "tier", "mode", "cumulative")}
            run.update(id=row_id, when=_time(when), duration=_safe_number(data.get("duration")))
            runs.append(run)

    trips, verified = [], set()
    changed_trips = {trip for key, _, _, trip in batches if key in fixed}
    for trip, key, when, payload, report in trip_rows:
        summary = json.loads(payload)
        if old._trip_storage_verified(summary):
            verified.add(trip)
        if trip in changed_trips:
            item_list = [item for _, _, items, number in reversed(batches) if number == trip for item in items]
            report = _report(trip, summary, item_list) + " · 含画面校对，原始推送保留"
        trips.append({
            "id": trip, "key": key, "when": _time(when), "report": report, "partial": False,
            "map": summary.get("map"), "duration": _safe_number(summary.get("duration")),
            "stored_slots": summary.get("stored_slots"), "stored_items": summary.get("stored_items"),
            "trial": bool(summary.get("trial")),
        })
    for when, report in partials:
        trips.append({"id": None, "key": "handoff-" + when, "when": _time(when), "report": report, "partial": True,
                      "map": None, "stored_slots": None, "stored_items": None, "duration": None, "trial": False})
    trips.sort(key=lambda row: row["when"] or "", reverse=True)

    item_objects, items, pickups = [], [], []
    for key, when, batch, trip in batches:
        origin = origins.get(key,{})
        pickups.append({**origin,"key": key, "when": when, "trip_id": trip,
                        "detail": _items_text(batch) + (" · 名称已按画面复核" if key in fixed else "")})
        for index, raw in enumerate(batch):
            item = old._item_record(when, raw, trip, trip in verified, key.rsplit("-", 3)[0] in partial_keys)
            item_objects.append(item)
            items.append({**origin, **asdict(item), "id": f"{key}.{index}", "batch": key,
                          **_pick(raw,"kind slot stacked verified quality_verified evidence recognition bound marketable"),
                          "quality": raw.get("quality"), "status": item.status,
                          "trip_label": item.trip_label, "quantity_label": item.quantity_label})
    stats = asdict(old._pickup_stats(tuple(item_objects), len(batches), runs))
    stats["completed_trips"] = len(trip_rows)
    return _json_value({"items": items, "pickups": pickups, "runs": runs, "trips": trips, "stats": stats})


class BoardData:
    """A per-view, thread-safe data adapter. The display cache never writes local game state."""

    def __init__(self, data_dir: Path):
        self.directory = Path(data_dir)
        self._lock = RLock()
        self._ledger_stamp = None
        self._history = _empty_ledger()
        self._observed = _Journal(self.directory / "observer" / "events.jsonl")
        self._shop = _Journal(self.directory / "sale" / "transactions.jsonl")
        self._log_stamp = None
        self._tbh = []
        self._sales = []

    def snapshot(self):
        with self._lock:
            return self._snapshot()

    def _snapshot(self):
        directory = self.directory
        now = datetime.now().astimezone()
        warnings = []
        flags = {
            "paused": (directory / "PAUSE").is_file(), "stop": (directory / "STOP").is_file(),
            "observer_stop": (directory / "observer" / "STOP").is_file(),
            "auto_return": (directory / "observer" / "return-after-chest").is_file(),
        }
        raw = []
        for path, label in ((directory / "status.json", "灰 4 状态"), (directory / "observer" / "status.json", "观测状态"),
                            (directory / "sale" / "preview.json", "出售预览")):
            value = old._read_object(path)
            if value is None and path.exists():
                warnings.append(label + "暂时无法读取")
            raw.append(value or {})
        status = _heartbeat(raw[0], now, flags["stop"])
        observer = _heartbeat(raw[1], now, flags["observer_stop"], True)
        preview = raw[2]
        preview = _pick(preview, "updated_at phase trip detail blocker_count items")
        if not isinstance(preview.get("items"), list):
            preview["items"] = []
        else:
            preview["items"] = [_pick(item, "page slot name quality decision reason blocker price inside")
                                for item in preview["items"] if isinstance(item, dict)]
        try:
            db_path = directory / "ledger.sqlite3"
            session = old._read_object(directory / "session.json") or {}
            # A full-warehouse report may acquire a final balance without a new database event.
            handoff = (session.get("id"), session.get("after")) if session.get("stage") == "native" else None
            signature = (_signature(db_path), _signature(db_path.with_suffix(".sqlite3-wal")), handoff,
                         tuple((p.name, _signature(p)) for p in sorted((directory / "review").glob("*.csv"))))
            if self._ledger_stamp != signature:
                self._history = _read_ledger(directory)
                self._ledger_stamp = signature
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
            warnings.append("灰 4 账本暂时无法读取")
        try:
            observed, shop = self._observed.read(), self._shop.read()
            log_stamp = self._observed.stamp, self._shop.stamp
            if self._log_stamp != log_stamp:
                self._tbh = _observations(observed)
                sales = [_sale(row) for row in observed if row.get("kind") == "原生出售"]
                sales.extend(_sale(row) for row in shop if row.get("kind") in old.SHOP_SALE_KINDS)
                self._sales = sorted((sale for sale in sales if sale), key=lambda sale: sale["when"], reverse=True)
                self._log_stamp = log_stamp
        except (OSError, ValueError, TypeError):
            warnings.append("观测或出售日志暂时无法读取")
        stats = {**self._history["stats"]}
        for label, native in (("shop_gold", False), ("native_gold", True)):
            gold = [sale["gold"] for sale in self._sales if (sale["kind"] == "原生出售") == native and sale["gold"] is not None]
            stats[label] = sum(gold) if gold else None
        return {**self._history, "stats": stats, "flags": flags, "status": status, "observer": observer,
                "tbh": self._tbh, "sales": self._sales, "preview": preview, "warnings": warnings}
