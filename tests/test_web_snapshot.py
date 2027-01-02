from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from deskrawl import web_snapshot as web
from deskrawl.ledger import Ledger
from deskrawl.market_quotes import target_for


class WebSnapshotTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(web._reader.cache_clear)
        self.directory = Path(temporary.name) / "runtime"
        self.now = datetime.now().replace(hour=14, minute=25, second=0, microsecond=0).astimezone()
        instant = self.now

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return instant if tz is None else instant.astimezone(tz)

        clock = patch.object(web, "datetime", FrozenDateTime)
        clock.start()
        self.addCleanup(clock.stop)

    def file(self, relative):
        path = self.directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write(self, relative, data):
        self.file(relative).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def at(self, delta=0):
        return (self.now + timedelta(minutes=delta)).isoformat()

    def observe(self, *rows):
        self.file("observer/events.jsonl").write_text(
            "".join(json.dumps(dict(game="TaskBarHero", detail="PRIVATE", **row)) + "\n" for row in rows),
            encoding="utf-8",
        )

    def view(self):
        data = web.snapshot(self.directory)
        return data, {row["id"]: row for row in data["games"]}

    def test_empty_snapshot_is_read_only_and_missing_records_are_null(self):
        data, games = self.view()
        self.assertFalse(self.directory.exists())
        self.assertFalse(data["scheduler"])
        self.assertIsNone(data["owner"])
        self.assertEqual((data["loot"], data["events"], len(data["trend"])), ([], [], 24))
        for row in games.values():
            for key in ("wins", "pickups", "items", "pending", "gold"):
                self.assertIsNone(row[key])
        self.assertIsNone(data["trend"][-1]["games"]["tbh"]["items"])
        json.dumps(data, allow_nan=False)

    def test_fast_state_redacts_private_fields_and_holds(self):
        config = {game: {"enabled": True, "paused": False, "session": "PRIVATE"} for game in web.GAMES}
        config["settings"] = {"deskrawl_auto_chests": True, "tbh_auto_corrode": True}
        self.write("v2/config.json", config)
        self.write("v2/status.json", {
            "updated_at": self.at(), "owner": "throne", "pid": 99, "token": "PRIVATE",
            "deskrawl": {"phase": "灰 4 · 战斗", "detail": "PRIVATE", "level": "炼狱 · 灰烬之冠 4",
                         "hwnd": 123, "bag_used": 0, "capacity": 60, "next_at": self.now.timestamp() + 3},
            "tbh": {"hold": True, "phase": "PRIVATE", "detail": "PRIVATE", "level": "折磨瘟疫之地 20",
                    "pollution": 0, "next_at": self.now.timestamp() + 4},
            "throne": {"last_frame_at": self.at(), "phase": "观察战场", "detail": "PRIVATE",
                       "level": "简单 10-10", "follower": 3, "follower_capacity": 20},
        })
        with patch.object(web.automation, "running", return_value=True), patch.object(web.BoardData, "snapshot") as history:
            data = web.state(self.directory)
            history.assert_not_called()
        self.assertTrue(data["scheduler"])
        self.assertEqual(data["owner"], "throne")
        desk, tbh, throne = data["games"]
        self.assertEqual((desk["phase"], desk["used"]), ("灰 4 · 战斗", 0))
        self.assertEqual((tbh["hold"], tbh["paused"], tbh["nextAt"], tbh["extra"]), (True, True, None, "污染度 0"))
        self.assertEqual(throne["extra"], "跟班 3/20")
        for private in ("PRIVATE", "hwnd", "pid", "settings", "token", "session"):
            self.assertNotIn(private, json.dumps(data))

    def test_tbh_counts_receipts_once_and_excludes_observer_baseline(self):
        old = (self.now.replace(hour=23, minute=59) - timedelta(days=1)).isoformat()
        self.observe(dict(when=self.at(-1), kind="通关", level="折磨瘟疫之地 20"),
                     dict(when=self.at(-2), kind="初见 · 通关", snapshot=True),
                     dict(when=old, kind="通关"))
        event = dict(game="tbh", kind="开箱", mode="plague20", when=self.at(-2),
                     loot_key="PRIVATE", detail="PRIVATE", evidence="PRIVATE.png", loot_items=[
                         dict(name="灵魂石碎片", kind="材料", quality="传奇", count=3, stacked=True, verified=True),
                         dict(name="名称待核", quality="新增占格", verified=False, count=2),
                     ])
        with closing(sqlite3.connect(self.file("v2/events.sqlite3"))) as db, db:
            db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, payload TEXT)")
            db.executemany("INSERT INTO events(payload) VALUES (?)", [
                (json.dumps(row),) for row in (event, event, dict(event, kind="获得", loot_key="toast"))
            ])
        data, games = self.view()
        tbh = games["tbh"]
        self.assertEqual((tbh["wins"], tbh["pickups"], tbh["items"], tbh["pending"]), (1, 1, 3, 1))
        self.assertEqual(sum(x["games"]["tbh"]["wins"] for x in data["trend"]), 2)
        self.assertEqual(data["trend"][-1]["games"]["tbh"], {"wins": 1, "items": 3})
        self.assertEqual(len(data["loot"]), 2)
        pending = next(row for row in data["loot"] if not row["verified"])
        self.assertIsNone(pending["count"])
        self.assertNotIn("PRIVATE", json.dumps(data))

    def test_throne_does_not_count_baseline_forging_or_bag_transfers_as_loot(self):
        previous_date = self.now.replace(hour=23, minute=59) - timedelta(days=1)
        cleared_at = (self.now - timedelta(minutes=1)).astimezone(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.file("v2/throne/ledger.sqlite3"))) as db, db:
            db.execute("CREATE TABLE runs(ended TEXT, kind TEXT, level TEXT, gold INTEGER, baseline INTEGER)")
            db.executemany("INSERT INTO runs VALUES (?, '通关', '简单 1-1', ?, ?)", [
                (cleared_at, 100 if i == 0 else None, 0) for i in range(205)
            ] + [(cleared_at, 900, 1)])
            db.execute("CREATE TABLE loot(when_seen TEXT, kind TEXT, data TEXT)")
            db.executemany("INSERT INTO loot VALUES (?,?,?)", [
                (self.at(-2), kind, json.dumps(dict(name="战利品", count=count, verified=verified, **extra)))
                for kind, count, verified, extra in [
                    ("获得", 5, True, {}), ("获得", 6, True, {"minute": previous_date.isoformat()}),
                    ("获得", 80, True, {"baseline": True}), ("合成产物", 9, True, {}), ("孵化", 1, True, {}),
                    ("材料净增", 7, False, {}), ("进包", 4, True, {}), ("进包", 3, False, {}),
                ]
            ])
        data, games = self.view()
        throne = games["throne"]
        self.assertEqual((throne["wins"], throne["gold"], throne["goldKnownRuns"]), (205, 100, 1))
        self.assertEqual((throne["pickups"], throne["items"], throne["pending"]), (2, 5, 1))
        self.assertEqual((throne["collectedItems"], throne["collectionPending"]), (4, 1))
        self.assertEqual(sum(x["games"]["throne"]["items"] for x in data["trend"]), 11)
        self.assertEqual(data["trend"][-1]["games"]["throne"], {"wins": 205, "items": 5, "collectedItems": 4})
        self.assertEqual({row["count"] for row in data["loot"] if row["verified"]}, {5, 6})
        self.assertEqual(len(data["events"]), 60)

    def test_desk_rollup_uses_local_verified_price_cache_only(self):
        item = dict(game="deskrawl", name="开光石", kind="材料", quality="传奇", count=2, verified=True)
        target = target_for(item)
        self.write("v2/market-cny.json", {"currency": "CNY", "entries": {
            target.key: dict(hash=target.exact, at=self.now.timestamp(), state="priced", price="¥1.50"),
        }})
        with (patch("deskrawl.ledger._now", return_value=self.at(-1)), redirect_stdout(StringIO()),
              closing(Ledger(self.directory)) as db):
            db.loot([item, dict(name="未知", quality="新增占格", count=3, verified=False)], "pickup-1")
            db.event("run", dict(map="炼狱 · 灰烬之冠 4", result="通关", gold=17))
        with patch.object(web.Prices, "_get", side_effect=AssertionError("网络请求")) as request:
            _, games = self.view()
            request.assert_not_called()
        desk = games["deskrawl"]
        self.assertEqual((desk["wins"], desk["gold"], desk["pickups"], desk["items"], desk["pending"]), (1, 17, 1, 2, 1))
        self.assertEqual((desk["marketValueFen"], desk["marketPricedItems"]), (300, 2))
