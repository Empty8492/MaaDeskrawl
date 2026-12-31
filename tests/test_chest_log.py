"""Only visible log rows proved to be new may be credited to a chest batch."""
from pathlib import Path
from tempfile import gettempdir
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from deskrawl import chest_log as log
from deskrawl.lootreader import LootReader


class ReplayLogTests(TestCase):
    def _run(self, windows):
        texts={5:"获得[神话代币 x3]",6:"获得 [深红卫士护肩]",7:"获得[神话代币]×2",
               8:"出售[腰带]获得337金",9:"获得[深红卫士护肩]"}
        class Reader:
            def _ocr(self,images):
                return [(texts.get(int(im.ravel()[0])//10,"已通关"),.99) for im in images]
        def rows(nums):
            return None if nums is None else tuple(np.full((18,130,3),n*10,np.uint8) for n in nums)
        audit={}
        with patch.object(log,"_rows",side_effect=rows), patch.object(
                log.logitems,"_item_line",side_effect=lambda row:(row[:,:,0],"黄色")):
            values=log.read_batch(windows,Reader(),audit)
        return [(item["name"],item["count"]) for item in values],audit

    def test_real_scrolling_with_repeated_names_and_stacks(self):
        start=[1,2,3,4,5,6,7]
        middle=[4,5,6,7,8,9,9]
        final=[6,7,8,9,9,7,5]
        values,report=self._run([start,middle,middle,final,final])
        self.assertEqual(values,[("深红卫士护肩",1),("深红卫士护肩",1),("神话代币",2),("神话代币",3)])
        self.assertTrue(report["complete"])
        self.assertEqual(report["appended_rows"],5)

    def test_disjoint_or_backward_window_cannot_credit_old_records(self):
        initial=[1,2,3,4,5,6,7]
        back=[1,1,1,1,1,2,3]
        values,report=self._run([initial,back,[8,8,8,8,8,8,8],initial])
        self.assertFalse(values)
        self.assertEqual(report["gaps"],2)
        self.assertFalse(report["complete"])

    def test_short_known_prefix_and_identical_full_window(self):
        values,report=self._run([[],[6],[6,6],[6,6,7]])
        self.assertEqual(values,[("深红卫士护肩",1),("深红卫士护肩",1),("神话代币",2)])
        self.assertTrue(report["complete"])
        values,report=self._run([[5]*7,[5]*7])
        self.assertEqual((values,report["ambiguous"],report["complete"]),([],1,False))
        values,report=self._run([None,[6],[6,7]])
        self.assertEqual(values,[("神话代币",2)])
        self.assertFalse(report["baseline"])

    def test_real_game_capture(self):
        folder=Path(__file__).resolve().parents[1]/"runtime/probe"
        paths=[folder/(n+".png") for n in ("presync","acquired")]
        if not all(p.is_file() for p in paths):self.skipTest("缺少本机连续战斗日志样本")
        first,last=(cv2.imdecode(np.fromfile(p,np.uint8),1) for p in paths)
        audit={}
        items=log.read_batch([first,last,last],LootReader(),audit)
        self.assertTrue(audit["complete"])
        self.assertEqual([(i["name"],i["color"]) for i in items],
                         [("农夫短衫","白色"),("紫晶暗影腰带","黄色"),
                          ("红宝石泪滴吊坠","蓝色"),("扣带旅行靴","蓝色")])

    def test_user_log_with_legacy_layout_offset(self):
        path=Path(gettempdir())/"codex-clipboard-f40ee375-6422-4e67-a37e-7bf7da6ec84f.png"
        if not path.is_file():self.skipTest("缺少用户日志参考图")
        shot=cv2.imdecode(np.fromfile(path,np.uint8),1)
        self.assertTrue(log.visible(shot))
        empty=shot.copy()
        empty[81:248,148:447]=20
        audit={}
        items=log.read_batch([empty,shot,shot],LootReader(),audit)
        self.assertTrue(audit["complete"])
        self.assertEqual([r["name"] for r in items],
                         ["灰色冒险者披风","神话代币","甲壳尖刺护肩","黑钢头盔",
                          "圣战者大头盔","蓝宝石碎片护符","紫晶黄金护符"])
        self.assertEqual([r["color"] for r in items[:3]],["黄色","橙色","橙色"])

    def test_stack_syntax(self):
        self.assertEqual(log._parse("获得【神话代币 × ３】"),("神话代币",3))
        self.assertEqual(log._parse("获得 [抛光的蓝宝石菱形] x 12"),("抛光的蓝宝石菱形",12))
        for wrong in ("获得[金币 ×0]","获得[金币x]","获得[金币×2]×3","出售[青金石]","获得[???]"):
            self.assertIsNone(log._parse(wrong))
