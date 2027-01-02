import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from deskrawl import web_auth


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class WebCredentialTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory())) / "web-console"
        self.file = self.directory / "credentials.json"

    def test_initialization_persists_only_the_hash_and_protected_password(self):
        web_auth.ensure(self.directory)
        password = web_auth.reveal(self.directory)
        generation = web_auth.generation(self.directory)

        self.assertTrue(re.fullmatch(r"[2-9A-HJ-KM-NP-Z]{6}(?:-[2-9A-HJ-KM-NP-Z]{6}){3}", password))
        for path in self.directory.iterdir():
            self.assertFalse(password.encode("ascii") in path.read_bytes())

        wrong = ("3" if password[0] == "2" else "2") + password[1:]
        self.assertTrue(web_auth.verify(self.directory, password))
        self.assertFalse(web_auth.verify(self.directory, wrong))
        self.assertFalse(web_auth.verify(self.directory, "非 ASCII 输入"))

        web_auth.ensure(self.directory)
        self.assertEqual(web_auth.generation(self.directory), generation)
        self.assertTrue(web_auth.verify(self.directory, password))

    def test_rotation_replaces_password_and_invalidates_session_generation(self):
        web_auth.ensure(self.directory)
        old_password = web_auth.reveal(self.directory)
        old_generation = web_auth.generation(self.directory)

        web_auth.rotate(self.directory)

        self.assertNotEqual(web_auth.generation(self.directory), old_generation)
        self.assertFalse(web_auth.verify(self.directory, old_password))
        self.assertTrue(web_auth.verify(self.directory, web_auth.reveal(self.directory)))

    def test_corrupt_record_is_rejected_without_resetting_it(self):
        web_auth.ensure(self.directory)
        record = json.loads(self.file.read_bytes())
        record["generation"] = "1" * 32
        damaged = json.dumps(record).encode("ascii")
        self.file.write_bytes(damaged)

        for action in (web_auth.ensure, web_auth.reveal, web_auth.rotate, web_auth.generation):
            with self.subTest(action=action.__name__), self.assertRaises(web_auth.CredentialError):
                action(self.directory)
        with self.assertRaises(web_auth.CredentialError):
            web_auth.verify(self.directory, "invalid")
        self.assertTrue(self.file.read_bytes() == damaged)

    def test_failed_rotation_preserves_existing_credentials(self):
        web_auth.ensure(self.directory)
        generation = web_auth.generation(self.directory)

        with patch.object(Path, "replace", side_effect=PermissionError):
            with self.assertRaises(web_auth.CredentialError):
                web_auth.rotate(self.directory)

        self.assertEqual(web_auth.generation(self.directory), generation)
        self.assertEqual(list(self.directory.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
