"""Local item icons backed by saved backpack crops and ledger evidence."""

from __future__ import annotations

from base64 import b64encode
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import closing
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sqlite3
from threading import RLock

import cv2
import numpy as np

from .itemcheck import point


_BATCH = re.compile(r"([0-9a-f]{32})-(?:[0-9]+-[0-9]+-[0-9]+|opened-[0-9]+)")
_SALE = re.compile(r"([0-9a-f]{32})-op-[0-9]+")
_CROP_SIZE = (332, 494)
_FULL_SIZE = (1068, 1920)
_MAX_BATCHES = 5_000
_MAX_ICONS = 256
_MAX_BYTES = 512 * 1024
_ICON_SIZE = 40


@dataclass(frozen=True)
class _Source:
    path: Path
    slot: int
    merchant: bool = False


def _file_stamp(path: Path) -> tuple[int, int]:
    try:
        stat = path.stat()
        return stat.st_size, stat.st_mtime_ns
    except OSError:
        return 0, 0


def _json(raw: str):
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _name(value: object) -> str | None:
    if isinstance(value, str) and 0 < len(value.strip()) <= 80:
        value = value.strip()
        if value not in ("名称待核", "待核", "未识别"):
            return value
    return None


def _reviewed_names(files: list[Path]) -> dict[tuple[str, str], str]:
    corrected: dict[tuple[str, str], str] = {}
    for path in files:
        try:
            with path.open(encoding="utf-8-sig", newline="") as source:
                for row in csv.DictReader(source):
                    name = _name(row.get("画面复核"))
                    if row.get("校对状态") == "校对" and name:
                        corrected[(row.get("批号", ""), row.get("首次入账原文", ""))] = name
        except (OSError, UnicodeError, csv.Error):
            continue
    return corrected


def _audited_slots(path: Path) -> dict[str, dict[int, str]]:
    """Read the user's archived warehouse review, which resolves some mixed batches."""
    audited: dict[str, dict[int, str]] = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source):
                key = row.get("原始进包批号", "")
                batch = _BATCH.fullmatch(key)
                name = _name(row.get("物品名"))
                slot = row.get("原背包格", "")
                if not (batch and name and slot.isascii() and slot.isdecimal() and 1 <= int(slot) <= 60):
                    continue
                folder = Path("runtime") / "trips" / batch[1]
                if (Path(row.get("存入前", "")) != folder / "store-1-before.png"
                        or Path(row.get("存入后", "")) != folder / "store-1-after.png"
                        or not all((path.parent / folder / image).is_file()
                                   for image in ("store-1-before.png", "store-1-after.png"))):
                    continue
                audited.setdefault(key, {})[int(slot) - 1] = name
    except (OSError, UnicodeError, csv.Error):
        pass
    return audited


def _matching_slots(items: list[dict], slots: list[int]) -> Iterator[tuple[str, int]]:
    """Use tooltip-associated slots first. Resolve only a single residual name."""
    unique = set(slots)
    # Stacks occupy pre-existing cells. Only attach explicitly identified
    # stack icons and never infer their names by order of notifications.
    stacked = [item for item in items if item.get("stacked") is True]
    if stacked:
        added = set()
        for item in stacked:
            slot = item.get("slot")
            if type(slot) is not int or not 1 <= slot <= 60 or slot - 1 in unique | added:
                return
            added.add(slot - 1)
        slots = [*slots, *added]
        unique |= added
    if len(unique) != len(slots) or len(items) != len(slots):
        return
    occupied = set()
    assignments = []
    remaining = []
    for item in items:
        claimed = item.get("slot")
        name = _name(item.get("name"))
        if claimed is None:
            remaining.append(name)
            continue
        if type(claimed) is not int or claimed - 1 not in unique - occupied:
            return
        occupied.add(claimed - 1)
        if name:
            assignments.append((name, claimed - 1))
    yield from assignments
    if remaining and None not in remaining and len(set(remaining)) == 1:
        # A singleton, or a batch of identical items, has no ordering ambiguity.
        for slot in sorted(unique - occupied):
            yield remaining[0], slot


class LootIcons:
    """Read-only lookup. Results are reference images of previously seen items."""

    def __init__(self, data_dir: Path):
        self._data = Path(data_dir)
        self._stamp = None
        self._sources: dict[str, list[_Source]] = {}
        self._images: OrderedDict[tuple[_Source, tuple[int, int]], str | None] = OrderedDict()
        self._lock = RLock()

    def _refresh(self) -> None:
        database = self._data / "ledger.sqlite3"
        reviews = sorted((self._data / "review").glob("*.csv"))
        warehouse_review = self._data.parent / "第4页漏卖清单.csv"
        signature = tuple((path, _file_stamp(path)) for path in [
            database, database.with_name("ledger.sqlite3-wal"), warehouse_review, *reviews,
        ])
        if signature == self._stamp:
            return
        if not signature[0][1][0]:
            self._sources = {}
            self._stamp = signature
            return
        try:
            with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=0.2)) as reader:
                reader.execute("PRAGMA query_only = ON")
                reader.execute("BEGIN")
                sources = self._read_sources(reader, _reviewed_names(reviews), _audited_slots(warehouse_review))
        except (OSError, sqlite3.Error):
            return
        self._sources = sources
        self._stamp = signature

    def _read_sources(self, reader: sqlite3.Connection, corrections: dict, audited: dict) -> dict[str, list[_Source]]:
        # The nearest recorded shop card confirms both name and original slot.
        # The same item can also have a prior, unobstructed pickup crop.
        sources: dict[str, list[_Source]] = {}

        def record(name: str, source: _Source) -> None:
            options = sources.setdefault(name, [])
            if source not in options and len(options) < 8:
                options.append(source)

        for key, raw in reader.execute("""
            SELECT event_key, data FROM events WHERE kind = 'merchant_sale' ORDER BY id DESC LIMIT ?
        """, (_MAX_BATCHES,)):
            event = _json(raw)
            sale = _SALE.fullmatch(key or "")
            if not sale or not isinstance(event, dict) or event.get("trip") != sale[1]:
                continue
            name = _name(event.get("name"))
            slot = event.get("slot")
            gold, before, after = (event.get(k) for k in ("gold", "before", "after"))
            if (not name or type(slot) is not int or not 1 <= slot <= 60
                    or not all(type(amount) is int for amount in (gold, before, after))
                    or gold <= 0 or after - before != gold):
                continue
            folder = self._data / "trips" / sale[1]
            record(name, _Source(folder / f"{key}-grid.png", slot - 1, True))
            record(name, _Source(folder / f"{key}-before.png", slot - 1, True))

        for key, raw, labels in reader.execute("""
            SELECT e.event_key, e.data, b.items
            FROM events AS e JOIN loot_batches AS b ON b.batch_key = e.event_key
            WHERE e.kind = 'pickup' ORDER BY e.id DESC LIMIT ?
        """, (_MAX_BATCHES,)):
            batch = _BATCH.fullmatch(key or "")
            event, items = _json(raw), _json(labels)
            if (not batch or not isinstance(event, dict) or event.get("trip") != batch[1]
                    or not isinstance(items, list) or any(not isinstance(i, dict) for i in items)):
                continue
            slots = event.get("slots")
            if not isinstance(slots, list) or any(type(i) is not int or not 0 <= i < 60 for i in slots):
                continue
            for item in items:
                original = _name(item.get("name"))
                item["name"] = corrections.get((key, original), original)
            path = self._data / "trips" / batch[1] / f"{key}-bag.png"
            for name, slot in _matching_slots(items, slots):
                record(name, _Source(path, slot))
            names = {item["name"] for item in items}
            for slot, name in audited.get(key, {}).items():
                if slot in slots and name in names:
                    record(name, _Source(path, slot))
        return sources

    def _encode(self, source: _Source) -> str | None:
        stamp = _file_stamp(source.path)
        token = (source, stamp)
        if token in self._images:
            self._images.move_to_end(token)
            return self._images[token]
        icon = self._crop(source, stamp[0])
        self._images[token] = icon
        if len(self._images) > _MAX_ICONS:
            self._images.popitem(last=False)
        return icon

    def _crop(self, source: _Source, size: int) -> str | None:
        if not 0 < size <= 10 * 1024 * 1024:
            return None
        try:
            path = source.path.resolve()
            if not path.is_relative_to((self._data / "trips").resolve()):
                return None
            frame = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        except (OSError, cv2.error):
            return None
        expected = _FULL_SIZE if source.merchant else _CROP_SIZE
        if frame is None or frame.shape[:2] != expected:
            return None
        x, y = point(source.slot)
        if source.merchant:
            x, y = x + 735, y - 38
        else:
            x, y = x - 462, y - 736
        radius = _ICON_SIZE // 2
        tile = frame[y - radius:y + radius, x - radius:x + radius]
        center = tile[4:-4, 4:-4]
        if tile.shape != (_ICON_SIZE, _ICON_SIZE, 3) or center.std() < 9:
            return None
        if np.count_nonzero(center.max(2) > 55) < 180:
            return None
        ok, buffer = cv2.imencode(".webp", tile, [cv2.IMWRITE_WEBP_QUALITY, 91])
        return "data:image/webp;base64," + b64encode(buffer).decode("ascii") if ok else None

    def for_names(self, names: set[str]) -> dict[str, str]:
        """Get up to 256 representative 40-pixel images for exact ledger names."""
        with self._lock:
            self._refresh()
            images: dict[str, str] = {}
            size = 0
            for name in sorted(names & self._sources.keys())[:_MAX_ICONS]:
                for source in self._sources[name]:
                    icon = self._encode(source)
                    if icon is not None and size + len(icon) <= _MAX_BYTES:
                        images[name] = icon
                        size += len(icon)
                        break
            return images
