import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from deskrawl import control


class AfterSpace(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.session=self.root/'session.json'
        self.key='a'*32
        self.contents=dict(id=self.key,no_space=True,stage='native',used=47)
        self.session.write_text(json.dumps(self.contents),encoding='utf-8')

    def test_preserves_archived_partial_receipt(self):
        control.archive_overflow(self.root,self.key)
        archive=self.root/'trips'/self.key/'warehouse-full.json'
        self.assertFalse(self.session.exists())
        self.assertEqual(json.loads(archive.read_text()),self.contents)
        with self.assertRaises(ValueError):
            control.archive_overflow(self.root,self.key)

    def test_changed_session_and_unfinished_steps_cannot_be_discarded(self):
        for updates in (dict(id='../x'), dict(id='b'*32), dict(stage='return'),
                        dict(stage='hold'),dict(stage='farm'),dict(no_space=False)):
            value=self.contents|updates
            self.session.write_text(json.dumps(value),encoding='utf-8')
            with self.assertRaises(ValueError):
                control.archive_overflow(self.root,self.key)
            self.assertEqual(json.loads(self.session.read_text()),value)

    def test_normal_start_does_not_resume_a_full_warehouse(self):
        with patch.object(control,'RUNTIME',self.root),patch.object(control,'active',return_value=False), \
                patch.object(control.subprocess,'Popen') as launch:
            self.assertIn('不收存',control.start())
            launch.assert_not_called()
            self.assertTrue(self.session.exists())

    def test_rearm_is_unavailable_while_worker_is_active(self):
        with patch.object(control,'RUNTIME',self.root),patch.object(control,'active',return_value=True), \
                patch.object(control.subprocess,'Popen') as launch:
            self.assertIn('先停止',control.start(after_space=True))
            launch.assert_not_called()
            self.assertTrue(self.session.exists())
