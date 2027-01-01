"""TBH foreground wheel and reveal-log checks. No real user input."""
import ctypes as ct
import unittest
from unittest.mock import Mock, patch
import numpy as np
from deskrawl import device, tbh_worker


class WheelTests(unittest.TestCase):
    def test_interruption_preserves_only_a_confirmed_key_down(self):
        dev=Mock()
        dev.check.side_effect=[None,device.Blocked('takeover')]
        with patch.object(device.time,'sleep'),patch.object(device.time,'time',return_value=123.4):
            with self.assertRaises(device.Blocked) as raised:
                device.Device.key(dev,'SPACE')
        self.assertEqual(raised.exception.key_down_at,123.4)
        dev.ctrl.post_key_up.assert_called_once_with(32)
        dev.check.side_effect=device.Blocked('before delivery')
        with self.assertRaises(device.Blocked) as blocked:
            device.Device.key(dev,'SPACE')
        self.assertFalse(hasattr(blocked.exception,'key_down_at'))
        self.assertTrue(blocked.exception.key_not_dispatched)
        self.assertFalse(getattr(raised.exception,"key_not_dispatched",False))
        dev.ctrl.post_key_down.assert_called_once_with(32)

    def test_controller_failure_is_not_a_guard_rejection(self):
        dev=Mock()
        dev.ctrl.post_key_down.return_value.wait.return_value.succeeded=False
        with self.assertRaises(device.Blocked) as error:
            device.Device.key(dev,'SPACE')
        self.assertFalse(getattr(error.exception,"key_not_dispatched",False))

    def test_single_wheel_event_at_existing_cursor(self):
        with patch.object(device.USER, 'SendInput', return_value=1) as send:
            self.assertTrue(device._wheel_at_cursor(-4))
            n, pointer, size = send.call_args.args
            event = pointer._obj
            self.assertEqual((n, event.type, size), (1, 0, 40 if ct.sizeof(ct.c_void_p)==8 else 28))
            self.assertEqual((event.mouse.dx, event.mouse.dy, event.mouse.dwFlags), (0, 0, 0x0800))
            self.assertEqual(ct.c_int32(event.mouse.mouseData).value, -480)

    def test_virtual_desktop_motion_carries_no_click_or_wheel(self):
        with patch.object(device.USER,'GetSystemMetrics',side_effect=[-100,0,2000,1100]), \
             patch.object(device.USER,'SendInput',return_value=1) as send:
            device._move_to_screen(900,550)
            event=send.call_args.args[1]._obj.mouse
            self.assertEqual((event.mouseData,event.dwFlags),(0,0xc001))
            self.assertEqual((event.dx*2000//65536-100,event.dy*1100//65536),(900,550))

    def test_changed_owner_cannot_receive_a_wheel(self):
        fake = Mock(game='TaskBarHero', hwnd=123)
        fake.owns.return_value = True
        fake.point.return_value = device.wt.POINT(0, 0)
        with patch.object(device.USER, 'GetCursorPos',return_value=1), \
             patch.object(device.USER, 'WindowFromPoint', return_value=234), \
             patch.object(device, '_wheel_at_cursor') as wheel:
            with self.assertRaises(device.Blocked):
                device.Device.scroll(fake, (656, 691), 22)
            wheel.assert_not_called()
            fake.ctrl.post_scroll.assert_not_called()

    def test_log_not_obstructed_or_bank_open_no_click(self):
        w=Mock()
        frame=np.zeros((1115,1212,3),np.uint8)
        with patch.object(tbh_worker.V,'hero',return_value=(0,0)), \
             patch.object(tbh_worker.V,'bank',return_value=(0,0)):
            self.assertIs(tbh_worker.TBHWorker.reveal_log(w,frame),frame)
        with patch.object(tbh_worker,'records_panel',return_value=(425,304,787,899)):
            self.assertIs(tbh_worker.TBHWorker.reveal_log(w,frame),frame)
        w.dev.click.assert_not_called()
