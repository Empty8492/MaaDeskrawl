from unittest import TestCase
from unittest.mock import patch
import numpy as np
from datetime import datetime,timezone
from deskrawl.handoff import periodic_chest
from deskrawl.device import Device, Blocked
from deskrawl.observer import Motion, Stream, foreground_name


class ObserverTests(TestCase):
    def test_manual_switch_and_unrelated_windows_do_not_trigger_a_handoff(self):
        def row(t,kind,detail):
            value=dict(when=datetime.fromtimestamp(t,timezone.utc).isoformat(),kind=kind,detail=detail,
                       game='观察器' if kind=='前台变化' else 'TaskBarHero')
            if kind=='获得':value['loot']=detail
            return value
        events=[row(1000,'前台变化','Deskrawl → TaskBarHero'),
                row(1002,'获得','暴风之杖'),row(1100,'前台变化','TaskBarHero → Deskrawl'),
                row(1760,'可见宝箱','棕色宝箱'),row(1900,'前台变化','Deskrawl → TaskBarHero')]
        self.assertIsNone(periodic_chest(events,1972))
        events.append(row(1901,'获得','次元护手'))
        self.assertIsNone(periodic_chest(events,1949))
        self.assertEqual(periodic_chest(events,1951),1900)
        self.assertIsNone(periodic_chest(events,2201))
        self.assertIsNone(periodic_chest(events[1:],1951))
        self.assertIsNone(periodic_chest(events+[row(1950,'前台变化','TaskBarHero → 其他')],1951))

    def test_no_tbh_input_controller(self):
        with patch('deskrawl.device.Win32Controller') as controller:
            with self.assertRaises(Blocked):Device(game='TaskBarHero',control=True)
            with self.assertRaises(Blocked):Device(game='unrelated')
            controller.assert_not_called()

    def test_no_activation_with_no_focus_flag(self):
        d=object.__new__(Device)
        d.front=lambda:False
        with patch('deskrawl.device.DATA') as root,patch('deskrawl.device.USER') as user:
            self.assertFalse(d.resume_idle())
            user.SetForegroundWindow.assert_not_called()
            user.SetCursorPos.assert_not_called()

    def test_unrelated_foreground_is_anonymous(self):
        state=dict(tbh=dict(hwnd=4),deskrawl=dict(hwnd=11))
        self.assertEqual(foreground_name(4,state),'TaskBarHero')
        self.assertEqual(foreground_name(11,state),'Deskrawl')
        self.assertEqual(foreground_name(1,state),'其他')

    def test_alert_is_latched_and_recovers(self):
        s=Stream('TaskBarHero')
        frame=np.full((300,310,3),80,np.uint8)
        for t,expect in ((0,False),(1,False),(92,True),(99,False),(109,False),(205,True)):
            if t==109:frame.fill(152)
            state,alerts=s.observe(frame,t)
            self.assertEqual(any(e['kind']=='提醒' for e in alerts),expect)
        self.assertEqual(state['frames'],6)

    def test_initial_log_and_chests_not_counted_as_new_loot(self):
        s=Stream('TaskBarHero')
        frame=np.full((300,310,3),80,np.uint8)
        with patch.object(s.reader,'update',side_effect=[
                [dict(kind='通关',detail='折磨 20',level='折磨 20')],
                [],[dict(kind='获得',detail='次元权杖',loot='次元权杖')],[]]), \
                patch('deskrawl.observer.visible_chests',return_value=('蓝色宝箱',)):
            state,e=s.observe(frame,10)
            self.assertTrue(e[0]['snapshot'])
            self.assertEqual(state['clears'],0)
            state,e=s.observe(frame,11)
            self.assertEqual(e[0]['kind'],'可见宝箱')
            state,e=s.observe(frame,12)
            self.assertEqual((state['loot'],state['obtained']),('次元权杖',1))
            self.assertEqual(len(e),1)
            state,e=s.observe(frame,340)
            self.assertIn('5 分钟',state['detail'])

    def test_faint_new_clear_needs_a_second_position_and_matching_digits(self):
        stream=Stream('TaskBarHero')
        frame=np.zeros((300,310,3),np.uint8)
        row=np.zeros((21,332,3),np.uint8)
        row[5:15,-1]=125
        history=[('[23:45][系统]获得了青铜锭',.99),('[23:46][系统]获得了银锭',.99),
                 ('[23:47][系统]获得了金锭',.99)]
        faint=('[23:48][战斗]通关了折磨瘟疫之地20（77',.961)
        with patch('deskrawl.tbh_log._transparent_records') as transparent, \
             patch.object(stream.reader,'_read_record_text') as ocr:
            def observe(rows):
                transparent.return_value=([row]*len(rows),(0,0,332,160))
                ocr.return_value=rows
                return [e['records_time'] for e in stream.reader.update(frame) if e.get('level')]
            self.assertEqual(observe(history),[])
            self.assertEqual(observe(history+[faint]),[])
            self.assertEqual(observe(history+[faint]),[])
            tail=('[23:49][系统]获得了银锭',.99)
            self.assertEqual(observe(history[1:]+[(faint[0][:-1]+'8',.96),tail]),[])
            self.assertEqual(observe(history[2:]+[faint,tail,('[23:50][系统]获得了铁锭',.99)]),['23:48'])
            self.assertEqual(observe(history+[faint]),[])

    def test_transparent_clipped_clears_are_counted_from_a_new_suffix_only(self):
        stream = Stream('TaskBarHero')
        frame = np.zeros((300, 310, 3), np.uint8)
        row = np.zeros((21, 331, 3), np.uint8)
        row[5:15, -3] = 255
        baseline = [('[23:20][战斗]通关了折磨瘟疫之地20（79', .98),
                    ('[23:21][系统]获得了次元弩', .99)]
        clipped = ('[23:22][战斗]通关了折磨瘟疫之地20（81', .98)
        complete = ('[23:22][战斗]通关了折磨瘟疫之地20（81秒）', .98)
        other = [('[23:23] [战斗] 折磨瘟疫之地20 挑战失败 (15/23)', .99),
                 ('[23:24][战斗]通关了折磨瘟疫之地20（8', .99),
                 ('[23:24][战斗]通关了折磨瘟疫之地20（97', .96),
                 ('[23:24][战斗]通关了折磨瘟疫之地21（79', .99),
                 ('[23:24]通关了折磨瘟疫之地20（92', .99)]
        older = [('[23:17][系统]获得了青铜锭', .99), ('[23:18][系统]获得了银锭', .99)]
        next_day = ('[00:01][战斗]通关了折磨瘟疫之地20（104', .99)

        with patch('deskrawl.tbh_log._transparent_records') as transparent, \
                patch.object(stream.reader, '_read_record_text') as ocr, \
                patch('deskrawl.observer.visible_chests', return_value=()):
            def sample(rows, now):
                transparent.return_value = ([row] * len(rows), (0, 0, 332, 200))
                ocr.return_value = rows
                state, events = stream.observe(frame, now)
                return state['clears'], [e for e in events if e['kind'] == '通关']

            self.assertEqual(sample(baseline, 1), (0, []))
            total, wins = sample(baseline + [clipped] + other, 2)
            self.assertEqual(total, 1)
            self.assertEqual([(e['records_time'], e['level']) for e in wins], [('23:22', '折磨瘟疫之地 20')])
            self.assertNotIn('duration', wins[0])
            self.assertEqual(sample(baseline + [clipped] + other, 3), (1, []))
            self.assertEqual(sample(baseline + [complete] + other, 4), (1, []))

            self.assertEqual(sample(older, 5), (1, []))
            self.assertEqual(sample(older + [clipped], 6), (1, []))
            self.assertEqual(sample(older, 7), (1, []))
            self.assertEqual(sample(older + [complete], 8), (1, []))

            total, wins = sample(older + [complete, next_day], 9)
            self.assertEqual(total, 2)
            self.assertEqual([e['records_time'] for e in wins], ['00:01'])
            self.assertNotIn('duration', wins[0])
