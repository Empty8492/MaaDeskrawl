"""Offline chest-card checks using synthetic rails and the shipped action glyph."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import stash_policy, vision
from deskrawl.itemcheck import point


X, Y = 194, 451
LEFT, BOTTOM = X - 178, Y - 34


def chest_crop(*, deposit=True):
    frame = np.zeros((470, 388, 3), dtype=np.uint8)
    frame[BOTTOM, X - 173:X + 174] = (105, 107, 120)
    frame[Y - 290, LEFT + 24:X + 153] = (95, 101, 135)
    if deposit:
        ref = vision.template("deposit-one")
        h, w = ref.shape[:2]
        x, y = LEFT + 55 - w // 2, BOTTOM - 39 - h // 2
        frame[y:y + h, x:x + w] = ref
    return frame


def chest_reader(name="银色宝箱", kind="优秀宝箱", *, second=None, lock="标记为锁定", action="使用"):
    def recognize(images):
        if len(images) == 3:
            return [(name, .99), (name if second is None else second, .99), (kind, .99)]
        if len(images) == 2:
            return [(action, .99), (lock, .99)]
        text = lock if images[0].shape[0] == 48 else action
        return [(text, .99)]

    return Mock(_ocr=Mock(side_effect=recognize))


class SealedChestCardTests(TestCase):
    def test_crop_reads_known_grades_and_only_returns_the_bank_action(self):
        for name, kind in (("普通宝箱", "普通宝箱"), ("银色宝箱", "优秀宝箱"),
                           ("黄金宝箱", "稀有宝箱"), ("符文宝箱", "稀有宝箱"),
                           ("南瓜王宝箱(炼狱)", "传奇宝箱")):
            with self.subTest(name=name):
                card = stash_policy.sealed_chest_card(chest_crop(), X, Y, chest_reader(name, kind), bank=True)
                self.assertEqual((card.name, card.quality, card.action, card.inside),
                                 (name, kind, "存入仓库", 0))

    def test_requires_matching_title_grade_and_unlock_label(self):
        for reader in (chest_reader(second="黄金宝箱"), chest_reader(kind="稀有宝箱"),
                       chest_reader("稀有材料包", "稀有宝箱"), chest_reader(lock="解除锁定"),
                       chest_reader("神话宝箱", "稀有宝箱")):
            with self.subTest(reader=reader):
                self.assertIsNone(stash_policy.sealed_chest_card(chest_crop(), X, Y, reader, bank=True))

    def test_bank_rejects_missing_deposit_text_and_bag_requires_use(self):
        frame = chest_crop(deposit=False)
        reader = chest_reader()
        self.assertIsNone(stash_policy.sealed_chest_card(frame, X, Y, reader, bank=True))
        card = stash_policy.sealed_chest_card(frame, X, Y, reader, bank=False)
        self.assertEqual((card.action, card.inside), ("使用", 0))
        self.assertIsNone(stash_policy.sealed_chest_card(
            frame, X, Y, chest_reader(action="存入仓库"), bank=False))

        icon_only = chest_crop()
        icon_only[BOTTOM - 54:BOTTOM - 25, LEFT + 31:LEFT + 111] = 0
        self.assertIsNone(stash_policy.sealed_chest_card(icon_only, X, Y, reader, bank=True))

    def test_bank_command_between_half_pixel_samples_still_requires_strict_match(self):
        reference = vision.template("deposit-one")
        h, w = reference.shape[:2]
        x, y = LEFT + 55 - w // 2, BOTTOM - 39 - h // 2
        noise = np.random.default_rng(42).normal(0, 1, (h, w, 1))
        shift = np.float32([[1, 0, .3], [0, 1, -.2]])
        for noise_scale, expected in ((22, True), (30, False)):
            with self.subTest(noise_scale=noise_scale):
                frame = chest_crop(deposit=False)
                layer = np.zeros_like(frame)
                layer[y:y + h, x:x + w] = np.clip(reference + noise_scale * noise, 0, 255).round()
                shifted = cv2.warpAffine(layer, shift, frame.shape[1::-1], flags=cv2.INTER_CUBIC)
                card = stash_policy.sealed_chest_card(np.maximum(frame, shifted), X, Y, chest_reader(), bank=True)
                self.assertEqual(card is not None, expected)

    def test_live_card_reader_uses_the_chest_rail_for_the_hovered_slot(self):
        frame = np.zeros((1068, 1920, 3), dtype=np.uint8)
        x, y = point(21)
        frame[y - Y:y + 19, x - X:x + X] = chest_crop()
        empty = [0] * 60
        empty[21] = 1
        with patch.object(vision, "near", return_value=True), \
                patch.object(vision, "scan_grid", return_value=SimpleNamespace(cells=empty)), \
                patch("deskrawl.town.right_panel", return_value=True):
            card = stash_policy.read_stash_card(frame, 21, chest_reader())
            self.assertEqual((card.name, card.quality, card.action), ("银色宝箱", "优秀宝箱", "存入仓库"))
            self.assertIsNone(stash_policy.read_stash_card(frame, 22, chest_reader()))
