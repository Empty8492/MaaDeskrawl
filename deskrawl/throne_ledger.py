"""Local visual receipts for AFK Throne."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4

_RESULTS = {"通关", "战败"}
_KINDS = _RESULTS | {"阵亡", "获得", "成长", "自动"}
_TIME = re.compile(r"(?:[01]?\d|2[0-3]):[0-5]\d\Z")
_LEVEL = re.compile(r"([\u4e00-\u9fff]+(?:\d+(?=\s))?)?\s*(\d{1,3})\s*[-–—－]\s*(10|[1-9])\Z")
_DIFFICULTY = {name: rank for rank, name in enumerate(("简单", "普通", "困难", "噩梦", "地狱", "折磨"), 1)}
_LOG_SOURCE = "战报日志"
_BANNER_SOURCE = "战场横幅"
_MATCHED_SOURCE = "横幅与战报日志"
_LOG_MINUTE = timedelta(minutes=1)
_BANNER_GRACE = timedelta(seconds=10)
# Settlements remain visible briefly after the log's minute rolls over.
_BANNER_DISPLAY_TIME = timedelta(seconds=20)
_RESULT_WINDOW = _LOG_MINUTE + _BANNER_DISPLAY_TIME
_PENDING = ("pending", "review")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    session TEXT NOT NULL,
    when_seen TEXT NOT NULL,
    ended TEXT NOT NULL,
    kind TEXT NOT NULL,
    level TEXT NOT NULL,
    seconds REAL,
    gold INTEGER,
    source TEXT NOT NULL,
    baseline INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_settlement ON runs(ended DESC, id DESC);
CREATE INDEX IF NOT EXISTS runs_identity ON runs(level, kind, source, ended);
CREATE TABLE IF NOT EXISTS loot (
    id INTEGER PRIMARY KEY,
    session TEXT NOT NULL,
    when_seen TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    capture_key TEXT UNIQUE,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS loot_receipts ON loot(name, kind, when_seen);
CREATE TABLE IF NOT EXISTS log_rows (
    id INTEGER PRIMARY KEY,
    minute TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    when_seen TEXT NOT NULL,
    run_id INTEGER REFERENCES runs(id),
    loot_id INTEGER REFERENCES loot(id),
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS log_occurrences ON log_rows(minute, fingerprint);
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    session TEXT NOT NULL,
    started TEXT NOT NULL,
    day TEXT NOT NULL,
    operation TEXT NOT NULL,
    target TEXT NOT NULL,
    outcome TEXT NOT NULL,
    before TEXT NOT NULL,
    after TEXT,
    detail TEXT NOT NULL,
    cost INTEGER NOT NULL,
    updated TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_action
    ON actions ((1)) WHERE outcome IN ('pending', 'review');
CREATE INDEX IF NOT EXISTS actions_by_day ON actions(day, outcome);
"""


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _date_time(value=None):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    value = value or datetime.now().astimezone()
    return value.astimezone() if value.tzinfo is None else value


def _stamp(value=None):
    return _date_time(value).isoformat(timespec="seconds")


def _utc(value):
    return _date_time(value).astimezone(timezone.utc).isoformat(timespec="seconds")


def _int(value, minimum=0):
    return value if type(value) is int and value >= minimum else None


def _string(value):
    return unicodedata.normalize("NFKC", value).strip() if isinstance(value, str) else ""


def _level(value):
    match = _LEVEL.fullmatch(_string(value))
    if not match:
        return ""
    difficulty, chapter, stage = match.groups()
    if int(chapter) == 0:
        return ""
    prefix = "".join((difficulty or "").split())
    return f"{prefix} {int(chapter)}-{int(stage)}".strip()


def _rank(level):
    if not level:
        return (-1, "", 0, 0, 0)
    match = _LEVEL.fullmatch(level)
    difficulty, chapter, stage = match.groups()
    difficulty = (difficulty or "").strip()
    name = difficulty.rstrip("0123456789")
    tier = int(difficulty[len(name):] or "0")
    return (_DIFFICULTY.get(name, 0), name, tier, int(chapter), int(stage))


def _next_level(previous, current):
    prior, following = _rank(previous), _rank(current)
    if prior[:3] != following[:3]:
        return False
    chapter, stage = prior[-2:]
    return following[-2:] == ((chapter + 1, 1) if stage == 10 else (chapter, stage + 1))


def _state(db, key, fallback=None):
    row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else fallback


def _put(db, key, value):
    db.execute(
        """INSERT INTO state (key, value) VALUES (?, ?)
           ON CONFLICT(key) DO UPDATE SET value=excluded.value
           WHERE state.value <> excluded.value""",
        (key, _json(value)),
    )


def _receipt_fields(raw):
    row = {}
    for key in ("kind", "hero", "skill", "name", "quality", "detail", "monster", "time",
                "source", "evidence", "unit", "binding", "item_id", "parent_id"):
        value = _string(raw.get(key))
        if value:
            row[key] = value
    if level := _level(raw.get("level")):
        row["level"] = level
    for key in ("gold", "damage", "count", "item_level"):
        value = raw.get(key)
        if key == "damage" and type(value) is int:
            value = abs(value)
        if (number := _int(value)) is not None:
            row[key] = number
    seconds = raw.get("seconds")
    if type(seconds) in (int, float) and 0 < seconds <= 86_400 and math.isfinite(seconds):
        row["seconds"] = round(seconds, 2)
    for key in ("verified", "bound", "new", "stacked"):
        if isinstance(raw.get(key), bool):
            row[key] = raw[key]
    return row


def _normalized_log(db, rows, observed):
    result = []
    later = observed + timedelta(minutes=1)
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        row = _receipt_fields(raw)
        clock = row.get("time", "")
        kind = row.get("kind")
        if not _TIME.fullmatch(clock) or kind not in _KINDS:
            continue
        if (kind in _RESULTS and not row.get("level")) or (kind == "阵亡" and not row.get("hero")):
            continue
        if kind == "获得" and not row.get("name"):
            continue
        hours, minutes = map(int, clock.split(":"))
        event = later.replace(hour=hours, minute=minutes, second=0, microsecond=0)
        if event > later:
            if result:
                # An apparent rollover can be a reordered row already known on this day.
                same_day = {**row, "minute": event.isoformat(timespec="minutes")}
                if event <= later + timedelta(minutes=2):
                    return None
                known = db.execute("SELECT data FROM log_rows WHERE minute=?", (same_day["minute"],))
                if any(_matches(same_day, json.loads(data)) for (data,) in known):
                    return None
            if event > later + timedelta(minutes=2):
                event -= timedelta(days=1)
        later = event
        row.update(time=f"{hours:02d}:{minutes:02d}", minute=event.isoformat(timespec="minutes"))
        result.append(row)
    return result


def _identity(row):
    kind = row["kind"]
    keys = {
        "通关": ("level", "seconds", "gold"),
        "战败": ("level", "seconds", "gold"),
        "阵亡": ("hero", "skill", "damage"),
        "获得": ("name", "count"),
    }.get(kind, ("detail", "name"))
    return (kind, *(row.get(key) for key in keys))


def _matches(left, right):
    if left["minute"] != right["minute"] or left["kind"] != right["kind"]:
        return False
    return all(a == b or a is None or b is None for a, b in zip(_identity(left), _identity(right)))


def _merge(old, new):
    """Keep prior confirmed fields through a frame that drops text or changes a number."""
    return {**new, **old}


def _overlap(rows, previous, match=_matches):
    """Return the longest shared ordered block and its offsets in both windows."""
    best = None
    score = (0, 0, 0)
    for incoming, first in enumerate(rows):
        for prior, second in enumerate(previous):
            if not match(first, second):
                continue
            size = 1
            while incoming + size < len(rows) and prior + size < len(previous):
                if not match(rows[incoming + size], previous[prior + size]):
                    break
                size += 1
            candidate = (size, -prior, -incoming)
            if candidate > score:
                score = candidate
                best = (incoming, prior, size)
    return best


def _same_log_clock(row, previous):
    return row["time"] == previous["time"] and _matches({**row, "minute": previous["minute"]}, previous)


def _restore_log_dates(rows, previous):
    """Preserve an ordered old window when the same display clocks recur on another day."""
    overlap = _overlap(rows, previous, _same_log_clock)
    if overlap is None:
        return rows
    incoming, prior, size = overlap
    if prior or (size == 1 and len(rows) > 1):
        return rows
    visible = rows[incoming:incoming + size]
    if incoming and len({(row["time"], _identity(row)) for row in visible}) < 2:
        return rows

    anchors = list(zip(visible, previous[:size]))
    shifts = {(_date_time(row["minute"]).date() - _date_time(old["minute"]).date()).days
              for row, old in anchors}
    if len(shifts) != 1 or min(shifts) <= 0:
        return rows
    # Unmatched older lines lack a confirmed date after correcting the anchor block.
    return rows[:incoming] + [{**row, "minute": old["minute"]} for row, old in anchors]


def _matches_result(observation, row):
    if observation["kind"] != row["kind"] or observation["level"] != row["level"]:
        return False
    return observation.get("seconds") is None or row["seconds"] is None or observation["seconds"] == row["seconds"]


def _gold_evidence(row, old_log_amount=None):
    if "gold_sources" in row:
        return dict(row["gold_sources"])
    if row.get("gold") is None:
        return {}
    source = row["source"]
    if source == _MATCHED_SOURCE:
        # Older merged rows did not preserve the source amounts.
        source = _LOG_SOURCE if row["gold"] == old_log_amount else _BANNER_SOURCE
    return {source: row["gold"]}


def _apply_gold(row, evidence):
    if not evidence:
        return
    row["gold_sources"] = evidence
    amounts = set(evidence.values())
    if len(amounts) > 1:
        row["gold_conflict"] = True
    row["gold"] = None if row.get("gold_conflict") or row.get("gold_pending") else next(iter(amounts))


def _can_link_result(log, banner, minute, log_seen, banner_seen):
    log_gold = log.get("gold_sources", {}).get(_LOG_SOURCE, log.get("gold"))
    banner_gold = banner.get("gold_sources", {}).get(_BANNER_SOURCE, banner.get("gold"))
    if log_gold is not None and banner_gold is not None and log_gold != banner_gold:
        if log.get("seconds") is None or banner.get("seconds") is None:
            return False
    duration = banner.get("seconds") or log.get("seconds")
    if not duration:
        return False
    # A minute-precision log and a late banner can describe two short attempts.
    # Link only when a whole matching fight cannot fit between their evidence intervals.
    floor = _date_time(minute)
    last_log_end = min(floor + _LOG_MINUTE, max(floor, _date_time(log_seen)))
    banner_end = _date_time(banner_seen)
    possible_gap = max(banner_end - floor, last_log_end - banner_end + _BANNER_DISPLAY_TIME)
    return possible_gap < timedelta(seconds=duration)


def _repeated_banner(receipt, prior, when):
    if prior["source"] not in (_BANNER_SOURCE, _MATCHED_SOURCE) or not _matches_result(receipt, prior):
        return False
    original = json.loads(prior["data"]).get("banner_at") or prior["when_seen"]
    elapsed = abs(_date_time(when) - _date_time(original))
    return elapsed <= _RESULT_WINDOW and elapsed + _BANNER_GRACE < timedelta(seconds=receipt["seconds"])


def _newer(left, right):
    return _date_time(left) >= _date_time(right)


def _loot_name(name):
    return "".join(re.sub(r"^绑定|\(绑定\)$|（绑定）$", "", name).split())


def _confirmed_count(value):
    return _int(value, 1)


def _read_action(row):
    if row is None:
        return None
    result = dict(row)
    result["before"] = json.loads(result["before"])
    result["after"] = json.loads(result["after"]) if result["after"] is not None else None
    result["when"] = result.pop("started")
    result.pop("day")
    return result


def _pending(db):
    return _read_action(db.execute(
        "SELECT * FROM actions WHERE outcome IN ('pending','review') ORDER BY started DESC LIMIT 1"
    ).fetchone())


def _budget_spent(db, day):
    return db.execute(
        "SELECT coalesce(sum(cost),0) FROM actions WHERE day=? AND outcome<>'cancelled'", (day,)
    ).fetchone()[0]


def _record(row):
    return {**json.loads(row["data"]), "id": row["id"], "when": row["when_seen"], "session": row["session"]}


class Ledger:
    """One writer per visual worker. Commits preserve checkpoints and actions across restarts."""

    def __init__(self, folder, session):
        self.database_path = Path(folder) / "throne" / "ledger.sqlite3"
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.session = str(session or "throne")
        self._db = sqlite3.connect(self.database_path, timeout=3)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            self._level_state = _state(self._db, "level", {})
        except BaseException:
            self._db.close()
            raise
        self._banner_candidate = None
        self._banner_frames = 0
        self._banner_committed = False
        self._log_needs_baseline = True

    def close(self):
        self._db.close()

    def observe_level(self, level, observed_at=None):
        level = _level(level)
        if not level:
            return dict(self._level_state)
        now = _stamp(observed_at)
        saved = self._level_state
        old = saved.get("last_frame_at")
        if old and not _newer(now, old):
            return dict(saved)
        previous_best = saved.get("best_seen")
        self._level_state = {
            "level": level,
            "best_seen": max((previous_best, level), key=_rank),
            "last_frame_at": now,
        }
        persisted = _state(self._db, "level", {})
        prior_stamp = persisted.get("last_frame_at")
        if (persisted.get("level") != level or not prior_stamp
                or _date_time(now) - _date_time(prior_stamp) >= timedelta(seconds=10)):
            with self._db:
                _put(self._db, "level", self._level_state)
        return dict(self._level_state)

    def observe_details(self, fields, observed_at=None):
        """Publish auxiliary visual statistics with individual observation timestamps."""
        now = _stamp(observed_at)
        with self._db:
            current = _state(self._db, "observations", {})
            for key, value in fields.items():
                if value is None or (key in current and not _newer(now, current[key]["when"])):
                    continue
                current[key] = {"value": value, "when": now}
            _put(self._db, "observations", current)
        return current

    def _insert_result(self, raw, when, baseline, source, ended=None):
        row = {**raw, "source": source, "baseline": baseline}
        row.pop("minute", None)
        row.setdefault("time", _date_time(when).strftime("%H:%M"))
        row.setdefault("deaths", [])
        row.setdefault("first_death", None)
        inserted = self._db.execute(
            """INSERT INTO runs (session, when_seen, ended, kind, level, seconds, gold, source, baseline, data)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (self.session, when, _utc(ended or when), row["kind"], row["level"], row.get("seconds"),
             row.get("gold"), source, int(baseline), _json(row)),
        )
        return {**row, "id": inserted.lastrowid, "when": when}

    def observe_banner(self, row, current_level=None, observed_at=None):
        """Confirm two matching result frames and the corresponding stage movement."""
        receipt = _receipt_fields(row) if isinstance(row, dict) else {}
        level, kind = receipt.get("level"), receipt.get("kind")
        if not level or kind not in _RESULTS or not receipt.get("seconds"):
            self._banner_candidate = None
            self._banner_frames = 0
            self._banner_committed = False
            return []

        candidate = _identity(receipt)
        if candidate != self._banner_candidate:
            self._banner_candidate = candidate
            self._banner_frames = 0
            self._banner_committed = False
        self._banner_frames += 1
        if self._banner_committed or self._banner_frames < 2:
            return []

        current = _level(current_level)
        if kind == "通关":
            moved = _next_level(level, current or self._level_state.get("level"))
        else:
            # A cached level from before a missed frame or reconnect cannot prove retreat.
            moved = _next_level(current, level)
        if not moved:
            return []

        when = _stamp(observed_at)
        inserted = []
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            observed = _date_time(when)
            recent = self._db.execute(
                "SELECT * FROM runs WHERE kind=? AND level=? AND ended BETWEEN ? AND ? ORDER BY ended DESC, id DESC",
                (kind, level, _utc(observed - 2 * _RESULT_WINDOW), _utc(observed + _BANNER_GRACE)),
            ).fetchall()
            if not any(_repeated_banner(receipt, prior, when) for prior in recent):
                matches = [prior for prior in recent if prior["source"] == _LOG_SOURCE
                           and observed - _RESULT_WINDOW <= _date_time(prior["ended"])
                           and _matches_result(receipt, prior)]
                if not matches:
                    inserted.append(self._insert_result(receipt, when, False, _BANNER_SOURCE))
                elif len(matches) == 1 and _can_link_result(json.loads(matches[0]["data"]), receipt,
                                                           matches[0]["ended"], matches[0]["when_seen"], when):
                    self._link_result(matches[0], receipt, _BANNER_SOURCE, when)
                else:
                    self._review_settlement(receipt, when, _BANNER_SOURCE, matches)
        self._banner_committed = True
        return inserted

    def _link_result(self, prior, incoming, source, when):
        saved = json.loads(prior["data"])
        evidence = _gold_evidence(saved)
        if incoming.get("gold") is not None:
            evidence[source] = incoming["gold"]
        merged = {**saved, **incoming} if source == _LOG_SOURCE else {**incoming, **saved}
        merged.pop("minute", None)
        merged["source"] = _MATCHED_SOURCE
        merged["banner_at"] = prior["when_seen"] if source == _LOG_SOURCE else when
        _apply_gold(merged, evidence)
        ended = _utc(incoming["minute"]) if source == _LOG_SOURCE else prior["ended"]
        self._db.execute(
            "UPDATE runs SET ended=?, seconds=?, gold=?, source=?, data=? WHERE id=?",
            (ended, merged.get("seconds"), merged.get("gold"), _MATCHED_SOURCE, _json(merged), prior["id"]),
        )

    def _review_settlement(self, incoming, when, source, matches):
        reviews = _state(self._db, "settlement_review", [])
        reviews.append({**incoming, "source": source, "when": when, "session": self.session,
                        "candidate_runs": [prior["id"] for prior in matches]})
        _put(self._db, "settlement_review", reviews)
        for prior in matches:
            if incoming.get("gold") is None or prior["gold"] is None or incoming["gold"] == prior["gold"]:
                continue
            data = json.loads(prior["data"])
            evidence = _gold_evidence(data)
            data["gold_pending"] = True
            _apply_gold(data, evidence)
            self._db.execute("UPDATE runs SET gold=NULL,data=? WHERE id=?", (_json(data), prior["id"]))

    def _log_result(self, row, when, baseline):
        minute = _date_time(row["minute"])
        candidates = self._db.execute(
            """SELECT * FROM runs WHERE level=? AND kind=? AND source=?
               AND ended BETWEEN ? AND ? ORDER BY ended DESC, id DESC""",
            (row["level"], row["kind"], _BANNER_SOURCE, _utc(minute - _BANNER_GRACE), _utc(minute + _RESULT_WINDOW)),
        )
        matches = [prior for prior in candidates if _matches_result(row, prior)]
        if matches:
            if len(matches) == 1 and _can_link_result(row, json.loads(matches[0]["data"]),
                                                     row["minute"], when, matches[0]["when_seen"]):
                prior = matches[0]
                self._link_result(prior, row, _LOG_SOURCE, when)
                return prior["id"], None
            self._review_settlement(row, when, _LOG_SOURCE, matches)
            return None, None
        inserted = self._insert_result(row, when, baseline, _LOG_SOURCE, row["minute"])
        return inserted["id"], inserted

    def _write_loot(self, row, when, source, capture_key=None):
        data = {**row, "name": row["name"], "kind": row.get("kind", "获得"),
                "count": _confirmed_count(row.get("count")), "source": source}
        data.pop("minute", None)
        data.setdefault("verified", data["count"] is not None and bool(data["name"]))
        cursor = self._db.execute(
            """INSERT INTO loot (session, when_seen, name, kind, capture_key, data)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(capture_key) DO NOTHING""",
            (self.session, when, data["name"], data["kind"], capture_key, _json(data)),
        )
        if cursor.rowcount:
            return {**data, "id": cursor.lastrowid, "when": when}
        return None

    def _enrich_material(self, receipt, when, gained_at, source):
        # Match only a unique whole-stack increment inside its measured interval.
        name = _loot_name(receipt["name"])
        count = _confirmed_count(receipt.get("count"))
        if count is None:
            return None
        matches = []
        for prior in self._db.execute(
            "SELECT * FROM loot WHERE session=? AND kind='材料净增' ORDER BY id DESC LIMIT 200",
            (self.session,),
        ):
            candidate = json.loads(prior["data"])
            if _loot_name(candidate["name"]) != name or candidate["count"] != count:
                continue
            earliest = _date_time(candidate["previous_when"]).replace(second=0)
            if earliest <= _date_time(gained_at) <= _date_time(prior["when_seen"]):
                matches.append((prior, candidate))
        if len(matches) != 1:
            return None
        prior, candidate = matches[0]
        merged = {**candidate, **receipt, "confirmed_in_bag": True,
                  "verified": receipt.get("verified", True), "source": source}
        merged.pop("minute", None)
        self._db.execute("UPDATE loot SET name=?,kind=?,data=? WHERE id=?",
                         (merged["name"], merged["kind"], _json(merged), prior["id"]))
        return {**merged, "id": prior["id"], "when": when}

    def _insert_log(self, row, when, baseline):
        result = None
        run_id = loot_id = None
        if row["kind"] in _RESULTS:
            run_id, result = self._log_result(row, when, baseline)
        elif row["kind"] == "获得":
            receipt = {**row, "baseline": baseline}
            linked = None if baseline else self._enrich_material(receipt, when, row["minute"], _LOG_SOURCE)
            result = None if linked else self._write_loot(receipt, when, _LOG_SOURCE)
            loot_id = (linked or result)["id"]
        inserted = self._db.execute(
            """INSERT INTO log_rows(minute, fingerprint, when_seen, run_id, loot_id, data)
               VALUES(?,?,?,?,?,?)""",
            (row["minute"], _json(_identity(row)), when, run_id, loot_id, _json(row)),
        )
        return {**row, "_id": inserted.lastrowid, "_run_id": run_id, "_loot_id": loot_id}, result

    def _baseline_log(self, rows, when):
        ordered = list(reversed(rows))
        known = {}
        for minute in dict.fromkeys(row["minute"] for row in ordered):
            known[minute] = [
                {**json.loads(prior["data"]), "_id": prior["id"],
                 "_run_id": prior["run_id"], "_loot_id": prior["loot_id"]}
                for prior in self._db.execute("SELECT * FROM log_rows WHERE minute=? ORDER BY id", (minute,))
            ]

        matches = {}
        used = set()
        # Match exact occurrences first. An incomplete read must not take a known complete row's place.
        for exact in (True, False):
            for index, row in enumerate(ordered):
                if index in matches:
                    continue
                for prior in known[row["minute"]]:
                    if prior["_id"] in used or not _matches(prior, row):
                        continue
                    if exact and _identity(prior) != _identity(row):
                        continue
                    matches[index] = prior
                    used.add(prior["_id"])
                    break

        resolved = []
        for index, row in enumerate(ordered):
            prior = matches.get(index)
            resolved.append(self._refine_log(prior, row) if prior is not None else self._insert_log(row, when, True)[0])
        return list(reversed(resolved))

    def _refine_log(self, old, new):
        merged = _merge(old, new)
        if merged == old:
            return merged
        data = {key: value for key, value in merged.items() if not key.startswith("_")}
        self._db.execute("UPDATE log_rows SET data=?,fingerprint=? WHERE id=?",
                         (_json(data), _json(_identity(merged)), old["_id"]))
        table = "runs" if old.get("_run_id") else "loot"
        ref = old.get("_run_id") or old.get("_loot_id")
        if ref:
            record = self._db.execute(f"SELECT data FROM {table} WHERE id=?", (ref,)).fetchone()
            prior = json.loads(record["data"])
            data.pop("minute", None)
            actual = _merge({key: val for key, val in prior.items() if val is not None}, data)
            if table == "runs":
                if prior["source"] == _MATCHED_SOURCE or "gold_sources" in prior:
                    evidence = _gold_evidence(prior, old.get("gold"))
                    if data.get("gold") is not None:
                        evidence[_LOG_SOURCE] = data["gold"]
                    _apply_gold(actual, evidence)
                self._db.execute("UPDATE runs SET seconds=?,gold=?,data=? WHERE id=?",
                                 (actual.get("seconds"), actual.get("gold"), _json(actual), ref))
            else:
                actual["verified"] = bool(_confirmed_count(actual.get("count")))
                self._db.execute("UPDATE loot SET data=? WHERE id=?", (_json(actual), ref))
        return merged

    def _attach_deaths(self, rows):
        current = []
        carry = []
        result = None
        for row in rows + [{"kind": "end"}]:
            if row["kind"] == "阵亡":
                current.append(row)
            elif row["kind"] in _RESULTS | {"end"}:
                if result is None:
                    carry = current
                else:
                    self._settlement_deaths(result, current)
                current, result = [], row
        return [{k: v for k, v in row.items() if not k.startswith("_") and k != "minute"}
                for row in reversed(carry)]

    def _settlement_deaths(self, result, rows):
        if not result.get("_run_id"):
            return
        end = _date_time(result["minute"])
        cutoff = timedelta(seconds=(result.get("seconds") or 600) + 120)
        deaths = [row for row in reversed(rows)
                  if row.get("level", result["level"]) == result["level"]
                  and timedelta(0) <= end - _date_time(row["minute"]) <= cutoff]
        if not deaths:
            return
        unique_heroes = set()
        public = []
        for row in deaths:
            if row["hero"] in unique_heroes:
                continue
            unique_heroes.add(row["hero"])
            public.append({key: row[key] for key in ("hero", "skill", "damage", "time", "monster") if key in row})
        run = self._db.execute("SELECT data FROM runs WHERE id=?", (result["_run_id"],)).fetchone()
        receipt = json.loads(run["data"])
        if len(public) >= len(receipt.get("deaths") or []) and public != receipt.get("deaths"):
            receipt.update(deaths=public, first_death=public[0])
            self._db.execute("UPDATE runs SET data=? WHERE id=?", (_json(receipt), result["_run_id"]))

    def observe_logs(self, rows, observed_at=None):
        """Advance a newest-first game log by ordered overlap and keep its reading position."""
        if rows is None:
            return []
        rows = list(rows)
        now = _date_time(observed_at)
        when = _stamp(now)
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            previous = _state(self._db, "log_window", [])
            checkpoint = _state(self._db, "log_checkpoint", {})
            last = _date_time(checkpoint["when"]) if "when" in checkpoint else None
            if last is not None and now < last:
                return []
            if not rows:
                self._log_needs_baseline = True
                return []
            rows = _normalized_log(self._db, rows, now)
            if rows is None:
                self._log_needs_baseline = True
                return []
            if not rows:
                return []
            rebuild = (self._log_needs_baseline or checkpoint.get("session") != self.session
                       or last is None or now.date() != last.date())
            overlap = _overlap(rows, previous)
            if overlap is None and previous:
                restored = _restore_log_dates(rows, previous)
                if restored is not rows:
                    rows = restored
                    overlap = _overlap(rows, previous)
            if rebuild:
                overlap = None
            entered = []
            if overlap is None:
                if not rebuild and previous and _date_time(rows[0]["minute"]) < _date_time(previous[0]["minute"]):
                    return []
                committed = self._baseline_log(rows, when)
            else:
                incoming, prior, size = overlap
                head = rows[:incoming]
                # Scrolling and reordering can move old rows above an overlap.
                if (prior and not head) or any(not _newer(row["minute"], previous[0]["minute"]) for row in head):
                    return []
                outside_overlap = previous[:prior] + previous[prior + size:]
                if any(_matches(row, seen) for row in head for seen in outside_overlap):
                    return []
                if prior:
                    head = [row for row in head if row["minute"] != previous[0]["minute"]]
                added = []
                for row in reversed(head):
                    inserted, receipt = self._insert_log(row, when, False)
                    added.append(inserted)
                    if receipt is not None:
                        entered.append(receipt)
                shared = [
                    self._refine_log(previous[prior + index], rows[incoming + index])
                    for index in range(size)
                ]
                committed = list(reversed(added)) + previous[:prior] + shared + previous[prior + size:]
            _put(self._db, "log_window", committed[:120])
            _put(self._db, "log_checkpoint", dict(session=self.session, when=when))
            _put(self._db, "pending_deaths", self._attach_deaths(committed))
            entered = [
                _record(self._db.execute("SELECT * FROM runs WHERE id=?", (row["id"],)).fetchone())
                if row["kind"] in _RESULTS else row for row in entered
            ]
        self._log_needs_baseline = False
        return entered

    def observe_loot(self, items, source="画面", *, capture_id=None, observed_at=None):
        """Write independently verified item or hatch receipts with an optional stable capture ID."""
        when = _stamp(observed_at)
        entered = []
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            for index, raw in enumerate(items):
                if not isinstance(raw, dict):
                    continue
                row = _receipt_fields(raw)
                if not row.get("name"):
                    continue
                key = _json((self.session, source, capture_id, index)) if capture_id is not None else None
                if receipt := self._write_loot(row, when, source, key):
                    entered.append(receipt)
        return entered

    def _annotate_receipt(self, name, change, start, when):
        """A matching visible receipt absorbs a stack difference without another acquisition."""
        earliest = _date_time(start).replace(second=0, microsecond=0)
        matches = []
        for row in self._db.execute(
            "SELECT * FROM loot WHERE session=? AND kind='获得' ORDER BY id DESC LIMIT 200",
            (self.session,),
        ):
            receipt = json.loads(row["data"])
            if (_loot_name(receipt["name"]) == _loot_name(name) and receipt["count"] == change
                    and not receipt.get("baseline") and not receipt.get("confirmed_in_bag")
                    and earliest <= _date_time(row["when_seen"]) <= _date_time(when)):
                matches.append((row, receipt))
        if len(matches) != 1:
            return False
        row, receipt = matches[0]
        receipt.update(confirmed_in_bag=True, bag_observed_at=when)
        self._db.execute("UPDATE loot SET data=? WHERE id=?", (_json(receipt), row["id"]))
        return True

    def observe_inventory(self, equipment_counts=None, materials=None, bag_used=None, capacity=None,
                          source="", *, observed_at=None, materials_complete=False, **fields):
        """Persist only visible values. Stack changes differ from occupied slots and total drops."""
        when = _stamp(observed_at)
        entered = []
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            current = _state(self._db, "inventory", {})
            seen = current.get("when")
            if seen and not _newer(when, seen):
                return []
            stamps = current.setdefault("field_times", {})
            self._observe_materials(current, stamps, materials, when, source, materials_complete, entered)
            self._observe_equipment(current, stamps, equipment_counts, when)
            for key, value in fields.items():
                if value is not None:
                    current[key], stamps[key] = value, when
            used, limit = _int(bag_used), _int(capacity, 1)
            if used is not None and limit is not None and used <= limit:
                current.update(bag_used=used, capacity=limit, free=limit - used)
                stamps.update(bag_used=when, capacity=when, free=when)
            if not stamps:
                return entered
            current["when"] = when
            current["source"] = source or "游戏画面"
            _put(self._db, "inventory", current)
            return entered

    def _observe_materials(self, current, stamps, materials, when, source, complete, entered):
        if not isinstance(materials, dict):
            return
        values = {_string(name): count for name, count in materials.items()
                  if _string(name) and _int(count) is not None}
        complete = complete and len(values) == len(materials)
        previous = current.get("materials", {})
        known = current.setdefault("material_times", {})
        current["materials"] = values if complete else {**previous, **values}
        last_session = current.get("materials_session")
        if last_session != self.session:
            known.clear()
            current.pop("materials_complete_when", None)
        first = current.get("materials_complete_when")
        current["materials_session"] = self.session
        stamps["materials"] = when
        names = values.keys() | (previous.keys() if complete else set())
        for name in sorted(names):
            start = known.get(name) or first
            old = previous.get(name, 0)
            current_count = values.get(name, 0)
            known[name] = when
            if last_session != self.session or not start or old == current_count:
                continue
            change = current_count - old
            if change > 0 and self._annotate_receipt(name, change, start, when):
                continue
            row = self._write_loot(
                {"name": name, "kind": "材料净增" if change > 0 else "材料净减",
                 "count": abs(change), "verified": False, "stacked": True, "previous_count": old,
                 "current_count": current_count, "previous_when": start},
                when, source or "材料背包",
            )
            entered.append(row)
        if complete:
            current["materials_complete_when"] = when

    def _observe_equipment(self, current, stamps, counts, when):
        if not isinstance(counts, dict):
            return
        values = {_string(quality): count for quality, count in counts.items()
                  if _string(quality) and _int(count) is not None}
        if not values:
            return
        previous = current.get("equipment_counts", {})
        shared = values.keys() & previous.keys()
        same_counter = (current.get("equipment_session") == self.session
                        and all(values[key] >= previous[key] for key in shared))
        current["equipment_delta"] = {
            key: values[key] - previous[key] for key in sorted(shared) if values[key] != previous[key]
        } if same_counter else {}
        current["equipment_counts"] = {**previous, **values} if same_counter else values
        current["equipment_session"] = self.session
        stamps["equipment_counts"] = when

    def forged_space(self, since, until):
        """Net bag space released by confirmed forge receipts between two inventory reads."""
        if not since or not until:
            return 0
        consumed = produced = 0
        for kind, data in self._db.execute(
                """SELECT kind,data FROM loot WHERE session=? AND when_seen>? AND when_seen<=?
                   AND kind IN ('合成消耗','合成产物')""", (self.session,since,until)):
            item = json.loads(data)
            if not item.get("verified") or not _int(item.get("count")):
                return 0
            if kind=="合成消耗":
                consumed += item["count"]
            else:
                produced += item["count"]
        return consumed-produced if consumed == 9*produced else 0

    def pending_action(self):
        return _pending(self._db)

    def begin_action(self, operation, before, target="", cost=0, *, daily_limit=None, observed_at=None):
        """Commit the intent before sending inputs. Unresolved intents block another action."""
        operation = _string(operation)
        if not operation or not isinstance(before, dict) or _int(cost) is None:
            raise ValueError("无有效操作、前置证据或支出")
        if daily_limit is not None and _int(daily_limit) is None:
            raise ValueError("无效的每日预算")
        moment = _date_time(observed_at)
        when, day = _stamp(moment), moment.date().isoformat()
        ident = uuid4().hex
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            if _pending(self._db):
                return None
            if daily_limit is not None and _budget_spent(self._db, day) + cost > daily_limit:
                return None
            self._db.execute(
                """INSERT INTO actions (id,session,started,day,operation,target,outcome,before,detail,cost,updated)
                   VALUES (?,?,?,?,?,?,'pending',?,'',?,?)""",
                (ident, self.session, when, day, operation, _string(target), _json(before), cost, when),
            )
        return ident

    def reserve_registration(self, ident, nest, pet):
        """Commit the separate collection click once, under the original hatch ID."""
        name, quality = pet.get("pet"), pet.get("quality")
        if (type(nest) is not int or not 1 <= nest <= 3
                or not isinstance(name, str) or not re.fullmatch(r"[\u4e00-\u9fff]{2,10}", name)
                or quality not in ("普通", "优秀", "稀有", "史诗", "传奇", "神话")):
            return False
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            action = _pending(self._db)
            if (not action or action["id"] != ident or action["session"] != self.session
                    or action["operation"] != "破壳" or action["target"] != str(nest)
                    or action["after"] is not None):
                return False
            nests = action["before"].get("nests")
            if not isinstance(nests, list) or len(nests) != 3 or nests[nest - 1] != "可破壳":
                return False
            evidence = dict(phase="register_started", nest=nest, pet=name, quality=quality)
            if type(pet.get("new")) is bool:
                evidence["new"] = pet["new"]
            return self._db.execute(
                """UPDATE actions SET after=?, detail=?, updated=? WHERE id=?
                   AND after IS NULL AND outcome IN ('pending','review')""",
                (_json(evidence), "已核实破壳，图鉴收录待核实，禁止重发", _stamp(), ident),
            ).rowcount == 1

    def confirm_registration(self, ident, nursery):
        """No input. Settle only the registered pet and its original, now-empty slot."""
        action = self.pending_action()
        if not action or action["id"] != ident or action["session"] != self.session or action["operation"] != "破壳":
            return None
        proof = action["after"] or {}
        nest = proof.get("nest")
        nests = nursery.get("nests")
        if (proof.get("phase") != "register_started" or type(nest) is not int
                or not 1 <= nest <= 3 or str(nest) != action["target"]
                or not isinstance(nests, list) or len(nests) != 3
                or "待核" in nests or nests[nest - 1] != "空窝"):
            return None
        name, quality = proof["pet"], proof["quality"]
        return self.finish_action(
            ident, dict(proof, phase="registered", empty=True, nests=nests),
            detail=f"已收录{quality}宠物「{name}」",
            loot=[dict(name=name, quality=quality, kind="孵化", new=proof.get("new"), count=1, unit="只")],
        )

    def finish_action(self, ident, after, outcome="confirmed", detail="", *, loot=(), observed_at=None):
        """Finalize from visual evidence, or mark an ambiguous postcondition for review."""
        if outcome not in {"confirmed", "review", "cancelled"}:
            raise ValueError("未知操作结果")
        if after is not None and not isinstance(after, dict):
            raise ValueError("操作结果证据格式不正确")
        if outcome == "confirmed" and not after:
            raise ValueError("缺少操作完成证据")
        when = _stamp(observed_at)
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            action = _read_action(self._db.execute("SELECT * FROM actions WHERE id=?", (ident,)).fetchone())
            if action is None or action["outcome"] not in _PENDING:
                return action
            if outcome == "review" and (action["after"] or {}).get("phase") == "register_started":
                # A timeout during the final focus check or after the click
                # cannot erase the durable fence or authorize another click.
                after = action["after"]
                detail = "破壳已核实，图鉴收录结果待核对，禁止重发"
            if outcome != "review" and not _newer(when, action["when"]):
                raise ValueError("操作结果采集早于意图登记")
            updated = max((action["updated"], when), key=_date_time)
            observed_cost = _int((after or {}).get("actual_cost")) if outcome == "confirmed" else None
            cost = observed_cost if observed_cost is not None else action["cost"]
            self._db.execute(
                "UPDATE actions SET outcome=?, after=?, detail=?, cost=?, updated=? WHERE id=?",
                (outcome, _json(after) if after is not None else None, detail, cost, updated, ident),
            )
            if outcome == "confirmed":
                for index, item in enumerate(loot):
                    row = _receipt_fields(item)
                    if row.get("name"):
                        key = _json(("action", ident, index))
                        self._write_loot(row, when, action["operation"], key)
            return _read_action(self._db.execute("SELECT * FROM actions WHERE id=?", (ident,)).fetchone())

    def note_action(self, ident, detail):
        return self.finish_action(ident, None, outcome="review", detail=detail)

    def budget_spent(self, day=None):
        if isinstance(day, str):
            day = date.fromisoformat(day)
        return _budget_spent(self._db, (day or _date_time().date()).isoformat())


def _stall(runs, active_level):
    live = [row for row in runs if not row["baseline"]]
    if not live:
        return None
    session = live[0]["session"]
    route = _rank(active_level or live[0]["level"])[:3]
    succeeding = []
    failures = {}
    for row in live:
        if row["session"] != session:
            break
        rank = _rank(row["level"])
        if rank[:3] != route:
            continue
        if row["kind"] == "通关":
            succeeding.append(rank)
        elif not any(passed >= rank for passed in succeeding):
            failures.setdefault(row["level"], []).append(row)
    stalled = {key: value for key, value in failures.items() if len(value) >= 3}
    if not stalled:
        return None
    target = max(stalled, key=_rank)
    failed = stalled[target]
    return {"level": target, "count": len(failed), "first_death": failed[0]["first_death"],
            "recent": [{"seconds": row.get("seconds"), "time": row["time"], "first_death": row["first_death"]}
                       for row in failed[:3]]}


def _empty():
    return dict(
        wins=0, losses=0, baseline_wins=0, baseline_losses=0, average_seconds=None,
        best_seen=None, best_clear=None, last_result_at=None, stall=None, runs=[], loot=[], actions=[],
        pending=None, inventory={}, observations={}, recent_deaths=[],
        settlement_review=[],
    )


def snapshot(folder):
    """Read display state without creating files or mutating the active worker."""
    file = Path(folder) / "throne" / "ledger.sqlite3"
    if not file.is_file():
        return _empty()
    try:
        with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=.2)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            return _snapshot(db)
    except (sqlite3.Error, ValueError, OSError):
        return {**_empty(), "error": "王座账本暂时无法读取"}


def _snapshot(db):
    counts = {(row["kind"], row["baseline"]): row["total"] for row in db.execute(
        "SELECT kind,baseline,COUNT(*) AS total FROM runs GROUP BY kind,baseline"
    )}
    avg = db.execute("SELECT AVG(seconds) FROM runs WHERE kind='通关' AND baseline=0").fetchone()[0]
    best_clear = max((row[0] for row in db.execute("SELECT DISTINCT level FROM runs WHERE kind='通关'")),
                     key=_rank, default=None)
    runs = [_record(row) for row in db.execute("SELECT * FROM runs ORDER BY ended DESC,id DESC LIMIT 200")]
    loot = [_record(row) for row in db.execute("SELECT * FROM loot ORDER BY id DESC LIMIT 200")]
    actions = [_read_action(row) for row in db.execute("SELECT * FROM actions ORDER BY started DESC,rowid DESC LIMIT 120")]
    level = _state(db, "level", {})
    best_seen = max((level.get("best_seen"), best_clear), key=_rank)
    return dict(
        wins=counts.get(("通关", 0), 0), losses=counts.get(("战败", 0), 0),
        baseline_wins=counts.get(("通关", 1), 0), baseline_losses=counts.get(("战败", 1), 0),
        average_seconds=round(avg, 2) if avg is not None else None,
        best_seen=best_seen, best_clear=best_clear, last_result_at=runs[0]["when"] if runs else None,
        runs=runs, loot=loot, actions=actions, pending=_pending(db),
        stall=_stall(runs, level.get("level")), inventory=_state(db, "inventory", {}),
        observations=_state(db, "observations", {}), recent_deaths=_state(db, "pending_deaths", []),
        settlement_review=_state(db, "settlement_review", [])[-200:],
    )
