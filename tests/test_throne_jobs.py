"""Exercise dangerous branches without opening a window or touching the production store."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from deskrawl.automation import normalized
from deskrawl.device import Blocked
from deskrawl.throne_jobs import Jobs, _refilled
from deskrawl.throne_ledger import snapshot
from deskrawl.throne_panels import Panel
from deskrawl.throne_worker import ThroneWorker


class JobsTest(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.dev = Mock(control=True,pid=112)
        self.dev.guard.interrupted=False
        self.dev.root.hwnd=42
        self.dev.hwnd=42
        self.dev.refresh.return_value={}
        self.vision=Mock()
        self.vision.read.return_value=SimpleNamespace(level="简单 9-5",follower=1)
        self.w=ThroneWorker(self.dev,Mock(),folder=self.root,vision=self.vision)
        self.addCleanup(self.w.close)
        self.w.configure(normalized(dict(throne_mode="push",throne_eggs=True,
             throne_skills=True,throne_skill_once=60,throne_skill_daily=100,throne_gold_floor=100,
             throne_skill_allow=["狂战士/战吼"])),"sample")
        self.w.state.update(level="简单 9-5")
        self.calls=[]
        def send(h,xy,verify,on_send=None):
            if on_send:
                on_send()
                self.assertTrue(self.w.ledger.pending_action())
            self.calls.append(xy)
        self.dev.click.side_effect=send
        delay=patch("deskrawl.throne_jobs.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)
        self.job=Jobs(self.w)
        self.job._cleanup=Mock()
        self.job._show=Mock(return_value=9)
        self.job._new=Mock(return_value=9)

    def skill(self, price=60, gold=161, level=7):
        return Panel("heroes","skills",1,dict(hero="狂战士",gold=gold,
                     roster=["狂战士","圣光祭司","赤焰法师","暗夜游侠"],skills={
            "狂战士/战吼":dict(level=level,price=price)}),{"skill/狂战士/战吼":(498,655)})

    def test_budget_one_action_and_exact_receipt(self):
        self.job.created=[(9,"heroes")]
        self.job._read=Mock(side_effect=[self.skill(),self.skill(gold=101,level=8)])
        self.job.perform("开荒")
        self.assertEqual(self.w.ledger.budget_spent(),60)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.w.ledger.pending_action())
        self.job._read=Mock(return_value=self.skill())
        with self.assertRaises(Blocked):
            self.job.perform("开荒")
        self.assertEqual(len(self.calls),1)

    def test_selected_hero_also_gets_a_turn(self):
        self.job.created=[(9,"heroes")]
        p=self.skill()
        p.buttons.update({"hero/狂战士":(109,84),"hero/圣光祭司":(109,163)})
        self.job._read=Mock(side_effect=[p,self.skill(gold=101, level=8)])
        self.job.perform("开荒")
        self.assertEqual(self.calls,[(498,655)])
        self.assertEqual(self.w._detail["next_hero_index"],1)

    def test_scrolled_roster_requires_fresh_top_before_any_upgrade(self):
        self.job.created=[(9,"heroes")]
        p=self.skill()
        p.data.update(roster_above=2,roster=[])
        self.job._read=Mock(side_effect=[p,Blocked("未回到顶部")])
        with self.assertRaises(Blocked):
            self.job.perform("开荒")
        self.dev.scroll_heroes_up.assert_called_once_with(9,self.w.panels)
        self.assertFalse(self.calls)
        self.assertFalse(self.w.ledger.pending_action())

    def test_wheel_follows_each_confirmed_decrease_and_stops_if_unchanged(self):
        def partial(n):
            p=self.skill()
            p.buttons.clear()
            p.data.update(roster_above=n,roster=[])
            return p
        self.job.created=[(9,"heroes")]
        self.job._read=Mock(side_effect=[partial(4),partial(3),partial(2),partial(2)])
        with self.assertRaises(Blocked):
            self.job.perform("开荒")
        self.assertEqual(self.dev.scroll_heroes_up.call_count,3)
        self.assertFalse(self.calls)
        self.assertIsNone(self.w.ledger.pending_action())

    def test_reaching_roster_top_does_not_trigger_extra_wheel_events(self):
        a=self.skill()
        a.data.update(roster_above=1,roster=[])
        self.job.created=[(9,"heroes")]
        self.job._read=Mock(side_effect=[a,self.skill(),self.skill(level=8,gold=101)])
        self.job.perform("开荒")
        self.assertEqual(self.dev.scroll_heroes_up.call_count,1)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.w.ledger.pending_action())

    def test_ambiguous_gold_changes_stay_pending(self):
        self.job.created=[(9,"heroes")]
        self.job._read=Mock(side_effect=[self.skill(),self.skill(gold=111,level=8)])
        with self.assertRaises(Blocked):
            self.job.perform("开荒")
        self.assertEqual(self.w.ledger.pending_action()["outcome"],"review")
        self.assertFalse(self.w.act(False))
        self.assertEqual(len(self.calls),1)

    def test_wait_for_selected_rank_after_animation(self):
        self.job.created=[(9,"heroes")]
        def read(h,kind,*,test,stable):
            obscured=self.skill(gold=101,level=8)
            obscured.data["skills"]={}
            self.assertFalse(test(obscured))
            self.assertFalse(test(self.skill()))
            settled=self.skill(gold=101,level=8)
            self.assertTrue(test(settled))
            return settled
        self.job._read=read
        self.job._upgrade(self.skill(),9)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.w.ledger.pending_action())

    def test_floor_budget_breakthrough_and_other_heroes(self):
        self.job.created=[(9,"heroes")]
        for p in (self.skill(price=65),self.skill(gold=153),self.skill(price=None),
                  Panel("heroes","skills",1,dict(hero="圣光祭司",roster=self.skill().data["roster"],skills={}))):
            self.job._read=Mock(return_value=p)
            self.job.perform("开荒")
        self.assertFalse(self.calls)

    def nest(self, status, remaining, buttons=None):
        return Panel("pets","nursery",1,dict(nests=[status,"空窝","空窝"],waiting=remaining,
                                            timers=[870] if "14:" in status else []),buttons or {})

    def test_refill_waits_for_the_stock_and_real_countdown(self):
        old=dict(nests=["空窝","空窝","空窝"],waiting=1)
        end=dict(nests=["史诗蛋29:44","空窝","空窝"],timers=[1784],waiting=0)
        self.assertFalse(_refilled(old,old))
        self.assertFalse(_refilled(old,dict(end,waiting=1)))
        self.assertFalse(_refilled(old,dict(end,timers=[])))
        self.assertFalse(_refilled(old,dict(end,nests=["可破壳","空窝","空窝"])))
        self.assertFalse(_refilled(dict(old,nests=["普通蛋01:03","空窝","空窝"]),end))
        self.assertTrue(_refilled(old,end))

    @patch("deskrawl.throne_panels.pet_icon",return_value=(620,39))
    @patch("deskrawl.throne_jobs.USER")
    def test_pet_hover_never_targets_a_popup(self, user, _icon):
        self.dev.root.origin = (572,635)
        user.GetForegroundWindow.return_value = 42
        popup = SimpleNamespace(pid=112, origin=(920,688), size=(414,240))
        def check(h, xy, verify):
            self.assertEqual((h,xy), (42,(620,39)))
            self.assertTrue(verify(None))
            self.dev.refresh.return_value = {51:popup}
            self.assertTrue(verify(None))
            user.GetForegroundWindow.return_value = 51
            self.assertFalse(verify(None))
            user.GetForegroundWindow.return_value = 42
            popup.origin = (920,654)
            self.assertFalse(verify(None))
            popup.origin, popup.pid = (920,688), 111
            self.assertFalse(verify(None))
            raise Blocked("test end")
        self.dev.click.side_effect = check
        with self.assertRaisesRegex(Blocked, "test end"):
            self.job.eggs()
        self.assertIsNone(self.w.ledger.pending_action())

    @patch("deskrawl.throne_panels.pet_icon",return_value=(620,39))
    def test_single_hatch_register_refill(self, _icon):
        self.job.created=[(9,"pets")]
        start=self.nest("可破壳",1,{"hatch0":(138,411)})
        result=Panel("pets","result",1,dict(pet="测试宠物",quality="稀有",new=True),
                     {"register":(650,591)})
        self.job._read=Mock(side_effect=[start,start,result,self.nest("空窝",1,{"refill":(610,465)}),
                                         self.nest("稀有蛋14:30",0)])
        self.job.perform("育蛋")
        self.assertEqual(self.calls,[(620,39),(138,411),(650,591),(610,465)])
        book=snapshot(self.root)
        self.assertEqual([r["name"] for r in book["loot"]],["测试宠物"])
        self.assertEqual([r["outcome"] for r in book["actions"]],["confirmed","confirmed"])

    @patch("deskrawl.throne_panels.pet_icon",return_value=(620,39))
    def test_interrupted_hatch_not_replayed(self, _icon):
        self.job.created=[(9,"pets")]
        p=self.nest("可破壳",0,{"hatch0":(138,411)})
        self.job._read=Mock(side_effect=[p,p,Blocked("失去焦点")])
        with self.assertRaises(Blocked):
            self.job.perform("育蛋")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.w.ledger.pending_action()["outcome"],"review")
        self.assertTrue(self.w._pending())
        self.assertFalse(self.w.priority())

    @patch("deskrawl.throne_panels.pet_icon",return_value=(620,39))
    def test_failed_empty_nest_read_keeps_the_registration_fence(self, _icon):
        self.job.created=[(9,"pets")]
        start=self.nest("可破壳",0,{"hatch0":(138,411)})
        result=Panel("pets","result",1,dict(pet="测试精灵",quality="史诗",new=True),
                     {"register":(650,591)})
        self.job._read=Mock(side_effect=[start,start,result,Blocked("等待空窝")])
        with self.assertRaises(Blocked):
            self.job.perform("育蛋")
        self.assertEqual(self.calls,[(620,39),(138,411),(650,591)])
        pending=self.w.ledger.pending_action()
        self.assertEqual(pending["outcome"],"review")
        self.assertEqual(pending["after"]["phase"],"register_started")
        self.assertEqual(snapshot(self.root)["loot"],[])
        with self.assertRaises(Blocked):
            self.job._click(result,"register")
        self.assertEqual(len(self.calls),3)
        self.assertTrue(self.w._pending())

    @patch("deskrawl.throne_panels.pet_icon",return_value=(620,39))
    def test_existing_pet_result_not_treated_as_a_new_egg(self, _icon):
        self.job.created=[(9,"pets")]
        result=Panel("pets","result",1,dict(pet="测试精灵",quality="史诗"),
                     {"register":(650,591),"nursery":(52,17)})
        self.job._read=Mock(return_value=result)
        with self.assertRaises(Blocked):
            self.job.perform("育蛋")
        self.assertEqual(self.calls,[(620,39)])
        self.assertFalse(self.job.created)
        self.assertIsNone(self.w.ledger.pending_action())

    def test_foreign_panel_or_natural_collection_blocks_input(self):
        self.dev.refresh.return_value={19:Mock()}
        self.job.perform("核账")
        self.job._show.assert_not_called()
        self.dev.refresh.return_value={}
        self.w._settled=1
        self.w._follower_since=None
        self.job.perform("补收")
        self.assertFalse(self.calls)
        self.job._show.assert_not_called()
