"""Offline receipts and true client-size cards; no input controller is instantiated."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch
import cv2
import numpy as np

from deskrawl import vision as vis
from deskrawl.device import DATA, Blocked
from deskrawl.itemcheck import decide, inspect, origin, Card, CHESTS, point, previous_intact
from deskrawl.lootreader import LootReader
from deskrawl.farm import game_only
from deskrawl.merchant import (balance, shop, normalized, matching_offer, shifted_bag, translated,
    sale_result, right_once, trade_menu, opened_context)
from deskrawl.town import roof


def image(name):
    path=DATA/'probe'/(name+'.png')
    if not path.exists():raise SkipTest('仅限本机截图回放')
    return cv2.imdecode(np.fromfile(path,np.uint8),cv2.IMREAD_COLOR)


def gear(kind='传奇武器',lock='标记为锁定',price='355',action='装备',name='红木猎弓',prefix=True):
    return decide(name,kind,action,lock,price,ordinary_prefix=prefix)


class Safety(TestCase):
    def test_chest_cannot_authorize_relocated_old_gear(self):
        im=np.zeros((1068,1920,3),np.uint8)
        x,y=point(0)
        im[y-16:y+16,x-16:x+16]=110
        before=(1,1)+(0,)*58
        after=(1,1,1)+(0,)*57
        post=im.copy()
        self.assertTrue(previous_intact(im,post,before,after,1))
        post[y-16:y+16,x-16:x+16]=0
        self.assertFalse(previous_intact(im,post,before,after,1))
        self.assertFalse(previous_intact(im,im,before,(0,1,1)+(0,)*57,1))

    def test_strict_grade_whitelist(self):
        for grade in ('普通','优秀','稀有','传奇'):
            self.assertEqual(gear(grade+'护肩').decision,'可出售')
        for label in ('远古传奇护肩','远古稀有武器','黑雾传奇项链','普通药剂','神圣护腿',
                      '符文套装护手','传奇仆从装备','传奇宝箱','橙色','武器','传 骑护腕'):
            self.assertNotEqual(gear(label).decision,'可出售',label)
        for item in (gear(lock='取消锁定'),gear(lock=''),gear(price='0'),gear(prefix=False),
                     gear(action='购买'),gear(name='红木猎弓+10'),gear(name='')):
            self.assertNotEqual(item.decision,'可出售')

    def test_same_grade_title_price_and_sell_action_are_all_required(self):
        original=gear()
        self.assertTrue(matching_offer(original,gear(action='出售')))
        for changed in (gear(),gear(price='354',action='出售'),gear(action='出售',name='无尽之弓'),
                        gear('优秀武器',action='出售'),gear('远古传奇武器',action='出售')):
            self.assertFalse(matching_offer(original,changed))
        for kind in ('普通护腿','优秀武器','稀有项链','传奇仆从装备','远古传奇项链'):
            self.assertFalse(matching_offer(gear(kind),gear(kind,action='出售')))

    def test_unknown_prior_action_never_reissued(self):
        app=SimpleNamespace(session={'pending_item':{'operation':'出售'}},dev=Mock())
        with self.assertRaises(Blocked):
            right_once(app,4,gear(action='出售'),'出售',shop)
        self.assertEqual(app.dev.mock_calls,[])
        self.assertFalse({'神话宝箱','符文宝箱','英雄宝箱'} & CHESTS)

    def test_invalid_action_cannot_send_input(self):
        for item,operation in [(gear(),'出售'),(gear(action='出售'),'开箱'),
                (Card('神话宝箱',action='使用',inside=1),'开箱'),
                (Card('黄金宝箱',action='使用',inside=2,price=30),'开箱')]:
            app=SimpleNamespace(session={},dev=Mock())
            with self.assertRaises(Blocked):right_once(app,8,item,operation,shop)
            self.assertEqual(app.dev.mock_calls,[])

    def test_wrong_gold_or_wrong_slot_never_confirms(self):
        before=vis.Grid((1,1,1,0),0,0,2,1)
        after=vis.Grid((1,0,1,0),0,0,2,1)
        self.assertTrue(sale_result(before,after,1,5000,5355,gear()))
        for i,total in [(0,5355),(1,5000),(1,5354),(1,None)]:
            self.assertFalse(sale_result(before,after,i,5000,total,gear()))
        self.assertFalse(sale_result(before,vis.Grid((1,0,0,1),0,0,2,1),1,5000,5355,gear()))


class MerchantReplays(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader=LootReader()

    def test_real_free_chest_and_protected_ancient(self):
        f=image('item10')
        self.assertTrue(opened_context(f))
        c=inspect(f,10,self.reader)
        self.assertEqual((c.name,c.inside,c.action),('银色宝箱',1,'使用'))
        self.assertFalse(inspect(f,11,self.reader).inside)
        f[703:726,327:380]=0
        self.assertFalse(inspect(f,10,self.reader).inside)
        self.assertEqual(inspect(image('tip4'),8,self.reader).decision,'保留')
        self.assertEqual(inspect(image('keep6'),6,self.reader).decision,'保留')

    def test_comparison_may_cover_upper_left(self):
        f=image('failedItem')
        self.assertGreater(f[:200,:190].mean(),4)
        self.assertTrue(game_only(f))
        f[1027:1065,800:909]=0
        self.assertFalse(game_only(f))
        self.assertFalse(game_only(f[:820]))

    def test_right_bag_after_shop_is_not_a_merchant(self):
        f=image('afterHold2')
        self.assertTrue(shifted_bag(f))
        self.assertTrue(vis.role(translated(f)))
        self.assertEqual(vis.scan_grid(translated(f),499,767).count,60)
        self.assertFalse(shop(f))
        with self.assertRaises(Blocked):
            normalized(f)

    def test_cross_checked_shop_gold(self):
        trip='d5425fcfcf8d42be8ead748320665be0'
        folder=DATA/'trips'/trip
        app=SimpleNamespace(reader=self.reader)
        for suffix,total in (('grid',12054309),('after',12054582)):
            path=folder/f'{trip}-op-14-{suffix}.png'
            if not path.exists():self.skipTest('本机商店余额样本未保留')
            self.assertEqual(balance(app,cv2.imdecode(np.fromfile(path,np.uint8),1)),total)

    def test_shop_coordinates_distinct_and_prices_confirmed(self):
        f=image('shopMain')
        self.assertTrue(shop(f))
        self.assertFalse(shop(image('newsale')))
        self.assertFalse(shop(image('bank1')))
        self.assertTrue(trade_menu(image('tradeFixture')))
        self.assertIsNotNone(roof(image('afterShop')))
        self.assertIsNotNone(roof(image('merchantHover')))
        self.assertEqual(balance(SimpleNamespace(reader=self.reader),f),11807712)
        self.assertEqual(vis.scan_grid(normalized(f),499,767).count,13)
        for normal,trade,idx,name,price in [('item12','shopBow',12,'红木猎弓',355),
                                           ('legArmor','shopLeg',10,'岩浆裂纹长裤',334)]:
            a=inspect(image(normal),idx,self.reader)
            b=inspect(normalized(image(trade)),idx,self.reader)
            self.assertEqual((a.name,a.price),(name,price))
            # These historic two sales are now handled by the equipment filter.
            self.assertEqual((b.name,b.price,b.action),(name,price,'出售'))
            self.assertFalse(matching_offer(a,b))

    def test_original_slots_and_other_sessions_are_excluded(self):
        trip='1adbecf30fa647669b8da345ff117e4f'
        folder=DATA/'trips'/trip
        if not folder.exists():self.skipTest('本机联调图未保留')
        s=dict(id=trip,new_slots={'10':trip+'-opened-1','12':trip+'-0-12-13'})
        app=SimpleNamespace(session=s,evidence=folder)
        f=normalized(image('shopMain'))
        self.assertFalse(origin(app,0,f,shop=True))
        self.assertTrue(origin(app,10,f,shop=True))
        self.assertTrue(origin(app,12,f,shop=True))
        s['new_slots']['10']=s['new_slots']['12']
        self.assertFalse(origin(app,10,f,shop=True))
        s['new_slots']['12']='another-0-12-13'
        self.assertFalse(origin(app,12,f,shop=True))
