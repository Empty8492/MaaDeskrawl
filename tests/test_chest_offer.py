"""The chest-only offer reader requires the hovered card, a complete grade and visible price."""
from pathlib import Path
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import chest_offer as offer, itemcheck as ic, merchant
from deskrawl.lootreader import LootReader, _tooltip_heading


FOLDER=Path(__file__).resolve().parents[1]/"runtime/replays/chests"


def sample(pattern):
    path=next(FOLDER.glob(pattern),None)
    if path is None:raise SkipTest("缺少本机仓库开箱回放")
    return cv2.imdecode(np.fromfile(path,np.uint8),1)


class ChestOfferTests(TestCase):
    def test_full_shoulder_text_on_current_merchant_and_legendary_bag_cards(self):
        reader=LootReader()
        for n,filename,name,kind,price,action in (
                (51,"*-op-76-before.png","深红卫士护肩","稀有护肩",339,"出售"),
                (40,"chest-open-89ed0d*-slot-40.png","收割者护肩","传奇护肩",407,"装备")):
            x,y=ic.point(n-1)
            frame=sample(filename)
            if action=="出售":
                frame=merchant.translated(frame)
            card=offer.inspect(frame,n-1,reader)
            self.assertIsNotNone(card)
            self.assertEqual((card.name,card.quality,card.price,card.action),(name,kind,price,action))
            l,t,r,b=_tooltip_heading(frame,(x,y),1,bounds_only=True)
            frame[b-27:b-3,l+29:l+153]=0
            self.assertIsNone(offer.inspect(frame,n-1,reader))

    def test_shoulder_in_another_subpixel_phase_and_leggings_with_divider(self):
        reader=LootReader()
        for label,slot,name,kind,price in (("cb7806",51,"深红卫士护肩","稀有护肩",339),
                                          ("fc68d2",38,"暮影追猎者护腿","稀有护腿",339)):
            frame=sample(f"chest-open-{label}*-slot-{slot}.png")
            card=offer.inspect(frame,slot-1,reader)
            self.assertIsNotNone(card)
            self.assertEqual((card.name,card.quality,card.price,card.action),(name,kind,price,"装备"))

    def test_shop_title_behind_second_rail(self):
        frame=sample("chest-open-8ea1ed*-slot-37.png")
        l,t,r,b=_tooltip_heading(frame,ic.point(36),1,bounds_only=True)
        with patch.object(offer,"_tooltip_heading",return_value=(l,t-20,r,b)):
            card=offer.inspect(frame,36,LootReader())
            self.assertIsNotNone(card)
            self.assertEqual((card.name,card.price),("翠绿鹰爪腰带",337))

    def test_current_batch_cropped_shop_quote_and_source(self):
        reader=LootReader()
        # Immutable transaction evidence survives subsequent reuse of the slot.
        for n,filename,name,price,action in (
                (37,"*-op-51-before.png","翠绿鹰爪腰带",337,"出售"),
                (51,"chest-open-cb7806*-slot-51.png","深红卫士护肩",339,"装备")):
            frame=sample(filename)
            if action=="出售":
                frame=merchant.translated(frame)
            x,y=ic.point(n-1)
            crop=frame[y-780:y+19,x-194:x+194].copy()
            frame=np.zeros_like(frame)
            frame[y-780:y+19,x-194:x+194]=crop
            card=offer.inspect(frame,n-1,reader)
            self.assertIsNotNone(card)
            self.assertEqual((card.name,card.price,card.action),(name,price,action))

    def test_two_source_cards_missed_by_basic_reader(self):
        reader=LootReader()
        for prefix,n,name,label,price in (
                ("9fb958",32,"琥珀叶护符","稀有项链",439),("32e891",40,"深红卫士护肩","稀有护肩",341)):
            frame=sample(f"chest-open-{prefix}*-slot-{n}.png")
            self.assertNotEqual(ic.inspect(frame,n-1,reader).decision,"可出售")
            card=offer.inspect(frame,n-1,reader)
            self.assertIsNotNone(card)
            self.assertEqual((card.name,card.quality,card.price,card.action),(name,label,price,"装备"))
            self.assertIsNone(offer.inspect(frame,n-2,reader))

    def test_missing_coin_lock_or_left_rarity_prefix_excludes_the_offer(self):
        frame=sample("chest-open-9fb958*-slot-32.png")
        l,t,r,b=_tooltip_heading(frame,ic.point(31),1,bounds_only=True)
        reader=LootReader()
        for area in ((l+1,b-85,l+31,b-52),(l+22,b-28,l+158,b-2),(l+81,t+57,l+126,t+80)):
            x,y,x2,y2=area
            missing=frame.copy()
            missing[y:y2,x:x2]=0
            self.assertIsNone(offer.inspect(missing,31,reader))

    def test_two_crops_cannot_outvote_a_conflicting_grade_or_amount(self):
        self.assertIsNone(offer._agree([("341",1),("341",.98),("1341",.94)],.90))
        self.assertIsNone(offer._agree([("传奇护肩",1),("传奇护肩",.97),("远古传奇护肩",.92)],.91))

    def test_rejects_typed_gems(self):
        frame=sample("chest-open-8ea1ed*-slot-10.png")
        self.assertIsNone(offer.inspect(frame,9,LootReader()))

    def test_frame_shape_and_slot_guard(self):
        reader=Mock()
        image=np.zeros((40,500,3),np.uint8)
        self.assertIsNone(offer.inspect(image,0,reader))
        self.assertIsNone(offer.inspect(np.zeros((1068,1920,3),np.uint8),True,reader))
        reader._ocr.assert_not_called()
