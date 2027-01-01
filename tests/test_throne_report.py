"""Offline tests for the AFK Throne statistics reader."""
import unittest
from unittest.mock import Mock

import numpy as np

from deskrawl.throne_report import _equipment_counts, _log_row, read_report


def frame_with_text_lines(body_lines=3):
    frame = np.zeros((305, 405, 3), dtype=np.uint8)
    boxes = [(175, 12, 225, 27), (362, 12, 392, 27),
             (32, 48, 59, 62), (112, 48, 139, 62), (202, 48, 229, 62), (293, 48, 351, 62)]
    boxes += [(20, 88 + i * 31, 300, 100 + i * 31) for i in range(body_lines)]
    for x0, y0, x1, y1 in boxes:
        frame[y0:y1, x0:x1] = 230
    return frame


class ReportTests(unittest.TestCase):
    def test_settlements_have_explicit_stage_exact_duration_and_confirmed_gold(self):
        self.assertEqual(_log_row("［２１：４９］ 简单 ８－１０ 战败，用时 １：５３．７０"), {
            "kind": "战败", "level": "简单 8-10", "seconds": 113.70, "time": "21:49",
        })
        self.assertEqual(_log_row("21:47 简单 8-9 通关 2:50.61 金币+1,234"), {
            "kind": "通关", "level": "简单 8-9", "seconds": 170.61, "gold": 1234, "time": "21:47",
        })
        self.assertEqual(_log_row("21:49 8-10 战败 1:83.70"), {
            "kind": "战败", "level": "8-10", "time": "21:49",
        })

    def test_retreat_or_unrelated_failure_does_not_become_a_settlement(self):
        for line in ("21:49 退回简单 8-9", "21:49 合成失败", "21:49 简单 8-10", "21:49 简单 8-10 通关奖励",
                     "21:49 8-5 通关 8-7", "2:50.61 8-9 通关", "24:01 简单 8-10 战败"):
            with self.subTest(line=line):
                self.assertIsNone(_log_row(line))

    def test_death_and_loot_fields_only_come_from_explicit_evidence(self):
        self.assertEqual(_log_row("21:48 狂战士被深渊领主的「深渊灾变」击倒 伤害-2,641"), {
            "kind": "阵亡", "hero": "狂战士", "monster": "深渊领主",
            "skill": "深渊灾变", "damage": 2641, "time": "21:48",
        })
        self.assertEqual(_log_row("21:49 获得 [绑定抽卡券] × 2"),
                         {"kind": "获得", "name": "绑定抽卡券", "count": 2, "bound": True, "time": "21:49"})
        self.assertEqual(_log_row("21:49 获得 7 本 小经验书"),
                         {"kind": "获得", "name": "小经验书", "count": 7, "time": "21:49"})
        self.assertEqual(_log_row("21:49 获得 初级技能卷轴"),
                         {"kind": "获得", "name": "初级技能卷轴", "time": "21:49"})

    def test_equipment_counts_do_not_read_item_level_as_quantity_or_guess_conflicts(self):
        self.assertEqual(_equipment_counts(["普通装备 10", "优秀：１２", "稀有10级", "史诗 2", "史诗 3"]),
                         {"普通": 10, "优秀": 12})

    def test_header_verifies_visible_buttons_and_log_order_across_midnight(self):
        reader = Mock()
        reader._ocr.side_effect = [
            [(text, .99) for text in ("统计", "关闭", "战斗", "日志", "效率", "战利品")],
            [(text, .99) for text in ("全部 掉落 自动 成长 阵亡", "00:01 简单8-10 战败 1:53.70",
                                      "23:59 简单8-9 通关 2:50.61")],
        ]
        panel = read_report(frame_with_text_lines(), reader)
        self.assertEqual((panel.kind, panel.page, panel.scale), ("report", "logs", 1))
        self.assertEqual(panel.point("battle"), (45, 55))
        self.assertEqual(panel.point("logs"), (125, 55))
        self.assertEqual(panel.point("close"), (377, 19))
        self.assertEqual([row["time"] for row in panel.data["logs"]], ["00:01", "23:59"])

    def test_invalid_or_ambiguous_header_has_no_targets(self):
        reader = Mock()
        reader._ocr.return_value = [
            ("物品", .99), ("关闭", .99), ("战斗", .99), ("日志", .99), ("效率", .99), ("战利品", .99),
        ]
        self.assertIsNone(read_report(frame_with_text_lines(), reader))
        self.assertEqual(reader._ocr.call_count, 1)
        reader._ocr.return_value = [
            ("统计", .99), ("关闭", .99), ("战斗", .99), ("日志", .68), ("效率", .99), ("战利品", .99),
        ]
        self.assertIsNone(read_report(frame_with_text_lines(), reader))
        self.assertIsNone(read_report(np.zeros((100, 765, 3), np.uint8), reader))

    def test_visible_combat_and_loot_require_their_own_anchors(self):
        header = [(text, .99) for text in ("统计", "", "战斗", "日志", "效率", "战利品")]
        reader = Mock()
        reader._ocr.side_effect = [header, [("本关 上一场 今日", .99), ("输出", .99), ("狂战士 21,943", .99)]]
        panel = read_report(frame_with_text_lines(), reader)
        self.assertEqual(panel.page, "battle")
        self.assertEqual(len(panel.data["combat"]), 3)
        self.assertNotIn("close", panel.buttons)
        reader._ocr.side_effect = [header, [("装备累计", .99), ("普通装备 12", .99), ("优秀装备 5", .99)]]
        panel = read_report(frame_with_text_lines(), reader)
        self.assertEqual(panel.page, "loot")
        self.assertEqual(panel.data["equipment_counts"], {"普通": 12, "优秀": 5})


if __name__ == "__main__":
    unittest.main()
