"""Window handoffs and countdown tests. All windows and input are synthetic."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from deskrawl.device import Blocked
from deskrawl.throne_device import ThroneDevice
from deskrawl.throne_jobs import Jobs, _observed


class TransitionTest(TestCase):
    def test_confirmed_empty_tab_only_resets_log_cursor(self):
        from deskrawl.throne_worker import ThroneWorker
        worker = Mock()
        for page in ("battle", "loot", "logs"):
            ThroneWorker.accept(worker, SimpleNamespace(kind="report", page=page, data={"logs":[]}))
        worker.ledger.observe_logs.assert_called_once_with([])

    def setUp(self):
        self.dev = dev = object.__new__(ThroneDevice)
        dev.guard = self.guard = Mock(interrupted=False, xy=(12, 15))
        dev.control = True
        dev.root = SimpleNamespace(hwnd=12)
        dev.hwnd = 24
        dev.pid = 40
        dev.views = {12: Mock(), 24: Mock()}
        dev.guard.owner = dev

    @patch("deskrawl.throne_device.windows")
    def test_disappeared_panel_only_resets_outside_lease(self, windows):
        windows.return_value = (self.dev.root, {})
        self.dev.refresh()
        self.assertEqual(self.dev.hwnd, 24)
        self.guard.owner = None
        self.dev.refresh()
        self.assertEqual(self.dev.hwnd, 12)
        self.assertEqual(set(self.dev.views), {12})

    @patch("deskrawl.throne_device.system_dialog_open", return_value=False)
    @patch("deskrawl.throne_device.process_id", return_value=40)
    @patch("deskrawl.throne_device.USER")
    def test_transition_requires_permission_pid_and_expected_window(self, user, pid, dialog):
        user.GetForegroundWindow.return_value = 24
        self.assertEqual(self.dev.transition({12, 24}), 24)
        for foreground, proc, permitted in ((15, 40, True), (24, 41, True), (24, 40, False)):
            self.guard.interrupted = False
            self.guard.permitted.return_value = permitted
            user.GetForegroundWindow.return_value, pid.return_value = foreground, proc
            with self.assertRaises(Blocked):
                self.dev.transition({12, 24})
            self.assertTrue(self.guard.interrupted)

    @patch("deskrawl.throne_device.manual", return_value=False)
    def test_input_moved_during_send(self, manual):
        self.dev._sent((12, 15))
        with self.assertRaises(Blocked):
            self.dev._sent((15, 20))
        self.assertTrue(self.guard.interrupted)

    @patch("deskrawl.throne_device._title", return_value="AFK Throne")
    @patch("deskrawl.throne_device.window_class", return_value="Engine")
    @patch("deskrawl.throne_device.system_dialog_open", return_value=False)
    @patch("deskrawl.throne_device.process_id", return_value=40)
    @patch("deskrawl.throne_device.USER")
    def test_new_panel_between_enumeration_and_focus_is_not_adopted(self, user, pid, dialog, cls, title):
        user.GetForegroundWindow.return_value = 30
        self.assertIsNone(self.dev.transition({24}, opening=True))
        self.assertEqual(self.dev.hwnd, 24)
        self.assertFalse(self.guard.interrupted)
        pid.return_value = 90
        with self.assertRaises(Blocked):
            self.dev.transition({24}, opening=True)
        self.assertTrue(self.guard.interrupted)

    @patch("deskrawl.throne_jobs.time.sleep")
    @patch("deskrawl.throne_jobs.time.monotonic")
    def test_candidate_must_remain_continuous(self, clock, sleep):
        clock.side_effect = (i / 10 for i in range(100))
        dev = Mock(hwnd=12)
        dev.transition.return_value = 24
        a = {24: "left"}
        dev.refresh.side_effect = [a, {}, a, a, a, a, a, a]
        job = Jobs(SimpleNamespace(dev=dev))
        self.assertEqual(job._new("heroes"), 24)
        self.assertGreaterEqual(dev.refresh.call_count, 6)
        dev.adopt.assert_called_once_with({24})

    def test_never_adopt_ambiguous_window(self):
        dev = Mock(hwnd=12)
        dev.refresh.return_value = {24: "first", 26: "second"}
        with self.assertRaises(Blocked):
            Jobs(SimpleNamespace(dev=dev))._new("heroes")
        dev.adopt.assert_not_called()

    @patch("deskrawl.throne_jobs.time.sleep")
    @patch("deskrawl.throne_jobs.time.monotonic")
    def test_report_foreground_fallback_only_after_visual_identity(self, clock, sleep):
        for recognized in (False,True):
            clock.side_effect = (i / 5 for i in range(250))
            dev=Mock(hwnd=12)
            dev.root.hwnd=12
            dev.refresh.return_value={23:"panel"}
            dev.transition.side_effect=lambda *a,**kw:23 if dev.focus_report.called else 12
            job=Jobs(SimpleNamespace(dev=dev))
            job._sample=Mock(return_value=SimpleNamespace(page="logs") if recognized else None)
            if recognized:
                self.assertEqual(23,job._new("report"))
                dev.focus_report.assert_called_once_with("panel")
                dev.adopt.assert_called_once_with({23})
            else:
                with self.assertRaises(Blocked):
                    job._new("report")
                dev.focus_report.assert_not_called()
            dev.click.assert_not_called()

    def test_only_countdown_is_volatile(self):
        def seen(value):
            return _observed(dict(nests=["空窝", value, "可破壳"]), "nests")
        self.assertEqual(seen("史诗蛋20:00"), seen("史诗蛋19:59"))
        for other in ("空窝", "普通蛋19:59", "可破壳", "待核"):
            self.assertNotEqual(seen("史诗蛋20:00"), seen(other))
