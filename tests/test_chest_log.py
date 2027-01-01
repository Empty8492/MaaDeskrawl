"""Only visible log rows proved to be new may be credited to a chest batch."""
from pathlib import Path
from tempfile import gettempdir
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import chest_log as log
from deskrawl.lootreader import LootReader


class ReplayLogTests(TestCase):
    def test_weak_orange_name_requires_two_matching_native_channels(self):
        first=self._native_crop([1,2,3,4,5,6,7])
        after=self._native_crop([2,3,4,5,6,7,8])
        weak=("获得[唇龙戒]",.874)
        good=("获得[屠龙戒]",.98)
        for votes,expected in [([good,good],"屠龙戒"),
                               ([good,weak],"唇龙戒"),
                               ([good,(good[0],.87)],"唇龙戒"),
                               ([("获得[屠龙戒]×2",.99)]*2,"唇龙戒"),
                               ([("获得[虚龙戒]",.99)]*2,"唇龙戒")]:
            reader=Mock()
            reader._ocr.side_effect=[[weak],votes]
            with self.subTest(votes=votes), patch.object(
                    log,"_item_line",return_value=(np.zeros((26,108),np.uint8),"橙色")):
                rows=log.read_batch([first,after,after],reader)
                self.assertEqual([(r["name"],r["count"],r["quality_verified"]) for r in rows],
                                 [(expected,1,False)])
                self.assertEqual(reader._ocr.call_count,2)

    @staticmethod
    def _native_crop(labels, *, shifted=False, crisp=False):
        panel=np.full((233,304,3),24,np.uint8)
        panel[2:5,12:277]=(157,161,173)
        panel[227:230,12:277]=(140,144,155)
        title=log.vision.template("logtitle")
        panel[5:44,102:220]=title if crisp else cv2.GaussianBlur(title,(5,5),1.1)
        for index,label in enumerate(labels):
            y=53+24*index
            row=panel[y:y+18,5:302]
            row[:]=(53,76,96)
            row[1:16]=(79,112,141)
            cv2.putText(row,f"Gain item {label}",(12,13),cv2.FONT_HERSHEY_SIMPLEX,.42,(35,215,236),1,cv2.LINE_AA)
            if shifted:
                region=row[5:10,17:66]
                region[:]=np.minimum(region.astype(np.int16)+10,255)
        return panel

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

    def test_native_crop_accepts_soft_title_and_only_reads_the_new_rows(self):
        first=self._native_crop([1,2,3,4,5,6,7])
        latest=self._native_crop([3,4,5,6,7,8,8],shifted=True)
        score,_=log.vision.locate(first,"logtitle")
        self.assertGreaterEqual(score,.90)
        self.assertLess(score,.92)
        reader=Mock()
        reader._ocr.return_value=[("获得[神话宝箱]",.98)]*2
        audit={}
        items=log.read_batch([first,latest,latest],reader,audit)
        self.assertEqual([(item["name"],item["count"]) for item in items],[("神话宝箱",1)]*2)
        self.assertTrue(audit["complete"])
        self.assertEqual((audit["visible_frames"],audit["appended_rows"]),(3,2))
        reader._ocr.assert_called_once()
        self.assertEqual(len(reader._ocr.call_args.args[0]),2)

    def test_native_crop_rejects_missing_anchors_and_an_overlapped_prefix(self):
        first=self._native_crop([1,2,3,4,5,6,7],crisp=True)
        for area in (np.s_[2:5,12:277],np.s_[227:230,12:277],np.s_[5:44,102:220]):
            hidden=first.copy()
            hidden[area]=24
            self.assertFalse(log.visible(hidden))
        latest=self._native_crop([3,4,5,6,7,8,8],shifted=True)
        y=53+24*5
        latest[y+1:y+4,14:76]=235
        reader=Mock()
        reader._ocr.return_value=[("获得[神话宝箱]",.98)]
        audit={}
        items=log.read_batch([first,latest,latest],reader,audit)
        self.assertEqual([(item["name"],item["row"]) for item in items],[("神话宝箱",1)])
        self.assertEqual(audit["unread_rows"],1)
        self.assertFalse(audit["complete"])
        reader._ocr.assert_called_once()
        self.assertEqual(len(reader._ocr.call_args.args[0]),1)

    def test_long_short_layout_row_preserves_overlap_only_with_clear_edges(self):
        first=self._native_crop([1,2,3,4,5,6,7])
        latest=self._native_crop([3,4,5,6,7,8,9],shifted=True)
        for panel,index in ((first,5),(latest,3)):
            y=53+24*index
            row=panel[y:y+18,5:302]
            row[1:16]=log.runreader._ROW_BACKGROUND
            # Approximate a dense log line with separated strokes in the body.
            for x in range(12,252,4):
                row[2:16,x:x+3]=(35,215,236)
            coverage=(np.abs(row.astype(np.int16)-log.runreader._ROW_BACKGROUND).max(axis=2)<=15).mean()
            self.assertGreaterEqual(coverage,.35)
            self.assertLess(coverage,.38)
        reader=Mock()
        reader._ocr.return_value=[("获得[抛光的钻石菱形]",.98),("获得[抛光的蓝宝石菱形]",.98)]
        audit={}
        items=log.read_batch([first,latest,latest],reader,audit)
        self.assertEqual([(item["name"],item["count"]) for item in items],
                         [("抛光的钻石菱形",1),("抛光的蓝宝石菱形",1)])
        self.assertTrue(audit["complete"])
        self.assertEqual(audit["appended_rows"],2)
        reader._ocr.assert_called_once()
        self.assertEqual(len(reader._ocr.call_args.args[0]),2)

        covered=latest.copy()
        y=53+24*3
        covered[y+8:y+10,265:283]=24
        self.assertFalse(log.visible(covered))

    def test_four_retained_rows_allow_isolated_antialiasing_drift(self):
        first=self._native_crop([1,2,3,4,5,6,7])
        latest=self._native_crop([4,5,6,7,8,9,10])
        for index in range(4):
            y=53+24*index
            row=latest[y:y+18,5:302]
            row[1:16]=np.minimum(row[1:16].astype(np.int16)+2,255)
            contrast=np.abs(row.astype(np.int16)-log.runreader._ROW_BACKGROUND).max(axis=2)
            ink_y,ink_x=np.argwhere(contrast>=55)[0]
            row[ink_y,ink_x,0]+=23

        names=("抛光的祖母绿菱形","神话宝箱","抛光的紫水晶菱形")
        reader=Mock()
        reader._ocr.return_value=[(f"获得[{name}]",.98) for name in names]
        audit={}
        items=log.read_batch([first,latest,latest],reader,audit)
        self.assertEqual([(item["name"],item["count"]) for item in items],[(name,1) for name in names])
        self.assertEqual(audit["appended_rows"],3)
        self.assertTrue(audit["complete"])
        reader._ocr.assert_called_once()
        self.assertEqual(len(reader._ocr.call_args.args[0]),3)

    def test_row_match_rejects_even_a_faint_change_to_a_stack_digit(self):
        two=log._rows(self._native_crop(["x2"]))[0]
        three=log._rows(self._native_crop(["x3"]))[0]
        faint_three=cv2.addWeighted(two,.77,three,.23,0)
        delta=cv2.absdiff(two,faint_three).max(axis=2)
        self.assertGreater(delta.max(),20)
        self.assertLessEqual(delta.max(),28)
        self.assertLess(delta.mean(),2)
        self.assertFalse(log._same(two,faint_three))

    def test_three_distinct_rows_moving_together_anchor_four_gains(self):
        before=log._rows(self._native_crop([1,2,3,4,5,6,7]))
        after=log._rows(self._native_crop([5,6,7,8,9,9,10]))
        def shift(row):
            moved=np.concatenate((row[1:],row[-1:]))
            return cv2.addWeighted(row,.77,moved,.23,0)
        moved=tuple(map(shift,after[:3]))+after[3:]
        self.assertFalse(log._same(before[-3],moved[0]))
        self.assertEqual(len(log._new_rows(before,moved)),4)
        self.assertIsNone(log._new_rows(moved,before))
        self.assertIsNone(log._new_rows(before,moved[1:]+(after[-1],)))
        self.assertIsNone(log._new_rows(before,(after[0],)+moved[1:]))
        repeated=(before[-1],)*7
        self.assertIsNone(log._new_rows(repeated,(shift(before[-1]),)*3+after[3:]))
        changed=moved[2].copy()
        changed[5:12,98:101,1]+=22
        self.assertIsNone(log._new_rows(before,moved[:2]+(changed,)+moved[3:]))

    def test_pickup_accepts_only_one_strong_pixel_aligned_with_the_scroll(self):
        old=np.full((18,297,3),60,np.uint8)
        old[4:7,40:220]=180
        moved=cv2.addWeighted(old,.90,np.roll(old,-1,axis=0),.10,0)
        moved[6,144]=143
        self.assertIsNone(log._vertical_drift(old,moved))
        self.assertIsNotNone(log._vertical_drift(old,moved,check_icons=True))
        for y,x,value in ((6,145,143),(6,144,217),(6,144,139)):
            changed=moved.copy()
            changed[y,x]=value
            self.assertIsNone(log._vertical_drift(old,changed,check_icons=True))
        moved[6,144]=168
        moved[10,144]=97
        self.assertIsNone(log._vertical_drift(old,moved,check_icons=True))

    def test_two_long_anchors_require_stable_tail_and_separate_icon_check(self):
        rows=log._rows(self._native_crop([1,2,3,4,5,6,7]))
        def dense(label):
            r=rows[0].copy()
            cv2.putText(r,label*7,(1,13),cv2.FONT_HERSHEY_SIMPLEX,.42,(35,215,236),1,cv2.LINE_AA)
            return r
        def shift(row):
            return cv2.addWeighted(row,.83,np.concatenate((row[1:],row[-1:])),.17,0)
        old=rows[:5]+(dense("ABCD"),dense("MXYZ"))
        new=tuple(map(shift,old[-2:]))+rows[2:]
        reader=Mock()
        reader._ocr.return_value=[("获得[神话宝箱]",.99)]*5
        with patch.object(log,"_rows",side_effect=lambda r:r):
            self.assertEqual(log.read_batch([old,new,new],reader),[])
            self.assertEqual(len(log.pickup_tail([old,new,new],reader)),5)
            self.assertFalse(log.pickup_tail([old,new],reader))
            self.assertFalse(log.pickup_tail([old,new,old],reader))
            self.assertFalse(log.pickup_tail([old,(new[0],old[-1])+new[2:],new],reader))
            repeated=(old[-1],)*7
            duplicate=(new[1],)*2+new[2:]
            self.assertFalse(log.pickup_tail([repeated,duplicate,duplicate],reader))
            reader._ocr.return_value=[("获得[神话宝箱]x2",.99)]*5
            self.assertEqual([i["count"] for i in log.pickup_tail([old,new,new],reader)],[2]*5)

    def test_borderline_prefix_only_for_icon_corroboration(self):
        row=log._rows(self._native_crop([1]))[0]
        row[1,9:71]=log.runreader._ROW_BACKGROUND
        row[1,10:34:2,0]+=56
        row[1,40,0]+=16
        self.assertIsNone(log._item_line(row))
        self.assertIsNotNone(log._item_line(row,check_icons=True))
        row[1,41,0]+=16
        self.assertIsNone(log._item_line(row,check_icons=True))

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
