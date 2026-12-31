"""Backpack-to-vault reconciliation, with no controller or live window."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch

import numpy as np

from deskrawl import chest_job, chest_store as store, itemcheck, stash, vision
from deskrawl.device import Blocked
from deskrawl.lootreader import LootReader


class StoreRecovery(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.before=np.zeros((*vision.SHAPE,3),np.uint8)
        fixed=[0,1,2,3,4,7]
        rng=np.random.default_rng(123)
        for slot in fixed+[9]:
            tile=stash._tile(self.before,itemcheck.point(slot))
            tile[:]=rng.integers(40,234,tile.shape,dtype=np.uint8)
        self.after=self.before.copy()
        stash._tile(self.after,itemcheck.point(9))[:]=0
        self.job=dict(active=True,daily=True,step="bank",queue=[],pending_boxes=[],
                      allow_store_all=True,intent=dict(kind="store_all",page=2,
                          label="store-proof",before_count=7,pages={"2":0}))
        self.f=Mock(last_count=7,evidence=Path(tmp.name),session={
            'chest_job':self.job,'stash_snapshots':{'2':'prior'}})
        self.f.stash.stable_bank.return_value=self.after,dict(bag=6,page=2,occupied=1)

    def settle_one(self):
        move=(stash._tile(self.before,itemcheck.point(9)),1,0)
        with patch.object(store,"saved",return_value=self.before), \
             patch.object(store,"protected",return_value=True), \
             patch.object(store,"locked",side_effect=lambda im,i:i==7), \
             patch.object(stash,"_quantity",return_value=1), \
             patch.object(store,"_changes",return_value=[move]):
            return store.settle(self.f,self.job)

    def test_verified_removal_is_not_a_moved_survivor(self):
        result=self.settle_one()
        self.assertEqual(result["removed"],[9])
        self.assertEqual(result["moves"],[dict(slot=10,page=2,destination=1,units=1)])
        self.f.dev.click.assert_not_called()
        self.f.stash.available_pages.assert_not_called()

    def test_survivor_change_and_missing_lock_both_rejected(self):
        stash._tile(self.after,itemcheck.point(7))[:]=[45,90,230]
        with self.assertRaises(Blocked):
            self.settle_one()
        self.after[:]=self.before
        stash._tile(self.after,itemcheck.point(7))[:]=0
        with self.assertRaises(Blocked):
            self.settle_one()
        self.f.dev.click.assert_not_called()

    def test_surviving_lock_change_keeps_store_intent(self):
        slot=7
        x,y=itemcheck.point(slot)
        badge=vision.template("locked0")
        height,width=badge.shape[:2]
        area=np.s_[y-22:y-22+height,x+9:x+9+width]
        changed_badge=255-badge
        # Leave the part covered by the existing central icon comparison intact.
        changed_badge[6:,:7]=badge[6:,:7]
        intent=self.job["intent"]
        w=SimpleNamespace(farm=self.f)
        for before,after in ((badge,changed_badge),(changed_badge,badge)):
            with self.subTest(was_locked=before is badge):
                self.before[area]=before
                self.after[area]=after
                self.assertEqual(store.locked(self.before,slot),before is badge)
                self.assertEqual(store.locked(self.after,slot),after is badge)
                self.assertTrue(np.array_equal(itemcheck.icon(self.before,slot),itemcheck.icon(self.after,slot)))
                with patch.object(store,"saved",return_value=self.before), \
                     patch.object(store,"protected",return_value=True):
                    with self.assertRaisesRegex(Blocked,"锁定状态发生变化"):
                        chest_job._pending(w)
        self.assertIs(self.job["intent"],intent)
        self.f.db.event.assert_not_called()
        self.f.dev.click.assert_not_called()

    def test_six_protected_items_do_not_trigger_another_store(self):
        self.job.pop('intent')
        self.f.last_count=6
        self.f.session['stash_pages']={'2':1}
        w=Mock(farm=self.f)
        with patch.object(store,'protected',return_value=True), \
             patch.object(store,'locked',side_effect=lambda im,i:i==7), \
             patch.object(chest_job,'_store_remaining') as retry, \
             patch.object(chest_job,'_begin_batch') as done:
            chest_job._enter_bank(w)
            retry.assert_not_called()
            done.assert_called_once()
        with patch.object(store,'protected',return_value=True), \
             patch.object(store,'locked',return_value=False):
            self.assertFalse(store.protected_only(self.after,6))

    def test_unregistered_current_page_switches_before_store(self):
        self.job.pop("intent")
        self.f.session["stash_pages"]={"2":0}
        self.f.stash.stable_bank.side_effect=[
            (self.before,dict(bag=7,page=8,occupied=0)),
            (self.before,dict(bag=7,page=2,occupied=0)),
        ]
        w=SimpleNamespace(farm=self.f)
        with patch.object(store,"protected_only",return_value=False), \
             patch.object(store,"run") as run,patch.object(chest_job,"_store_receipt") as receipt:
            chest_job._enter_bank(w)
            self.f.stash.change_page.assert_called_once_with(2)
            run.assert_not_called()
            chest_job._enter_bank(w)
            run.assert_called_once_with(self.f,self.job)
            receipt.assert_called_once_with(w,run.return_value)

    def test_leave_recovers_only_until_escape_has_been_attempted(self):
        self.job.pop("intent")
        self.job.update(id="store-job",opened=0,step="leave")
        self.f.session["stage"]=chest_job.STAGE
        self.f.frame.return_value=self.after
        self.f.last_count=6
        w=Mock(farm=self.f,dev=self.f.dev,target="rift50",state={})
        self.f.dev.check.side_effect=[Blocked("前台变化"),None]
        self.f.dev.key.side_effect=Blocked("发送结果待核")
        with patch.object(chest_job.town,"storage",return_value=True), \
             patch.object(chest_job.combat_recovery,"clear_town",return_value=False) as clear:
            # An old persisted "leave" step has no proof that Esc was unsent.
            with self.assertRaisesRegex(Blocked,"等待关闭仓库"):
                chest_job.step(w,self.after)
            self.f.dev.key.assert_not_called()
            chest_job._leave_bank(w,self.after,"整理结束")
            self.f.dev.key.assert_not_called()
            with self.assertRaisesRegex(Blocked,"前台变化"):
                chest_job.step(w,self.after)
            self.f.dev.key.assert_not_called()
            with self.assertRaisesRegex(Blocked,"发送结果待核"):
                chest_job.step(w,self.after)
            with self.assertRaisesRegex(Blocked,"等待关闭仓库"):
                chest_job.step(w,self.after)
            self.f.dev.key.assert_called_once_with("ESC")
            clear.return_value=True
            chest_job.step(w,self.after)
        self.f.stash.advance.assert_called_once_with("map",returned=True,route_only=False,pans=0,
                                                    merchant_checked=True,stash_reviewed=True,after=6)

    def test_no_double_assignment_of_similar_chests(self):
        # First source matches both, second matches only the first.
        targets=[(10,1,2,0),(11,1,2,1)]
        with patch.object(stash,'_tile',side_effect=[1,2]), \
             patch.object(stash,'_quantity',return_value=1), \
             patch.object(store,'same_art',side_effect=lambda x,y:x==1 or y==10), \
             patch.object(store,'_aligned',return_value=False):
            result=store._match(self.before,[0,1],targets,Mock())
        self.assertEqual([v['destination'] for v in result],[2,1])
        self.assertIsNone(store._match(self.before,[0,1],targets[:1],Mock()))

    def test_three_digit_stacks_must_agree(self):
        tile=np.zeros((45,45,3),np.uint8)
        tile[28:41,12:42]=220
        reader=Mock()
        reader._ocr.return_value=[("512",.999),("512",.998)]
        self.assertEqual(store._stack_quantity(tile,reader),512)
        reader._ocr.return_value=[("512",.999),("12",.998)]
        self.assertIsNone(store._stack_quantity(tile,reader))

    def test_highlights_above_the_baseline_do_not_make_a_third_digit(self):
        tile=np.zeros((45,45,3),np.uint8)
        tile[26:30,13:20]=200
        tile[27:40,34:42]=235
        reader=Mock()
        reader._ocr.return_value=[("4",.99),("4",.998)]
        self.assertEqual(store._stack_quantity(tile,reader),4)
        tile[29:40,13:16]=200
        self.assertIsNone(store._stack_quantity(tile,reader))

    def test_bare_rune_and_unreadable_badge_are_distinct(self):
        src=stash._tile(self.before,itemcheck.point(9))
        src[25:43]=0
        src[25:32,29:36]=225
        dst=src.copy()
        reader=Mock()
        new=self.after.copy()
        new[733-22:733+23,1009-22:1009+23]=dst
        with patch.object(stash,'warehouse_grid',side_effect=[
                SimpleNamespace(count=0,cells=[False]*50),
                SimpleNamespace(count=1,cells=[True]+[False]*49,point=lambda i:(1009,733))]):
            target,=store._changes(np.zeros_like(new),new,reader)
        self.assertEqual(target[1],1)
        self.assertEqual(store._match(self.before,[9],[(dst,1,2,0)],reader)[0]["units"],1)
        src[37:39,37:40]=235
        self.assertIsNone(store._match(self.before,[9],[(src.copy(),None,2,0)],reader))
        self.assertIsNone(store._match(self.before,[9],[(src.copy(),1,2,0)],reader))

    def test_new_hud_needs_both_opaque_buttons(self):
        frame=np.zeros((*vision.SHAPE,3),np.uint8)
        frame[1021:1059,1825:1857]=vision.template("hud-shield")
        self.assertFalse(vision.valid(frame))
        frame[1017:1055,1636:1662]=vision.template("hud")[5:43,8:34]
        self.assertTrue(vision.valid(frame))
        frame[1021:1059,1825:1857]=0
        self.assertFalse(vision.valid(frame))

    def test_local_full_bag_and_seven_merged_stacks(self):
        root=Path(__file__).resolve().parents[1]/"runtime"/"replays"/"store"
        label='store-proof'
        if not (root/(label+"-after.png")).is_file():
            raise SkipTest("本机无该次 8 页存仓凭证")
        pages=dict(zip("12345678",[16,0,0,0,0,0,33,38]))
        job=dict(intent=dict(kind='store_all',label=label,before_count=60,page=2,pages=pages))
        f=SimpleNamespace(evidence=root,reader=LootReader(),session=dict(chest_job=job,
                          stash_snapshots=dict.fromkeys(pages,"original")))
        result=store.settle(f,job,from_evidence=True)
        self.assertEqual(result['after_count'],6)
        self.assertEqual(len(result['moves']),54)
        self.assertEqual(sum(m['units'] for m in result['moves']),68)
        self.assertEqual(len({(m['page'],m['destination']) for m in result['moves']}),54)
        self.assertTrue(store.protected_only(store.saved(f,label+"-after"),6))
        self.assertNotIn(7,result['removed'])
