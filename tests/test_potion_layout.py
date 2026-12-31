"""Only daily jobs with a verified original single locked potion use this layout."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import bulk_sale, chest_job, chest_salvage, chest_store, itemcheck
from deskrawl import protected_bag as bag, stash, vision
from deskrawl.device import Blocked


class PotionLayoutTests(TestCase):
    def setUp(self):
        self.start=np.zeros((*vision.SHAPE,3),np.uint8)
        self.put(self.start,'role',671,341)
        self.put(self.start,'bagfoot',812,1028)
        self.potion(self.start)
        self.job=dict(active=True,daily=True,potion_only=True,step='bulk',bulk_equipment=True)
        self.session=dict(stage='warehouse_chests',mode='rift50',chest_job=self.job,
                          baseline=[0],protected_baseline=[0],initial=1,new_slots={'1':'source'})

    @staticmethod
    def put(frame, name, x, y):
        ref=vision.template(name)
        h,w=ref.shape[:2]
        frame[y:y+h,x:x+w]=ref

    def potion(self,frame,dx=0,dy=0):
        tile=stash._tile(frame,(499+dx,767+dy))
        tile[:]=42
        self.put(frame,'starter-potion',485+dx,746+dy)
        self.put(frame,'locked1',508+dx,745+dy)

    def test_start_requires_one_occupied_slot_lock_potion_and_matching_counter(self):
        f=Mock(session=self.session)
        with patch.object(bag,'saved',return_value=self.start), patch.object(vision,'counter',return_value=1) as counter:
            self.assertTrue(bag.started_with_potion_only(f))
            counter.return_value=2
            self.assertFalse(bag.started_with_potion_only(f))
            counter.return_value=1
            self.start[745:763,508:521]=0
            self.assertFalse(bag.started_with_potion_only(f))
            self.potion(self.start)
            self.start[746:769,485:508]=0
            self.assertFalse(bag.started_with_potion_only(f))

    def test_no_inference_from_current_bag_or_manual_chest_job(self):
        self.assertEqual(bag.prefix(self.session),1)
        for changes in ({'initial':5},{'baseline':[0,4]},{'protected_baseline':list(range(5))},
                        {'bag_rearranged':True},{'stage':'farm'},
                        {'chest_job':dict(self.job,daily=False)},
                        {'chest_job':dict(self.job,potion_only=False)}):
            self.assertEqual(bag.prefix(dict(self.session,**changes)),5)
        self.assertFalse(chest_store.protected(self.start))
        self.assertTrue(chest_store.protected_only(self.start,1,1))
        self.assertFalse(chest_store.protected_only(self.start,1))
        self.assertFalse(bulk_sale.eligible_baseline(self.session,self.start,[0]))

    def test_shop_evidence_does_not_override_filter_sources_or_lock(self):
        shop=np.zeros_like(self.start)
        self.potion(shop,735,-38)
        with patch.object(bulk_sale,'ready',return_value=True) as ready:
            self.assertTrue(bulk_sale.warehouse_batch(self.session,shop,[0,1]))
            self.assertFalse(bulk_sale.warehouse_batch(self.session,shop,[0,1,2]))
            self.assertFalse(bulk_sale.warehouse_batch(dict(self.session,pending_item={'key':'x'}),shop,[0,1]))
            ready.return_value=False
            self.assertFalse(bulk_sale.warehouse_batch(self.session,shop,[0,1]))
            ready.return_value=True
            shop[707:725,1243:1256]=0
            self.assertFalse(bulk_sale.warehouse_batch(self.session,shop,[0,1]))

    def test_salvage_excludes_protected_slots_and_unknown_materials(self):
        with self.assertRaises(Blocked):
            chest_salvage._slots([0],1)
        with self.assertRaises(Blocked):
            chest_salvage._slots([1])
        self.assertEqual(chest_salvage._slots([1],1),[1])
        self.job.update(offers={'1':{}},drops={'1':'source'})
        f=Mock(session=self.session,last_count=3)
        grid=SimpleNamespace(occupied=[0,1,2],count=3)
        with patch.object(chest_job.merchant,'grid',return_value=grid):
            self.assertFalse(chest_job._ready_for_salvage(f,self.start,False))
            self.job['inert']=[2]
            self.assertTrue(chest_job._ready_for_salvage(f,self.start,False))
            x,y=itemcheck.point(1)
            self.put(self.start,'locked0',x+9,y-22)
            self.assertFalse(chest_job._ready_for_salvage(f,self.start,False))

    def test_interrupted_page_scan_rechecks_original_bank_without_a_second_click(self):
        after=self.start.copy()
        before=after.copy()
        tile=stash._tile(before,itemcheck.point(1))
        tile[:]=np.random.default_rng(7).integers(45,210,tile.shape,dtype=np.uint8)
        self.job.update(step='bank',intent=dict(kind='store_all',page=2,pages={'2':0,'3':0},
                                                label='proof',before_count=2,protected_prefix=1))
        self.session['stage']='hold'
        self.session.update(stash_snapshots={'2':'prior','3':'prior'})
        with tempfile.TemporaryDirectory() as tmp:
            f=Mock(session=self.session,evidence=Path(tmp))
            f.stash.stable_bank.side_effect=[(after,dict(page=3,bag=1,occupied=0)),
                                              (after,dict(page=2,bag=1,occupied=1))]
            with patch.object(chest_store,'saved',return_value=before), \
                 patch.object(stash,'_quantity',return_value=1), \
                 patch.object(chest_store,'_changes',return_value=[(tile,1,0)]):
                receipt=chest_store.settle(f,self.job)
            self.assertEqual(receipt['removed'],[1])
            f.stash.change_page.assert_called_once_with(2)
            f.dev.click.assert_not_called()

    def test_receipts_default_to_five_and_never_authorize_a_new_click(self):
        self.assertEqual(bag.receipt_prefix({}),5)
        for value in (True,0,2,4,'1',None):
            with self.assertRaises(Blocked):
                bag.receipt_prefix({'protected_prefix':value})
        self.job.pop('potion_only')
        self.job['intent']={'protected_prefix':1}
        self.assertEqual(bag.prefix(self.session),5)

    def test_changed_source_blocks_shop_before_submit(self):
        shop=np.zeros_like(self.start)
        self.potion(shop,735,-38)
        f=Mock(session=self.session,last_count=2)
        with patch('deskrawl.merchant.park',return_value=shop), \
             patch('deskrawl.merchant.normalized',return_value=self.start), \
             patch('deskrawl.merchant.grid',return_value=SimpleNamespace(occupied=[0,1],count=2)), \
             patch.object(bulk_sale,'ready',return_value=True), \
             patch.object(itemcheck,'origin',return_value=False) as verify:
            with self.assertRaisesRegex(Blocked,'来源'):
                bulk_sale.run(f)
            verify.assert_called_once_with(f,1,self.start,shop=True)
            f.dev.click.assert_not_called()
            self.assertNotIn('pending_item',self.session)
