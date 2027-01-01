import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import cv2
import numpy as np
from deskrawl.tbh_vision import PanelText, Word, resource,grid,ASSETS
from deskrawl.tbh_worker import TBHWorker
from deskrawl.tbh_log import visible_chests
from deskrawl.tbh_inventory import scroll_shift
from deskrawl.tbh_actions import recover,page_id



def local_replay(*names):
    root = Path(__file__).parent / "fixtures" / "tbh_v2"
    return skipUnless(all((root / (name + ".png")).is_file() for name in names), "需要本机 TBH 面板回放样本")


class UncoveredWheelDevice:
    def check(self):
        pass

    def owns(self, point):
        return True


class AutomationTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dev=Mock()
        self.events=Mock()
        self.w=TBHWorker(self.dev,self.events,Path(self.tmp.name)/'tbh')
        self.frame=np.zeros((1115,1212,3),np.uint8)
        self.dev.frame.return_value=self.frame

    def test_balance_only_labelled_pollution(self):
        def word(s):return Word(s,0,0,.99)
        self.assertIsNone(resource([word('79/1'),word('腐蚀强度20')]))
        self.assertEqual(resource([word('当前污染度:1,234/9900')]),1234)

    def test_native_fraction_requires_consensus_on_a_marginal_read(self):
        from deskrawl import tbh_route as route
        reader=Mock()
        self.w.log._reader=reader
        strong=('851/500',.95)
        weak=('851/500',.88)
        with patch.object(route.V,'locate',return_value=(130,120)):
            reader._ocr.side_effect=[[strong],[weak],[('851/500',.99),strong]]
            self.assertEqual(route.native_plague(self.w,self.frame),(851,500))
            for alternate in [('851/500',.80),('851/500',.93),('851/50',.99),('85/500',.99)]:
                reader._ocr.side_effect=[[strong],[weak],[alternate,strong]]
                self.assertIsNone(route.native_plague(self.w,self.frame))
            for a,b in [(strong,('85/500',.98)),(weak,weak),(('0/500',.98),('0/500',.89))]:
                reader._ocr.side_effect=[[a],[b]]
                self.assertIsNone(route.native_plague(self.w,self.frame))
            reader._ocr.side_effect=[[('0/500',.98)],[('0/500',.98)]]
            self.assertEqual(route.native_plague(self.w,self.frame),(0,500))
        self.dev.click.assert_not_called()

    def test_portal_confirmed_between_turns_reveals_log_once(self):
        w=self.w
        with patch('deskrawl.tbh_actions.navigate') as navigate, \
             patch('deskrawl.tbh_cube.result_box',return_value=None), \
             patch('deskrawl.tbh_worker.V.battle',return_value=True), \
             patch.object(w,'reveal_log',return_value=self.frame) as reveal, \
             patch.object(w,'capture_loot') as capture:
            w.act()
            navigate.assert_called_once()
            w.set_actual('plague20','折磨瘟疫之地 20')
            self.assertEqual(w.priority(),2)
            w.act()
            reveal.assert_called_once_with(self.frame)
            capture.assert_called_once_with(self.frame,force=True)
            self.assertEqual(w.priority(),0)
            self.dev.key.assert_not_called()

    def test_old_input_is_quarantined(self):
        self.w.intent('进场',self.frame,target='plague20')
        self.w.s['pending']['when']=0
        self.w.persist()
        reopened=TBHWorker(self.dev,self.events,self.w.path)
        reopened.act()
        self.assertTrue(reopened.hold)
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_pending_plague_does_not_block_proven_fallback_or_resubmit_entry(self):
        self.w.intent('进场',self.frame,target='plague20')
        self.w.fallback('污染度不足')
        with patch('deskrawl.tbh_actions.V.locate',return_value=(550,600)), \
             patch('deskrawl.tbh_route.flagged',return_value=False), \
             patch('deskrawl.tbh_route.native_plague',side_effect=[None,(0,500),(0,500)]), \
             patch('deskrawl.tbh_actions.V.near',side_effect=[False,True]):
            for _ in range(2):
                self.w.act()
                self.assertEqual(self.w.s['pending']['operation'],'进场')
            self.w.act()
        self.assertIsNone(self.w.s['pending'])
        self.assertEqual(self.w.s['target'],'torment39')
        self.assertTrue(self.w.s['route_needed'])
        self.assertGreater(self.w.priority(),0)
        self.dev.click.assert_not_called()
        self.dev.key.assert_not_called()

    def test_confirming_prior_plague_entry_preserves_next_route(self):
        self.w.intent('进场',self.frame,target='plague20')
        self.w.fallback('污染度不足')
        with patch('deskrawl.tbh_actions.V.locate',return_value=(550,600)), \
             patch('deskrawl.tbh_route.flagged',return_value=True):
            self.w.act()
        self.assertIsNone(self.w.s['pending'])
        self.assertEqual(self.w.s['actual'],'plague20')
        self.assertEqual(self.w.s['target'],'torment39')
        self.assertTrue(self.w.s['route_needed'])
        self.dev.click.assert_not_called()

    def test_fallback_persists_across_restart(self):
        self.w.persist(configured='plague20',actual='plague20')
        self.w.fallback('不足')
        reopened=TBHWorker(self.dev,self.events,self.w.path)
        self.assertEqual(reopened.s['target'],'torment39')
        self.assertGreater(reopened.priority(),0)
        self.assertFalse(self.dev.key.called)

    def test_missing_receipt_preserves_intent(self):
        self.w.intent('开箱',self.frame,bag=7)
        self.w.bag=Mock(return_value=(True,)*7+(False,)*98)
        self.assertFalse(recover(self.w,self.w.s['pending'],self.frame))
        self.assertEqual(self.w.s['pending']['operation'],'开箱')
        self.assertTrue(self.w.state['hold'])
        self.dev.key.assert_not_called()

    def test_chests_current_client(self):
        for i,(name,label) in enumerate((('blue','蓝色宝箱'),('brown','棕色宝箱'))):
            t=cv2.imdecode(np.fromfile(ASSETS/(name+'-card-v2.png'),np.uint8),cv2.IMREAD_COLOR)
            h,w=t.shape[:2]
            self.frame[900:900+h,520+i*80:520+i*80+w]=t
        self.assertEqual(visible_chests(self.frame),('蓝色宝箱','棕色宝箱'))

    def test_quality_scrolling_rejects_ambiguous_overlap(self):
        tile=np.zeros((12,12,3),np.uint8)
        self.assertIsNone(scroll_shift([tile]*21,[tile]*21))

    def test_deposit_button_differs_from_withdraw(self):
        from deskrawl.tbh_vision import template,locate
        t=template('deposit')
        h,w=t.shape[:2]
        self.frame[410:410+h,100:100+w]=t[:,::-1]
        self.assertIsNone(locate(self.frame,'deposit'))
        self.frame[410:410+h,100:100+w]=t
        self.assertEqual(locate(self.frame,'deposit'),(100+w//2,410+h//2))

    def test_full_bag_sweep_with_sparse_hidden_rows(self):
        from deskrawl.tbh_inventory import scan_bag
        from deskrawl.tbh_vision import template
        class Device(UncoveredWheelDevice):
            def __init__(self, cover_after):
                self.cover_after = cover_after
                self.index = 5
                self.moves = []

            def owns(self, point):
                if self.cover_after is None or len(self.moves) < self.cover_after:
                    return True
                x, y = point[0] + 354, point[1] - 17
                return not (572 <= x < 1337 and 635 <= y < 848)

            def hover(self,point):pass
            def scroll(self,point,steps):
                assert self.owns(point), point
                self.moves.append((point, steps))
                self.index=max(0,min(12,self.index-round(steps*.75)))
            def frame(self):
                im=np.zeros((850,810,3),np.uint8)
                for name,x,y in [('hero',575,315),('bagtab',426,724)]:
                    t=template(name)
                    im[y:y+t.shape[0],x:x+t.shape[1]]=t
                if self.index==12:
                    t=template("bag-end")
                    im[680:680+t.shape[0],744:744+t.shape[1]]=t
                for cell in [0,8,13,34,95]:
                    row,col=divmod(cell,7)
                    if 0<=row-self.index<3:
                        x,y=434+50*col,569+50*(row-self.index)
                        im[y+5:y+39,x+5:x+39]=[135+cell,129,200]
                return im
        steps = [22, 22, -4, -4, -4, -4, 22]
        for cover_after in (None, 0, 2):
            with self.subTest(cover_after=cover_after), patch('deskrawl.tbh_inventory.time.sleep'):
                d = Device(cover_after)
                actual = scan_bag(d)
                self.assertEqual([i for i,taken in enumerate(actual) if taken], [0, 8, 13, 34, 95])
                self.assertEqual((len(actual), d.index), (104, 0))
                self.assertEqual(d.moves, [((656, 691) if cover_after is None or i < cover_after
                                           else (556, 591), count) for i, count in enumerate(steps)])

    def test_baseline_checkbox_requires_label_and_visible_empty_box(self):
        from deskrawl.tbh_cube import checkbox_state
        from deskrawl.tbh_vision import template
        t=template('warehouse-check-frame').copy()
        f=self.frame[:120,:210].copy()
        f[38:62,55:79]=t
        label=Word('包含仓库物品',125,50,.96,85,168,16)
        self.assertTrue(checkbox_state(f,label))
        f[42:58,59:75]=25
        self.assertFalse(checkbox_state(f,label))
        f[38:62,55:79]=0
        self.assertIsNone(checkbox_state(f,label))

    @local_replay("pages")
    def test_calibrated_live_backpack_and_expansion_marker(self):
        from deskrawl.tbh_inventory import scan_bag
        from deskrawl.tbh_vision import template
        pack=Path(__file__).parent/'fixtures'/'tbh_v2'/'pages.png'
        pages=cv2.imdecode(np.fromfile(pack,np.uint8),1)
        class Device(UncoveredWheelDevice):
            def hover(self,point):pass
            i=4
            def scroll(self,p,steps):
                assert p==(656,691)
                self.i=max(0,min(4,self.i-round(steps/4)))
            def frame(self):
                frame=np.zeros((850,810,3),np.uint8)
                for name,x,y in [('hero',575,315),('bagtab',426,724)]:
                    tile=template(name)
                    frame[y:y+tile.shape[0],x:x+tile.shape[1]]=tile
                frame[557:719,417:798]=pages[self.i*162:(self.i+1)*162]
                return frame
        d=Device()
        counted=scan_bag(d)
        self.assertEqual((len(counted),sum(counted)),(104,15))
        self.assertEqual(d.i,0)

    def test_dropped_scroll_does_not_append_duplicate_rows_or_restart_pickup(self):
        from deskrawl.tbh_inventory import scan_bag
        from deskrawl.tbh_vision import template
        from unittest.mock import patch
        class Device(UncoveredWheelDevice):
            page=0
            moves=0
            def hover(self,point):pass
            def scroll(self,point,steps):
                self.moves+=1
                if self.moves in (4,8):return
                self.page=0 if steps>0 else min(4,self.page+1)
            def frame(self):
                im=np.zeros((850,810,3),np.uint8)
                for name,x,y in [('hero',575,315),('bagtab',426,724),('bag-end',744,680)]:
                    if name=='bag-end' and self.page!=4:continue
                    t=template(name)
                    im[y:y+t.shape[0],x:x+t.shape[1]]=t
                x=434+self.page*50
                im[574:609,x+5:x+40]=210
                return im
        d=Device()
        with patch('deskrawl.tbh_inventory.time.sleep'):
            actual=scan_bag(d)
        self.assertEqual([i for i,taken in enumerate(actual) if taken],[0,22,44,66,88])
        self.assertEqual((len(actual),d.page),(104,0))

    def test_scroll_retry_targets_slot_interiors_and_never_clicks(self):
        from deskrawl.tbh_inventory import scan_bag, ScanDrift
        from deskrawl.tbh_vision import template
        for name,x,y in [('hero',575,315),('bagtab',426,724)]:
            t=template(name)
            self.frame[y:y+t.shape[0],x:x+t.shape[1]]=t
        # Same occupied page on both attempts cannot be counted twice.
        self.frame[574:613,439:478]=200
        self.dev.frame.return_value=self.frame
        with self.assertRaisesRegex(ScanDrift,'上一屏'):
            scan_bag(self.dev)
        points=[call.args[0] for call in self.dev.scroll.call_args_list]
        self.assertEqual(len(set(points)),3)
        for x,y in points:
            self.assertIn((x-434)%50,range(17,28))
            self.assertIn((y-569)%50,range(17,28))
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_both_scroll_anchors_covered_yields_before_any_input(self):
        from deskrawl.device import Blocked
        from deskrawl.tbh_inventory import scan_bag

        self.dev.owns.side_effect = lambda point: point == (606, 641)
        with patch('deskrawl.tbh_inventory.V.hero', return_value=(0, 0)), \
                self.assertRaisesRegex(Blocked, '两个滚轮锚点均被遮挡'):
            scan_bag(self.dev)
        self.dev.scroll.assert_not_called()
        self.dev.hover.assert_not_called()
        self.dev.click.assert_not_called()
        self.dev.key.assert_not_called()

    def test_scroll_fallback_requires_a_fresh_bag_page(self):
        from deskrawl.tbh_inventory import ScanDrift, scan_bag

        self.dev.owns.side_effect = lambda point: point == (556, 591)
        with patch('deskrawl.tbh_inventory.V.hero', side_effect=[(0, 0), None, None]), \
                self.assertRaisesRegex(ScanDrift, '滚动前未确认原英雄背包面板'):
            scan_bag(self.dev)
        self.dev.scroll.assert_not_called()
        self.dev.hover.assert_not_called()
        self.dev.click.assert_not_called()
        self.dev.key.assert_not_called()

    def test_foreground_and_delivery_guards_end_the_scroll_fallback(self):
        from deskrawl.device import Blocked
        from deskrawl.tbh_inventory import scan_bag

        self.dev.owns.side_effect = lambda point: point == (556, 591)
        with patch('deskrawl.tbh_inventory.V.hero', return_value=(0, 0)):
            self.dev.check.side_effect = [None, Blocked('非游戏前台，未发送输入')]
            with self.assertRaisesRegex(Blocked, '非游戏前台'):
                scan_bag(self.dev)
            self.dev.scroll.assert_not_called()
            self.dev.check.side_effect = None
            self.dev.scroll.side_effect = Blocked('已让出键鼠 · 手动操作或前台变化')
            with self.assertRaisesRegex(Blocked, '已让出键鼠'):
                scan_bag(self.dev)
        self.dev.scroll.assert_called_once_with((556, 591), 22)
        self.dev.hover.assert_not_called()
        self.dev.click.assert_not_called()
        self.dev.key.assert_not_called()

    def test_static_tooltip_cannot_become_a_stable_bag_page(self):
        from deskrawl.tbh_inventory import settled_view, ScanDrift
        from deskrawl.tbh_vision import template
        from unittest.mock import patch
        for name,x,y in [('hero',575,315),('bagtab',426,724)]:
            t=template(name)
            self.frame[y:y+t.shape[0],x:x+t.shape[1]]=t
        self.frame[507:691,590:790]=6
        self.frame[570:573,590:790]=199
        self.dev.frame.return_value=self.frame
        with patch("deskrawl.tbh_inventory.time.sleep"), self.assertRaises(ScanDrift):
            settled_view(self.dev,(0,0))
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()

    def test_scroll_waits_for_uncovered_stable_bag_without_replaying_input(self):
        from deskrawl.tbh_inventory import settled_view, ScanDrift
        from deskrawl.tbh_vision import template
        for name,x,y in [('hero',575,315),('bagtab',426,724)]:
            t=template(name)
            self.frame[y:y+t.shape[0],x:x+t.shape[1]]=t
        covered=self.frame.copy()
        covered[716:775,410:561]=0
        self.dev.frame.side_effect=[covered]*3+[self.frame]*2
        _,cells,_=settled_view(self.dev,(0,0))
        self.assertEqual(sum(cells),0)
        self.dev.hover.assert_called_once_with((606,332))
        self.dev.frame.side_effect=[covered]*6
        with self.assertRaises(ScanDrift):
            settled_view(self.dev,(0,0))
        self.dev.key.assert_not_called()
        self.dev.click.assert_not_called()
        self.dev.scroll.assert_not_called()

    def test_start_on_blocked_expansion_cell_is_rejected(self):
        from deskrawl.tbh_inventory import scan_bag
        from deskrawl.tbh_vision import template
        from deskrawl.device import Blocked
        for name,x,y in [('hero',575,315),('bagtab',426,724),('bag-end',744,680)]:
            t=template(name)
            self.frame[y:y+t.shape[0],x:x+t.shape[1]]=t
        self.dev.frame.return_value=self.frame.copy()
        with self.assertRaisesRegex(Blocked,'底部'):
            scan_bag(self.dev)

    @local_replay("tbh-cube-stockscope", "tbh-portal", "tbh-cube-options")
    def test_portal_income_and_cube_scope(self):
        from deskrawl import tbh_vision as v
        from deskrawl.tbh_route import flagged,native_plague
        root=Path(__file__).parent/'fixtures'/'tbh_v2'
        for name in ('tbh-cube-stockscope','tbh-map39','tbh-portal','tbh-cube-options'):
            crop=cv2.imdecode(np.fromfile(root/(name+'.png'),np.uint8),1)
            if name=='tbh-portal':
                self.assertEqual(native_plague(self.w,crop),(1228,500))
                self.assertTrue(flagged(crop,v.locate(crop,'plague-level-label')))
            if name=='tbh-cube-stockscope':
                self.assertIsNotNone(v.locate(crop,'cube-not-warehouse-tip'))
            if name=='tbh-cube-options':
                self.assertIsNone(v.locate(crop,'cube-auto-on'))
            if name=='tbh-map39':
                x,y=v.locate(crop,'route-39')
                self.assertIsNotNone(v.locate(crop,'route-dot',(x-75,y-20,x-14,y+20)))


    def test_active_stage_transitions_only_emitted_once(self):
        self.w.set_actual('plague20','折磨瘟疫之地 20')
        self.w.set_actual('plague20','折磨瘟疫之地 20')
        self.w.set_actual('torment39','折磨 3-9')
        self.assertEqual(self.events.call_count,2)
        self.assertEqual(self.events.call_args.kwargs['previous'],'plague20')

    def test_real_routed_screens_confirm_selected_and_hovers(self):
        from deskrawl import tbh_vision as v,tbh_route as route
        root=Path(__file__).parent/'fixtures'/'tbh_v2'
        read=lambda n: cv2.imdecode(np.fromfile(root/(n+'.png'),np.uint8),1)
        selected=read('tbh-again39-20')
        anchor=v.locate(selected,'route-39-selected')
        self.assertTrue(route.selected39(selected,v.offset(anchor,(-40,-1))))
        point=read('tbh-to39-26')
        self.assertIsNotNone(v.locate(point,'39-tip'))
        self.assertIsNotNone(v.locate(point,'39-enter'))
        hover=read('tbh-plague-hover')
        self.assertIsNotNone(v.locate(hover,'plague-tooltip-name'))
        self.assertIsNotNone(v.locate(hover,'plague-tooltip-strength'))
        self.assertIsNotNone(v.locate(hover,'plague-tooltip-enter'))

    @local_replay("tbh-cube")
    def test_native_cube_refuses_unknown_stock_scope(self):
        from deskrawl import tbh_cube as cube
        root=Path(__file__).parent/'fixtures'/'tbh_v2'
        marker=cv2.imdecode(np.fromfile(root/'tbh-cube.png',np.uint8),1)
        self.dev.frame.return_value=marker
        cube.current_cube(self.w,marker)
        self.assertTrue(self.w.hold)
        self.dev.click.assert_not_called()
        self.assertIsNone(self.w.s.get('pending'))

    def test_equipment_name_must_match_hovered_slot_icon(self):
        from deskrawl.tbh_items import tooltip_name
        from deskrawl.lootreader import LootReader
        root=Path(__file__).parent/'fixtures'/'tbh_v2'
        f=cv2.imdecode(np.fromfile(root/'hover-equip.png',np.uint8),1)
        tile=f[275:308,306:339].copy()
        self.assertEqual(tooltip_name(f,(322,291),tile,LootReader()),'次元铠甲')
        self.assertIsNone(tooltip_name(f,(322,291),np.zeros_like(tile),LootReader()))

    def test_plague_entry_tip_distinguishes_reentry_from_travel(self):
        from deskrawl import tbh_vision as v,tbh_route as r
        root=Path(__file__).parent/'fixtures'/'tbh_v2'
        entry=cv2.imdecode(np.fromfile(root/'tbh-entry-tip.png',np.uint8),1)
        self.assertIsNotNone(v.locate(entry,'plague-enter-tip'))
        self.assertIsNone(v.locate(entry,'plague-tooltip-enter'))
        selected=cv2.imdecode(np.fromfile(root/'tbh-entry-9.png',np.uint8),1)
        self.assertTrue(r.flagged(selected,v.locate(selected,'plague-level-label')))

    @local_replay("bank-buttons")
    def test_both_bank_direction_markers_and_page(self):
        from deskrawl import tbh_vision as v
        from deskrawl.tbh_actions import deposit_direction,page_id
        p=Path(__file__).parent/'fixtures'/'tbh_v2'/'bank-buttons.png'
        f=cv2.imdecode(np.fromfile(p,np.uint8),1)
        o=v.bank(f)
        self.assertEqual(page_id(f,o),7)
        self.assertTrue(deposit_direction(f,o))
        x,y=v.offset(o,(258,814))
        f[y-10:y+10,x-13:x+14]=f[y-10:y+10,x-174:x-147]
        self.assertFalse(deposit_direction(f,o))


    @local_replay("tbh-cube", "tbh-cube-stockscope")
    def test_corrosion_replays_only_bag_scope_and_commits_one_operation(self):
        from deskrawl.automation import save_settings
        save_settings(self.w.path.parent, {'tbh_auto_corrode':True})
        from deskrawl import tbh_vision as v,tbh_cube as cube
        from unittest.mock import patch
        fixture=Path(__file__).parent/'fixtures'/'tbh_v2'
        def put(name,y,x):
            crop=cv2.imdecode(np.fromfile(fixture/(name+'.png'),np.uint8),1)
            im=np.zeros_like(self.frame)
            im[y:y+crop.shape[0],x:x+crop.shape[1]]=crop
            return im
        neutral=put('tbh-cube',270,700)
        tooltip=put('tbh-cube-stockscope',300,809)
        class Device:
            mode='empty'
            over=None
            calls=[]
            def hover(self,p):self.over=p
            def frame(self):
                im=(tooltip if self.over==(927,712) else neutral).copy()
                if self.mode=='filled':im[471:515,936:980]=180
                return im
            def click(self,p,guard,intent):
                self.assert_guard=guard(self.frame())
                if not self.assert_guard:raise AssertionError('guard mismatch')
                intent()
                if self.mode=='empty':self.mode='filled'
                else:self.mode='sent'
                self.calls.append(p)
        d=Device()
        self.w.dev=d
        self.w.persist(stage='corrode')
        self.w.state['bag_used']=90
        with patch('deskrawl.tbh_cube.time.sleep'):
            cube.run(self.w,d.frame())
            self.assertTrue(self.w.s['fill_sent'])
            self.assertIsNone(self.w.s.get('pending'))
            cube.run(self.w,d.frame())
        self.assertEqual(len(d.calls),2)
        self.assertEqual(self.w.s['pending']['operation'],'腐蚀')
        self.assertEqual(self.w.s['pending']['bag'],90)
        self.assertEqual(self.w.s['pending']['pollution'],1229)


    @local_replay("bank-buttons")
    def test_store_requires_destination_grid_change_and_receipt(self):
        from deskrawl.tbh_actions import recover
        fixture=Path(__file__).parent/'fixtures'/'tbh_v2'/'bank-buttons.png'
        before=cv2.imdecode(np.fromfile(fixture,np.uint8),1)
        after=before.copy()
        # In the seventh warehouse page, a new item appears in cell five.
        after[125:169,231:275]=before[125:169,31:75]
        self.w.persist(stage='deposit')
        self.w.intent('存仓',before,page=7,bag=3)
        self.w.bag=Mock(return_value=(True,True)+(False,)*102)
        self.dev.frame.return_value=after
        self.assertFalse(recover(self.w,self.w.s['pending'],after))
        self.assertEqual(self.w.s['visited'],[7])
        self.assertIsNone(self.w.s['pending'])
        self.assertEqual(self.w.s['last_receipt']['before'],3)
        self.assertEqual(self.w.s['last_receipt']['after'],2)
        self.dev.click.assert_not_called()

    def test_confirmed_native_exit_waits_for_cleanup_before_reentry(self):
        self.w.persist(configured='plague20',actual='plague20',target='plague20',
                       route_needed=False,torment_verified=True)
        self.w.first_log=False
        self.w.log.update=Mock(return_value=[{'kind':'通关','level':'关卡 3-9','detail':'关卡 3-9'}])
        self.w.observe(self.frame,'plague20')
        self.assertEqual(self.w.s['target'],'torment39')
        self.assertTrue(self.w.s['route_needed'])
        from deskrawl.tbh_actions import finish
        finish(self.w)
        self.assertEqual(self.w.s['target'],'plague20')
