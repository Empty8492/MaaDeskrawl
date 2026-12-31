"""Offline storage receipts and recovery checks. No game or input device."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from deskrawl import vision as vis
from deskrawl.device import Blocked
from deskrawl.itemcheck import point, Card
from deskrawl.lootreader import LootReader
from deskrawl.stash import planned, receipt, warehouse_grid, _quantity, _tile, run_bank, _other_page, _stash_card, _one
from deskrawl.town import Town, right_panel, highlighted_page
from deskrawl.stash_policy import stash_category

BASE = Path(__file__).resolve().parents[1]
PROBE = BASE/'runtime'/'probe'
PREVIOUS = BASE/'runtime'/'trips'/'d5425fcfcf8d42be8ead748320665be0'


def image(path):
    if not path.is_file():
        raise SkipTest('缺本机截图 '+path.name)
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


def replace_tile(target, dest_point, source, source_point):
    a, b = dest_point
    x, y = source_point
    target[b-22:b+23, a-22:a+23] = source[y-22:y+23, x-22:x+23]


class StackCounter(TestCase):
    def setUp(self):
        self.tile=np.full((45,45,3),30,np.uint8)
        cv2.rectangle(self.tile,(33,26),(40,32),(255,255,255),1)
        self.tile[26:38,39:41]=250
        self.tile[37:39,33:41]=245
        self.reader=Mock()

    def test_clipped_digit_needs_three_matching_full_corner_readings(self):
        self.reader._ocr.side_effect=[[("9",.99),("9.",.79)],[("9",.99)]*3]
        self.assertEqual(_quantity(self.tile,self.reader),9)
        first,second=self.reader._ocr.call_args_list
        self.assertEqual(len(second.args[0]),3)
        self.assertGreater(second.args[0][0].shape[1],first.args[0][0].shape[1])

    def test_disagreement_low_scores_and_leading_strokes_stay_pending(self):
        for bad in [("8",.99),("9",.91),("9.",.99),("19",.99)]:
            self.reader._ocr.side_effect=[[("9",.99),("9.",.79)],[("9",.99)]*2+[bad]]
            self.assertIsNone(_quantity(self.tile,self.reader))
        for bad in [("8",.99),("19",.71),("9.",.99),("9.5",.80)]:
            self.reader._ocr.return_value=[("9",.99),bad]
            self.reader._ocr.side_effect=None
            self.reader._ocr.reset_mock()
            self.assertIsNone(_quantity(self.tile,self.reader))
            self.reader._ocr.assert_called_once()
        self.tile[26:38,27]=255
        self.reader._ocr.reset_mock()
        self.reader._ocr.return_value=[("9",.99),("9.",.79)]
        self.assertIsNone(_quantity(self.tile,self.reader))
        self.reader._ocr.assert_called_once()


class Selection(TestCase):
    def test_hover_is_not_a_storage_receipt(self):
        from deskrawl.stash import _same_item
        folder = BASE/'runtime'/'trips'/'4b9dbe23659b42cb844d16f482386d51'
        plain = image(folder/'stash-1-before.png')
        detail = image(folder/'stash-1-detail.png')
        p = point(10)
        self.assertTrue(_same_item(_tile(plain, p), _tile(detail, p), hover=True))
        self.assertFalse(_same_item(_tile(plain, p), _tile(detail, p)))
        self.assertFalse(_same_item(_tile(plain, p), _tile(detail, point(11)), hover=True))

    def test_requires_current_origin_and_valid_whitelist(self):
        session = {'stash_plan':{'9':{'name':'开光石','quality':'制作材料','source_key':'old'}},
                   'new_slots':{'9':'new'}}
        self.assertIsNone(planned(session, 9, stash_category))
        session['new_slots']['9'] = 'old'
        self.assertEqual(planned(session,9,stash_category)['name'], '开光石')
        session['stash_plan']['9'].update(name='抛光的钻石菱形',quality='优秀宝石')
        self.assertIsNone(planned(session,9,stash_category))
        self.assertIsNone(planned(session,59,stash_category))

    def test_legacy_deposit_only_reports_visible_counts(self):
        town = SimpleNamespace(hold=Mock(), dev=Mock(), app=Mock())
        Town.do_deposit(town,np.zeros((1068,1920,3),np.uint8))
        town.hold.assert_called_once()
        self.assertFalse(town.dev.mock_calls)

    def test_empty_plan_and_full_warehouse(self):
        frame = image(PROBE/'bank1.png')
        for used, counts, expected in [
            (57, {'8':19}, 'return'), (60, {'8':19}, 'hold'),
            (60, {str(i):50 for i in range(1,9)}, 'native'), (60, {'8':50}, 'hold')
        ]:
            with self.subTest(used=used,expected=expected):
                app = Mock(last_count=used)
                s = dict(id='t',stash_pages=counts,stash_plan={},merchant_checked=True)
                info = dict(bag=used,occupied=counts['8'],page=8)
                town = SimpleNamespace(app=app,s=s,dev=Mock(),hold=Mock(),close_bank=Mock(),
                                       stable_bank=lambda:(frame,info))
                run_bank(town,frame)
                self.assertEqual(town.hold.called,expected=='hold')
                self.assertEqual(town.close_bank.called,expected!='hold')
                self.assertEqual(bool(s.get('no_space')),expected=='native')
                self.assertFalse(town.dev.mock_calls)

    def test_pending_never_reissues_click(self):
        town=SimpleNamespace(app=Mock(),s={'pending_deposit':{'slot':5}},dev=Mock(),hold=Mock())
        run_bank(town,None)
        town.hold.assert_called_once()
        self.assertFalse(town.dev.mock_calls)

    def test_missing_or_legacy_plan_never_starts_bank(self):
        for session in ({}, {'merchant_checked':True}, {'stash_plan':{}}):
            town=SimpleNamespace(app=Mock(),s=session,dev=Mock(),hold=Mock())
            run_bank(town,None)
            town.hold.assert_called_once()
            self.assertFalse(town.dev.mock_calls)


class PageReceipts(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader=LootReader()

    def test_single_destination_and_distinct_source(self):
        baseline=image(PREVIOUS/'store-1-before.png')
        legacy_bulk=image(PREVIOUS/'store-1-after.png')
        after=baseline.copy()
        src,dst=11,3
        bank=warehouse_grid(baseline)
        replace_tile(after,point(src),legacy_bulk,point(src))
        replace_tile(after,bank.point(dst),legacy_bulk,bank.point(dst))
        result=receipt(baseline,after,src,self.reader)
        self.assertEqual((result['destination'],result['increase'],result['stacked']),(4,1,False))
        replaced=after.copy()
        replace_tile(replaced,bank.point(dst),legacy_bulk,bank.point(4))
        self.assertIsNone(receipt(baseline,replaced,src,self.reader))
        replace_tile(after,bank.point(4),legacy_bulk,bank.point(4))
        self.assertIsNone(receipt(baseline,after,src,self.reader))
        self.assertIsNone(receipt(baseline,legacy_bulk,src,self.reader))
        self.assertIsNone(receipt(baseline,baseline,src,self.reader))

    def test_key_submission_is_persisted_first_and_never_replayed(self):
        before=image(PREVIOUS/'store-1-before.png')
        entry=dict(name='开光石',quality='制作材料',source_key='test-key')
        src=11
        session=dict(stash_plan={str(src):entry},new_slots={str(src):'test-key'})
        grid=vis.scan_grid(before,499,767)
        info=dict(page=4,bag=grid.count,occupied=warehouse_grid(before).count)
        dev=Mock()
        dev.owns.return_value=True
        dev.ctrl.post_click.return_value.wait.return_value.succeeded=False
        app=Mock(session=session,dev=dev,last_count=grid.count)
        app.frame.return_value=before
        pending_on_disk=[]
        app.persist.side_effect=lambda:pending_on_disk.append(session.get('pending_deposit',{}).copy())
        def click(*args,**kwargs):
            self.assertEqual(kwargs.get('contact'),1)
            self.assertEqual(pending_on_disk[-1]['source_key'],'test-key')
            return dev.ctrl.post_click.return_value
        dev.ctrl.post_click.side_effect=click
        town=SimpleNamespace(app=app,s=session)
        card=Card('开光石','制作材料','保留','材料','存入仓库')
        with patch('deskrawl.stash.origin',return_value=True),patch('deskrawl.stash.pause'), \
                patch('deskrawl.stash._present',return_value=True),patch('deskrawl.stash._stash_card',return_value=card):
            with self.assertRaises(Blocked):
                _one(town,before,info,src,entry)
            with self.assertRaises(Blocked):
                _one(town,before,info,src,entry)
        self.assertEqual(dev.ctrl.post_click.call_count,1)
        self.assertEqual(session['pending_deposit']['slot'],src+1)

    def test_stack_requires_icon_and_quantity_delta(self):
        # The gem here is only a screenshot fixture for a stack of two.
        f=image(PROBE/'bank1.png')
        src=5
        self.assertEqual(_quantity(_tile(f,point(4)),self.reader),227)
        self.assertEqual(_quantity(_tile(f,point(src)),self.reader),2)
        old=f.copy()
        x,y=point(src)
        old[y+3:y+21,x+7:x+21]=24
        dest=warehouse_grid(old).point(42)
        replace_tile(old,dest,old,point(src))
        latest=old.copy()
        replace_tile(latest,dest,f,point(src))
        replace_tile(latest,point(src),f,point(59))
        self.assertEqual(receipt(old,latest,src,self.reader),
                         dict(destination=43,increase=0,units=1,stacked=True))
        replace_tile(latest,dest,old,dest)
        self.assertIsNone(receipt(old,latest,src,self.reader))

    def test_storage_identity_with_role_occluded(self):
        f=image(PROBE/'problem.png')
        self.assertTrue(right_panel(f))
        self.assertIn(highlighted_page(f),range(1,9))
        self.assertGreater(vis.locate(f,'deposit-one')[0],.98)
        # Correct built-in deposit action, but a blue bow is outside the whitelist.
        self.assertIsNone(_stash_card(f,33,dict(name='红木猎弓',quality='优秀武器'),
                                     self.reader,highlighted_page(f)))
        self.assertIsNone(_stash_card(f,33,dict(name='开光石',quality='制作材料'),
                                     self.reader,highlighted_page(f)))

    def test_cross_page_reconciliation_identifies_only_the_unique_changed_page(self):
        old=image(PREVIOUS/'store-1-before.png')
        bulk=image(PREVIOUS/'store-1-after.png')
        bag_after=old.copy()
        slot=11
        replace_tile(bag_after,point(slot),bulk,point(slot))
        observed=bag_after.copy()
        dst=warehouse_grid(old).point(3)
        replace_tile(observed,dst,bulk,dst)
        base_count=warehouse_grid(old).count
        originals={str(i):base_count for i in range(1,9)}
        pages=dict(originals)
        pages['4']+=1
        session=dict(stash_pages=originals,stash_snapshots=dict.fromkeys(pages,'start'))
        app=SimpleNamespace(reader=self.reader,evidence=Path('.'))
        town=SimpleNamespace(app=app,s=session,available_pages=Mock(return_value=pages))

        def archived(frame,directory,prefix,number):
            if prefix=='start':
                return old
            return observed if number==4 else bag_after

        with patch('deskrawl.stash._with_page',side_effect=archived):
            number,outcome=_other_page(town,old,bag_after,{},slot,'stash-1')
        self.assertEqual((number,outcome['destination'],outcome['increase']),(4,4,1))
        self.assertEqual(set(session['stash_snapshots'].values()),{'stash-1-check'})
