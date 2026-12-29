"""Replay the gold-bar card without sending game input."""

from pathlib import Path
import unittest

import cv2
import numpy as np

from deskrawl.itemcheck import point
from deskrawl.lootreader import LootReader
from deskrawl.merchant import plan_storage, single_legendary
from deskrawl.stash import _stash_card
from deskrawl.stash_policy import read_stash_card, stash_category
from deskrawl.town import highlighted_page


RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
TRIP = RUNTIME / "trips" / "24f0db7a311f44a4978de88decff9330"
GOLD_SLOT = 31


def screenshot(path):
    if not path.is_file():
        raise unittest.SkipTest("缺少本机金条识别截图")
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


def card_frame(*, warehouse=False):
    # The merchant review keeps the hovered region only. Restore the crop to
    # its normalized position using the same trip's unhovered bag and footer.
    base = screenshot(TRIP / "stash-1-before.png")
    gold = screenshot(TRIP / "review-0-32-bag.png")
    x, y = point(GOLD_SLOT)
    base[y-800:y+19, x-194:x+194] = gold
    if warehouse:
        # Replay just the native deposit line. No warehouse hover over a
        # gold bar was saved in the failed trip, which stopped at the ring.
        deposit = screenshot(RUNTIME / "probe" / "problem.png")
        base[608:821, 367:726] = gold[527:740, 15:374]
        base[821:846, 369:499] = deposit[821:846, 458:588]
    else:
        base[:, 965:] = 0
    return base


class GoldBarRecognition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = LootReader()

    def test_only_the_named_commodity_can_enter_storage(self):
        self.assertEqual(stash_category("金条", "传奇商品"), "材料")
        self.assertIsNone(stash_category("银条", "传奇商品"))
        self.assertIsNone(stash_category("金条", "稀有商品"))
        self.assertIsNone(stash_category("金条", "传奇戒指"))
        raw = card_frame()
        card = read_stash_card(raw, GOLD_SLOT, self.reader)
        self.assertIsNotNone(card)
        self.assertEqual((card.name, card.quality, card.action), ("金条", "传奇商品", "标记为锁定"))
        self.assertFalse(single_legendary(card, "装备"))
        entry = {"name": "金条", "quality": "传奇商品", "source_key": "本趟新增凭证"}
        source = {"new_slots": {str(GOLD_SLOT): entry["source_key"]}}
        self.assertEqual(plan_storage(source, {GOLD_SLOT: card.row(GOLD_SLOT)}), {str(GOLD_SLOT): entry})
        self.assertEqual(plan_storage({}, {GOLD_SLOT: card.row(GOLD_SLOT)}), {})
        self.assertIsNone(read_stash_card(raw, GOLD_SLOT + 1, self.reader))
        without_image = raw.copy()
        without_image[700:751, 380:426] = 0
        self.assertIsNone(read_stash_card(without_image, GOLD_SLOT, self.reader))
        other_slot_image = raw.copy()
        x, y = point(GOLD_SLOT)
        ox, oy = point(GOLD_SLOT + 1)
        other_slot_image[y-17:y+17, x-17:x+17] = raw[oy-17:oy+17, ox-17:ox+17]
        self.assertIsNone(read_stash_card(other_slot_image, GOLD_SLOT, self.reader))

    def test_storage_still_requires_deposit_action_and_unlock_text(self):
        raw = card_frame(warehouse=True)
        page = highlighted_page(raw)
        self.assertIsNotNone(page)
        entry = {"name": "金条", "quality": "传奇商品", "source_key": "本趟新增凭证"}
        card = _stash_card(raw, GOLD_SLOT, entry, self.reader, page)
        self.assertIsNotNone(card)
        self.assertEqual(card.action, "存入仓库")
        raw[821:846, 369:499] = 0
        self.assertIsNone(_stash_card(raw, GOLD_SLOT, entry, self.reader, page))
        raw = card_frame(warehouse=True)
        raw[846:869, 390:520] = 0
        self.assertIsNone(_stash_card(raw, GOLD_SLOT, entry, self.reader, page))
