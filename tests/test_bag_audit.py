"""Replay the dated, read-only town and merchant captures."""
from types import SimpleNamespace
import sqlite3
import unittest
import json

from deskrawl import bag_audit as audit, merchant, vision
from deskrawl.lootreader import LootReader
from deskrawl.device import DATA


class BagEvidence(unittest.TestCase):
    def test_proof_requires_all_batches_and_unchanged_slots(self):
        trip = "4b9dbe23659b42cb844d16f482386d51"
        evidence = DATA/"trips"/trip
        file = DATA/"ledger.sqlite3"
        if not file.is_file() or not (evidence/"stash-2-after.png").is_file():
            self.skipTest("未安装对应实机样本")
        db=sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)
        self.addCleanup(db.close)
        receipts=[json.loads(d) for d, in db.execute(
            "SELECT data FROM events WHERE kind='store' AND event_key IN (?,?)",
            (trip+"stash-1",trip+"stash-2"))]
        s=dict(id=trip,mode="rift50",baseline=list(range(5)),protected_baseline=list(range(5)),
               returned=True,receipts=receipts)
        # Replay precisely the first 23 pickup batches seen before the
        # sale. The real ledger now also includes the later town pickup.
        history=sqlite3.connect(":memory:")
        self.addCleanup(history.close)
        history.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, event_key TEXT, kind TEXT, data TEXT)")
        history.executemany("INSERT INTO events VALUES(?,?,?,?)", db.execute(
            "SELECT id,event_key,kind,data FROM events WHERE kind='pickup' AND event_key LIKE ? ORDER BY id",
            (trip+"-0-%",)))
        self.assertEqual(history.execute("SELECT count(*) FROM events").fetchone()[0],23)
        app=SimpleNamespace(evidence=evidence,session=s,reader=LootReader(),last_count=58,
                            db=SimpleNamespace(_db=history))
        town=audit.load_picture(evidence/"stash-2-after.png",vision.SHAPE)
        shop=merchant.normalized(audit.load_picture(DATA/"v2/probe/shop-recheck.png",vision.SHAPE))
        proof=audit.replay(app,town)
        self.assertEqual(len(proof),53)
        self.assertNotIn("10",proof)
        self.assertNotIn("55",proof)
        self.assertTrue(audit.matches_counter(town,shop))
        wrong=town.copy()
        wrong[890:935,525:568]=town[890:935,571:614]
        self.assertFalse(audit.matches_counter(wrong,shop))
        self.assertIsNone(audit.replay(app,wrong))
        app.db._db=db
        self.assertIsNone(audit.replay(app,town))  # later pickup, cannot reuse old evidence
        app.db._db=history
        s["receipts"]=receipts[:1]
        self.assertIsNone(audit.replay(app,town))
        s.update(receipts=receipts,baseline=list(range(6)))
        self.assertIsNone(audit.replay(app,town))
