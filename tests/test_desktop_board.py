import codecs
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from contextlib import ExitStack

from deskrawl import desktop_board
from deskrawl.desktop_board import BoardAPI


class BoardAPITests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.directory = self.root / "测试账本"
        self.api = BoardAPI(self.directory)

    def test_snapshot_returns_data_only_when_revision_changes(self):
        with patch.object(self.api._art, "for_names", return_value={}) as artwork:
            first = self.api.snapshot()
            self.assertFalse(first["data"]["flags"]["paused"])
            self.assertFalse(first["data"]["readonly"])
            self.assertEqual(self.api.snapshot(first["revision"]), {"revision": first["revision"]})
            self.directory.mkdir()
            (self.directory / "PAUSE").touch()
            second = self.api.snapshot(first["revision"])
            self.assertNotEqual(second["revision"], first["revision"])
            self.assertTrue(second["data"]["flags"]["paused"])
            self.assertEqual(self.api.snapshot(second["revision"]), {"revision": second["revision"]})
            artwork.assert_called_once_with(set())
            json.dumps(second, allow_nan=False)

    def test_icons_retry_after_transient_read_error(self):
        with patch.object(self.api._art, "for_names", side_effect=[OSError("忙"), {}]):
            first = self.api.snapshot()
            self.assertIn("部分物品缩略图暂不可用", first["data"]["warnings"])
            retry = self.api.snapshot(first["revision"])
            self.assertEqual(retry["data"]["warnings"], [])
            self.assertNotIn("data", self.api.snapshot(retry["revision"]))

    def test_preferences_round_trip_and_validate_known_options(self):
        self.assertEqual(self.api.preferences(), {})
        self.assertFalse(self.api.save_preferences(["意外格式"]))
        self.assertFalse(self.directory.exists())
        self.assertTrue(self.api.save_preferences(dict(
            compact=True, quiet=False, collapsed=True, interval=15, path="../不应写入")))
        expected = {"compact": True, "quiet": False, "collapsed": True, "interval": 15}
        self.assertEqual(BoardAPI(self.directory).preferences(), expected)
        self.assertEqual(set(path.name for path in self.directory.iterdir()), {"board-preferences.json"})
        self.assertTrue(self.api.save_preferences({"compact": 1, "quiet": "true", "collapsed": False, "interval": 9}))
        self.assertEqual(self.api.preferences(), {"collapsed": False})
        (self.directory / "board-preferences.json").write_text("[1,2]", encoding="utf-8")
        self.assertEqual(self.api.preferences(), {})
        (self.directory / "board-preferences.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.api.preferences(), {})

    def test_csv_round_trip_with_chinese_excel_fields_and_formula_protection(self):
        fields = ["名称", "说明", "空值", "实际金币", "等号", "加号", "负号", "命令",
                  "制表符", "回车", "换行开头"]
        values = ["银骑士板甲", '已核实,"出售"\n第 8 格', None, 332, "=1+1", "   +1",
                  "-2+4", "@SUM(A1)", "\t中文", "\r中文", "\n中文"]
        reply = self.api.export_csv("sales", [fields, values])
        self.assertTrue(reply["ok"])
        path = self.directory / "exports" / reply["filename"]
        self.assertEqual(path.parent.resolve(), (self.directory / "exports").resolve())
        self.assertTrue(path.name.startswith("出售实绩-"))
        self.assertTrue(path.read_bytes().startswith(codecs.BOM_UTF8))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            header, row = list(csv.reader(stream))
        self.assertEqual(header, fields)
        self.assertEqual(row[:4], [values[0], values[1], "", "332"])
        self.assertEqual(row[4:], ["'" + text for text in values[4:]])

    def test_unknown_export_and_no_rows_never_create_files(self):
        for label, rows in (("sales", []), ("sales", ["行"]), ("../../file", [["格"]])):
            with self.subTest(label=label, rows=rows):
                self.assertFalse(self.api.export_csv(label, rows)["ok"])
        self.assertFalse(self.directory.exists())

    def test_readonly_prevents_writes_folder_open_and_all_controls_even_for_primary_path(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(desktop_board, "BASE", self.root))
            launch = stack.enter_context(patch.object(desktop_board.os, "startfile", create=True))
            controls = [
                stack.enter_context(patch(f"deskrawl.control.{name}"))
                for name in ("active", "start", "resume")
            ]
            observer = Mock()
            stack.enter_context(patch.dict("sys.modules", {"deskrawl.observer": observer}))
            primary = self.root / "runtime"
            api = BoardAPI(primary, readonly=True)
            with patch.object(api._art, "for_names", return_value={}):
                self.assertTrue(api.snapshot()["data"]["readonly"])
            self.assertFalse(api.save_preferences({"compact": True}))
            self.assertFalse(api.export_csv("items", [["名称"], ["短弓"]])["ok"])
            self.assertFalse(api.open_exports())
            for action in ("start-gray", "pause-gray", "resume-gray", "stop-gray", "start-observer", "stop-observer"):
                with self.subTest(action=action):
                    self.assertFalse(api.request(action)["ok"])
            launch.assert_not_called()
            for control_call in controls:
                control_call.assert_not_called()
            observer.launch.assert_not_called()
            self.assertFalse(primary.exists())

    def test_nonprimary_directory_cannot_dispatch_any_game_or_observer_control(self):
        # Patch BASE, so a failed directory check still cannot address the user's real runtime.
        with patch.object(desktop_board, "BASE", self.root), \
                patch("deskrawl.control.active") as active, patch("deskrawl.control.start") as start, \
                patch("deskrawl.control.resume") as resume, \
                patch.dict("sys.modules", {"deskrawl.observer": Mock()}) as modules:
            for action in ("start-gray", "pause-gray", "resume-gray", "stop-gray", "start-observer", "stop-observer", "bogus"):
                with self.subTest(action=action):
                    self.assertFalse(self.api.request(action)["ok"])
            modules["deskrawl.observer"].launch.assert_not_called()
            active.assert_not_called()
            start.assert_not_called()
            resume.assert_not_called()
            self.assertFalse(self.directory.exists())


if __name__ == "__main__":
    unittest.main()
