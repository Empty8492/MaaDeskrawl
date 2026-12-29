"""Local viewer for Deskrawl activity and read-only game observations."""

from __future__ import annotations

from contextlib import closing
import csv
from dataclasses import dataclass
from datetime import datetime
import json
from math import isfinite
from pathlib import Path
import sqlite3
from statistics import fmean
import tkinter as tk
from tkinter import ttk
from unicodedata import normalize

from .ledger import _items_text, _report


DATA_DIR = Path(__file__).resolve().parents[1] / "runtime"
MISSING = "—"
BACKGROUND = "#111720"
PANEL = "#18212d"
LINE = "#2b3748"
TEXT = "#e8eef6"
SECONDARY = "#a7b6c9"
ACCENT = "#8fddc1"
TBH_ACCENT = "#91bcff"
FONT = "Microsoft YaHei UI"
VISIBLE_COLORS = frozenset(("白色", "红色", "橙色", "黄色", "绿色", "蓝色", "紫色"))
GAME_NAMES = {"Deskrawl": "桌面破坏神", "TaskBarHero": "TBH", "其他": "其他窗口"}
SALE_DECISIONS = ("可出售", "暂缓入库", "待核", "保留", "已出售")
SALE_FILTERS = ("全部", "入库阻挡", *SALE_DECISIONS)
SHOP_SALE_KINDS = ("商店出售", "商店批量出售")


@dataclass(frozen=True)
class ItemRecord:
    when: str
    name: str | None
    color: str | None
    count: int | None
    occupied_slots: int | None
    trip_id: int | None
    trip_stored: bool
    warehouse_full: bool = False
    disposition: str | None = None

    @property
    def trip_label(self) -> str:
        if self.trip_id is not None:
            return f"第 {self.trip_id} 趟"
        return "仓满收尾" if self.warehouse_full else "待归趟"

    @property
    def quantity_label(self) -> str:
        if self.occupied_slots is not None:
            return f"数量未知（新增 {self.occupied_slots} 格）"
        return "数量未知" if self.count is None else str(self.count)

    @property
    def status(self) -> str:
        if self.disposition:
            return self.disposition
        if self.name is None or self.count is None:
            return "待核"
        return "本趟完成收存" if self.trip_stored else "已进包"


@dataclass(frozen=True)
class NamedTotal:
    name: str
    known_count: int | None
    unknown_records: int


@dataclass(frozen=True)
class PickupStats:
    batches: int = 0
    candidates: int = 0
    known_count: int | None = None
    unnamed_records: int = 0
    unknown_quantities: int = 0
    occupied_slots: int = 0
    named_totals: tuple[NamedTotal, ...] = ()
    runs: int = 0
    clears: int = 0
    timed_clears: int = 0
    average: float | None = None
    fastest: float | None = None


@dataclass(frozen=True)
class History:
    pickups: tuple[tuple[str, str], ...] = ()
    runs: tuple[tuple[str, ...], ...] = ()
    trips: tuple[tuple[str, str], ...] = ()
    count: int | None = None
    stamp: tuple = ()
    items: tuple[ItemRecord, ...] = ()
    stats: PickupStats = PickupStats()


@dataclass(frozen=True)
class ObservationEvent:
    when: str
    kind: str
    detail: str


@dataclass(frozen=True)
class SaleTransaction:
    when: str
    kind: str
    name: str
    quality: str
    gold: int | None
    slot: str
    trip: str
    count: int | None = 1


def read_status(data_dir: Path) -> dict | None:
    return _read_object(data_dir / "status.json")


def _read_object(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_recent_jsonl(path: Path):
    """Yield the most recent complete records within the last 64 KiB."""
    with path.open("rb") as log:
        end = log.seek(0, 2)
        start = max(0, end - 64 * 1024)
        if start:
            log.seek(start - 1)
            if log.read(1) != b"\n":
                log.readline(end - start)
        else:
            log.seek(0)
        lines = log.read(max(0, end - log.tell())).splitlines()
    for line in reversed(lines):
        try:
            event = json.loads(line.decode("utf-8-sig"))
        except (UnicodeError, ValueError):
            continue
        if isinstance(event, dict):
            yield event


def _tbh_loot(value: object) -> str:
    if isinstance(value, str) and any(mark in value for mark in "!！�□"):
        return "名称待核"
    return _visible(value)


def read_observer_events(path: Path, game: str) -> tuple[ObservationEvent, ...]:
    events = []
    for event in _read_recent_jsonl(path):
        if event.get("game") != game:
            continue
        if all(isinstance(event.get(key), str) and event[key] for key in ("when", "kind", "detail")):
            detail = event["detail"]
            if game == "TaskBarHero" and event["kind"].endswith("获得"):
                name = event.get("loot") or detail
                if _tbh_loot(name) == "名称待核":
                    detail = "名称待核"
            events.append(ObservationEvent(event["when"], event["kind"], detail))
            if len(events) == 80:
                break
    return tuple(events)


def read_sale_transactions(observer_log: Path, shop_log: Path) -> tuple[SaleTransaction, ...]:
    transactions = []
    for path, kinds in ((observer_log, ("原生出售",)), (shop_log, SHOP_SALE_KINDS)):
        try:
            matched = 0
            for event in _read_recent_jsonl(path):
                kind = event.get("kind")
                if kind not in kinds or _timestamp(event.get("when")) is None:
                    continue
                if kind == "原生出售" and event.get("game") != "Deskrawl":
                    continue
                name = event.get("name")
                if not isinstance(name, str) or not name.strip():
                    continue
                count, slot_label = 1, _visible(event.get("slot"))
                if kind == "商店批量出售":
                    cleared = _bulk_sale_slots(event)
                    count = len(cleared) if cleared else None
                    slot_label = "、".join(str(slot + 1) for slot in cleared) if cleared else MISSING
                transactions.append(SaleTransaction(
                    event["when"], kind, name.strip(), _visible(event.get("quality")),
                    _known_count(event.get("gold")), slot_label, _visible(event.get("trip")), count,
                ))
                matched += 1
                if matched == 80:
                    break
        except FileNotFoundError:
            continue
    transactions.sort(key=lambda transaction: _timestamp(transaction.when), reverse=True)
    return tuple(transactions)


def request_stop(data_dir: Path) -> None:
    try:
        with (data_dir / "STOP").open("x"):
            pass
    except FileExistsError:
        pass


def _visible(value: object) -> str:
    return MISSING if value is None or value == "" else str(value)


def _timestamp(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
        except (ValueError, OSError, OverflowError):
            pass
    return None


def _local_time(value: object) -> str:
    timestamp = _timestamp(value)
    return timestamp.strftime("%m-%d %H:%M:%S") if timestamp is not None else _visible(value)


def _observation_age(status: dict, now: datetime) -> float | None:
    timestamp = _timestamp(status.get("updated_at"))
    return max(0, (now - timestamp).total_seconds()) if timestamp else None


def _game_status(status: dict, name: str) -> dict:
    game = status.get(name)
    return game if isinstance(game, dict) else {}


def _file_stamp(path: Path) -> tuple | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns


def _run_row(when: str, data: dict) -> tuple[str, ...]:
    duration = data.get("duration")
    return (
        _local_time(when),
        _visible(data.get("map")),
        _visible(data.get("result")),
        _visible(data.get("wave")),
        f"{duration} 秒" if type(duration) in (int, float) else _visible(duration),
        _visible(data.get("exp")),
        _visible(data.get("gold")),
        _visible(data.get("loot")),
    )


def _known_count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _trip_storage_verified(summary: dict) -> bool:
    if summary.get("returned") is not True or summary.get("reentered") is not True:
        return False
    if (_known_count(summary.get("stored_items")) or 0) > 0:
        return True
    receipts = summary.get("receipts") or summary.get("batches")
    if not isinstance(receipts, list):
        return False
    for receipt in receipts:
        if isinstance(receipt, dict):
            freed = _known_count(receipt.get("freed")) or 0
            increase = _known_count(receipt.get("increase")) or 0
            if freed > 0 and increase > 0:
                return True
    return False


def _item_record(when: str, item: dict, trip_id: int | None, trip_stored: bool, warehouse_full=False) -> ItemRecord:
    name = item.get("name")
    name = name.strip() if isinstance(name, str) else None
    name = None if not name or name == "名称待核" else name
    quality = item.get("quality")
    color = item.get("color") or quality
    color = color if isinstance(color, str) and color in VISIBLE_COLORS else None
    count = _known_count(item.get("count"))
    disposition = item.get("disposition")
    if quality == "新增占格":
        return ItemRecord(when, name, color, None, count, trip_id, trip_stored, warehouse_full, disposition)
    return ItemRecord(when, name, color, count, None, trip_id, trip_stored, warehouse_full, disposition)


def filter_items(items: tuple[ItemRecord, ...], search: str) -> tuple[ItemRecord, ...]:
    query = normalize("NFKC", search).casefold().strip()
    if not query:
        return items
    matches = []
    for item in items:
        label = item.name or "名称待核"
        if item.count is None:
            label += " 数量未知"
        if query in normalize("NFKC", label).casefold() or query in (item.color, item.trip_label, item.status):
            matches.append(item)
    return tuple(matches)


def _pickup_stats(items: tuple[ItemRecord, ...], batch_count: int, runs: list[dict]) -> PickupStats:
    totals: dict[str, NamedTotal] = {}
    known_count = None
    for item in items:
        if item.count is not None:
            known_count = (known_count or 0) + item.count
        if item.name is not None:
            subtotal = totals.get(item.name, NamedTotal(item.name, None, 0))
            if item.count is None:
                subtotal = NamedTotal(item.name, subtotal.known_count, subtotal.unknown_records + 1)
            else:
                subtotal = NamedTotal(
                    item.name, (subtotal.known_count or 0) + item.count, subtotal.unknown_records,
                )
            totals[item.name] = subtotal

    cleared = [run for run in runs if run.get("result") == "通关"]
    durations = [run.get("duration") for run in cleared]
    valid_times = [
        seconds for seconds in durations
        if type(seconds) in (int, float) and seconds > 0 and isfinite(seconds)
    ]
    return PickupStats(
        batches=batch_count,
        candidates=len(items),
        known_count=known_count,
        unnamed_records=sum(item.name is None for item in items),
        unknown_quantities=sum(item.count is None for item in items),
        occupied_slots=sum(item.occupied_slots or 0 for item in items),
        named_totals=tuple(sorted(totals.values(), key=lambda row: (-(row.known_count or 0), row.name))),
        runs=len(runs),
        clears=len(cleared),
        timed_clears=len(valid_times),
        average=fmean(valid_times) if valid_times else None,
        fastest=min(valid_times) if valid_times else None,
    )


def reviewed_names(data_dir: Path):
    """Display-only corrections. Do not overwrite the time-stamped original OCR."""
    corrections = {}
    for index in (data_dir / 'review').glob('*.csv'):
        with index.open(encoding='utf-8-sig', newline='') as file:
            for entry in csv.DictReader(file):
                if entry.get('校对状态') != '校对':
                    continue
                key=(entry.get('批号'),entry.get('首次入账原文'))
                if all(key) and entry.get('画面复核'):
                    corrections[key]=entry['画面复核']
    return corrections


def _warehouse_full_reports(db, data_dir: Path, completed_keys: set[str], batches):
    handoffs = {}
    for when, raw in db.execute("SELECT created_at, data FROM events WHERE kind = 'stage' ORDER BY id DESC"):
        event = json.loads(raw)
        key = event.get("trip")
        if event.get("stage") == "native" and isinstance(key, str) and key not in completed_keys:
            handoffs.setdefault(key, when)
    if not handoffs:
        return [], set()

    receipts = {key: [] for key in handoffs}
    for event_key, raw in db.execute("SELECT event_key, data FROM events WHERE kind = 'store' ORDER BY id"):
        if event_key:
            key = event_key.rpartition("store-")[0]
            if key in receipts:
                receipts[key].append(json.loads(raw))

    session = _read_object(data_dir / "session.json") or {}
    reports = []
    for key, when in handoffs.items():
        stores = receipts[key]
        bag = _known_count(stores[-1].get("after", {}).get("bag")) if stores else None
        if session.get("id") == key and session.get("stage") == "native":
            snapshot = _known_count(session.get("after"))
            if snapshot is not None:
                bag = snapshot
        net = sum(
            store["pages_after"][page] - store["pages_before"][page]
            for store in stores
            for page in store.get("pages_before", {}).keys() & store.get("pages_after", {}).keys()
        )
        picks = [item for batch_key, _, items, trip_id in reversed(batches)
                 if trip_id is None and batch_key.startswith(key + "-") for item in items]
        bag_label = f"{bag}/60 格" if bag is not None else "待核"
        reports.append((when, (
            "仓满 · 本趟未完成收存 · 已回灰 4 原生续战\n"
            f"交接前最后确认的背包占用 {bag_label} · 核对仓页净增 {net} 格\n"
            f"本趟进包记录（含可能仍在背包的物品） · {_items_text(picks)}"
        )))
    return reports, set(handoffs)


def _inventory_slot(value: object, *, one_based: bool = False) -> int | None:
    if type(value) is not int:
        return None
    slot = value - int(one_based)
    return slot if 0 <= slot < 60 else None


def _bulk_sale_slots(event: dict) -> tuple[int, ...]:
    values = event.get("slots")
    count = _known_count(event.get("count"))
    if not isinstance(values, list) or not count or len(values) != count:
        return ()
    slots = [_inventory_slot(value, one_based=True) for value in values]
    if None in slots or len(set(slots)) != count:
        return ()
    return tuple(sorted(slots))


def _mark_bulk_sale(event: dict, live: dict[int, str | None], active: dict[str, set[int]], items_by_key):
    cleared = _bulk_sale_slots(event)
    sources = event.get("source_keys")
    if not cleared or not _known_count(event.get("gold")):
        return
    groups: dict[str, set[int]] = {}
    if isinstance(sources, dict):
        for slot in cleared:
            source = sources.get(str(slot + 1))
            if isinstance(source, str) and source in active and slot in active[source] and live.get(slot) == source:
                groups.setdefault(source, set()).add(slot)
    for key, sold_slots in groups.items():
        items = items_by_key[key]
        remaining = [item for item in items if not item.get("disposition")]
        live_in_batch = {slot for slot in active[key] if live.get(slot) == key}
        explicit = [item.get("slot") for item in remaining if item.get("slot") is not None]
        claimed_slots = {_inventory_slot(value, one_based=True) for value in explicit}
        complete_batch = (
            sold_slots == live_in_batch
            and len(remaining) == len(sold_slots)
            and all(item.get("count") == 1 for item in remaining)
            and len(claimed_slots & sold_slots) == len(explicit)
        )
        if complete_batch:
            for item in remaining:
                item["disposition"] = "商店售出"
            continue
        for slot in sold_slots:
            exact = [item for item in items if _inventory_slot(item.get("slot"), one_based=True) == slot]
            if len(exact) == 1 and exact[0].get("count") == 1 and not exact[0].get("disposition"):
                exact[0]["disposition"] = "商店售出"
    for slot in cleared:
        live[slot] = None


def _disposed_item(items: list[dict], slots: set[int], slot: int | None, name: str, sale: bool):
    """Find a single matching row without assuming OCR banners align with grid order."""
    available = [item for item in items if not item.get("disposition") and item.get("count") == 1]
    exact_slot = [item for item in items if slot is not None and _inventory_slot(
        item.get("slot"), one_based=True) == slot]
    if exact_slot:
        if len(exact_slot) != 1 or exact_slot[0] not in available:
            return None
        candidates = exact_slot
    else:
        candidates = [item for item in available if slot is None or item.get("slot") is None]

    matches = [item for item in candidates if item.get("name") == name]
    if len(matches) == 1:
        return matches[0]
    unique_slot = exact_slot or len(items) == len(slots) == 1
    if sale and slot is not None and len(candidates) == 1 and unique_slot:
        item = candidates[0]
        if item.get("name") in (None, "", "名称待核"):
            return item
    return None


def _apply_item_dispositions(db, batches) -> set[str]:
    """Link confirmed operations to their original pickup rows in chronological order."""
    items_by_key = {key: items for key, _, items, _ in batches}
    live_slots: dict[str, dict[int, str | None]] = {}
    active_batches: dict[str, dict[str, set[int]]] = {}
    corrected = set()
    for kind, key, raw in db.execute("""
        SELECT kind, event_key, data FROM events
        WHERE kind IN ('pickup', 'merchant_sale', 'merchant_bulk', 'store') ORDER BY id
    """):
        event = json.loads(raw)
        trip = event.get("trip")
        if kind == "store":
            if not trip and key:
                trip = key.rpartition("store-")[0]
            live_slots.pop(trip, None)
            active_batches.pop(trip, None)
            continue
        if not isinstance(trip, str) or not trip:
            continue
        slots = live_slots.setdefault(trip, {})
        active = active_batches.setdefault(trip, {})
        if kind == "merchant_bulk":
            _mark_bulk_sale(event, slots, active, items_by_key)
            continue
        recorded = event.get("slots")
        added = {_inventory_slot(value) for value in recorded} if isinstance(recorded, list) else set()
        added.discard(None)
        sale = kind == "merchant_sale"
        source_key = event.get("source_key")
        name = event.get("name") if sale else event.get("source")
        slot = _inventory_slot(event.get("slot" if sale else "source_slot"), one_based=True)
        if not sale and slot is None and not source_key and len(added) == 1:
            slot = next(iter(added))
        if isinstance(name, str) and name.strip() and (not sale or _known_count(event.get("gold"))):
            if source_key is None:
                source_key = slots.get(slot)
            valid_source = (isinstance(source_key, str) and source_key in active
                            and (slot not in slots or slots[slot] == source_key))
            if valid_source and (not sale or slot is not None):
                row = _disposed_item(items_by_key[source_key], active[source_key], slot, name.strip(), sale)
                if row is not None:
                    row["disposition"] = "商店售出" if sale else "已开箱"
                    if row.get("name") != name.strip():
                        row["name"] = name.strip()
                        if row.get("quality") == "新增占格":
                            row["quality"] = "品质待核"
                        corrected.add(source_key)
                    if slot is not None:
                        slots[slot] = None
        if kind == "pickup" and key in items_by_key:
            active[key] = added
            slots.update(dict.fromkeys(added, key))
    return corrected


def read_history(data_dir: Path, previous: History | None = None) -> History:
    path = data_dir / "ledger.sqlite3"
    if not path.is_file():
        return History()
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=0.2)) as db:
        db.execute("PRAGMA query_only = ON")
        db.execute("BEGIN")
        stamp = db.execute("""
            SELECT (SELECT MAX(id) FROM loot_batches),
                   (SELECT MAX(id) FROM events WHERE kind = 'run'),
                   (SELECT MAX(id) FROM events
                    WHERE kind IN ('stage', 'store', 'pickup', 'merchant_sale', 'merchant_bulk', 'name_check')),
                   (SELECT MAX(id) FROM trips), (SELECT COUNT(*) FROM trips)
        """).fetchone()
        if previous is not None and previous.stamp == stamp:
            return previous

        trip_rows = db.execute(
            "SELECT id, trip_key, completed_at, summary, report FROM trips ORDER BY id DESC"
        ).fetchall()
        verified = {
            trip_id for trip_id, _, _, summary, _ in trip_rows if _trip_storage_verified(json.loads(summary))
        }
        edits = reviewed_names(data_dir)
        batches, fixed_keys = [], set()
        for key,when,raw,trip_id in db.execute(
            "SELECT batch_key, created_at, items, trip_id FROM loot_batches ORDER BY id DESC"
        ):
            items = json.loads(raw)
            for item in items:
                correction=edits.get((key,item.get("name")))
                if correction:
                    item["name"]=correction
                    fixed_keys.add(key)
            batches.append((key,_local_time(when),items,trip_id))
        fixed_keys.update(_apply_item_dispositions(db, batches))
        changed = {trip_id for key, _, _, trip_id in batches if key in fixed_keys}
        pickups = tuple(
            (when, _items_text(items) + (" · 名称已按画面复核" if key in fixed_keys else ""))
            for key, when, items, _ in batches
        )
        trip_reports = [(when, report if trip_id not in changed else
                         _report(trip_id, json.loads(summary),
                                 [it for _, _, batch, num in reversed(batches) if num == trip_id for it in batch])
                         + " · 含画面校对，原始推送保留")
                        for trip_id, _, when, summary, report in trip_rows]
        handoff_reports, handoffs = _warehouse_full_reports(db, data_dir, {row[1] for row in trip_rows}, batches)
        trip_reports.extend(handoff_reports)
        trip_reports.sort(key=lambda entry: entry[0], reverse=True)
        trips = tuple((_local_time(when), report) for when, report in trip_reports)
        items = tuple(
            _item_record(when, row, trip_id, trip_id in verified, key.rsplit('-', 3)[0] in handoffs)
            for key, when, batch_items, trip_id in batches
            for row in batch_items
        )
        run_data = [
            (when, json.loads(payload))
            for when, payload in db.execute(
                "SELECT created_at, data FROM events WHERE kind = 'run' ORDER BY id DESC"
            )
        ]
    runs = tuple(_run_row(when, data) for when, data in run_data)
    stats = _pickup_stats(items, len(batches), [data for _, data in run_data])
    return History(pickups, runs, trips, stamp[-1], stamp, items, stats)


class Dashboard:
    def __init__(self, root: tk.Tk, data_dir: Path) -> None:
        self.root = root
        self.data_dir = data_dir
        self.history = History()
        self.status: dict = {}
        self.stopped_instance: tuple | None = None
        self.observer_dir = data_dir / "observer"
        self.observation: dict = {}
        self.observer_stop_pending: tuple | None = None
        self.event_stamp = None
        self.sale_preview: dict | None = None
        self.sale_stamp = None
        self.transaction_stamp = (None, None)
        self.transactions: tuple[SaleTransaction, ...] = ()
        root.title("双游戏挂机看板")
        root.geometry("1120x680")
        root.minsize(720, 460)
        root.configure(background=BACKGROUND)
        self._style()

        body = ttk.Frame(root, padding=(18, 14))
        body.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(body)
        top.pack(fill=tk.X)
        ttk.Label(top, text="双游戏挂机看板", style="Title.TLabel").pack(side=tk.LEFT)
        self.foreground = ttk.Label(top, style="Muted.TLabel")
        self.foreground.pack(side=tk.RIGHT)
        ttk.Label(body, text="停止观察只结束双窗采集。灰 4 助手有独立的停止和暂停控制。",
                  style="Muted.TLabel").pack(anchor=tk.W, pady=(2, 0))

        overview = ttk.Frame(body)
        overview.pack(fill=tk.X, pady=(12, 7))
        overview.columnconfigure((0, 1), weight=1, uniform="games")
        grey, self.stop = self._game_card(overview, 0, "桌面破坏神 · 灰 4", "停止灰 4 助手", self._stop)
        tbh, self.stop_observer = self._game_card(overview, 1, "TBH · 塔斯克巴·英雄", "仅停观察", self._stop_observer)
        self.phase = self._card_label(grey, "Phase.TLabel")
        self.metrics = self._card_label(grey)
        self.detail = self._card_label(grey)
        self.tbh_phase = self._card_label(tbh, "TbhPhase.TLabel")
        self.tbh_metrics = self._card_label(tbh)
        self.tbh_detail = self._card_label(tbh)
        self.hint = ttk.Label(body, style="Muted.TLabel")
        self.hint.pack(fill=tk.X, pady=(0, 8))
        self.hint.bind("<Configure>", lambda event: self.hint.configure(wraplength=event.width))

        tabs = ttk.Notebook(body)
        tabs.pack(fill=tk.BOTH, expand=True)
        grey_page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(grey_page, text="灰 4 记录")
        grey_tabs = ttk.Notebook(grey_page)
        grey_tabs.pack(fill=tk.BOTH, expand=True, padx=2, pady=(4, 0))
        self.pickup_page = self._text_page(grey_tabs, "进包通知")
        self.run_page = self._runs_page(grey_tabs)
        self.trip_page = self._text_page(grey_tabs, "趟次汇总")
        self.items_page = self._items_page(grey_tabs)
        self.stats_page = self._stats_page(grey_tabs)
        self.tbh_events = self._tbh_page(tabs)
        sale_page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(sale_page, text="灰 4 出售")
        sale_tabs = ttk.Notebook(sale_page)
        sale_tabs.pack(fill=tk.BOTH, expand=True, padx=2, pady=(4, 0))
        self.sale_items = self._sale_page(sale_tabs)
        self.sale_transactions = self._sale_transaction_page(sale_tabs)
        self._write_entries(self.tbh_events, (), "暂无 TBH 观测事件")
        self._show_sale()
        self._show_sale_transactions()
        self._show_history()
        self._refresh()

    def _style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), background=BACKGROUND, foreground=TEXT)
        style.configure("Title.TLabel", font=(FONT, 19, "bold"))
        style.configure("Muted.TLabel", foreground=SECONDARY)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Panel.TLabel", background=PANEL, foreground=SECONDARY)
        style.configure("Game.TLabel", background=PANEL, foreground=TEXT, font=(FONT, 12, "bold"))
        style.configure("Phase.TLabel", background=PANEL, foreground=ACCENT, font=(FONT, 11, "bold"))
        style.configure("TbhPhase.TLabel", background=PANEL, foreground=TBH_ACCENT, font=(FONT, 11, "bold"))
        style.configure("Warning.TLabel", background=PANEL, foreground="#f1c783", font=(FONT, 10, "bold"))
        style.configure("TButton", background=PANEL, bordercolor=LINE, padding=(10, 5))
        style.map("TButton", background=[("active", LINE)], foreground=[("disabled", SECONDARY)])
        style.configure("TCombobox", background=LINE, fieldbackground=BACKGROUND, foreground=TEXT,
                        arrowcolor=TEXT, bordercolor=LINE, padding=(7, 3))
        style.map("TCombobox", fieldbackground=[("readonly", BACKGROUND)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", LINE)],
                  selectforeground=[("readonly", TEXT)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        style.configure("TEntry", fieldbackground=BACKGROUND, foreground=TEXT, insertcolor=TEXT,
                        bordercolor=LINE, lightcolor=PANEL, darkcolor=PANEL, padding=(6, 3))
        style.configure("TNotebook", borderwidth=0, background=BACKGROUND)
        style.configure("TNotebook.Tab", background=BACKGROUND, padding=(14, 7))
        style.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", ACCENT)])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, rowheight=27, borderwidth=0)
        style.configure("Treeview.Heading", background=BACKGROUND, foreground=SECONDARY, relief="flat")
        style.map("Treeview", background=[("selected", LINE)], foreground=[("selected", TEXT)])
        style.configure("TScrollbar", background=LINE, troughcolor=PANEL, bordercolor=PANEL)

    @staticmethod
    def _game_card(parent, col, title, action, command):
        card = ttk.Frame(parent, style="Panel.TFrame", padding=(13, 9))
        card.grid(row=0, column=col, sticky="nsew", padx=(0, 5) if col == 0 else (5, 0))
        heading = ttk.Frame(card, style="Panel.TFrame")
        heading.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(heading, text=title, style="Game.TLabel").pack(side=tk.LEFT)
        button = ttk.Button(heading, text=action, command=command)
        button.pack(side=tk.RIGHT)
        return card, button

    @staticmethod
    def _card_label(card, style="Panel.TLabel"):
        label = ttk.Label(card, style=style, justify=tk.LEFT, anchor=tk.W, wraplength=280)
        label.pack(fill=tk.X, pady=(3, 0))
        label.bind("<Configure>", lambda event: label.configure(wraplength=event.width))
        return label

    def _text_page(self, tabs: ttk.Notebook, title: str) -> tk.Text:
        page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(page, text=title)
        return self._text_view(page)

    @staticmethod
    def _text_view(page: ttk.Frame, accent: str = ACCENT) -> tk.Text:
        view = tk.Text(
            page, background=PANEL, foreground=TEXT, selectbackground=LINE, wrap=tk.WORD,
            relief=tk.FLAT, borderwidth=0, highlightthickness=0, padx=14, pady=10,
            font=(FONT, 10), cursor="arrow", width=42, height=9,
        )
        view.tag_configure("time", foreground=accent, spacing1=5)
        view.tag_configure("entry", spacing1=3, spacing3=10)
        scrollbar = ttk.Scrollbar(page, command=view.yview)
        view.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        view.pack(side=tk.LEFT, expand=True, fill=tk.BOTH)
        return view

    @staticmethod
    def _table(page: ttk.Frame, columns: tuple[tuple[str, str, int], ...], stretch: str) -> ttk.Treeview:
        view = ttk.Treeview(page, columns=[name for name, _, _ in columns], show="headings", height=6)
        for name, label, width in columns:
            view.heading(name, text=label, anchor=tk.W)
            view.column(name, width=width, minwidth=width, stretch=name == stretch)
        vertical = ttk.Scrollbar(page, command=view.yview)
        horizontal = ttk.Scrollbar(page, orient=tk.HORIZONTAL, command=view.xview)
        view.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        page.rowconfigure(0, weight=1)
        page.columnconfigure(0, weight=1)
        view.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        return view

    def _runs_page(self, tabs: ttk.Notebook) -> ttk.Treeview:
        page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(page, text="实战记录")
        columns = (
            ("time", "时间", 123), ("map", "地图", 156), ("result", "结果", 72),
            ("wave", "波次", 52), ("duration", "用时", 73), ("exp", "经验", 84),
            ("gold", "金币", 82), ("loot", "掉落", 190),
        )
        view = self._table(page, columns, "loot")
        loot_detail = ttk.Label(page, style="Panel.TLabel", padding=(10, 5))

        def show_loot(_event=None) -> None:
            selected = view.selection()
            values = view.item(selected[0], "values") if selected else ()
            if len(values) == len(columns):
                loot_detail.configure(text=f"掉落 {values[-1]}")
                loot_detail.grid(row=2, column=0, columnspan=2, sticky="ew")
            else:
                loot_detail.grid_remove()

        view.bind("<<TreeviewSelect>>", show_loot)
        page.bind("<Configure>", lambda event: loot_detail.configure(wraplength=max(1, event.width - 20)))
        return view

    def _items_page(self, tabs: ttk.Notebook) -> ttk.Treeview:
        page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(page, text="物品账")
        controls = ttk.Frame(page, style="Panel.TFrame", padding=(12, 9))
        controls.pack(fill=tk.X)
        ttk.Label(controls, text="查找物品", style="Panel.TLabel").pack(side=tk.LEFT)
        self.item_query = tk.StringVar(master=self.root)
        query = ttk.Entry(controls, textvariable=self.item_query, width=22)
        query.pack(side=tk.LEFT, padx=(8, 12))
        ttk.Label(controls, text="可查名称、颜色、商店售出、已开箱或仓满收尾", style="Panel.TLabel").pack(side=tk.LEFT)
        self.item_query.trace_add("write", lambda *_: self._show_items())
        ttk.Label(page, text="本趟完成收存表示本趟有核实的入库记录。", style="Panel.TLabel",
                  padding=(12, 0, 12, 7)).pack(anchor=tk.W)
        table = ttk.Frame(page, style="Panel.TFrame")
        table.pack(expand=True, fill=tk.BOTH)
        return self._table(table, (
            ("time", "时间", 125), ("name", "名称", 157), ("color", "可见颜色", 84),
            ("quantity", "数量", 142), ("trip", "趟次", 78), ("status", "状态", 109),
        ), "name")

    def _stats_page(self, tabs: ttk.Notebook) -> ttk.Treeview:
        page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(page, text="入包统计")
        summary = ttk.Frame(page, style="Panel.TFrame", padding=(12, 9))
        summary.pack(fill=tk.X)
        self.pickup_stats = ttk.Label(summary, style="Panel.TLabel")
        self.pickup_stats.pack(anchor=tk.W)
        self.pickup_unknowns = ttk.Label(summary, style="Panel.TLabel")
        self.pickup_unknowns.pack(anchor=tk.W, pady=(3, 0))
        self.run_stats = ttk.Label(summary, style="Panel.TLabel")
        self.run_stats.pack(anchor=tk.W, pady=(3, 0))
        ttk.Label(summary, text="仅统计账本中可见的进包和通关记录。", style="Panel.TLabel").pack(anchor=tk.W, pady=(3, 0))
        table = ttk.Frame(page, style="Panel.TFrame")
        table.pack(expand=True, fill=tk.BOTH)
        return self._table(table, (
            ("name", "名称", 240), ("quantity", "同名已读件数", 140),
            ("pending", "同名数量未知条目", 146),
        ), "name")

    def _tbh_page(self, tabs):
        page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(page, text="TBH 观测")
        summary = ttk.Frame(page, style="Panel.TFrame", padding=(13, 8))
        summary.pack(fill=tk.X)
        self.tbh_session = self._card_label(summary, "TbhPhase.TLabel")
        self.tbh_snapshot = self._card_label(summary)
        self.tbh_notice = self._card_label(summary)
        return self._text_view(page, TBH_ACCENT)

    def _sale_page(self, tabs):
        page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(page, text="出售预览")
        summary = ttk.Frame(page, style="Panel.TFrame", padding=(13, 8))
        summary.pack(fill=tk.X)
        self.sale_phase = self._card_label(summary, "Phase.TLabel")
        self.sale_counts = self._card_label(summary)
        self.sale_blockers = self._card_label(summary, "Warning.TLabel")
        self.sale_details = self._card_label(summary)
        controls = ttk.Frame(page, style="Panel.TFrame", padding=(13, 0, 13, 7))
        controls.pack(fill=tk.X)
        ttk.Label(controls, text="显示", style="Panel.TLabel").pack(side=tk.LEFT)
        self.sale_filter = tk.StringVar(self.root, "全部")
        choose = ttk.Combobox(controls, values=SALE_FILTERS,
                              textvariable=self.sale_filter, state="readonly", width=11)
        choose.pack(side=tk.LEFT, padx=(8, 0))
        choose.bind("<<ComboboxSelected>>", lambda _event: self._show_sale())
        table = ttk.Frame(page, style="Panel.TFrame")
        table.pack(expand=True, fill=tk.BOTH)
        self.sale_reason = self._card_label(page)
        view = self._table(table, (
            ("page", "位置", 82), ("slot", "格", 46), ("name", "名称", 152),
            ("quality", "品质", 110), ("decision", "判断", 92), ("reason", "依据", 220),
        ), "reason")
        view.tag_configure("可出售", foreground=ACCENT)
        view.tag_configure("待核", foreground="#f1c783")
        view.tag_configure("暂缓入库", foreground="#f1c783")

        def show_reason(_event=None):
            selected = view.selection()
            row = view.item(selected[0], "values") if selected else ()
            self.sale_reason.configure(text=row[5] if len(row) == 6 else "")

        view.bind("<<TreeviewSelect>>", show_reason)
        return view

    def _sale_transaction_page(self, tabs):
        page = ttk.Frame(tabs, style="Panel.TFrame")
        tabs.add(page, text="出售实绩")
        summary = ttk.Frame(page, style="Panel.TFrame", padding=(13, 8))
        summary.pack(fill=tk.X)
        self.native_sale_total = self._card_label(summary, "Phase.TLabel")
        self.shop_sale_total = self._card_label(summary)

        controls = ttk.Frame(page, style="Panel.TFrame", padding=(13, 0, 13, 7))
        controls.pack(fill=tk.X)
        ttk.Label(controls, text="成交来源", style="Panel.TLabel").pack(side=tk.LEFT)
        self.transaction_source = tk.StringVar(self.root, "全部")
        choose = ttk.Combobox(controls, values=("全部", "原生出售", *SHOP_SALE_KINDS),
                              textvariable=self.transaction_source, state="readonly", width=12)
        choose.pack(side=tk.LEFT, padx=(8, 0))
        choose.bind("<<ComboboxSelected>>", lambda _event: self._show_sale_transactions())
        table = ttk.Frame(page, style="Panel.TFrame")
        table.pack(expand=True, fill=tk.BOTH)
        return self._table(table, (
            ("when", "时间", 144), ("source", "来源", 106), ("name", "物品名称", 180),
            ("quality", "品质或可见颜色", 122), ("count", "件数", 54), ("gold", "实收金币", 86),
            ("slot", "背包格", 65), ("trip", "趟号", 95),
        ), "name")

    def _show_sale_transactions(self):
        selected = self.transaction_source.get()
        rows = (
            (_local_time(record.when), record.kind, record.name, record.quality, _visible(record.count),
             f"{record.gold:,}" if record.gold is not None else MISSING, record.slot, record.trip[:8])
            for record in self.transactions if selected in ("全部", record.kind)
        )
        self._write_rows(self.sale_transactions, tuple(rows), "暂无符合条件的出售记录")
        shop = tuple(record for record in self.transactions if record.kind in SHOP_SALE_KINDS)
        confirmed = tuple(record.gold for record in shop if record.gold is not None)
        total = f"{sum(confirmed):,}" if confirmed else MISSING
        units = sum(record.count for record in shop if record.count is not None)
        quantity = f"已核实 {units} 件" if any(record.count is None for record in shop) else f"{units} 件"
        self.shop_sale_total.configure(text=(
            f"商店出售（最近记录）{len(shop)} 笔 · {quantity} · 已核实金币 {total}"
            if shop else "暂无商店成交"
        ))

    def _show_native_sale_total(self, grey_view):
        count = _known_count(grey_view.get("visible_sales"))
        gold = _known_count(grey_view.get("sale_gold"))
        observer = self._observer_instance()
        label = "本次观察"
        if observer is None or self._observer_stop_requested(observer):
            label = "上次观察"
        detail = (
            f"{label} · 原生出售提示 {count} 条 · {gold:,} 金币"
            if count is not None and gold is not None else "等待原生出售记录"
        )
        self.native_sale_total.configure(text=detail)

    def _show_sale(self):
        preview = self.sale_preview or {}
        items = preview.get("items")
        items = [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
        decision_filter = self.sale_filter.get()
        self.sale_phase.configure(text=preview.get("phase") or "暂无出售预览")
        if preview:
            counts = "    ".join(f"{name} {sum(row.get('decision') == name for row in items)}"
                                 for name in SALE_DECISIONS)
            self.sale_counts.configure(text=f"{counts}    生成时间 {_local_time(preview.get('updated_at'))}")
            self.sale_details.configure(text=preview.get("detail") or "")
        else:
            self.sale_counts.configure(text="")
            self.sale_details.configure(text="生成预览后可查看物品位置、品质及判断依据。")
        def blocks_storage(item):
            return item.get("decision") == "暂缓入库" or item.get("blocker") is True

        blocker_count = _known_count(preview.get("blocker_count"))
        listed_blockers = sum(blocks_storage(item) for item in items)
        count = blocker_count if blocker_count is not None else listed_blockers
        if count:
            warning = f"入库暂缓 · {count} 格需先处理。"
            if listed_blockers:
                warning += " 选择「入库阻挡」查看对应格和原因。"
            else:
                warning += " 本次名单未标注对应格，请查看预览说明。"
        elif listed_blockers:
            warning = "预览总数与格位标记不一致，请核对「入库阻挡」。"
        elif blocker_count == 0:
            warning = "入库阻挡 0 格"
        else:
            warning = ""
        self.sale_blockers.configure(text=warning)
        rows = []
        for item in items:
            decision = item.get("decision")
            if decision_filter == "入库阻挡":
                if not blocks_storage(item):
                    continue
            elif decision_filter not in ("全部", decision):
                continue
            page = item.get("page")
            location = f"仓库 {page} 页" if type(page) is int else _visible(page)
            rows.append((location, _visible(item.get("slot")), _visible(item.get("name")),
                         _visible(item.get("quality")), _visible(decision), _visible(item.get("reason"))))
        self._write_rows(self.sale_items, rows, "暂无符合条件的物品", tagged_column=4)

    @staticmethod
    def _write_entries(view: tk.Text, entries: tuple[tuple[str, str], ...], empty: str) -> None:
        offset = view.yview()[0]
        view.configure(state=tk.NORMAL)
        view.delete("1.0", tk.END)
        if not entries:
            view.insert(tk.END, empty)
        for when, message in entries:
            view.insert(tk.END, f"{when}\n", "time")
            view.insert(tk.END, f"{message}\n", "entry")
        view.configure(state=tk.DISABLED)
        view.yview_moveto(offset)

    @staticmethod
    def _write_rows(view: ttk.Treeview, rows, empty: str, tagged_column: int | None = None) -> None:
        offset = view.yview()[0]
        old_rows = view.get_children()
        if old_rows:
            view.delete(*old_rows)
        for row in rows or ((empty,),):
            tags = (row[tagged_column],) if tagged_column is not None and len(row) > tagged_column else ()
            view.insert("", tk.END, values=row, tags=tags)
        view.yview_moveto(offset)

    def _show_items(self) -> None:
        query = self.item_query.get()
        self._write_rows(self.items_page, tuple(
            (
                item.when,
                item.name or "名称待核",
                item.color or MISSING,
                item.quantity_label,
                item.trip_label,
                item.status,
            )
            for item in filter_items(self.history.items, query)
        ), "没有符合条件的物品" if query.strip() else "暂无物品记录")

    def _show_stats(self) -> None:
        stats = self.history.stats
        self.pickup_stats.configure(
            text=f"进包候选 {stats.candidates} 条    物品批次 {stats.batches}    已读件数 {_visible(stats.known_count)}"
        )
        self.pickup_unknowns.configure(
            text=f"名称待核 {stats.unnamed_records} 条    数量未知 {stats.unknown_quantities} 条    "
                 f"待核新增占格 {stats.occupied_slots} 格"
        )
        average = MISSING if stats.average is None else f"{stats.average:.2f} 秒"
        fastest = MISSING if stats.fastest is None else f"{stats.fastest:.2f} 秒"
        self.run_stats.configure(
            text=f"记录局数 {stats.runs}    通关 {stats.clears} 局    有效用时 {stats.timed_clears} 局    "
                 f"平均 {average}    最快 {fastest}"
        )
        self._write_rows(self.stats_page, tuple(
            (entry.name, _visible(entry.known_count), entry.unknown_records) for entry in stats.named_totals
        ), "暂无已读名称")

    def _show_history(self, previous: History | None = None) -> None:
        if previous is None or self.history.pickups != previous.pickups:
            self._write_entries(self.pickup_page, self.history.pickups, "暂无进包记录")
        if previous is None or self.history.trips != previous.trips:
            self._write_entries(self.trip_page, self.history.trips, "暂无趟次汇总")
        if previous is None or self.history.runs != previous.runs:
            self._write_rows(self.run_page, self.history.runs, "暂无实战记录")
        if previous is None or self.history.items != previous.items:
            self._show_items()
        if previous is None or self.history.stats != previous.stats:
            self._show_stats()

    def _instance(self) -> tuple | None:
        pid = self.status.get("pid")
        phase = self.status.get("phase")
        if type(pid) is int and pid > 0 and phase not in ("已停止", "已退出", "异常停止"):
            return pid, self.status.get("started_at")
        return None

    def _observer_instance(self) -> tuple | None:
        pid = self.observation.get("pid")
        phase = self.observation.get("phase")
        age = _observation_age(self.observation, datetime.now().astimezone())
        ended = isinstance(phase, str) and any(word in phase for word in ("停止", "退出", "结束"))
        if type(pid) is int and pid > 0 and age is not None and age <= 30 and not ended:
            return pid, self.observation.get("started_at")
        return None

    def _observer_stop_requested(self, instance: tuple | None) -> bool:
        return instance is not None and (
            instance == self.observer_stop_pending or (self.observer_dir / "STOP").is_file()
        )

    def _grey_control_hint(self, instance: tuple | None, observer: tuple | None) -> str:
        phase = self.status.get("phase")
        stage = self.status.get("stage")
        if instance is not None and (instance == self.stopped_instance or (self.data_dir / "STOP").is_file()):
            return "灰 4 已请求停止。窗口观察使用独立控制。"
        if (self.data_dir / "PAUSE").is_file() or phase == "已暂停":
            return "灰 4 手动暂停。收存、出售和焦点交还等待手动继续。"
        if instance is None:
            if phase in ("已停止", "已退出", "异常停止"):
                return "灰 4 助手已停止。窗口观察使用独立控制。"
            return "等待灰 4 助手状态。"
        if stage == "native":
            return "仓满后由游戏原生续战。收存账显示交接前确认的数据。"
        if stage == "hold":
            return "灰 4 暂停待核，保持当前画面，等待手动处理。"
        if (self.observer_dir / "no-focus").is_file():
            if not (self.observer_dir / "return-after-chest").is_file():
                return "灰 4 失焦后等待你切回窗口。"
            if observer is None or self._observer_stop_requested(observer):
                return "已设置开箱后交还。当前没有实时窗口观察，需手动切回灰 4。"
            if self.observation.get("foreground") not in ("Deskrawl", "TaskBarHero"):
                return "开箱后交还已开启。其他应用在前台时，灰 4 等待你手动切回。"
            return "开箱后交还已开启。仅在 TBH 留在前台、核实自动开箱且电脑空闲满 50 秒时，尝试切回灰 4 一次。"
        return "灰 4 失焦时暂停游戏输入。电脑空闲满 50 秒后，助手会尝试切回游戏。"

    def _stop_observer(self):
        instance = self._observer_instance()
        if instance is None or self._observer_stop_requested(instance):
            return
        try:
            request_stop(self.observer_dir)
        except OSError:
            self.tbh_notice.configure(text="无法写入停止请求，请检查观察目录权限。")
            return
        self.observer_stop_pending = instance
        self._show_observation()

    def _stop(self) -> None:
        instance = self._instance()
        if instance is None:
            return
        try:
            request_stop(self.data_dir)
        except OSError:
            self.hint.configure(text="无法写入停止请求，请检查保存目录是否可写。")
            return
        self.stopped_instance = instance
        self._show_status()

    def _show_status(self, history_error: bool = False) -> None:
        now = datetime.now().astimezone()
        updated = _timestamp(self.status.get("updated_at"))
        started = _timestamp(self.status.get("started_at"))
        phase = str(self.status.get("phase") or "等待助手状态")
        if updated and (now - updated).total_seconds() > 30 and self._instance() is not None:
            phase += " · 状态超过 30 秒未更新"
        if (self.data_dir / "PAUSE").is_file() and not phase.startswith("已暂停"):
            phase = "手动暂停已请求 · " + phase
        native = self.status.get("stage") == "native"
        self.phase.configure(text=phase)

        count = self.history.count if self.history.count is not None else self.status.get("trips")
        bag = f"{_visible(self.status.get('bag_used'))} / {_visible(self.status.get('capacity'))} 格"
        seconds = max(0, int(((updated or now) - started).total_seconds())) if started else None
        elapsed = MISSING
        if seconds is not None:
            minutes, seconds = divmod(seconds, 60)
            hours, minutes = divmod(minutes, 60)
            elapsed = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        observer = self._observer_instance()
        observing = observer is not None and not self._observer_stop_requested(observer)
        grey_view = _game_status(self.observation, "deskrawl")
        visible_bag = grey_view.get("bag")
        grey_age = _observation_age(grey_view, now)
        if native and observing and grey_age is not None and grey_age <= 30 and isinstance(visible_bag, str) and visible_bag:
            bag_caption = "实测背包"
            bag = f"{visible_bag} 格"
        else:
            bag_caption = "背包最后确认" if native else "背包"
        self.metrics.configure(
            text=f"{bag_caption} {bag}    完成 {_visible(count)} 趟\n助手运行 {elapsed}    更新 {_local_time(self.status.get('updated_at'))}"
        )
        detail = self.status.get("detail") or "助手状态未知"
        if observing and grey_view.get("phase"):
            detail += f"\n画面 · {grey_view['phase']}"
        self.detail.configure(text=detail)
        self._show_native_sale_total(grey_view)
        instance = self._instance()
        stop_pending = instance is not None and (
            instance == self.stopped_instance or (self.data_dir / "STOP").is_file()
        )
        self.stop.configure(state=tk.NORMAL if instance is not None and not stop_pending else tk.DISABLED)
        note = self._grey_control_hint(instance, observer)
        if history_error:
            note += " 账本暂不可读，正在重试。"
        self.hint.configure(text=note)

    def _show_observation(self):
        observation = self.observation
        game = _game_status(observation, "tbh")
        instance = self._observer_instance()
        stop_pending = self._observer_stop_requested(instance)
        observing = instance is not None and not stop_pending
        age = _observation_age(observation, datetime.now().astimezone())
        foreground = GAME_NAMES.get(str(observation.get("foreground")), MISSING)
        front_label = "前台" if observing else "最近前台"
        self.foreground.configure(text=f"{front_label} · {foreground}" if observation else "窗口观察未启动")
        phase = game.get("phase") or "等待游戏画面"
        if game and not observing:
            phase = f"最后观测 · {phase}"
        self.tbh_phase.configure(text=phase)
        freshness = _local_time(game.get("updated_at") or observation.get("updated_at"))
        self.tbh_metrics.configure(text=(
            f"关卡 {_visible(game.get('level'))}    背包 {_visible(game.get('bag'))}\n"
            f"画面更新时间 {freshness}"
        ))
        status = str(observation.get("phase") or "观察未启动")
        if age is not None and age > 30 and instance is None and "停止" not in status:
            status = "观察状态超过 30 秒未更新"
        self.stop_observer.configure(state=tk.NORMAL if observing else tk.DISABLED)
        if stop_pending:
            status = "已发出观察停止请求"
        loot = game.get("loot")
        loot_label = _tbh_loot(loot)
        detail = game.get("detail")
        if isinstance(detail, str) and isinstance(loot, str) and loot and loot != loot_label:
            detail = detail.replace(loot, loot_label)
        self.tbh_detail.configure(text=(detail or status) if observing else status)
        self.tbh_session.configure(text=status)
        self.tbh_snapshot.configure(text=(
            f"{game.get('phase') or MISSING}    关卡 {_visible(game.get('level'))}    "
            f"背包 {_visible(game.get('bag'))}    最近收获 {loot_label}"
        ))
        notice = detail or "启动窗口观察后显示可见画面和提醒。"
        if observation:
            notice += f"\n采集帧数 {_visible(observation.get('frames'))}    前台变化 {_visible(observation.get('focus_switches'))} 次"
        self.tbh_notice.configure(text=notice)

    def _refresh_observer(self):
        status = _read_object(self.observer_dir / "status.json")
        if status is not None:
            self.observation = status
        self._show_observation()

        path = self.observer_dir / "events.jsonl"
        stamp = _file_stamp(path)
        if stamp == self.event_stamp:
            return
        try:
            events = read_observer_events(path, "TaskBarHero") if stamp is not None else ()
        except OSError:
            return
        self.event_stamp = stamp
        self._write_entries(
            self.tbh_events,
            tuple((f"{_local_time(event.when)}　{event.kind}", event.detail) for event in events),
            "暂无 TBH 观测事件",
        )

    def _refresh_sale(self):
        observer_log = self.observer_dir / "events.jsonl"
        shop_log = self.data_dir / "sale" / "transactions.jsonl"
        transaction_stamp = _file_stamp(observer_log), _file_stamp(shop_log)
        if transaction_stamp != self.transaction_stamp:
            try:
                transactions = read_sale_transactions(observer_log, shop_log)
            except OSError:
                pass
            else:
                self.transaction_stamp = transaction_stamp
                if transactions != self.transactions:
                    self.transactions = transactions
                    self._show_sale_transactions()

        path = self.data_dir / "sale" / "preview.json"
        stamp = _file_stamp(path)
        if stamp == self.sale_stamp:
            return
        if stamp is None:
            self.sale_preview = None
        else:
            latest = _read_object(path)
            if latest is None:
                return
            self.sale_preview = latest
        self.sale_stamp = stamp
        self._show_sale()

    def _refresh(self) -> None:
        self._refresh_observer()
        self._refresh_sale()
        status = read_status(self.data_dir)
        if status is not None:
            self.status = status
        try:
            history = read_history(self.data_dir, self.history)
        except (OSError, sqlite3.Error, ValueError):
            self._show_status(history_error=True)
        else:
            if history != self.history:
                previous = self.history
                self.history = history
                self._show_history(previous)
            self._show_status()
        self.root.after(1500, self._refresh)


def legacy_main() -> None:
    root = tk.Tk()
    Dashboard(root, DATA_DIR)
    root.mainloop()


def main() -> None:
    import sys
    if '--legacy' in sys.argv:
        legacy_main()
        return
    try:
        from .desktop_board import main as modern
    except ImportError:
        legacy_main()
        return
    modern()


if __name__ == "__main__":
    main()
