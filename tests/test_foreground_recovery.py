"""Exercise foreground arbitration with simulated HWNDs and no desktop input."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from deskrawl import focus


class ForegroundRecovery(unittest.TestCase):
    def setUp(self):
        self.fg = 77
        self.tick = 1
        self.pos = (12, 34)
        self.now = 1000
        self.dialogs = []
        self.hidden = set()
        self.cloaked = set()
        self.allowed = True
        self.return_allowed = True
        self.cls = 'OtherWindow'
        self.game_class = 'UnityWndClass'
        self.held = set()
        self.user = Mock()
        self.user.FindWindowExW.side_effect = self.next_dialog
        self.user.GetForegroundWindow.side_effect = lambda: self.fg
        self.user.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key in self.held else 0
        self.user.GetWindowTextW.side_effect = self.window_text
        self.user.IsWindowEnabled.return_value = True
        self.user.IsWindowVisible.side_effect = lambda h: h not in self.hidden
        self.user.IsIconic.return_value = False
        self.user.SetCursorPos.side_effect = self.set_cursor
        self.move = Mock(side_effect=self.move_cursor)
        self.locate = Mock(return_value=None)
        self.patch(focus, 'USER', self.user)
        self.patch(focus, '_dwm_attribute', self.get_cloak)
        self.patch(focus, 'window_class', lambda h: self.game_class if h == 11 else self.cls)
        self.patch(focus, 'input_stamp', lambda: self.tick)
        self.patch(focus, 'pointer', lambda: self.pos)
        self.patch(focus, 'idle_seconds', lambda: 90)
        self.patch(focus, 'process_id', lambda h: h)
        self.patch(focus, '_move_to_screen', self.move)
        self.patch(focus.tbh_vision, 'locate', self.locate)
        self.patch(focus.time, 'sleep', Mock())
        self.patch(focus.time, 'monotonic', lambda: self.now)
        self.dev = Mock(hwnd=11, pid=11)
        self.dev.front.side_effect = lambda: self.fg == self.dev.hwnd
        self.lease = focus.Lease(lambda dev: self.allowed, lambda: self.return_allowed)
        self.settings = dict(focus='global', idle_seconds=50, restore=True)

    def patch(self, owner, attr, value):
        patcher = patch.object(owner, attr, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def next_dialog(self, parent, previous, cls, title):
        self.assertIsNone(parent)
        self.assertEqual(cls, 'Shell_SystemDialog')
        index = self.dialogs.index(previous) + 1 if previous else 0
        return self.dialogs[index] if index < len(self.dialogs) else None

    def get_cloak(self, hwnd, attr, out, size):
        self.assertEqual(attr, 14)
        out._obj.value = int(hwnd in self.cloaked)
        return 0

    def begin(self):
        self.lease.begin([self.dev.hwnd], self.settings)

    def activate(self, hwnd, *args):
        self.fg = hwnd

    def window_text(self, hwnd, output, length):
        output.value = self.dev.game if hwnd == self.dev.hwnd else 'Other app'
        return len(output.value)

    def set_cursor(self, x, y):
        self.pos = (x, y)
        return True

    def move_cursor(self, x, y):
        self.set_cursor(x, y)
        self.tick += 1

    def game(self, name):
        self.dev.game = name
        self.dev.control = True
        self.dev.origin, self.dev.size = (100, 200), (800, 500)
        self.dev.geometry.return_value = (self.dev.origin, self.dev.size)
        self.dev.frame.return_value = SimpleNamespace(shape=(500, 800, 3))
        self.dev.point.side_effect = lambda xy: SimpleNamespace(x=xy[0] + 100, y=xy[1] + 200)
        self.dev.owns.side_effect = lambda xy: self.dev.front()

    def panel(self, name='panels-expand'):
        self.game('TaskBarHero')
        self.locate.side_effect = lambda frame, key, region, score: (400, 420) if key == name else None

    def assert_no_game_input(self):
        self.assertEqual(self.dev.ctrl.mock_calls, [])
        self.dev.click.assert_not_called()
        self.dev.scroll.assert_not_called()
        self.user.SendInput.assert_not_called()

    def assert_no_input(self):
        self.assert_no_game_input()
        self.move.assert_not_called()
        self.user.SetCursorPos.assert_not_called()

    def test_visible_shell_dialog_blocks_even_when_game_foreground(self):
        self.fg = self.dev.hwnd
        self.dialogs = [80, 81, 82]
        self.hidden.add(80)
        self.cloaked.add(81)
        with self.assertRaisesRegex(focus.FocusUnavailable, '系统对话框'):
            self.begin()
        self.dialogs.remove(82)
        self.begin()
        self.lease.take(self.dev)
        self.assertIs(self.lease.owner, self.dev)
        self.user.SetForegroundWindow.assert_not_called()
        self.user.SwitchToThisWindow.assert_not_called()
        self.assert_no_input()

    def test_new_dialog_blocks_before_switch_and_after_acquisition(self):
        self.begin()
        self.dialogs = [90]
        with self.assertRaisesRegex(focus.FocusUnavailable, '系统对话框'):
            self.lease.take(self.dev)
        self.user.SetForegroundWindow.assert_not_called()
        self.dialogs.clear()
        self.begin()
        self.user.SetForegroundWindow.side_effect = self.activate
        self.lease.take(self.dev)
        self.dialogs.append(91)
        with self.assertRaisesRegex(focus.Blocked, '系统对话框'):
            self.lease.check(self.dev)
        self.assertTrue(self.lease.interrupted)
        self.assertFalse(self.lease.finish())
        self.user.SetForegroundWindow.assert_called_once_with(11)
        self.assert_no_input()

    def test_transient_standard_dialog_denial_backs_off_then_retries(self):
        self.cls = '#32770'
        self.begin()
        with self.assertRaisesRegex(focus.FocusUnavailable, '#32770'):
            self.lease.take(self.dev)
        self.begin()
        with self.assertRaises(focus.FocusUnavailable):
            self.lease.take(self.dev)
        self.user.SetForegroundWindow.assert_called_once_with(11)
        self.now += 121
        self.user.SetForegroundWindow.side_effect = self.activate
        self.begin()
        self.lease.take(self.dev)
        self.assertIs(self.lease.owner, self.dev)
        self.user.SwitchToThisWindow.assert_not_called()
        self.assert_no_input()

    def test_denied_normal_foreground_never_moves_pointer(self):
        self.begin()
        with self.assertRaises(focus.FocusUnavailable):
            self.lease.take(self.dev)
        self.assertFalse(self.lease.finish())
        self.user.SetForegroundWindow.assert_called_once_with(11)
        self.user.SwitchToThisWindow.assert_called_once_with(11, False)
        self.assert_no_input()

    def test_fail_closed_if_dwm_cannot_confirm_dialog_is_cloaked(self):
        self.dialogs = [80]
        self.patch(focus, '_dwm_attribute', lambda *args: -1)
        self.assertTrue(focus.system_dialog_open())
        self.user.IsIconic.return_value = True
        self.assertFalse(focus.system_dialog_open())

    def test_manual_takeover_or_permission_change_while_switching(self):
        for event in ('user', 'foreground', 'stop', 'system dialog', 'pid changed'):
            with self.subTest(event=event):
                self.fg, self.tick, self.allowed = 77, 1, True
                self.dialogs.clear()
                self.hidden.clear()
                def intervene(_):
                    if event == 'user': self.tick += 1
                    if event == 'foreground': self.fg = 22
                    if event == 'stop': self.allowed = False
                    if event == 'system dialog': self.dialogs.append(90)
                    if event == 'pid changed': self.dev.pid = 111
                self.dev.pid = 11
                self.user.SetForegroundWindow.side_effect = intervene
                self.begin()
                with self.assertRaises(focus.Blocked):
                    self.lease.take(self.dev)
                self.assertIsNone(self.lease.owner)
                self.user.SwitchToThisWindow.assert_not_called()
                self.assert_no_input()

    def test_guarded_native_fallback_and_release(self):
        self.user.SwitchToThisWindow.side_effect = self.activate
        self.begin()
        self.lease.take(self.dev)
        self.assertTrue(self.lease.finish())
        self.assertEqual(self.user.SwitchToThisWindow.call_args_list,
                         [call(11, False), call(77, False)])
        self.assert_no_input()

    def test_release_honors_fresh_stop_or_restore_setting(self):
        self.user.SetForegroundWindow.side_effect = self.activate
        self.begin()
        self.lease.take(self.dev)
        self.return_allowed = False
        self.assertFalse(self.lease.finish())
        self.user.SetForegroundWindow.assert_called_once_with(11)
        self.user.SwitchToThisWindow.assert_not_called()
        self.assert_no_input()

    def test_deskrawl_is_raised_after_foreground_grant(self):
        self.game('Deskrawl')
        self.user.SwitchToThisWindow.side_effect = self.activate
        raised = False

        def bring_to_top(hwnd):
            nonlocal raised
            self.assertEqual(self.fg, hwnd)
            raised = True
            return True

        self.user.BringWindowToTop.side_effect = bring_to_top
        self.dev.owns.side_effect = lambda xy: raised
        self.begin()
        self.assertFalse(self.dev.owns((340, 420)))
        self.lease.take(self.dev)
        self.assertTrue(self.dev.owns((340, 420)))
        self.user.SetForegroundWindow.assert_called_once_with(11)
        self.user.SwitchToThisWindow.assert_called_once_with(11, False)
        self.user.BringWindowToTop.assert_called_once_with(11)
        self.assertIs(self.lease.owner, self.dev)
        self.assert_no_input()

    def test_deskrawl_can_already_have_foreground_below_other_apps(self):
        self.game('Deskrawl')
        self.fg = self.dev.hwnd
        self.begin()
        self.lease.take(self.dev)
        self.user.BringWindowToTop.assert_called_once_with(11)
        self.user.SetForegroundWindow.assert_not_called()
        self.user.SwitchToThisWindow.assert_not_called()
        self.assert_no_input()

    def test_deskrawl_raise_failure_leaves_task_pending(self):
        self.game('Deskrawl')
        self.user.SetForegroundWindow.side_effect = self.activate
        self.user.BringWindowToTop.return_value = False
        self.begin()
        with self.assertRaisesRegex(focus.FocusUnavailable, '已移到前面'):
            self.lease.take(self.dev)
        self.assertIsNone(self.lease.owner)
        self.assert_no_input()

    def test_native_dialog_never_causes_raise_or_probe(self):
        for game in ('Deskrawl', 'TaskBarHero'):
            with self.subTest(game=game):
                self.game(game)
                self.fg = 77
                self.cls = '#32770'
                self.user.SetForegroundWindow.side_effect = self.activate if game == 'Deskrawl' else None
                self.begin()
                if game == 'Deskrawl':
                    self.lease.take(self.dev)
                else:
                    with self.assertRaises(focus.FocusUnavailable):
                        self.lease.take(self.dev)
                self.user.BringWindowToTop.assert_not_called()
                self.user.SwitchToThisWindow.assert_not_called()
                self.dev.frame.assert_not_called()
                self.assert_no_input()

    def test_held_normal_key_or_wrong_game_class_prevents_recovery(self):
        self.panel()
        self.game_class = 'DifferentWindow'
        self.begin()
        with self.assertRaisesRegex(focus.FocusUnavailable, 'Unity'):
            self.lease.take(self.dev)
        self.game_class = 'UnityWndClass'
        self.held.add(65)
        self.begin()
        with self.assertRaisesRegex(focus.Blocked, '人工输入'):
            self.lease.take(self.dev)
        self.assertTrue(self.lease.interrupted)
        self.user.SetForegroundWindow.assert_not_called()
        self.user.SwitchToThisWindow.assert_not_called()
        self.user.BringWindowToTop.assert_not_called()
        self.dev.frame.assert_not_called()
        self.assert_no_input()

    def test_human_motion_during_permission_check_prevents_activation(self):
        self.game('Deskrawl')

        def permit_with_motion(dev):
            self.pos = (13, 34)
            return True

        self.lease.permitted = permit_with_motion
        self.begin()
        with self.assertRaisesRegex(focus.Blocked, '用户输入变化'):
            self.lease.take(self.dev)
        self.assertTrue(self.lease.interrupted)
        self.user.SetForegroundWindow.assert_not_called()
        self.user.BringWindowToTop.assert_not_called()
        self.assert_no_input()

    def test_tbh_moves_to_verified_toggle_then_retries(self):
        for anchor in ('panels-expand', 'panels-collapse', 'same position'):
            with self.subTest(anchor=anchor):
                self.panel(anchor)
                if anchor == 'same position':
                    self.locate.side_effect = None
                    self.locate.return_value = (400, 420)
                self.fg, self.pos = 77, (12, 34)
                history = Mock()
                history.attach_mock(self.user.SetForegroundWindow, 'request_foreground')
                history.attach_mock(self.user.SwitchToThisWindow, 'native_fallback')
                history.attach_mock(self.move, 'move')
                history.attach_mock(focus.time.sleep, 'wait')

                def after_verified_motion(hwnd):
                    if self.pos == (500, 620):
                        self.activate(hwnd)

                self.user.SetForegroundWindow.side_effect = after_verified_motion
                self.locate.reset_mock()
                self.dev.owns.reset_mock()
                self.begin()
                self.lease.take(self.dev)
                self.assertEqual(history.mock_calls, [
                    call.request_foreground(11), call.wait(.3),
                    call.native_fallback(11, False), call.wait(.35),
                    call.move(500, 620), call.wait(.4), call.request_foreground(11), call.wait(.3),
                ])
                frame = self.dev.frame.return_value
                self.assertEqual(self.locate.call_args_list, [
                    call(frame, 'panels-expand', (0, 270, 800, 500), .97),
                    call(frame, 'panels-collapse', (0, 270, 800, 500), .97),
                ])
                self.dev.owns.assert_called_once_with((400, 420))
                self.assertIs(self.lease.owner, self.dev)
                self.user.SetCursorPos.assert_not_called()
                self.user.BringWindowToTop.assert_not_called()
                self.assert_no_game_input()

    def test_missing_or_ambiguous_toggle_never_moves_cursor(self):
        self.game('TaskBarHero')
        for matches in [(None, None), ((200, 400), (400, 420))]:
            with self.subTest(matches=matches):
                self.locate.side_effect = matches
                self.begin()
                with self.assertRaises(focus.FocusUnavailable):
                    self.lease.take(self.dev)
                self.assertIsNone(self.lease.owner)
                self.assert_no_input()

    def test_tbh_denied_retry_or_foreign_landing_restores_cursor(self):
        for foreign_landing in (False, True):
            with self.subTest(foreign_landing=foreign_landing):
                self.panel()
                self.fg, self.pos = 77, (12, 34)
                self.move.reset_mock()
                self.user.SetCursorPos.reset_mock()
                self.user.SetForegroundWindow.reset_mock()
                self.dev.owns.side_effect = None
                self.dev.owns.return_value = False
                self.user.SetForegroundWindow.side_effect = (
                    lambda hwnd: self.activate(hwnd) if foreign_landing and self.pos == (500, 620) else None
                )
                self.begin()
                with self.assertRaises(focus.FocusUnavailable):
                    self.lease.take(self.dev)
                self.assertIsNone(self.lease.owner)
                self.move.assert_called_once_with(500, 620)
                self.user.SetCursorPos.assert_called_once_with(12, 34)
                self.assertEqual(self.pos, (12, 34))
                self.assertTrue(self.lease.quiet())
                self.assertEqual(self.user.SetForegroundWindow.call_args_list, [call(11), call(11)])
                self.assert_no_game_input()

    def test_tbh_target_loss_still_restores_cursor_to_unchanged_foreground(self):
        self.panel()

        def hide_target(seconds):
            if seconds == .4:
                self.hidden.add(11)

        focus.time.sleep.side_effect = hide_target
        self.begin()
        with self.assertRaisesRegex(focus.Blocked, '目标游戏不可用'):
            self.lease.take(self.dev)
        self.assertIsNone(self.lease.owner)
        self.assertEqual(self.fg, 77)
        self.user.SetForegroundWindow.assert_called_once_with(11)
        self.user.SetCursorPos.assert_called_once_with(12, 34)
        self.assert_no_game_input()

    def test_tbh_rechecks_window_geometry_and_input_after_frame(self):
        self.panel()

        def moved_window():
            self.dev.geometry.return_value = ((104, 200), self.dev.size)
            return self.dev.frame.return_value

        self.dev.frame.side_effect = moved_window
        self.begin()
        with self.assertRaises(focus.FocusUnavailable):
            self.lease.take(self.dev)
        self.assert_no_input()

        self.user.SetForegroundWindow.reset_mock()
        self.panel()

        def user_action():
            self.tick += 1
            return self.dev.frame.return_value

        self.dev.frame.side_effect = user_action
        self.begin()
        with self.assertRaisesRegex(focus.Blocked, '用户输入变化'):
            self.lease.take(self.dev)
        self.user.SetForegroundWindow.assert_called_once_with(11)
        self.assertTrue(self.lease.interrupted)
        self.assert_no_input()

    def test_tbh_releases_after_manual_takeover_during_probe(self):
        for event in ('motion', 'key', 'foreground', 'pause', 'system dialog'):
            with self.subTest(event=event):
                self.panel()
                self.fg, self.pos, self.allowed = 77, (12, 34), True
                self.dialogs.clear()
                self.held.clear()
                self.move.reset_mock()
                self.user.SetForegroundWindow.reset_mock()

                def intervene(seconds):
                    if seconds == .4:
                        if event == 'motion':
                            self.pos = (13, 34)
                        if event == 'key':
                            self.held.add(65)
                        if event == 'foreground':
                            self.fg = 22
                        if event == 'pause':
                            self.allowed = False
                        if event == 'system dialog':
                            self.dialogs.append(90)

                focus.time.sleep.side_effect = intervene
                self.begin()
                with self.assertRaises(focus.Blocked):
                    self.lease.take(self.dev)
                self.assertTrue(self.lease.interrupted)
                self.assertIsNone(self.lease.owner)
                self.user.SetForegroundWindow.assert_called_once_with(11)
                self.move.assert_called_once_with(500, 620)
                self.user.SetCursorPos.assert_not_called()
                self.assert_no_game_input()
