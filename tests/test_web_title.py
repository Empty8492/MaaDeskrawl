"""Offline checks for existing-role recognition and the single title input."""
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import web_title
from deskrawl.device import Blocked


def title_frame(*slots, button=True):
    image = np.zeros((545, 979, 3), dtype=np.uint8)
    image[406:428, 824:938] = (10, 14, 52)
    if button:
        image[526:543, 824:938] = (10, 14, 52)
    for slot in slots:
        top = (429, 451, 474, 497)[slot]
        image[top + 2:top + 5, 838:860] = (170, 175, 189)
        image[top + 10:top + 16, 839:857] = (25, 95, 190)
        image[top + 8:top + 13, 909:921] = (25, 95, 190)
    return image


def text_reader(online="在线", start="开始"):
    return Mock(side_effect=[([(None, text, score)], 0) for text, score in ((online, .98), (start, .99))])


class TitleVisionTests(TestCase):
    def test_only_continue_on_the_offline_reward(self):
        image = np.zeros((1068, 1920, 3), dtype=np.uint8)
        image[1006:1023, 901:931] = (11, 10, 64)
        image[826:840, 930:985] = 210
        self.assertEqual(web_title.inspect_reward(image, reader=text_reader("离线奖励", "继续")), (960, 1015))
        self.assertIsNone(web_title.inspect_reward(image, reader=text_reader("离线奖励", "购买")))
        self.assertIsNone(web_title.inspect_reward(image, reader=text_reader("确认分解", "继续")))
        self.assertFalse(web_title.reward_visible(image[:1000]))

    def test_requires_one_selected_role_online_and_a_start_button(self):
        screen = web_title.inspect_deskrawl_title(title_frame(0), reader=text_reader())
        self.assertEqual((screen.slot, screen.button), (0, (877, 535)))
        for image in (title_frame(), title_frame(0, 1), title_frame(0, button=False)):
            reader = text_reader()
            self.assertIsNone(web_title.inspect_deskrawl_title(image, reader=reader))
            reader.assert_not_called()
        self.assertIsNone(web_title.inspect_deskrawl_title(title_frame(0), reader=text_reader(online="离线")))
        self.assertIsNone(web_title.inspect_deskrawl_title(title_frame(0), reader=text_reader(start="创建角色")))

    def test_same_layout_scales_to_native_client_and_rejects_other_aspects(self):
        native = cv2.resize(title_frame(1), (1920, 1068), interpolation=cv2.INTER_LINEAR)
        proof = web_title.inspect_deskrawl_title(native, reader=text_reader())
        self.assertEqual(proof.slot, 1)
        self.assertEqual(proof.button, (1720, 1048))
        wide = cv2.resize(title_frame(1), (1920, 900))
        self.assertIsNone(web_title.inspect_deskrawl_title(wide, reader=text_reader()))


class TitleInputTests(TestCase):
    def setUp(self):
        self.entry = web_title.DeskrawlTitleEntry(20, 23)
        self.device = Mock(pid=20, hwnd=23, origin=(15, 20), size=(979, 545))
        self.device.geometry.return_value = self.device.origin, self.device.size
        self.device.frame.return_value = title_frame(0)
        self.lease = self.enterContext(patch.object(web_title.focus, "Lease")).return_value
        self.lease.configure_mock(owner=None, start_hwnd=None, **{"idle_for.return_value": 51})
        self.create_device = self.enterContext(patch.object(web_title, "Device", return_value=self.device))
        self.enterContext(patch.object(web_title.rift_vision, "_detector", side_effect=text_reader))
        self.settings = {"idle_seconds": 2, "focus": "global", "restore": True}
        self.permitted = Mock(return_value=True)

    def enter(self):
        return self.entry.try_enter(self.settings, permitted=self.permitted, game_handles=(31,))

    def test_requires_same_window_permission_and_fifty_seconds_idle(self):
        self.lease.idle_for.return_value = 49.9
        self.assertEqual(self.enter(), "waiting")
        self.create_device.assert_not_called()
        self.lease.idle_for.return_value = 51
        self.permitted.return_value = False
        self.assertEqual(self.enter(), "waiting")
        self.create_device.assert_not_called()
        self.permitted.return_value = True
        self.device.hwnd = 99
        self.assertEqual(self.enter(), "waiting")
        self.device.click.assert_not_called()

    def test_refuses_selection_changed_after_foreground_and_releases_lease(self):
        def click(button, check, *, on_send):
            self.assertEqual(button, (877, 535))
            self.assertFalse(check(title_frame(1)))
            same_slot = title_frame(0)
            same_slot[439:447, 837:873] = (0, 0, 0)
            same_slot[439:447, 850:866] = (25, 95, 190)
            self.assertFalse(check(same_slot))
            raise Blocked("mock changed selection")

        self.device.click.side_effect = click
        self.assertEqual(self.enter(), "waiting")
        self.lease.take.assert_called_once_with(self.device, title_point=(877, 535))
        self.lease.finish.assert_called_once()

    def test_does_not_replay_after_uncertain_input_submission(self):
        def click(button, check, *, on_send):
            self.assertEqual(button, (877, 535))
            self.assertTrue(check(title_frame(0)))
            on_send()
            raise Blocked("mock receipt missing")

        self.device.click.side_effect = click
        self.assertEqual(self.enter(), "review")
        self.assertEqual(self.enter(), "review")
        self.device.click.assert_called_once()

    def test_only_clicks_start_and_keeps_existing_focus_policy(self):
        def click(button, check, *, on_send):
            self.assertEqual(button, (877, 535))
            self.assertTrue(check(title_frame(0)))
            on_send()

        self.device.click.side_effect = click
        self.assertEqual(self.enter(), "sent")
        self.assertEqual(self.enter(), "sent")
        self.device.click.assert_called_once()
        self.device.key.assert_not_called()
        self.device.resume_idle.assert_not_called()
        self.lease.begin.assert_called_once_with((31, 23), {**self.settings, "idle_seconds": 50})
        self.lease.finish.assert_called_once()

    def test_shared_lease_uses_its_idle_credit_and_refuses_an_active_owner(self):
        self.lease.owner = object()
        self.assertEqual(self.entry.try_enter(self.settings, permitted=self.permitted, lease=self.lease), "waiting")
        self.lease.idle_for.assert_not_called()
        self.lease.finish.assert_not_called()
        self.lease.owner = None

        def click(button, check, *, on_send):
            self.assertTrue(check(title_frame(0)))
            on_send()

        self.device.click.side_effect = click
        self.assertEqual(self.entry.try_enter(self.settings, permitted=self.permitted, lease=self.lease), "sent")
        self.lease.idle_for.assert_called_once()
        self.lease.finish.assert_called_once()
