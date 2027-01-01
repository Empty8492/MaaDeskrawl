import io
import json
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from deskrawl.automation import Journal, history


class JournalContentionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.folder / "events.sqlite3"
        self.pending = self.folder / "events-pending"
        self.journal = Journal(self.folder)
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def wait_for_events(self, details):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            events = history(self.folder)
            if [event["detail"] for event in reversed(events)] == details and not list(self.pending.glob("*.json")):
                return
            time.sleep(.025)
        self.assertEqual([event["detail"] for event in reversed(history(self.folder))], details)
        self.assertEqual(list(self.pending.glob("*.json")), [])

    def test_reader_blocks_commit_and_pending_events_replay_in_order(self):
        with closing(sqlite3.connect(self.database, timeout=0)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM events").fetchone()
            with closing(sqlite3.connect(self.database, timeout=0)) as probe:
                probe.execute("INSERT INTO events(payload) VALUES ('{}')")
                with self.assertRaises(sqlite3.OperationalError) as error:
                    probe.commit()
                self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                self.assertTrue(probe.in_transaction)

            started = time.monotonic()
            self.journal.record("deskrawl", "release", "first")
            self.journal.record("tbh", "operation", "second", count=2)
            self.assertLess(time.monotonic() - started, 1)
            self.assertEqual(len(list(self.pending.glob("*.json"))), 2)
            self.assertEqual(reader.execute("SELECT count(*) FROM events").fetchone()[0], 0)

        self.wait_for_events(["first", "second"])
        events = list(reversed(history(self.folder)))
        self.assertEqual(events[1]["count"], 2)
        self.assertEqual([json.loads(line) for line in self.output.getvalue().splitlines()], events)

    def test_replaying_a_committed_pending_file_is_idempotent(self):
        with closing(sqlite3.connect(self.database, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.journal.record("deskrawl", "release", "once")
            pending_file, = self.pending.glob("*.json")
            saved = pending_file.read_bytes()

        self.wait_for_events(["once"])
        # Reproduce the file left behind by an exit between commit and deletion.
        pending_file.write_bytes(saved)
        Journal(self.folder)
        self.wait_for_events(["once"])

    def test_pending_event_survives_exit_and_recovers_on_startup(self):
        script = (
            "import sys\n"
            "from pathlib import Path\n"
            "from deskrawl.automation import Journal\n"
            "Journal(Path(sys.argv[1])).record('deskrawl', 'release', 'after restart')\n"
        )
        with closing(sqlite3.connect(self.database, timeout=0)) as writer:
            writer.execute("BEGIN EXCLUSIVE")
            subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-c", script, str(self.folder)],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=20, check=True,
            )
            self.assertEqual(len(list(self.pending.glob("*.json"))), 1)

        Journal(self.folder)
        self.wait_for_events(["after restart"])

    def test_tbh_receipt_retry_is_idempotent_while_pending(self):
        with closing(sqlite3.connect(self.database, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.journal.record("tbh", "receipt", "original", loot_key="receipt-key")
            self.journal.record("tbh", "receipt", "retry", loot_key="receipt-key")
            self.assertEqual(history(self.folder), [])

        self.wait_for_events(["original"])
        self.journal.record("tbh", "receipt", "after replay", loot_key="receipt-key")
        self.assertEqual([event["detail"] for event in history(self.folder)], ["original"])

    def test_unrelated_sqlite_error_is_raised(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DROP TABLE events")

        with self.assertRaisesRegex(sqlite3.OperationalError, "no such table"):
            self.journal.record("deskrawl", "release", "cannot write")
        self.assertEqual(list(self.pending.glob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
