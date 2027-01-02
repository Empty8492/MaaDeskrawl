"""Offline coverage for choosing storage vs. corrosion and changing that choice."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import automation, tbh_actions, tbh_cube, tbh_vision as vision
from deskrawl.device import Blocked
from deskrawl.tbh_worker import TBHWorker


def bag(used):
    return (True,) * used + (False,) * (104 - used)


def stamp(frame, name, center):
    glyph = vision.template(name)
    height, width = glyph.shape[:2]
    x, y = center[0] - width // 2, center[1] - height // 2
    frame[y:y + height, x:x + width] = glyph


class AutoCorrodeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.dev = Mock()
        self.frame = np.zeros((470, 400, 3), np.uint8)
        self.dev.frame.return_value = self.frame
        self.events = Mock()
        self.w = TBHWorker(self.dev, self.events, self.root / 'tbh')

    def switch(self, value):
        automation.save_settings(self.root, {'tbh_auto_corrode': value})

    def test_off_by_default_and_independent_from_deskrawl_and_other_settings(self):
        self.assertFalse(self.w.auto_corrode)
        automation.save_settings(self.root, {'deskrawl_auto_chests': True, 'tbh_free': 8})
        self.assertFalse(self.w.auto_corrode)
        self.switch(True)
        self.assertTrue(TBHWorker(self.dev, self.events, self.w.path).auto_corrode)
        self.switch(False)
        settings = automation.snapshot(self.root)['settings']
        self.assertEqual(settings['tbh_free'], 8)
        self.assertTrue(settings['deskrawl_auto_chests'])
        self.assertFalse(settings['tbh_auto_corrode'])
        for value in (1, 'true', [], None):
            with self.assertRaises(ValueError):
                self.switch(value)

    def test_pre_space_near_limit_goes_to_deposit_then_verifies_direction(self):
        w = self.w
        w.scan_items = Mock(return_value=('before', (bag(90), [])))
        w.check_native_loot = Mock()
        w.persist(visited=[7], tab_edges=['left'])
        with patch.object(vision, 'battle', return_value=True):
            self.assertFalse(w.pickup())
        self.assertEqual((w.s['stage'], w.s['visited'], w.s['tab_edges']), ('deposit', [], []))
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()
        w.bag = Mock(return_value=bag(90))
        with patch.object(vision, 'bank', return_value=(0, 0)), \
             patch.object(tbh_actions, 'material_tab_selected', return_value=False), \
             patch.object(tbh_actions, 'page_id', return_value=7), \
             patch.object(tbh_actions, 'deposit_direction', return_value=True) as direction, \
             patch.object(tbh_actions, 'recover', return_value=False), \
             patch.object(tbh_actions, 'corrode', side_effect=AssertionError('不应进入魔方')):
            def click(point, verify, before_click):
                self.assertEqual(point, (258, 814))
                self.assertTrue(verify(self.frame))
                before_click()
            self.dev.click.side_effect = click
            w.act(pickup=True)
            self.assertEqual(w.s['pending']['operation'], '存仓')
            self.assertEqual(w.s['pending']['bag'], 90)
            self.assertGreaterEqual(direction.call_count, 2)
        self.dev.key.assert_not_called()

    def test_post_space_threshold_and_live_change(self):
        self.w.free_limit = 7
        self.w.receipt = Mock()
        with patch('deskrawl.tbh_log_batch.reconcile', return_value=([], [])):
            for enabled, used, target in ((False,96,'idle'),(False,97,'deposit'),
                                          (True,97,'corrode'),(False,104,'deposit')):
                with self.subTest(enabled=enabled, used=used):
                    self.switch(enabled)
                    self.w.reconcile_loot((bag(95), []), (bag(used), []), 'a', 'b')
                    self.assertEqual(self.w.receipt.call_args.kwargs['transition']['stage'], target)
        self.assertEqual(self.w.cleanup_transition(0, 104)['stage'], 'idle')

    def test_queued_corrosion_is_replaced_but_active_deposit_is_not_reversed(self):
        self.switch(True)
        self.w.persist(stage='corrode', visited=[1,2], tab_edges=['left'])
        self.switch(False)
        with patch.object(tbh_actions, 'deposit') as deposit, patch.object(tbh_actions,'corrode') as corrode:
            self.w.act()
            self.assertEqual(self.w.s['stage'], 'deposit')
            self.assertEqual(self.w.s['visited'], [])
            self.w.persist(visited=[2])
            self.switch(True)
            self.w.act()
            self.assertEqual(self.w.s['visited'], [2])
            self.assertEqual(deposit.call_count, 2)
            corrode.assert_not_called()

    def test_folded_hero_is_reopened_in_a_separate_turn_before_the_cube(self):
        self.switch(True)
        self.w.persist(stage='corrode', last_receipt={'operation': '开箱'})
        self.w.text.words = Mock(return_value=[])
        folded = np.zeros((1115, 1212, 3), np.uint8)
        shown = np.zeros_like(folded)
        expand, cube = (818, 1003), (636, 803)
        stamp(folded, 'panels-expand', expand)
        stamp(shown, 'hero', (606, 331))
        stamp(shown, 'bagtab', (486, 741))
        stamp(shown, 'cube-core', cube)
        self.dev.frame.return_value = folded

        self.assertFalse(self.w.act(pickup=True))
        self.dev.click.assert_called_once()
        point, still_folded = self.dev.click.call_args.args
        self.assertEqual(point, expand)
        self.assertTrue(still_folded(folded))
        self.assertFalse(still_folded(shown))
        contradictory = folded.copy()
        stamp(contradictory, 'panels-collapse', (600, 1003))
        self.assertFalse(still_folded(contradictory))
        bank_open = folded.copy()
        stamp(bank_open, 'bank', (202, 331))
        self.assertFalse(still_folded(bank_open))

        self.dev.click.reset_mock()
        self.dev.frame.return_value = shown
        self.assertFalse(self.w.act())
        self.dev.click.assert_called_once()
        point, verify, on_send = self.dev.click.call_args.args
        self.assertEqual(point, cube)
        self.assertTrue(verify(shown))
        self.assertFalse(verify(folded))
        self.assertIsNone(on_send)
        self.assertIsNone(self.w.s.get('pending'))
        self.assertEqual(self.w.s['last_receipt']['operation'], '开箱')
        self.dev.key.assert_not_called()

    def test_unknown_layout_and_unresolved_corrosion_keep_their_state(self):
        self.switch(True)
        self.w.persist(stage='corrode')
        self.w.text.words = Mock(return_value=[])
        with self.assertRaises(Blocked):
            self.w.act()

        folded = np.zeros((1115, 1212, 3), np.uint8)
        stamp(folded, 'panels-expand', (818, 1003))
        self.dev.frame.return_value = folded
        self.w.persist(fill_sent=True)
        with self.assertRaises(Blocked):
            self.w.act()
        self.assertTrue(self.w.s['fill_sent'])

        pending = {'operation': '腐蚀', 'when': time.time()}
        self.w.persist(pending=pending)
        with patch.object(tbh_actions, 'recover', return_value=False) as recover:
            self.assertFalse(self.w.act())
            recover.assert_called_once_with(self.w, pending, folded)
        self.assertEqual(self.w.s['pending'], pending)
        self.dev.click.assert_not_called()
        self.dev.key.assert_not_called()

    def test_recover_legacy_open_uses_actual_capacity_and_does_not_press_space(self):
        self.w.bag = Mock(return_value=bag(90))
        self.w.persist(stage='idle', pending={'operation':'开箱','bag':89})
        self.assertTrue(self.w.act())
        self.assertEqual(self.w.s['stage'], 'deposit')
        self.assertIsNone(self.w.s['pending'])
        self.dev.key.assert_not_called()

    def test_off_does_not_confirm_pending_request(self):
        self.w.persist(stage='corrode', pending={'operation':'腐蚀', 'when':time.time()})
        self.w.text.words = Mock(return_value=[
            vision.Word('确定进行批量腐蚀', 0, 0, 1), vision.Word('确认', 50, 50, 1)])
        self.w.act()
        self.assertTrue(self.w.hold)
        self.assertIn('自动腐蚀已关闭',self.w.s['reason'])
        self.assertFalse(self.w.s['pending'].get('confirmed'))
        self.dev.click.assert_not_called()

    def test_unresolved_fill_is_not_discarded_or_converted(self):
        self.w.persist(stage='corrode', fill_sent=True, fill_before=92)
        self.w.act()
        self.assertTrue(self.w.hold)
        self.assertTrue(self.w.s['fill_sent'])
        self.dev.click.assert_not_called()
        self.w.resume()
        self.assertEqual(self.w.s['stage'], 'corrode')
        with patch.object(tbh_cube, 'result_box', return_value=None), \
             patch.object(vision, 'locate', return_value=(20,20)), \
             patch.object(tbh_actions, 'deposit') as deposit:
            self.w.act()
            deposit.assert_called_once()
            self.assertFalse(self.w.s['fill_sent'])

    def test_disabled_after_scan_blocks_each_cube_input(self):
        self.switch(True)
        self.assertEqual(self.w.cleanup_transition(93,104)['stage'], 'corrode')
        self.switch(False)
        self.assertFalse(tbh_cube._corrosion_click(self.w, self.dev.click))
        self.dev.click.assert_not_called()
