"""Offline item-card checks and daily storage eligibility."""

from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from deskrawl import vision as vis
from deskrawl.lootreader import LootReader
from deskrawl.stash_policy import read_stash_card, stash_category


PROBE = Path(__file__).resolve().parents[1] / "runtime" / "probe"


def _sample(name):
    path = PROBE / f"{name}.png"
    if not path.is_file():
        raise unittest.SkipTest(f"本机没有 {name} 实机截图")
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


class StashPolicyTests(unittest.TestCase):
    def test_categories_accept_only_explicit_whitelist(self):
        allowed = [
            ("涌动心智吊坠", "远古 传奇 项链", "远古传奇装备"),
            ("锁链护手", "神圣传说手套", "神圣装备"),
            ("黄金可汗之鞍", "黑雾传奇仆从装备", "黑雾装备"),
            ("黄金可汗之鞍", "传奇 仆从装备", "传奇仆从装备"),
            ("幻影形态符文", "宏伟符文", "宏伟及以上符文"),
            ("幻影形态符文", "神圣套装符文", "宏伟及以上符文"),
            ("幻影形态符文", "符文套装", "宏伟及以上符文"),
            ("焰鞭魔之缰", "传说 缰绳", "传奇缰绳"),
            ("开光石", "普通材料", "材料"),
            ("金条", "普通其他", "材料"),
            ("月光精华", "制作材料", "材料"),
        ]
        for name, kind, label in allowed:
            with self.subTest(name=name, kind=kind):
                self.assertEqual(stash_category(name, kind), label)

        rejected = [
            ("收割者护肩", "传奇护肩"), ("黑雾护肩", "普通护肩"),
            ("焰鞭魔之缰", "稀有 缰绳"), ("幻影形态符文", "稀有符文"),
            ("幻影形态符文", "传奇符文"), ("幻影形态符文", "稀有符文套装"),
            ("幻影形态符文", "套装符文"), ("宏伟幻影符文", "符文"),
            ("抛光的蓝宝石菱形", "普通 宝石"), ("金条", "待核"),
            ("名称待核", "远古传奇护肩"), ("开光石", "未确认材料"),
            ("稀有材料包", "稀有宝箱"), ("灵魂之剑", "远古稀有武器"),
        ]
        for name, kind in rejected:
            with self.subTest(name=name, kind=kind):
                self.assertIsNone(stash_category(name, kind))

    def test_stash_anti_aliasing_requires_exact_action_and_icon(self):
        from deskrawl.stash_policy import _deposit_action
        frame = np.zeros((145, 260, 3), np.uint8)
        icon = vis.template("deposit-one")
        h, w = icon.shape[:2]
        x, y = 80 - w // 2, 80 - h // 2
        frame[y:y+h, x:x+w] = icon
        with patch.object(vis, "locate", return_value=(.895, (80, 80))):
            self.assertTrue(_deposit_action(frame, 25, 119, "存入仓库"))
            self.assertFalse(_deposit_action(frame, 25, 119, "存人仓库"))
            self.assertFalse(_deposit_action(frame, 35, 119, "存入仓库"))
            self.assertFalse(_deposit_action(np.zeros_like(frame), 25, 119, "存入仓库"))

    def test_reads_hovered_card_not_the_equipped_comparison(self):
        reader = LootReader()
        cases = [
            ("tip4", 8, "涌动心智吊坠", "远古传奇项链", "装备", "远古传奇装备"),
            ("keep6", 6, "黄金可汗之鞍", "传奇仆从装备", "装备", "传奇仆从装备"),
            ("tip6", 5, "抛光的蓝宝石菱形", "普通宝石", "拆分堆叠", None),
        ]
        for image, slot, name, kind, action, category in cases:
            with self.subTest(image=image):
                frame = _sample(image)
                card = read_stash_card(frame, slot, reader)
                self.assertIsNotNone(card)
                self.assertEqual((card.name, card.quality, card.action), (name, kind, action))
                self.assertEqual(stash_category(card.name, card.quality), category)
                self.assertIsNone(read_stash_card(frame, slot + 1, reader))

    def test_warehouse_action_requires_its_icon_and_unlocked_label(self):
        frame = _sample("problem")
        reader = LootReader()
        card = read_stash_card(frame, 33, reader)
        self.assertIsNotNone(card)
        self.assertEqual((card.name, card.quality, card.action), ("红木猎弓", "优秀武器", "存入仓库"))
        self.assertIsNone(stash_category(card.name, card.quality))
        self.assertIsNone(read_stash_card(frame, 23, reader))
        self.assertIsNone(read_stash_card(frame, -1, reader))

        locate = vis.locate

        def missing_deposit(image, name, zone=None):
            return (-1, None) if name == "deposit-one" else locate(image, name, zone)

        with patch.object(vis, "locate", side_effect=missing_deposit):
            self.assertIsNone(read_stash_card(frame, 33, reader))

        unchanged_item = frame.copy()
        frame[846:870, 487:611] = 0
        self.assertIsNone(read_stash_card(frame, 33, reader))
        self.assertIsNotNone(read_stash_card(unchanged_item, 33, reader))


if __name__ == "__main__":
    unittest.main()
