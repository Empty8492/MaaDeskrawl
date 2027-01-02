import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from deskrawl.desktop_board import BoardAPI, _appearance_background, open_board


class BoardAppearanceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_round_trips_each_mode_with_existing_preferences(self):
        api = BoardAPI(self.directory)
        for appearance in ('light', 'dark', 'system'):
            with self.subTest(appearance=appearance):
                values = {'appearance': appearance, 'compact': True, 'interval': 15}
                self.assertTrue(api.save_preferences(values))
                self.assertEqual(BoardAPI(self.directory).preferences(), values)

    def test_ignores_invalid_modes_and_preserves_legacy_settings(self):
        api = BoardAPI(self.directory)
        for appearance in ('invalid', None, {'look': 'dark'}):
            with self.subTest(appearance=appearance):
                self.assertTrue(api.save_preferences({'appearance': appearance, 'quiet': True}))
                self.assertEqual(api.preferences(), {'quiet': True})

    def test_desktop_window_receives_saved_appearance_before_navigation(self):
        page = self.directory / 'board-ui' / 'dist' / 'index.html'
        page.parent.mkdir(parents=True)
        page.touch()
        api = BoardAPI(self.directory / 'runtime')
        webview = MagicMock()
        with (
            patch('deskrawl.desktop_board.BASE', self.directory),
            patch('deskrawl.desktop_board.UI', page),
            patch.dict('sys.modules', {'webview': webview}),
        ):
            open_board(readonly=True, hidden=True)
            default = webview.create_window.call_args.kwargs
            self.assertEqual(default['url'], f'{page.as_uri()}#appearance=light')
            self.assertEqual(default['background_color'], '#f2f5fa')
            self.assertEqual(default['js_api'].preferences(), {})
            api.save_preferences({'appearance': 'dark'})
            open_board(readonly=True, hidden=True)
        kwargs = webview.create_window.call_args.kwargs
        self.assertEqual(kwargs['url'], f'{page.as_uri()}#appearance=dark')
        self.assertEqual(kwargs['background_color'], '#111a29')
        self.assertEqual(kwargs['js_api'].preferences(), {'appearance': 'dark'})

    def test_system_background_reads_windows_apps_appearance(self):
        registry = MagicMock()
        with patch.dict('sys.modules', {'winreg': registry}):
            registry.QueryValueEx.return_value = (0, 4)
            self.assertEqual(_appearance_background('system'), '#111a29')
            registry.QueryValueEx.return_value = (1, 4)
            self.assertEqual(_appearance_background('system'), '#f2f5fa')
        self.assertEqual(registry.QueryValueEx.call_args.args[1], 'AppsUseLightTheme')


if __name__ == '__main__':
    unittest.main()
