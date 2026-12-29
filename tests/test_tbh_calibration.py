from types import SimpleNamespace
from pathlib import Path
from unittest import TestCase
import cv2
import numpy as np

from deskrawl.tbh_cube import batch_totals, result_box
from deskrawl import tbh_vision as v
from deskrawl.tbh_actions import deposit_direction


class RealOutcome(TestCase):
    def sample(self,file,xy):
        source=Path(__file__).parent/'fixtures/tbh_v2'/file
        if not source.is_file():
            self.skipTest("需要本机 TBH 腐蚀或入库回放样本")
        crop=cv2.imdecode(np.fromfile(source,np.uint8),1)
        im=np.zeros((1115,1212,3),np.uint8)
        x,y=xy
        im[y:y+crop.shape[0],x:x+crop.shape[1]]=crop
        return im

    def test_confirm_batch_busy_count(self):
        im=self.sample('batch-result.png',(813,310))
        reader=SimpleNamespace(text=v.PanelText())
        self.assertEqual(batch_totals(reader,im),(81,261))
        self.assertEqual(result_box(im),(1008,380))
        self.assertTrue(v.near(im,'cube-result-confirm',(1078,701),5,.87))
        self.assertFalse(v.near(im,'cube-result-confirm',(938,701),5,.87))

    def test_store_hover_while_reverse_forbidden(self):
        im=self.sample('deposit-right-hover.png',(0,305))
        self.assertEqual(v.bank(im),(0,0))
        self.assertTrue(deposit_direction(im,(0,0)))
        im[807:821,251:265]=im[807:821,90:104]
        self.assertFalse(deposit_direction(im,(0,0)))
