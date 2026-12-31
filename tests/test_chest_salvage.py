"""Offline replay for the native legendary salvage action."""
from pathlib import Path
from tempfile import gettempdir
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import chest_salvage as salvage, itemcheck, vision
from deskrawl.device import Blocked
from deskrawl.lootreader import LootReader


def picture(seed):
    return np.random.default_rng(seed).integers(40,235,(45,45,3),dtype=np.uint8)


def tile(frame,index,value):
    x,y=itemcheck.point(index)
    frame[y-22:y+23,x-22:x+23]=value


class SalvageTests(TestCase):
    def setUp(self):
        self.before=np.zeros((*vision.SHAPE,3),dtype=np.uint8)
        for i in (6,9,12):
            tile(self.before,i,picture(i))
        self.after=self.before.copy()
        tile(self.after,6,0)
        tile(self.after,9,picture(90))

    def test_menu_screenshot_requires_all_four_button_labels(self):
        path=Path(gettempdir())/"codex-clipboard-9f4a062c-3b0b-4b76-ad57-215fb3162f57.png"
        if not path.is_file():
            self.skipTest("本机缺少分解面板截图")
        cropped=cv2.imdecode(np.fromfile(path,np.uint8),1)
        f=np.zeros((*vision.SHAPE,3),dtype=np.uint8)
        f[248:1053,674:1768]=cropped
        r=LootReader()
        self.assertEqual(salvage.point(f,r),(996,767))
        self.assertTrue(salvage._protected(f))
        self.assertEqual(salvage._counter(f,r)[1].count,49)
        for l,t,w,h in ((248,498,141,40),(245,461,140,28),(177,579,100,29),(287,215,80,49)):
            bad=f.copy()
            bad[t+248:t+248+h,l+674:l+674+w]=0
            self.assertIsNone(salvage.point(bad,r))

    def test_extra_button_glyphs_cannot_be_cropped_away(self):
        frame = self.before.copy()
        frame[516:523, 338:345] = (20, 100, 180)
        labels = [(label, .99) for _, label in salvage._TEXT] + [("分解所有传奇", .99)] * 3
        reader = Mock()
        reader._ocr.return_value = labels
        with patch.object(salvage, "_offset", return_value=(0, 0)):
            self.assertEqual(salvage.point(frame, reader), (322, 519))
            for x in (225, 404):
                with self.subTest(x=x):
                    altered = frame.copy()
                    altered[513:527, x:x+2] = 205
                    reader._ocr.reset_mock()
                    self.assertIsNone(salvage.point(altered, reader))
                    reader._ocr.assert_not_called()

    def test_full_button_requires_exact_ordinary_legendary_label(self):
        frame = self.before.copy()
        frame[516:523, 338:345] = (20, 100, 180)
        labels = [(label, .99) for _, label in salvage._TEXT] + [("分解所有传奇", .99)] * 3
        reader = Mock()
        with patch.object(salvage, "_offset", return_value=(0, 0)):
            for result in ("分解所有远古传奇", "远古 分解所有传奇", "分解所有传奇 远古"):
                with self.subTest(result=result):
                    reader._ocr.return_value = [*labels[:-1], (result, .99)]
                    self.assertIsNone(salvage.point(frame, reader))

    def test_receipt_needs_exact_source_and_preserves_other_items(self):
        reader=Mock()
        got=salvage._changes(self.before,self.after,[6,9],reader)
        self.assertEqual(got,([6,9],[9],[]))
        for i,which in ((12,0),(12,picture(31)),(6,picture(6))):
            bad=self.after.copy()
            tile(bad,i,which)
            self.assertIsNone(salvage._changes(self.before,bad,[6,9],reader))
        self.assertIsNone(salvage._changes(self.before,self.after,[9],reader))
        self.assertIsNone(salvage._changes(self.before,self.after,[6,9,14],reader))

    def test_protects_old_stack_quantity_and_records_material_increase(self):
        after=self.after.copy()
        x,y=itemcheck.point(12)
        after[y+7:y+15,x+12:x+19]=220
        with patch.object(salvage.stash,'_quantity',side_effect=[3,6]):
            self.assertEqual(salvage._changes(self.before,after,[6,9],Mock()),
                             ([6,9],[9],[(12,3)]))
        for amounts in ((6,3),(None,6)):
            with patch.object(salvage.stash,'_quantity',side_effect=amounts):
                self.assertIsNone(salvage._changes(self.before,after,[6,9],Mock()))

    def test_intent_persisted_before_click_and_recovery_does_not_click(self):
        frame=self.before.copy()
        for i in range(5):
            tile(frame,i,picture(40+i))
        f=Mock()
        ctx=dict(active=True,pending_boxes=[])
        f.session=dict(stage="warehouse_chests",chest_job=ctx)
        f.last_count=8
        f.frame.return_value=frame
        def click(_,guard,remember):
            self.assertTrue(guard(frame))
            remember()
            self.assertEqual(ctx["intent"]["slots"],[6,9])
            self.assertEqual(ctx["intent"]["before_count"],8)
            f.persist.assert_called_once()
        f.dev.click.side_effect=click
        with patch.object(salvage,'point',return_value=(996,767)),patch.object(
                salvage,'_protected',return_value=True),patch.object(salvage.stash,'_present',return_value=True),patch.object(
                salvage,'_sources',return_value=True),patch.object(salvage,'_counter',
                return_value=(frame,vision.scan_grid(frame,499,767))),patch.object(
                salvage,'settle',side_effect=Blocked("分解后待核")),patch.object(salvage,'pause'):
            with self.assertRaises(Blocked):salvage.run(f,ctx,[6,9])
            with self.assertRaises(Blocked):salvage.run(f,ctx,[6,9])
            self.assertEqual(f.dev.click.call_count,1)
        with patch.object(salvage,'_read_file',side_effect=Blocked("等待截图")):
            with self.assertRaises(Blocked):salvage.settle(f,ctx)
        self.assertEqual(f.dev.click.call_count,1)
        self.assertEqual(ctx["intent"]["kind"],"salvage")

    def test_invalid_slots_and_unclosed_transaction(self):
        for bad in ([4],[5,5],[],[-1],[True],[60]):
            with self.assertRaises(Blocked):salvage._slots(bad)
        ctx=dict(active=True)
        f=Mock(session={"stage":"warehouse_chests","chest_job":ctx,"pending_item":{"key":"0"}})
        with self.assertRaises(Blocked):
            salvage.run(f,ctx,[8])
        f.dev.click.assert_not_called()
