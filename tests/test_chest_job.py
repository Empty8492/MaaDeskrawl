"""Isolated job tests. No real game window or storage."""
from unittest import TestCase
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory

from deskrawl import automation, chest_job as job, merchant
from deskrawl.itemcheck import Card
from deskrawl.device import Blocked


class ChestJobTests(TestCase):
    def test_full_gray_refused_preflight_only_returns_to_observation(self):
        from deskrawl.bulk_sale import UNVERIFIED_BASELINE
        w=Mock(target="gray4",state={})
        f=w.farm
        f.mode="gray4"
        f.last_count=60
        def reset(fields,updates):
            j=dict(active=True,daily=True,step="bulk",town=True,batch=1,bulk_equipment=True)
            j.update(updates)
            f.session=dict(stage="warehouse_chests",returned=True,mode="gray4",used=60,
                           protected_baseline=list(range(17)),new_slots={"17":"first"},chest_job=j)
            f.session.update(fields)
        for reason in [UNVERIFIED_BASELINE,"未确认杂货商人悬停名称"]:
            for k in ("pickup_intent","pending_item","pending_deposit","navigation_intent","bulk_checked",
                      "stash_plan","receipts","salvaged","bag_rearranged","gate_recheck","field_burst"):
                reset({k:True},{})
                self.assertFalse(job.combat_recovery.queue(w,reason),k)
            for updates in (dict(intent={"kind":"store_all"}),dict(sold=1),dict(pending_boxes=[1]),
                            dict(reviewed=["18"]),dict(step="review"),dict(batch=2),dict(daily=False)):
                reset({},updates)
                self.assertFalse(job.combat_recovery.queue(w,reason),updates)
            reset({"used":59},{})
            self.assertFalse(job.combat_recovery.queue(w,reason))
            reset({},{})
            self.assertFalse(job.combat_recovery.queue(w,"一键出售回执待核"))
            self.assertTrue(job.combat_recovery.queue(w,reason))
            self.assertFalse(f.session["chest_job"]["active"])
            self.assertEqual(f.stash.advance.call_args.args,("recover_gray",))
            self.assertEqual(f.session["protected_baseline"],list(range(17)))
            self.assertEqual(f.session["new_slots"],{"17":"first"})
        w.dev.key.assert_not_called()
        w.dev.click.assert_not_called()

    def test_rejected_preflight_only_recovers_an_unsubmitted_gray_switch(self):
        from deskrawl.bulk_sale import UNVERIFIED_BASELINE
        w=Mock(target="gray4",state={})
        f=w.farm
        f.mode="rift50"
        f.last_count=14
        task=dict(active=True,daily=True,step="bulk",town=True,batch=1,bulk_equipment=True)
        original=dict(stage="warehouse_chests",returned=True,initial=3,baseline=[0,1,2],
                      protected_baseline=[0],new_slots={"3":"original"})
        for fields,updates in [
                ({"pending_item":{"key":"pending"}},{}),({"navigation_intent":{"kind":"回城"}},{}),
                ({"pickup_intent":{"sent":True}},{}),({"pending_deposit":{"slot":9}},{}),
                ({"bulk_checked":["0.0"]},{}),({},{"intent":{"kind":"store_all"}}),
                ({},{"daily":False}),({},{"step":"after_bulk"}),({},{"sold":1})]:
            f.session=dict(original,**fields,chest_job=dict(task,**updates))
            self.assertFalse(job.combat_recovery.queue(w,UNVERIFIED_BASELINE))
            self.assertTrue(f.session["chest_job"]["active"])
        f.session=dict(original,chest_job=task.copy())
        self.assertFalse(job.combat_recovery.queue(w,"一键出售回执待核"))
        w.target="rift50"
        self.assertFalse(job.combat_recovery.queue(w,UNVERIFIED_BASELINE))
        w.target="gray4"
        f.stash.advance.assert_not_called()
        self.assertTrue(job.combat_recovery.queue(w,UNVERIFIED_BASELINE))
        self.assertFalse(f.session["chest_job"]["active"])
        self.assertEqual(f.stash.advance.call_args.args,("recover_gray",))
        self.assertEqual(f.session["new_slots"],{"3":"original"})
        self.assertEqual(f.session["baseline"],[0,1,2])
        w.dev.key.assert_not_called()
        w.dev.click.assert_not_called()

    def test_review_recovers_covered_bag_by_parking_only(self):
        w=Mock()
        f=w.farm
        f.session={'stage':'warehouse_chests','chest_job':{'active':True,'step':'review'}}
        f.last_count=59
        with patch.object(job.town,'storage',return_value=False), \
                patch.object(merchant,'shop',return_value=False), \
                patch.object(job.vis,'near',return_value=False), \
                patch.object(job.vis,'role',return_value=False), \
                patch.object(job.combat_recovery,'clear_town',return_value=False), \
                patch.object(merchant,'shifted_bag',side_effect=lambda im: im is clean), \
                patch.object(merchant,'park') as park,patch.object(merchant,'translated'), \
                patch.object(merchant,'grid',return_value=Mock(count=59)):
            clean=object()
            park.return_value=clean
            self.assertEqual(job._bag(w),(True,clean))
            park.return_value=object()
            with self.assertRaises(Blocked):
                job._bag(w)
        w.dev.key.assert_not_called()
        w.dev.click.assert_not_called()

    def test_comparison_hiding_footer_never_grants_equipment_eligibility(self):
        f=Mock(last_count=59)
        f.session={'stage':'warehouse_chests','chest_job':{'active':True,'step':'review'}}
        shown=object()
        with patch.object(merchant,'translated',return_value=shown), \
                patch.object(merchant,'shop',return_value=False), \
                patch.object(merchant.vis,'near',return_value=False), \
                patch.object(merchant,'park',return_value=shown), \
                patch.object(merchant,'shifted_bag',return_value=True), \
                patch.object(merchant,'origin',return_value=True), \
                patch.object(merchant,'grid',return_value=Mock(count=59,occupied=[22])), \
                patch.object(merchant,'pause'),patch.object(merchant,'_verified_card') as inspect:
            card=merchant.read_slot(f,22,shown,shifted=True)
            self.assertEqual(card.decision,'保留')
            self.assertFalse(merchant.saleable_drop(card,'装备'))
            inspect.assert_not_called()
            f.dev.click.assert_not_called()
            f.dev.key.assert_not_called()
            with patch.object(merchant,'origin',side_effect=[True,False]),self.assertRaises(Blocked):
                merchant.read_slot(f,22,shown,shifted=True)

    def test_half_space_and_full_yield(self):
        self.assertFalse(job.fits(1, [], dict(inside=1)))
        for free in range(2,61):
            chosen=[]
            for size in [4,2,3,4,1]*10:
                if job.fits(free,chosen,dict(inside=size)):
                    chosen.append(dict(inside=size))
            self.assertLessEqual(len(chosen),free//2)
            space=free-len(chosen)
            for box in chosen:
                self.assertGreaterEqual(space,box["inside"])
                space+=1-box["inside"]
        boxes=[dict(inside=3) for _ in range(3)]
        self.assertFalse(job.fits(10,boxes,dict(inside=5)))
        self.assertTrue(job.fits(14,boxes,dict(inside=4)))
        self.assertFalse(job.fits(6,[dict(inside=2)]*2,dict(inside=2)))
        for bad in (False,0,10,None,'3'):
            self.assertFalse(job.fits(15,[],dict(inside=bad)))

    def test_once_not_paused(self):
        c=dict(settings=dict(automation.DEFAULTS,deskrawl_mode='gray4'),deskrawl=dict(enabled=True,paused=True))
        with self.assertRaises(ValueError):automation.change(c,automation.CHEST_ACTION,True)
        c['deskrawl']['paused']=False
        automation.change(c,automation.CHEST_ACTION,True)
        with self.assertRaises(ValueError):automation.change(c,automation.CHEST_ACTION,True)
        automation.change(c,'stop-deskrawl')
        self.assertNotIn('chest_request',c['deskrawl'])

    def test_current_pickups_are_not_part_of_the_previous_job(self):
        s={"new_slots":{"8":"batch-A","9":"new"}}
        j={"skips":[{"page":3,"slot":8,"reason":"物品卡待核","source":"batch-A"},
                    {"page":3,"slot":8,"reason":"报价待核","source":"batch-A"},
                    {"page":3,"slot":9,"reason":"价格待核","source":"old"},
                    {"page":3,"slot":9,"reason":"旧记录缺少来源"},
                    {"page":1,"slot":9,"reason":"无法确认可开启箱型"}]}
        self.assertEqual(job.unresolved(s,j),2)
        s["new_slots"].pop("8")
        self.assertEqual(job.unresolved(s,j),1)

    def test_fresh_session_refuses_item_in_flight(self):
        worker=Mock(target="gray4",state={})
        worker.farm.passive=False
        worker.farm.mode="gray4"
        worker.farm.session={"stage":"farm","pending_item":{"operation":"出售"}}
        self.assertIn("未开始",job.start(worker,"x"))
        worker.farm.stash.advance.assert_not_called()

    def test_new_batch_cannot_reuse_stale_counters(self):
        s={"stash_snapshots":{"1":"proof-1"},"chest_job":{"pages":1,"queue":[[1,10]]}}
        f=Mock(session=s)
        w=Mock(farm=f)
        with patch.object(job.stash,"_with_page",return_value="old"),patch.object(
                job.stash,"warehouse_grid",side_effect=lambda im:Mock(count={"old":3,"new":4}[im])),patch.object(
                job.town,"page",return_value=1):
            with self.assertRaises(Blocked):
                job.restore_pages(w,"new")
            self.assertNotIn("stash_pages",s)
            job.restore_pages(w,"old")
            self.assertEqual(s["stash_pages"],{"1":3})

    def test_sale_only_proven_new_regular_gear(self):
        app=Mock(session=dict(id='trip',stage=job.STAGE,new_slots={'6':'trip-opened-11'},
                              chest_job=dict(active=True,drops={'6':'trip-opened-11'})))
        self.assertFalse(merchant._job_drop(app,1))
        self.assertTrue(merchant._job_drop(app,6))
        app.session['new_slots']['6']='another'
        self.assertFalse(merchant._job_drop(app,6))
        for quality in ('普通腰带','优秀戒指','稀有护肩','传奇手套','传说护腕'):
            self.assertTrue(merchant.saleable_drop(Card('秘银',quality,'可出售','', '出售',200),'出售'))
        for grade in ('神圣戒指','黑雾头盔','远古传奇头盔','传奇仆从装备','传奇缰绳','优秀符文','稀有宝箱'):
            self.assertFalse(merchant.saleable_drop(Card('测试',grade,'可出售','', '出售',200),'出售'))
        self.assertFalse(merchant.saleable_drop(Card('秘银','普通戒指','保留','锁定','出售',200),'出售'))

    def test_retry_scan_checks_original_job_and_source_slot(self):
        from deskrawl.ledger import Ledger
        with TemporaryDirectory() as temp:
            db=Ledger(temp)
            try:
                f=Mock(db=db)
                j=dict(id="this",drops={},batch=2)
                f.session=dict(id="trip",new_slots={"9":"trip-opened-1","10":"trip-opened-2",
                              "20":"trip-opened-1"},chest_job=j)
                db.event("pickup",dict(job="this",trip="trip",slots=[9]),"trip-opened-1")
                db.event("pickup",dict(job="other",trip="trip",slots=[10]),"trip-opened-2")
                job._review_prior_drops(f)
                self.assertEqual(j["drops"],{"9":"trip-opened-1"})
                j.update(batch=3,drops={})
                job._review_prior_drops(f)
                self.assertEqual(j["drops"],{})
            finally:
                db.close()

    def test_prevent_double_withdraw_from_an_existing_intent(self):
        worker=Mock()
        worker.farm.session={"chest_job":{"intent":{"kind":"withdraw"}}}
        with patch("deskrawl.chest_withdraw.reconcile",side_effect=Blocked("待核")),patch(
                "deskrawl.chest_withdraw.withdraw") as withdraw:
            with self.assertRaises(Blocked):job._pending(worker)
            withdraw.assert_not_called()

    def test_runeward_base_name_does_not_override_quality_or_lock(self):
        from deskrawl.itemcheck import decide
        def evaluate(kind,lock="标记为锁定",source=True,prefix=True):
            return decide("符文守护法衣",kind,"出售",lock,"399",warehouse_drop=source,ordinary_prefix=prefix)
        self.assertTrue(merchant.saleable_drop(evaluate("传奇胸甲"),"出售"))
        for item in (evaluate("黑雾传奇胸甲"),evaluate("传奇符文"),evaluate("远古传奇胸甲"),
                     evaluate("神圣胸甲"),evaluate("传奇胸甲","解除锁定"),evaluate("传奇胸甲",source=False),
                     evaluate("传奇胸甲",prefix=False)):
            self.assertFalse(merchant.saleable_drop(item,"出售"))

    def test_missing_receipt_never_reissues_open(self):
        worker=Mock()
        worker.farm.session={'chest_job':dict(intent=dict(kind='open'))}
        with patch('deskrawl.chest_open.recover_open',side_effect=Blocked('待核')),patch(
                'deskrawl.chest_open.open_one') as use:
            with self.assertRaises(Blocked):job._pending(worker)
            use.assert_not_called()
        self.assertTrue(worker.farm.session['chest_job']['intent'])
