"""Offline tests for the single upward wheel event in a Throne hero list."""

from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

from deskrawl.device import Blocked
from deskrawl.throne_device import PANEL, ThroneDevice
from deskrawl.throne_panels import Panel


class HeroScrollTests(TestCase):
    def setUp(self):
        self.dev = object.__new__(ThroneDevice)
        self.dev.pid = 30
        self.info = SimpleNamespace(pid=30, title=PANEL)
        self.view = Mock(info=self.info, size=(795,753))
        self.dev._panels = {24: self.info}
        self.dev._check = Mock(return_value=self.view)
        self.dev._permission = Mock()
        self.dev._sent = Mock()
        self.view.owns.return_value = True
        self.view.point.return_value = SimpleNamespace(x=375, y=650)
        self.panels = Mock()
        self.panels.identify.return_value = Panel("heroes", "skills", 1, {"roster_above": 2, "hero": "圣光祭司"})
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.wheel = stack.enter_context(patch("deskrawl.throne_device._wheel_at_cursor", return_value=True))
        self.move = stack.enter_context(patch("deskrawl.throne_device._move_to_screen"))
        self.pointer = stack.enter_context(patch("deskrawl.throne_device.pointer", return_value=(375,650)))
        stack.enter_context(patch("deskrawl.throne_device.time.sleep"))

    def test_only_one_upward_event_on_the_verified_list(self):
        self.dev.scroll_heroes_up(24,self.panels)
        self.assertEqual(self.dev._check.call_args_list, [call(24), call(24)])
        self.view.point.assert_called_once_with((155,350))
        self.move.assert_called_once_with(375,650)
        self.wheel.assert_called_once_with(4)
        self.assertEqual(self.dev._sent.call_args_list, [call((375,650)), call((375,650))])
        self.view.ctrl.post_click.assert_not_called()

    def test_read_only_device_cannot_scroll(self):
        self.dev.control = False
        self.dev.guard = None
        del self.dev._check
        del self.dev._permission
        with self.assertRaises(Blocked):
            self.dev.scroll_heroes_up(24,self.panels)
        self.move.assert_not_called()
        self.wheel.assert_not_called()

    def test_requires_a_skills_page_and_current_above_hint(self):
        for panel in (Panel("heroes", "other", 1, {"roster_above": 2, "hero": "圣光祭司"}),
                      Panel("heroes", "skills", 1, {"hero": "圣光祭司"})):
            with self.subTest(page=panel.page):
                self.panels.identify.return_value = panel
                with self.assertRaises(Blocked):
                    self.dev.scroll_heroes_up(24,self.panels)
        self.move.assert_not_called()
        self.wheel.assert_not_called()

    def test_roster_change_after_hover_stops_before_wheel(self):
        original = self.panels.identify.return_value
        shifted = Panel("heroes", "skills", 1, {"roster_above": 4, "hero": "圣光祭司"})
        self.panels.identify.side_effect = [original, shifted]
        with self.assertRaises(Blocked):
            self.dev.scroll_heroes_up(24,self.panels)
        self.wheel.assert_not_called()

    def test_stops_if_ownership_or_pointer_changes(self):
        self.view.owns.side_effect = [True,False]
        with self.assertRaises(Blocked):
            self.dev.scroll_heroes_up(24,self.panels)
        self.view.owns.side_effect = None
        self.pointer.return_value = (374,650)
        with self.assertRaises(Blocked):
            self.dev.scroll_heroes_up(24,self.panels)
        self.wheel.assert_not_called()
