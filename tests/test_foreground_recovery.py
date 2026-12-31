"""Exercise foreground arbitration with simulated HWNDs and no desktop input."""
import unittest
from unittest.mock import Mock, call, patch

from deskrawl import focus


class ForegroundRecovery(unittest.TestCase):
    def setUp(self):
        self.fg = 77
        self.tick = 1
        self.now = 1000
        self.dialogs = []
        self.hidden = set()
        self.cloaked = set()
        self.allowed = True
        self.return_allowed = True
        self.cls = 'OtherWindow'
        self.user = Mock()
        self.user.FindWindowExW.side_effect = self.next_dialog
        self.user.GetForegroundWindow.side_effect = lambda: self.fg
        self.user.GetAsyncKeyState.return_value = 0
        self.user.IsWindowVisible.side_effect = lambda h: h not in self.hidden
        self.user.IsIconic.return_value = False
        self.patch(focus, 'USER', self.user)
        self.patch(focus, '_dwm_attribute', self.get_cloak)
        self.patch(focus, 'window_class', lambda h: self.cls)
        self.patch(focus, 'input_stamp', lambda: self.tick)
        self.patch(focus, 'pointer', lambda: (12, 34))
        self.patch(focus, 'idle_seconds', lambda: 90)
        self.patch(focus, 'process_id', lambda h: h)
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

    def assert_no_input(self):
        self.assertEqual(self.dev.ctrl.mock_calls, [])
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
