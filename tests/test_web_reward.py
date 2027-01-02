import unittest
from unittest.mock import Mock, patch

import numpy as np

from deskrawl.device import Blocked
from deskrawl.tbh_vision import Word
from deskrawl import web_reward


def panel(*, scale=1.0, shift=(0, 0), title="离线奖励", elapsed="离线时间:", action="关闭"):
    width, height = round(1212 * scale), round(1115 * scale)
    frame = np.zeros((height, width, 3), dtype=np.uint8)

    def point(x, y):
        return round(x * scale + shift[0]), round(y * scale + shift[1])

    def fill(bounds, color):
        left, top = point(*bounds[:2])
        right, bottom = point(*bounds[2:])
        frame[top:bottom, left:right] = color

    fill((505, 405, 707, 445), (27, 23, 121))
    fill((550, 741, 662, 774), (0, 14, 60))
    words = [Word(label, *point(x, y), .99) for label, x, y in (
        (title, 606, 425), ("上次登录:", 520, 484), (elapsed, 519, 509), (action, 606, 755),
    )]
    reader = Mock()
    reader.words.side_effect = lambda _frame, region: [
        word for word in words if region[0] <= word.x < region[2] and region[1] <= word.y < region[3]
    ]
    return frame, reader, point(606, 757)


def device_for(before, at_click, after):
    device = Mock(game="TaskBarHero", control=True, origin=(100, 200), size=before.shape[1::-1])
    device.guard.owner = device
    device.frame.side_effect = [before, after]
    clicks = []

    def click(point, verify, on_send=None):
        if not verify(at_click):
            raise Blocked("弹窗变化")
        if on_send is not None:
            on_send()
        clicks.append(point)

    device.click.side_effect = click
    return device, clicks


class OfflineRewardTests(unittest.TestCase):
    def test_recognizes_button_relative_to_the_modal_at_different_scales(self):
        for scale, shift in ((.75, (10, -20)), (1, (0, 0)), (1.5, (-25, 31))):
            with self.subTest(scale=scale, shift=shift):
                frame, reader, expected = panel(scale=scale, shift=shift)
                actual = web_reward.reward_close_point(frame, reader)
                self.assertIsNotNone(actual)
                self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, expected)), 1)

    def test_unknown_popup_or_action_has_no_target(self):
        for details in ({"title": "任务奖励"}, {"elapsed": "剩余时间"}, {"action": "领取"}):
            with self.subTest(details=details):
                frame, reader, _ = panel(**details)
                self.assertIsNone(web_reward.reward_close_point(frame, reader))

        frame, reader, _ = panel()
        frame[741:774, 550:662] = 0
        self.assertIsNone(web_reward.reward_close_point(frame, reader))

    def test_one_click_under_the_lease_and_a_fresh_battle_frame(self):
        frame, reader, expected = panel()
        after = np.zeros_like(frame)
        device, clicks = device_for(frame, frame, after)
        sent = Mock()
        with patch.object(web_reward.tbh_vision, "battle", return_value=True) as battle:
            self.assertTrue(web_reward.close_offline_reward(device, reader=reader, on_send=sent))
        self.assertEqual(clicks, [expected])
        sent.assert_called_once()
        self.assertIs(battle.call_args.args[0], after)

    def test_rechecks_the_close_button_after_hover(self):
        frame, reader, _ = panel()
        changed = np.zeros_like(frame)
        device, clicks = device_for(frame, changed, changed)
        sent = Mock()
        with self.assertRaises(Blocked):
            web_reward.close_offline_reward(device, reader=reader, on_send=sent)
        self.assertEqual(clicks, [])
        sent.assert_not_called()

    def test_unconfirmed_close_cannot_submit_a_second_click(self):
        frame, reader, expected = panel()
        device, clicks = device_for(frame, frame, frame)
        with self.assertRaises(Blocked):
            web_reward.close_offline_reward(device, reader=reader)
        self.assertEqual(clicks, [expected])
        device.click.assert_called_once()

    def test_a_blank_result_does_not_count_as_verified_battle(self):
        frame, reader, expected = panel()
        device, clicks = device_for(frame, frame, np.zeros_like(frame))
        with patch.object(web_reward.tbh_vision, "battle", return_value=False):
            with self.assertRaises(Blocked):
                web_reward.close_offline_reward(device, reader=reader)
        self.assertEqual(clicks, [expected])

    def test_without_the_tbh_lease_or_without_the_panel_there_is_no_click(self):
        frame, reader, _ = panel(title="任务奖励")
        device, clicks = device_for(frame, frame, frame)
        self.assertFalse(web_reward.close_offline_reward(device, reader=reader))
        device.guard.owner = None
        with self.assertRaises(Blocked):
            web_reward.close_offline_reward(device, reader=reader)
        self.assertEqual(clicks, [])
        device.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
