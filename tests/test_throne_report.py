"""Offline tests for the AFK Throne statistics reader."""
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from deskrawl.throne_report import _equipment_counts, _log_row, read_report


_HEADER = ["战斗", "效率", "战利品", "离线", "日志"]


def reads(*lines):
    return [(line, .99) for line in lines]


def report_frame(page):
    frame = np.full((305, 405, 3), 233, dtype=np.uint8)
    frame[:38] = (22, 33, 50)
    cv2.line(frame, (378, 19), (386, 27), (225, 225, 225))
    cv2.line(frame, (386, 19), (378, 27), (225, 225, 225))
    x0, x1 = {"battle": (15, 47), "loot": (96, 141), "logs": (190, 223), "offline": (151, 182)}[page]
    frame[35:37, x0:x1] = (66, 206, 243)
    if page == "logs":
        for y in (110, 136, 161):
            frame[y:y + 8, 20:44] = 61
            frame[y:y + 8, 97:205] = 61
    if page == "loot":
        for y in (201, 224, 248, 272):
            frame[y:y + 8, 24:43] = 61
            frame[y:y + 8, 342:378] = 61
    return frame


class ReportTests(unittest.TestCase):
    def test_live_report_cleanup_requires_the_complete_header_and_x(self):
        reader=Mock()
        reader._ocr.return_value=reads(*_HEADER)
        frame=report_frame("battle")
        panel=read_report(frame,reader,close_only=True)
        self.assertEqual(panel.data,{})
        self.assertEqual(panel.buttons,{"close":(382,23)})
        reader._ocr.return_value=reads("战斗","效率","战利品","","日志")
        self.assertIsNone(read_report(frame,reader,close_only=True))
        reader._ocr.return_value=reads(*_HEADER)
        frame[19:28,378:387]=0
        self.assertIsNone(read_report(frame,reader,close_only=True))

    def test_midnight_only_explicit_empty_notice_resets_log(self):
        frame = report_frame("logs")
        frame[98:-18, 17:388] = 233
        for text in ("暂无重要事件", "", "无法识别"):
            reader = Mock()
            reader._ocr.side_effect = [reads(*_HEADER), reads("全部", "自动", "成长", "阵亡"), reads(text)]
            page = read_report(frame, reader)
            if text == "暂无重要事件":
                self.assertEqual(page.data["logs"], [])
            else:
                self.assertIsNone(page)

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

    def test_victory_card_records_only_the_signed_gold_beside_its_valid_duration(self):
        self.assertEqual(_log_row("23:31 简单9-6通关（3:10.76·+538)"), {
            "kind": "通关", "level": "简单 9-6", "seconds": 190.76, "gold": 538, "time": "23:31",
        })
        diverse = _log_row("20:07 普通 3-10 通关（2:38.12 · ＋1,275 ）")
        self.assertEqual((diverse["seconds"], diverse["gold"]), (158.12, 1275))
        for event in (
            "简单9-7战败（1:32.38·+538）",
            "简单9-6通关（3:10.76） +538",
            "简单9-6通关（3:10.76·538）",
            "简单9-6通关（3:10.76·+53B）",
            "简单9-6通关（3:70.76·+538）",
            "简单9-6通关（0:00.00·+538）",
            "简单9-6通关（3:10.76·+538经验）",
        ):
            with self.subTest(event=event):
                entry = _log_row(f"23:31 {event}")
                self.assertIsNotNone(entry)
                self.assertNotIn("gold", entry)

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
            reads(*_HEADER),
            reads("全部", "自动", "成长", "阵亡"),
            reads("00:01", "简单9-3战败（1:38.18）",
                  "00:01", "暗夜游侠阵亡：贪婪宝箱怪-937",
                  "23:59", "简单9-4战败（1:12.05）"),
        ]
        panel = read_report(report_frame("logs"), reader)
        self.assertEqual((panel.kind, panel.page, panel.scale), ("report", "logs", 1))
        self.assertEqual(panel.point("battle"), (31, 23))
        self.assertEqual(panel.point("logs"), (206, 23))
        self.assertEqual(panel.point("loot"), (118, 23))
        self.assertEqual(panel.point("close"), (382, 23))
        self.assertEqual([row["time"] for row in panel.data["logs"]], ["00:01", "00:01", "23:59"])
        self.assertEqual(panel.data["logs"][1], {"kind": "阵亡", "hero": "暗夜游侠", "monster": "贪婪宝箱怪",
                                                  "damage": 937, "time": "00:01"})

    def test_unknown_or_obscured_report_has_no_navigation_targets(self):
        reader = Mock()
        reader._ocr.return_value = reads("物品", *_HEADER[1:])
        self.assertIsNone(read_report(report_frame("logs"), reader))
        self.assertEqual(reader._ocr.call_count, 1)
        reader._ocr.side_effect = [reads(*_HEADER), reads("全部", "自动", "成长", "")]
        self.assertIsNone(read_report(report_frame("logs"), reader))

        reader.reset_mock()
        for mask in ("close", "underline", "other-tab"):
            with self.subTest(mask=mask):
                frame = report_frame("logs")
                if mask == "close":
                    frame[17:29, 375:392] = 0
                elif mask == "underline":
                    frame[35:37] = 0
                else:
                    frame[35:37, 15:47] = (66, 206, 243)
                self.assertIsNone(read_report(frame, reader))
        reader._ocr.assert_not_called()
        reader._ocr.side_effect = [reads(*_HEADER)]
        hidden_body = report_frame("logs")
        hidden_body[97:] = 0
        self.assertIsNone(read_report(hidden_body, reader))

        reader._ocr.side_effect = [reads(*_HEADER)]
        panel = read_report(report_frame("offline"), reader)
        self.assertEqual((panel.kind, panel.page, panel.buttons), ("report", "other", {}))
        self.assertIsNone(read_report(np.zeros((100, 765, 3), np.uint8), reader))

    def test_battle_and_loot_need_their_own_visible_page_anchors(self):
        reader = Mock()
        reader._ocr.side_effect = [
            reads(*_HEADER), reads("输出", "承伤", "治疗"),
            reads("上一场简单9-4·1:12·战斗失败", "全队10.3K/秒", "暗夜游侠[阵亡]", "5,196/秒 50%"),
        ]
        panel = read_report(report_frame("battle"), reader)
        self.assertEqual(panel.page, "battle")
        self.assertEqual(panel.data["combat"], ["上一场简单9-4·1:12·战斗失败 · 全队10.3K/秒",
                                                 "暗夜游侠[阵亡] · 5,196/秒 50%"])
        reader._ocr.side_effect = [
            reads(*_HEADER), reads("装备掉落（实色拾取 · 浅色分解）"),
            reads("史诗", "7拾取", "稀有", "35拾取", "优秀", "50拾取", "普通", "69拾取"),
        ]
        panel = read_report(report_frame("loot"), reader)
        self.assertEqual(panel.page, "loot")
        self.assertEqual(panel.data["equipment_counts"], {"史诗": 7, "稀有": 35, "优秀": 50, "普通": 69})
        self.assertEqual(panel.point("logs"), (206, 23))

    def test_two_quality_loot_page_after_midnight(self):
        reader = Mock()
        reader._ocr.side_effect = [
            reads(*_HEADER), reads("装备掉落（实色拾取 · 浅色分解）"),
            reads("稀有", "3拾取", "普通", "1拾取"),
        ]
        panel = read_report(report_frame("loot")[:258], reader)
        self.assertEqual(panel.data["equipment_counts"], {"稀有":3,"普通":1})

    def test_unreadable_live_clock_needs_three_distinct_combat_rows(self):
        reader=Mock()
        for hero in ("狂战士","赤焰法师"):
            reader._ocr.side_effect = [reads(*_HEADER), reads("输出","承伤","治疗"),
                                       reads("","全队10K","暗夜游侠","5K","赤焰法师","3K",hero,"1K")]
            panel=read_report(report_frame("battle"),reader)
            if hero=="狂战士":
                self.assertEqual(panel.data["combat"],[])
                self.assertIn("logs",panel.buttons)
            else:
                self.assertIsNone(panel)

    def test_click_targets_scale_only_after_the_resized_header_validates(self):
        reader = Mock()
        reader._ocr.side_effect = [
            reads(*_HEADER), reads("全部", "自动", "成长", "阵亡"),
            reads("23:10", "简单9-3战败（1:38.18）", "23:09", "简单9-2通关",
                  "23:08", "简单9-4战败（1:12.05）"),
        ]
        frame = report_frame("logs")
        frame[np.all(frame == 61, axis=2)] = 139
        larger = cv2.resize(frame, (608, 458), interpolation=cv2.INTER_NEAREST)
        panel = read_report(larger, reader)
        self.assertEqual(panel.page, "logs")
        self.assertEqual(panel.point("logs"), (309, 35))
        self.assertEqual(panel.point("close"), (573, 35))
        self.assertEqual([row["time"] for row in panel.data["logs"]], ["23:10", "23:09", "23:08"])


if __name__ == "__main__":
    unittest.main()
