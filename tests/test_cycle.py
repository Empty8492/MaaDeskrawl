"""Regression checks on the user's UI scale, entirely offline."""
import unittest
from pathlib import Path
from contextlib import closing
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sqlite3
import cv2
import numpy as np

from deskrawl import vision as vis
from deskrawl.ledger import Ledger
from deskrawl.lootreader import LootReader
from deskrawl.town import storage,right_panel,read_storage,channel,animated_battle,roof,chest_hover,tab_visible,confirmed_full
from deskrawl.mapnav import analyze
from deskrawl.logitems import gains

PROBE=Path(__file__).resolve().parents[1]/"runtime"/"probe"
def sample(name):
    p=PROBE/(name+".png")
    if not p.exists(): raise unittest.SkipTest("Missing local gameplay sample "+name)
    return cv2.imdecode(np.fromfile(p,np.uint8),cv2.IMREAD_COLOR)

class FullCycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader=LootReader()

    def test_vision_bag_combat_overlay_and_heal(self):
        for name,expected in [('first',5),('pickup',10),('collect2',11),('collect7',12),('logpick',13),('presync',15)]:
            im=sample(name)
            self.assertEqual(vis.bag(im).count,expected,name)
        self.assertIsNone(vis.bag(sample('world')))
        self.assertTrue(vis.repeat(sample('logpick')))
        self.assertFalse(vis.repeat(sample('pickup')))

    def test_count_and_grid(self):
        for name in ['first','pickup','collect2','collect7','logpick']:
            panel=sample(name)
            self.assertEqual(vis.counter(panel,self.reader),vis.bag(panel).count,name)
        self.assertEqual(vis.new_slots(vis.bag(sample('first')),vis.bag(sample('pickup'))),[5,6,7,8,9])

    def test_reorder_and_fake_last_slot(self):
        f=sample('pickup')
        f[981:1015,900:934]=f[750:784,480:514]
        self.assertEqual(vis.scan_grid(f,499,767).count,11)
        a=vis.Grid((1,1,0,0),0,0,2,1)
        b=vis.Grid((1,0,0,1),0,0,2,1)
        self.assertFalse(vis.new_slots(a,b))

    def test_town_and_counters(self):
        f=sample('bank1')
        self.assertTrue(storage(f))
        self.assertTrue(all(tab_visible(f,n) for n in range(1,9)))
        self.assertFalse(tab_visible(f,9))
        self.assertEqual(read_storage(f,self.reader),{'bag':15,'occupied':24,'page':8})
        self.assertFalse(storage(sample("world")))
        after=sample('bank2')
        self.assertEqual(vis.scan_grid(after,1009,733,5).count,30)
        self.assertEqual(vis.scan_grid(after,499,767).count,5)
        # A tooltip obscures the tab strip. Don't assign a page until it clears.
        self.assertIsNone(read_storage(after,self.reader))
        self.assertTrue(channel(sample('returnR')))
        self.assertFalse(channel(sample('bank1')))
        self.assertTrue(chest_hover(sample('chest'),roof(sample('snowtown'))))
        self.assertFalse(chest_hover(sample('afterbank'),roof(sample('afterbank'))))

    def test_map_entry_trust(self):
        self.assertTrue(analyze(sample('townmap'))['snowtown'])
        self.assertTrue(analyze(sample('nodetip'))['hover4'])
        self.assertFalse(analyze(sample('volcano'))['hover4'])
        self.assertEqual(analyze(sample('selected2'))['go'],(972,774))
        self.assertTrue(vis.near(sample('reenter1'),'enter-name',788,849,8,.8))
        after=sample('reenter4')
        self.assertTrue(animated_battle(sample('reenter3'),after))
        self.assertFalse(animated_battle(after,after))
        self.assertFalse(animated_battle(sample('bank1'),after))

    def test_one_page_does_not_determine_all_pages(self):
        self.assertFalse(confirmed_full({"8":50}))
        pages={str(i+1):50 for i in range(8)}
        self.assertTrue(confirmed_full(pages))
        pages["3"]=49
        self.assertFalse(confirmed_full(pages))

    def test_hovered_item_does_not_hide_right_panel(self):
        f=sample('problem')
        self.assertTrue(right_panel(f))
        self.assertFalse(storage(f))
        self.assertFalse(right_panel(sample('collect2')))

    def test_visible_gains(self):
        items=gains(sample('presync'),sample('acquired'),self.reader)
        self.assertTrue(any(item['name']=='农夫短衫' for item in items))
        self.assertTrue(any(item['name']=='紫晶暗影腰带' for item in items))
        self.assertFalse(gains(sample('presync'),sample('presync'),self.reader))

    def test_name_repair_is_not_a_new_pickup(self):
        with TemporaryDirectory() as tmp,closing(Ledger(tmp)) as db,patch('builtins.print'):
            db.loot([dict(name='名称待核',quality='新增占格',count=1)],'t')
            self.assertTrue(db.verify_names('t',['测试装备']))
            self.assertFalse(db.verify_names('t',['测试装备']))
            self.assertFalse(db.finish_trip(dict(returned=True,reentered=False),'trial'))
            self.assertEqual(0,db.trips())
            db.finish_trip(dict(returned=True,reentered=True),'trip')
            with closing(sqlite3.connect(db.database_path)) as reads:
                report=reads.execute('SELECT report FROM trips').fetchone()[0]
                self.assertIn('测试装备',report)
                self.assertEqual(reads.execute('SELECT count(*) FROM loot_batches').fetchone()[0],1)

if __name__=='__main__':unittest.main()
