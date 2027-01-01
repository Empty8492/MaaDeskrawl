"""Offline coverage of sealed mythic chest storage and the town pickup recovery."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import merchant, rift_worker as rift, stash, stash_policy as policy
from deskrawl.device import Blocked
from deskrawl.itemcheck import Card


CHEST = ("神话宝箱", "稀有宝箱")


class MythicStorageTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((360, 388, 3), dtype=np.uint8)
        self.x, self.y = 194, 341
        self.frame[self.y - 282:self.y - 254, self.x - 55:self.x + 60] = (12, 210, 225)
        self.reader = Mock()

    def test_exact_mythic_type_is_storable_but_not_openable_or_sellable(self):
        self.assertTrue(policy.stash_category(*CHEST))
        for sealed in (("普通宝箱", "普通宝箱"), ("银色宝箱", "优秀宝箱"), ("黄金宝箱", "稀有宝箱")):
            self.assertEqual(policy.stash_category(*sealed),policy.SEALED_CHEST)
            self.assertNotEqual(policy.stash_category(*sealed),policy.stash_category(*CHEST))
        for wrong in (("神话宝箱", "优秀宝箱"), ("神话牢箱", "稀有宝箱"),
                      ("普通宝箱", "稀有宝箱"), ("银色宝箱", "普通宝箱"),
                      ("黄金宝箱", "优秀宝箱")):
            with self.subTest(wrong=wrong):
                self.assertIsNone(policy.stash_category(*wrong))
        self.assertNotIn(CHEST[0], merchant.CHESTS)
        app = Mock(session={})
        with self.assertRaisesRegex(Blocked, "普通免费箱"):
            merchant.right_once(app, 0, Card(*CHEST, action="使用", inside=1), "开箱", Mock())
        with self.assertRaisesRegex(Blocked, "普通角色传奇"):
            merchant.right_once(app, 0, Card(*CHEST, decision="可出售", action="出售", price=1),
                                "出售", Mock())
        app.dev.ctrl.post_click.assert_not_called()

    def test_chest_card_needs_matching_title_type_unlock_label_and_deposit_action(self):
        def read(name=CHEST[0], second=CHEST[0], kind=CHEST[1], lock="标记为锁定",
                 action="存入仓库", score=.98):
            with patch.object(policy, "_ocr", side_effect=([name, second, kind, lock], [action])), \
                 patch.object(policy.vis, "locate", return_value=(score, (72, 266))):
                return policy.mythic_card(self.frame, self.x, self.y, self.reader, bank=True)

        card = read()
        self.assertEqual((card.name, card.quality, card.action, card.inside),
                         (*CHEST, "存入仓库", 0))
        for overrides in (dict(second="银色宝箱"), dict(kind="传奇宝箱"),
                          dict(lock="解除锁定"), dict(lock=""), dict(action="使用"),
                          dict(score=.85)):
            with self.subTest(overrides=overrides):
                self.assertIsNone(read(**overrides))

    def test_saved_review_requires_current_source_and_never_reuses_completed_transfer(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary)
            session = dict(id="trip", batch=1, new_slots={
                "0": "trip-1-59-60", "1": "older-trip-1-59-60",
                "2": "trip-1-57-60", "3": "trip-opened-1",
                "4": "trip-1-56-60", "5": "trip-1-55-60",
            }, receipts=[{"source_key": "trip-1-57-60"}])
            picture = cv2.imencode(".png", self.frame)[1].tobytes()
            # Slot 4 has a current source, but no saved review.
            for slot in (0, 1, 2, 3, 5, 6):
                (evidence / f"review-1-{slot + 1}-bag.png").write_bytes(picture)
            chest = Card(*CHEST, decision="保留", reason=policy.stash_category(*CHEST),
                         action="使用")
            app = SimpleNamespace(session=session, evidence=evidence, reader=self.reader)
            # The second eligible review cannot establish that its chest is unlocked.
            with patch.object(policy, "mythic_card", side_effect=(chest, None)) as identify:
                session["stash_plan"] = merchant.reviewed_chests(app)
            self.assertEqual(identify.call_count, 2)
            self.assertEqual(set(session["stash_plan"]), {"0"})
            self.assertEqual(stash.planned(session, 0, policy.stash_category)["source_key"],
                             "trip-1-59-60")
            session["new_slots"]["0"] = "different-source"
            self.assertIsNone(stash.planned(session, 0, policy.stash_category))

    def test_deposit_rechecks_live_origin_before_moving_pointer(self):
        entry = {"name": CHEST[0], "quality": CHEST[1], "source_key": "trip-1-59-60"}
        session = {"new_slots": {"0": entry["source_key"]}, "stash_plan": {"0": entry}}
        town = Mock(s=session, app=Mock(last_count=60))
        with patch.object(stash, "warehouse_grid", return_value=Mock(count=2)), \
             patch.object(stash.vis, "scan_grid", return_value=Mock(cells=[1] * 60)), \
             patch.object(stash, "origin", return_value=False) as origin:
            stash._one(town, self.frame, {"bag": 60, "occupied": 2}, 0, entry)
        origin.assert_called_once_with(town.app, 0, self.frame)
        self.assertEqual(session["stash_plan"], {})
        self.assertEqual(session["stash_skipped"][0]["source_key"], entry["source_key"])
        town.app.dev.hover.assert_not_called()
        town.app.dev.ctrl.post_click.assert_not_called()


class OutletRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.dev = Mock()
        self.frame = np.zeros((4, 4, 3), dtype=np.uint8)
        self.session = dict(stage="recheck", id="trip", repack_start=60, repack_receipts=1,
                            stash_reviewed=True, no_space=False, ground_checked=True,
                            bag_blocked=True, receipts=[{"freed": 1}, {"freed": 1}])
        self.app = Mock(dev=self.dev, session=self.session, last_count=59)
        self.town = rift.SessionTown(self.app)

    def recheck(self):
        with patch("deskrawl.town.storage", return_value=False), \
             patch.object(rift.vis, "role", return_value=False), \
             patch.object(rift, "roof", return_value=(5, 6)):
            self.town.do_recheck(self.frame)

    def test_new_receipt_and_lower_bag_count_queue_one_pickup(self):
        self.recheck()
        self.assertEqual(self.session["stage"], "ground")
        self.assertEqual(self.session["gate_recheck"], {"kind": "灰4旅行", "closed": True})
        self.assertNotIn("ground_checked", self.session)
        self.assertNotIn("repack_start", self.session)
        self.dev.key.assert_not_called()

    def test_recheck_holds_if_receipt_missing_or_no_space_was_freed(self):
        baseline = self.session.copy()
        cases = ((60, {}), (59, {"receipts": baseline["receipts"][:1]}),
                 (59, {"stash_reviewed": False}), (59, {"no_space": True}))
        for bag_count, updates in cases:
            with self.subTest(bag_count=bag_count, updates=updates):
                self.session.clear()
                self.session.update(baseline, **updates)
                self.app.last_count = bag_count
                self.recheck()
                self.assertEqual(self.session["stage"], "hold")
                self.assertTrue(self.session["ground_checked"])
                self.assertNotIn("gate_recheck", self.session)
        self.dev.key.assert_not_called()

    def test_unload_does_not_act_with_an_unsettled_operation_or_missing_review(self):
        session = dict(previous="arrival", returned=True, ground_checked=True,
                       merchant_checked=True, stash_reviewed=True)
        app = Mock(session=session, last_count=60, frame=Mock(return_value=self.frame))
        app.stash._selected_gray_map.return_value = False
        worker = Mock(farm=app, target="gray4", dev=self.dev, state={})
        with patch.object(merchant, "reviewed_chests", return_value={}) as reviewed, \
             patch.object(rift.vis, "lava", return_value=False), \
             patch.object(rift.recovery, "clear_town", return_value=True):
            for key in ("pending_deposit", "pending_item", "pickup_intent", "navigation_intent"):
                with self.subTest(key=key):
                    session[key] = {"when": 1}
                    rift.DeskWorker._unload_ground(worker, self.frame)
                    session.pop(key)
            reviewed.assert_not_called()
            rift.DeskWorker._unload_ground(worker, self.frame)
            reviewed.assert_called_once_with(app)
        self.assertEqual(worker._hold.call_count, 5)
        app.stash.advance.assert_not_called()
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()
