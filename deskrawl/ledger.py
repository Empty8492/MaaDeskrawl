"""Persist visible observations and publish local notifications for Grey 4."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3


_MAP = "炼狱 · 灰烬之冠 4"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    event_key TEXT UNIQUE,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY,
    trip_key TEXT NOT NULL UNIQUE,
    completed_at TEXT NOT NULL,
    summary TEXT NOT NULL,
    report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS loot_batches (
    id INTEGER PRIMARY KEY,
    batch_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    items TEXT NOT NULL,
    trip_id INTEGER REFERENCES trips(id)
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    message TEXT NOT NULL,
    log_end INTEGER
);
CREATE INDEX IF NOT EXISTS pending_notifications ON notifications (id) WHERE log_end IS NULL;
"""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False)


def _items_text(items: list[dict]) -> str:
    if not items:
        return "无已记录的进包物品"

    counts: dict[tuple[str, str], tuple[int | None, bool]] = {}
    confirmed = None
    pending = False
    pending_slots=0
    for item in items:
        name = item.get("name") or "名称待核"
        quality = item.get("quality") or "品质待核"
        count = item.get("count")
        if quality=="新增占格":
            pending_slots+=count if type(count) is int else 1
            continue
        total, has_unknown = counts.get((name, quality), (None, False))
        if type(count) is int and count >= 0:
            total = (total or 0) + count
            confirmed = (confirmed or 0) + count
        else:
            has_unknown = True
            pending = True
        counts[(name, quality)] = total, has_unknown

    parts = []
    for (name, quality), (total, has_unknown) in counts.items():
        count_text = f" ×{total}" if total is not None else ""
        if has_unknown:
            count_text += "，另有数量待核" if total is not None else "，数量待核"
        parts.append(f"{name}{count_text}（{quality}）")
    if confirmed is None:
        total_label = "总件数待核"
    elif pending:
        total_label = f"已确认 {confirmed} 件，另有数量待核"
    else:
        total_label = f"共 {confirmed} 件"
    if pending_slots:
        parts.append(f"名称待核 {pending_slots} 格")
    return f"{total_label} · {'、'.join(parts)}"


def _quantity(value: object, unit: str) -> str:
    if type(value) is int and value >= 0:
        return f"{value} {unit}"
    return "待核"


def _report(trip: int, summary: dict, items: list[dict]) -> str:
    zone = summary.get("map") or "关卡待核"
    duration = summary.get("duration")
    if type(duration) in (int, float) and duration >= 0:
        duration = f"{duration} 秒"
    duration = duration if isinstance(duration, str) and duration.strip() else "待核"
    batches = summary.get("batches")
    if isinstance(batches, list):
        batches = len(batches)
    parts = [
        f"第 {trip} 趟 · {zone}",
        f"已回城并重进开战，用时 {duration}",
        f"本趟进包记录 {_items_text(items)}",
        f"腾出背包格 {_quantity(summary.get('stored_slots'), '格')}",
        f"实际入库件数 {_quantity(summary.get('stored_items'), '件')}",
        f"入库批次 {_quantity(batches, '批')}",
    ]
    if "stored_old_items" in summary:
        parts.append(f"其中出发前旧物 {_quantity(summary['stored_old_items'], '件')}")
    sold=summary.get("sold",[])
    if sold:
        parts.append(f"商店出售 {sum(row.get('count',1) for row in sold)} 件，实收 {sum(row['gold'] for row in sold)} 金币，"+
                     "、".join(row['name'] for row in sold))
    if summary.get('opened'):
        parts.append(f"已开免费宝箱 {len(summary['opened'])} 个")
    if summary.get('trial'):
        parts.append("提前回城联调，未满包")
    receipts=summary.get("receipts",[])
    if receipts and all(isinstance(step.get('increase'),int) for step in receipts):
        parts.append(f"已观察仓页净增 {sum(step['increase'] for step in receipts)} 格")
        after=receipts[-1].get("pages_after",{})
        if len(after)==8:
            parts.append(f"全部仓页剩余 {400-sum(after.values())} 格")
    return " · ".join(parts)


class Ledger:
    """Keep each completed trip separate from earlier partial storage runs."""

    def __init__(self, data_dir: str | Path) -> None:
        directory = Path(data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.map_name = _MAP
        self.strict_trip = False
        self.database_path = directory / "ledger.sqlite3"
        self.log_path = directory / "notifications.log"
        self._db = sqlite3.connect(self.database_path, check_same_thread=False)
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.executescript(_SCHEMA)
            self._publish()
        except BaseException:
            self._db.close()
            raise

    def note(self, message: str) -> None:
        """Write a timestamped message to local history and the console."""
        with self._db:
            self._queue(_now(), message)
        self._publish()

    def pickup_for(self, key: str) -> dict | None:
        """Look up the original per-slot receipt for a verified pickup."""
        row = self._db.execute(
            "SELECT data FROM events WHERE event_key=? AND kind='pickup'", (key,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def event(self, kind: str, data: dict, key: str | None = None) -> bool:
        """Record JSON evidence, returning whether this key was newly inserted."""
        if self.strict_trip and isinstance(data, dict):
            data={**data}
            data.setdefault("map",self.map_name)
            data.setdefault("mode","gray4" if self.map_name==_MAP else "rift50")
        with self._db:
            cursor = self._db.execute(
                """INSERT INTO events (event_key, created_at, kind, data)
                   VALUES (?, ?, ?, ?) ON CONFLICT(event_key) DO NOTHING""",
                (key, _now(), kind, _json(data)),
            )
        return bool(cursor.rowcount)

    def loot(self, items: list[dict], key: str) -> bool:
        """Record one confirmed pickup batch and publish its item names."""
        if not items:
            return False
        created_at = _now()
        with self._db:
            cursor = self._db.execute(
                """INSERT INTO loot_batches (batch_key, created_at, items)
                   VALUES (?, ?, ?) ON CONFLICT(batch_key) DO NOTHING""",
                (key, created_at, _json(items)),
            )
            inserted = bool(cursor.rowcount)
            if inserted:
                self._queue(created_at, f"{self.map_name} · 已进背包 · {_items_text(items)}")
        self._publish()
        return inserted

    def refine_item(self, batch_key: str, slot: int, proof: dict) -> bool:
        """Attach a later verified card to one live slot. Never change quantity or source."""
        if (not isinstance(proof,dict) or type(slot) is not int or slot not in range(1,61)
                or not proof.get("evidence") or not proof.get("name")
                or proof.get("quality") in (None,"","待核","品质待核","未知","新增占格")
                or proof.get("quality_verified") is False or proof.get("slot",slot)!=slot):
            return False
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            found=self._db.execute("SELECT items FROM loot_batches WHERE batch_key=? AND trip_id IS NULL",
                                   (batch_key,)).fetchone()
            if not found:
                return False
            items=json.loads(found[0])
            matches=[i for i in items if i.get("slot")==slot]
            if len(matches)!=1:
                return False
            row=matches[0]
            if (row.get("name") not in (None,"","名称待核",proof["name"]) or row.get("quality_verified")
                    or row.get("quality") not in (None,"","待核","品质待核","未知","新增占格",
                                                  "橙色","白色","蓝色","黄色","紫色","红色","绿色")):
                return False
            before=row.copy()
            row.update({k:proof[k] for k in ("name","quality","kind","evidence","color","recognition")
                        if proof.get(k)})
            row.update(quality_verified=True,verified=bool(row.get("count")))
            self._db.execute("UPDATE loot_batches SET items=? WHERE batch_key=?",(_json(items),batch_key))
            self._db.execute("INSERT INTO events(created_at,kind,data) VALUES (?,?,?)",
                             (_now(),"loot_review",_json(dict(batch=batch_key,slot=slot,before=before,after=row))))
        return True

    def finish_trip(self, summary: dict, key: str) -> bool:
        """Publish one report after return to town and verified battle reentry."""
        if summary.get("returned") is not True or summary.get("reentered") is not True:
            return False

        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            existing = self._db.execute("SELECT id FROM trips WHERE trip_key = ?", (key,)).fetchone()
            if existing is None:
                self._insert_trip(summary, key)
        self._publish()
        return existing is None

    def run_duration(self, key, duration, source="单次耗时"):
        """Fill a delayed settlement timer on the already identified event."""
        with self._db:
            self._db.execute("""UPDATE events SET data=json_set(data,'$.duration',?,'$.duration_source',?)
                WHERE kind='run' AND event_key=?""",
                (duration,source,key))

    def recent_settlements(self, limit):
        """Only original observations can corroborate a missing settlement."""
        rows = self._db.execute(
            """SELECT event_key,created_at,data FROM events WHERE kind='run'
               AND (event_key IS NULL OR event_key NOT LIKE 'rift-%-gap') ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [(key, datetime.fromisoformat(stamp).timestamp(), json.loads(data))
                for key, stamp, data in reversed(rows)]

    def trips(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM trips").fetchone()[0]

    def pending_observations(self):
        rows=self._db.execute("""SELECT b.batch_key, b.items, e.data FROM loot_batches b
                 JOIN events e ON b.batch_key=e.event_key AND e.kind='pickup'
                 WHERE b.trip_id IS NULL ORDER BY b.id""")
        return [(key,json.loads(items),json.loads(data)) for key,items,data in rows]

    def verify_names(self,key,names):
        """Update names in-place, retain original OCR and number of batches."""
        with self._db:
            row=self._db.execute('SELECT items FROM loot_batches WHERE batch_key=? AND trip_id IS NULL',(key,)).fetchone()
            if not row:return False
            items=json.loads(row[0])
            if len(items)!=len(names) or any(not n for n in names):return False
            if any(i.get('count')!=1 for i in items):return False
            prior=[item.get('name') for item in items]
            if sorted(prior)==sorted(names):return False
            remaining=list(names)
            changes=[]
            for item in items:
                if item.get('name') in remaining:
                    remaining.remove(item['name'])
                else:
                    changes.append(item)
            if len(changes)!=len(remaining):return False
            for item,name in zip(changes,remaining):
                item['name']=name
                if item.get('quality')=='新增占格':item['quality']='品质待核'
            now=_now()
            self._db.execute('UPDATE loot_batches SET items=? WHERE batch_key=?',(_json(items),key))
            self._db.execute("INSERT INTO events(created_at,kind,data) VALUES (?, 'name_check', ?)",
                             (now,_json(dict(key=key,original=prior,verified=names))))
            self._queue(now,'装备名复核 · '+'、'.join(remaining)+'（更新原明细，不重复计数）')
        self._publish()
        return True

    def close(self) -> None:
        self._db.close()

    def _insert_trip(self, summary: dict, key: str) -> None:
        created_at = _now()
        # A full warehouse leaves a partial trip permanently unnumbered.
        # Earlier ledger clients supplied batches without a pickup event.
        pending = self._db.execute("""
            SELECT b.id, b.items FROM loot_batches b
            LEFT JOIN events e ON e.event_key = b.batch_key AND e.kind = 'pickup'
            WHERE b.trip_id IS NULL AND
                  ((? = 0 AND e.id IS NULL) OR json_extract(e.data, '$.trip') = ?)
            ORDER BY b.id
        """, (int(self.strict_trip),key)).fetchall()
        items = [item for _,payload in pending for item in json.loads(payload)]
        trip = self.trips() + 1
        report = _report(trip, summary, items)
        cursor = self._db.execute(
            "INSERT INTO trips (trip_key, completed_at, summary, report) VALUES (?, ?, ?, ?)",
            (key, created_at, _json(summary), report),
        )
        self._db.executemany(
            "UPDATE loot_batches SET trip_id = ? WHERE id = ? AND trip_id IS NULL",
            [(cursor.lastrowid, batch_id) for batch_id, _ in pending],
        )
        self._queue(created_at, report)

    def _queue(self, created_at: str, message: str) -> None:
        self._db.execute(
            "INSERT INTO notifications (created_at, message) VALUES (?, ?)",
            (created_at, message),
        )

    def _publish(self) -> None:
        # The database commits a message before the file is touched. Repair any
        # uncommitted file tail and resume publication from the committed offset.
        published = []
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            last_published_id, offset = self._db.execute(
                "SELECT id, log_end FROM notifications WHERE log_end IS NOT NULL ORDER BY id DESC LIMIT 1"
            ).fetchone() or (0, 0)
            with self.log_path.open("a+b") as log:
                if log.tell() < offset:
                    self._db.execute("UPDATE notifications SET log_end = NULL")
                    offset = 0
                if log.tell() != offset:
                    log.truncate(offset)
                pending = self._db.execute(
                    "SELECT id, created_at, message FROM notifications WHERE log_end IS NULL ORDER BY id"
                ).fetchall()
                for entry_id, created_at, message in pending:
                    line = f"[{created_at}] {message}"
                    offset += log.write(f"{line}\n".encode("utf-8"))
                    self._db.execute("UPDATE notifications SET log_end = ? WHERE id = ?", (offset, entry_id))
                    if entry_id > last_published_id:
                        published.append(line)
                if pending:
                    log.flush()
                    os.fsync(log.fileno())
        for line in published:
            try:
                print(line, flush=True)
            except (OSError, UnicodeError):
                break
