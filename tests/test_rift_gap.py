"""Rift accounting with independent evidence, no game input."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from deskrawl.ledger import Ledger
from deskrawl.rift_receipt import missed_clear
from deskrawl.rift_worker import DeskWorker


class MissingClearTests(TestCase):
    def setUp(self):
        self.runs=[
            ('rift-'+str(i)*32, stamp,
             dict(mode='rift50',tier=50,result='通关',cumulative=count,total_seconds=total))
            for i,(stamp,count,total) in enumerate([(10,7,620),(195,9,801),(286,10,890)],1)
        ]

    def test_one_gap_needs_the_entire_series_and_exact_balance_delta(self):
        self.assertEqual(missed_clear(self.runs,2,9)['cumulative'],8)
        for actual,observed,decrease in [(self.runs,2,6),(self.runs,2,10),
                                         (self.runs,1,6),(self.runs[:2],1,6)]:
            self.assertIsNone(missed_clear(actual,observed,decrease))
        for change in (dict(result='失败'),dict(mode='gray4'),dict(tier=51),
                       dict(cumulative=8),dict(cumulative=10),dict(total_seconds=940),
                       dict(total_seconds=None)):
            runs=self.runs.copy()
            key,stamp,data=runs[1]
            runs[1]=(key,stamp,{**data,**change})
            self.assertIsNone(missed_clear(runs,2,9))
        self.runs[-1][2]['cumulative']=11
        self.assertIsNone(missed_clear(self.runs,2,9))

    def test_verified_gap_is_recorded_once_without_inventing_duration(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            db=Ledger(folder)
            try:
                for key,stamp,data in self.runs:
                    db.event('run',data,key)
                    (folder/(key+'.png')).touch()
                    with db._db:
                        db._db.execute("UPDATE events SET created_at=? WHERE event_key=?",
                                       (f"2026-01-01T00:{stamp//60:02}:{stamp%60:02}+00:00",key))
                worker=SimpleNamespace(db=db,folder=folder,state={},emit=Mock(),_save=Mock(),
                    farm=SimpleNamespace(session=dict(stage='farm',start=1),dev=Mock()),
                    route=dict(win_key='3'*32))
                for _ in range(2):
                    worker.route['skull_balance']=dict(balance=100,clears=2)
                    DeskWorker._record_skull_balance(worker,91)
                recent=db.recent_runs(10)
                self.assertEqual(len(recent),4)
                self.assertEqual(recent[-1][2]['cumulative'],8)
                self.assertIsNone(recent[-1][2]['duration'])
                self.assertEqual(len([c for c in worker.emit.call_args_list if c.args[0]=='通关']),1)
                self.assertEqual(worker.farm.dev.mock_calls,[])
            finally:
                db.close()
