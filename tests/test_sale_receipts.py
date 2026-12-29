"""Replay captured desktop-game HUDs offline. No window or input API is used."""
from pathlib import Path
import unittest

import cv2
import numpy as np

from deskrawl.sale_receipts import SaleReceipts


PROBE = Path(__file__).resolve().parents[1] / "runtime" / "probe"
HELMET = dict(name="钢锅盔", gold=271, quality="蓝色")


class SaleReceiptsTest(unittest.TestCase):
    def setUp(self):
        self.receipts = SaleReceipts()

    def capture(self, name):
        path = PROBE / (name + ".png")
        if not path.is_file():
            self.skipTest(f"缺本机样本 {name}.png")
        return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)

    def test_single_line_and_two_line_prices(self):
        for name, expected in (
            ("dualJ", [HELMET]),
            ("saleStill", [dict(name="琥珀符印腰带", gold=332, quality="黄色")]),
            ("filterExplore", [dict(name="钢刃战弓", gold=434, quality="黄色"),
                               dict(name="鎏金守护者护手", gold=333, quality="黄色")]),
            ("wagonTool_before", [dict(name="扣带旅行靴", gold=273, quality="蓝色")]),
        ):
            with self.subTest(name=name):
                image = self.capture(name)
                self.assertEqual(self.receipts.update(image), expected)
                self.assertEqual(self.receipts.update(image), [])

    def test_other_huds_and_incomplete_currency_do_not_count(self):
        for name in ("dual-TaskBarHero", "findCarriage", "saleCombat", "pickup", "bank1", "townmap", "first"):
            self.assertEqual(self.receipts.update(self.capture(name)), [], name)
        unconfirmed = self.capture("dualJ")
        unconfirmed[866:884, 140:179] = unconfirmed[862:863, 140:179]
        self.assertEqual(self.receipts.update(unconfirmed), [])

    def test_same_name_changes_price_and_real_white_quality(self):
        self.assertEqual(self.receipts.update(self.capture("dualJ")), [HELMET])
        second_view = self.receipts.update(self.capture("during014127"))
        self.assertIn(dict(name="钢锅盔", gold=272, quality="蓝色"), second_view)
        self.assertNotIn(HELMET, second_view)
        self.assertEqual(self.receipts.update(self.capture("during014133")),
                         [dict(name="锤制银戒指", gold=273, quality="白色")])

    def test_duplicate_names_in_one_view_and_after_disappearance(self):
        one = self.capture("dualJ")
        two = one.copy()
        # Move a full second copy of a verified receipt to the slot above it.
        two[804:850, :225] = one[854:900, :225]
        self.assertEqual(self.receipts.update(one), [HELMET])
        self.assertEqual(self.receipts.update(two), [HELMET])
        self.assertEqual(self.receipts.update(two), [])
        self.assertEqual(self.receipts.update(one), [])
        self.assertEqual(self.receipts.update(self.capture("findCarriage")), [])
        self.assertEqual(self.receipts.update(two), [HELMET, HELMET])

    def test_startup_baseline_and_occluded_window_preserve_count(self):
        tracker = SaleReceipts(baseline_first=True)
        one = self.capture("dualJ")
        self.assertEqual(tracker.update(np.zeros_like(one)), [])
        self.assertEqual(tracker.update(one), [])
        self.assertEqual(tracker.update(self.capture("bank1")), [])
        self.assertEqual(tracker.update(one), [])
        self.assertEqual(tracker.update(self.capture("saleStill")),
                         [dict(name="琥珀符印腰带", gold=332, quality="黄色")])


if __name__ == "__main__":
    unittest.main()
