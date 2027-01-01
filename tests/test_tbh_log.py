"""Replay TBH's visible event stack without capturing or sending game input."""

from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from deskrawl.tbh_log import (
    TBHLog, _chest_templates, _read_event, _records_quality, _trim_records_line, log_evidence, records_panel,
    transparent_records_panel, visible_chests, _transparent_line, _clipped_records_clear,
)


ROOT = Path(__file__).resolve().parents[1] / "runtime"


class TransparentEdgeTests(unittest.TestCase):
    def test_broken_channel_tag_does_not_poison_the_next_receipt(self):
        log = TBHLog()
        frame = np.zeros((1, 1, 3), np.uint8)
        row = np.zeros((21, 244, 3), np.uint8)
        history = [('[00:16][系统]获得了暗影之弓', .99), ('[00:17]获得了银锭', .99)]
        bow = ('[00:18][系统]获得了暗影之弓', .99)
        covered = ('[00:18][系统获復石碎片', .943)
        fragment = ('[00:18][系统]获得了黑曜石碎片', .99)

        with patch('deskrawl.tbh_log._transparent_records') as snapshot, \
                patch.object(log, '_read_record_text') as ocr:
            def view(readings):
                snapshot.return_value = [row] * len(readings), None
                ocr.return_value = readings
                return log.harvest_view(frame)

            before = view(history)
            keys, _ = log.harvest_window(before, None)
            self.assertEqual(len(keys), 2)

            obscured = view(history + [bow, covered])
            self.assertFalse(obscured[1])
            self.assertEqual(log.harvest_window(obscured, keys), (None, []))

            clear = view(history + [bow, fragment])
            next_keys, gains = log.harvest_window(clear, keys, minimum_overlap=2)
            self.assertEqual([event['loot'] for event in gains], ['暗影之弓', '黑曜石碎片'])
            self.assertEqual(log.harvest_window(clear, next_keys, rebase=True), (next_keys, []))

    def test_covered_last_gain_does_not_advance_past_the_clean_row(self):
        def row(minute,body):
            event=_read_event('[系统]'+body,.96,'系统')
            return dict(event,records_time=minute,channel='系统')
        base=[row('06:01','获得了黄玉'),row('06:02','获得了银锭')]
        boots=row('06:05','获得了永恒靴')
        blurred=row('06:05','获得子永恒之弓')
        bow=row('06:05','获得了永恒之弓')
        def advance(keys,*events):
            return TBHLog.harvest_window((list(events),True,True),keys)
        keys,_=advance(None,*base)
        during,added=advance(keys,*base,boots,blurred)
        self.assertEqual([x['loot'] for x in added if x['kind']=='获得'],['永恒靴'])
        self.assertEqual(advance(during,*base,boots,blurred),(during,[]))
        after,added=advance(during,*base,boots,bow)
        self.assertEqual(added,[bow])
        self.assertEqual(advance(after,*base,boots,bow),(after,[]))
        self.assertEqual(advance(keys,*base,blurred),(keys,[]))
        # A pre-existing blurred row on startup must not become fresh loot.
        initial,_=advance(None,*base,blurred)
        self.assertFalse(advance(initial,*base,bow)[1])

    def test_dense_icon_defers_gain_until_an_uncovered_view(self):
        log = TBHLog()
        frame = np.zeros((1, 1, 3), np.uint8)
        clean = np.zeros((21, 265, 3), np.uint8)
        clean[3:17, 171:247:2] = (255, 159, 81)
        covered = clean.copy()
        covered[:, 173:225] = (30, 145, 210)
        base = [('[08:12][系统]获得了银锭', .99), ('[08:14][系统]获得了紫水晶', .99)]
        weak = ('[08:15][系统]获得了初的圣物', .96)
        confirmed = ('[08:15][系统]获得了被污染的圣物', .99)
        with patch('deskrawl.tbh_log._transparent_records') as snapshot, \
                patch.object(log, '_read_record_text') as ocr:
            def view(readings, rows):
                snapshot.return_value = rows, None
                ocr.return_value = readings
                return log.harvest_view(frame)

            before = view(base, [clean, clean])
            keys, gains = log.harvest_window(before, None)
            self.assertEqual(gains, [])
            self.assertEqual(log.fresh(frame, 1, before), [])
            for readings, rows in ((base + [weak], [clean, clean, covered]), ([weak], [covered])):
                obscured = view(readings, rows)
                self.assertEqual(obscured, ([], None, True))
                self.assertEqual(log.harvest_window(obscured, keys, rebase=True), (None, []))
                self.assertEqual(log.fresh(frame, 2, obscured), [])

            clear = view(base + [confirmed], [clean] * 3)
            keys, gains = log.harvest_window(clear, keys)
            self.assertEqual([event['loot'] for event in gains], ['被污染的圣物'])
            self.assertEqual(log.fresh(frame, 3, clear), gains)
            self.assertEqual(log.harvest_window(clear, keys), (keys, []))
            self.assertEqual(log.fresh(frame, 4, clear), [])

    def test_colour_retry_repairs_one_covered_name_without_merging_repeats(self):
        log=TBHLog()
        row=np.zeros((21,238,3),np.uint8)
        row[4:17,169:236:2]=(255,159,81)
        noise=row.copy()
        noise[14:19,192:233]=(25,135,190)
        self.assertEqual(_records_quality(noise),'待核')
        clean=('[05:54][系统]获得了次元铠甲',.99)
        weak=('[05:54][系统]获得了次元锚甲',.905)
        with patch('deskrawl.tbh_log._transparent_records',return_value=([row,noise],None)), \
                patch.object(log,'_read_record_text',return_value=[clean,weak]), \
                patch.object(log._reader,'_ocr',return_value=[('次元铠甲',.99)]*3) as read:
            events,_,_=log.harvest_view(np.zeros((1,1,3),np.uint8))
            self.assertEqual([(r['loot'],r['quality']) for r in events],[('次元铠甲','稀有')]*2)
            self.assertEqual(events[1]['detail'],'次元铠甲')
            self.assertEqual(len(read.call_args.args[0]),3)
            log.harvest_view(np.zeros((1,1,3),np.uint8))
            read.assert_called_once()

    def test_colour_retry_does_not_guess_a_different_or_uncertain_item(self):
        row=np.zeros((21,238,3),np.uint8)
        row[4:17,169:236:2]=(255,159,81)
        row[14:19,192:233]=(25,135,190)
        weak=('[05:54][系统]获得了次元锚甲',.905)
        for votes in [[('次元铠甲',.99)]*2+[('次元铠甲',.90)],
                      [('次元铠甲',.99)]*2+[('次元头盔',.99)],
                      [('次元头盔',.99)]*3,[('次元猫甲',.99)]*3]:
            log=TBHLog()
            with patch('deskrawl.tbh_log._transparent_records',return_value=([row,row],None)), \
                    patch.object(log,'_read_record_text',return_value=[weak,weak]), \
                    patch.object(log._reader,'_ocr',return_value=votes):
                events,_,_=log.harvest_view(np.zeros((1,1,3),np.uint8))
                self.assertEqual([(r['loot'],r['quality']) for r in events],[('次元锚甲','待核')]*2)

    def test_failure_spacing_is_stable_and_preserves_the_level(self):
        def failure(level):
            return _read_event('[战斗]折磨瘟疫之地'+level+' 挑战失败（',.98,'战斗')
        self.assertEqual(failure('20'),failure(' 20'))
        self.assertEqual(failure('20')['kind'],'提示')
        self.assertNotEqual(failure('20'),failure(' 21'))

    def test_scrolling_chest_suffix_does_not_hide_a_new_system_gain(self):
        old=_read_event('[战斗]获得了普通宝箱(血之祭司]',.98,'战斗')
        fresh=_read_event('[战斗]获得了普通宝箱（血之祭司）',.98,'战斗')
        self.assertEqual(old,fresh)
        self.assertNotEqual(old,_read_event('[战斗]获得了普通宝箱（眼球）',.98,'战斗'))
        start=dict(old,records_time='00:02',channel='战斗')
        middle=dict(fresh,records_time='00:04',channel='战斗')
        added=dict(_read_event('[系统]获得了暗影之弓',.99,'系统'),records_time='00:07',channel='系统')
        keys,_=TBHLog.harvest_window(([start,middle],True,True),None)
        view=([dict(fresh,records_time='00:02',channel='战斗'),middle,added],True,True)
        keys,gains=TBHLog.harvest_window(view,keys)
        self.assertEqual(gains,[added])
        self.assertFalse(TBHLog.harvest_window(view,keys)[1])

    def test_faded_final_pixel_keeps_old_clear_as_an_anchor(self):
        line = np.zeros((21, 332, 3), np.uint8)
        line[5:12, -2] = 100
        line[8, -1] = 30
        text = '[23:24][战斗]通关了折磨瘟疫之地20（82'
        self.assertTrue(_clipped_records_clear(text, .978, line)['anchor_only'])
        self.assertIsNone(_clipped_records_clear(text, .89, line))
        line[:, -2:] = 0
        self.assertIsNone(_clipped_records_clear(text, .978, line))

    def test_only_coloured_continuation_extends_name(self):
        line = np.zeros((21, 350, 3), np.uint8)
        line[4:13, 326:340] = 125
        self.assertEqual(_transparent_line(line).shape[1], 332)
        line[4:13, 334:340] = (255, 255, 0)
        self.assertEqual(_transparent_line(line).shape[1], 332)
        line[4:13, 326:334] = (255, 255, 0)
        self.assertEqual(_transparent_line(line).shape[1], 340)


def _sample(name):
    path = ROOT / "observer" / "samples" / f"tbh-{name}.png"
    if not path.exists():
        raise unittest.SkipTest("本机没有 TBH 实机样本")
    crop = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    return np.pad(crop, ((760, 0), (0, 0), (0, 0)))


def _records_frame(row_count, *, scrollback=False, all_tab=False):
    frame = np.zeros((1115, 1212, 3), dtype=np.uint8)
    panel = frame[304:899, 425:787]
    panel[[1, 594], 32:330] = 85
    tabs = [(17, 88, 145), (108, 108, 108), (17, 88, 145), (30, 131, 199)]
    edge = 275
    if all_tab:
        tabs[0], tabs[3] = tabs[3], tabs[0]
        edge = 5
    panel[39, [6, 96, 186, 276]] = tabs
    panel[61:64, edge:edge + 82] = (1, 92, 203)
    if scrollback:
        panel[330:349, 350:354] = 255
    else:
        panel[520:539, 350:354] = 255
    for index in range(row_count):
        y = round(84 + 28.75 * index)
        panel[y - 5:y + 6, 16:120] = 255
    return frame


class TBHLogTests(unittest.TestCase):
    def test_parses_screen_labels_and_preserves_visible_variants(self):
        event = _read_event("[战斗] 通关了折磨 瘟疫之地２０ （７８秒）", 0.98, "战斗")
        self.assertEqual(event["level"], "折磨瘟疫之地 20")
        self.assertEqual(event["duration"], 78)
        self.assertEqual(_read_event("[战斗]获得了关卡宝箱 (食尸鬼)", 0.96, "战斗"),
                         {"kind": "获得", "detail": "关卡宝箱（食尸鬼）", "loot": "关卡宝箱（食尸鬼）"})
        self.assertEqual(_read_event("[系统] 背包空间不足", 0.97, "系统")["kind"], "背包已满")
        self.assertIsNone(_read_event("[系统]获得了永恒护甲", 0.87, "系统"))
        self.assertIsNone(_read_event("[系统]获得了永恒护甲", 0.97, "战斗"))
        self.assertIsNone(_read_event("[战斗]通关了折磨瘟疫之地 20", 0.98, "战斗"))
        self.assertIsNone(_read_event("[战斗]通关了折磨！瘟疫之地 20（77秒）", 0.96, "战斗"))
        self.assertIsNone(_read_event("[系统]获得了空灵!折磨", 0.98, "系统"))
        self.assertEqual(_read_event("[系统]获得了空灵魂石-折磨", 0.98, "系统")["loot"],
                         "空灵魂石-折磨")

    def test_same_name_and_partial_occlusion_preserve_sequence(self):
        reader = TBHLog()
        fake_frame = np.zeros((300, 300, 3), dtype=np.uint8)
        mask = np.zeros((20, 64), dtype=np.uint8)
        with patch("deskrawl.tbh_log._log_rows") as rows, patch.object(reader._reader, "_ocr") as ocr:
            def sample(*names):
                rows.return_value = [("系统", mask) for _ in names]
                ocr.return_value = [(f"[系统]获得了{name}", 0.97) for name in names]
                return [entry["loot"] for entry in reader.update(fake_frame)]

            self.assertEqual(sample("甲胄", "次元权杖"), ["甲胄", "次元权杖"])
            self.assertEqual(sample("甲胄", "次元权杖"), [])
            self.assertEqual(sample("次元权杖"), [])
            self.assertEqual(sample(), [])
            self.assertEqual(sample("次元权杖", "次元权杖"), ["次元权杖"])
            self.assertEqual(sample("次元权杖", "次元权杖", "次元权杖"), ["次元权杖"])
            self.assertEqual(sample("次元权杖", "次元权杖", "次元权杖"), [])
            self.assertEqual(sample("次元权杖", "冰霜长矛"), ["冰霜长矛"])

    def test_empty_frame_skips_ocr(self):
        reader = TBHLog()
        self.assertEqual(reader.update(np.zeros((1115, 1212, 3), dtype=np.uint8)), [])
        self.assertNotIn("_recognizer", reader._reader.__dict__)

    def test_real_records_panel_reads_timestamps_and_loot_without_compact_prefixes(self):
        path = ROOT / "v2" / "tbh" / "layout-review" / "records.png"
        if not path.exists():
            self.skipTest("本机没有 TBH 系统面板样本")
        frame = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(records_panel(frame), (425, 304, 787, 899))
        self.assertEqual(log_evidence(frame).shape[:2], (595, 362))
        log = TBHLog()
        events = log.update(frame)
        loot = [(entry["records_time"], entry["loot"]) for entry in events if "loot" in entry]
        self.assertIn(("20:06", "灵魂石碎片"), loot)
        self.assertEqual(loot[-3:], [("20:15", "暴风之杖"), ("20:16", "普通宝箱（恶魔军团长）"),
                                    ("20:16", "关卡宝箱（食尸鬼）")])
        self.assertEqual(log.update(frame), [])

    def test_records_only_appends_new_rows_and_preserves_same_minute_repeats(self):
        log = TBHLog()
        with patch.object(log, "_read_record_text") as ocr:
            def sample(now, *rows, scrollback=False):
                ocr.return_value = [(row, 0.98) for row in rows]
                return [(e["records_time"], e["detail"])
                        for e in log.fresh(_records_frame(len(rows), scrollback=scrollback), now)]

            staff = "[20:15]获得了暴风之杖"
            chest = "[20:16]获得了普通宝箱（恶魔军团长）"
            self.assertEqual(sample(1, staff, chest), [])
            self.assertEqual(sample(1.2, chest, chest), [("20:16", "普通宝箱（恶魔军团长）")])
            self.assertEqual(sample(1.4, chest, chest), [])
            self.assertEqual(sample(1.6, staff, chest, scrollback=True), [])
            self.assertEqual(sample(1.8, chest, staff), [])
            self.assertEqual(sample(2, staff, "[20:17]获得了暴风之杖"), [("20:17", "暴风之杖")])

    def test_all_tab_parses_tagged_clear_and_loot_once_at_the_live_end(self):
        log = TBHLog()
        previous = "[19:13][战斗]获得了关卡宝箱(木乃伊)"
        clear = "[19:15] [战斗] 通关了关卡 3-9 (79秒)"
        staff = "[19:15] [系统] 获得了暴风之杖"
        with patch.object(log, "_read_record_text") as ocr:
            ocr.return_value = [(previous, .98)]
            self.assertEqual(log.fresh(_records_frame(1, all_tab=True), 1), [])

            ocr.return_value = [(previous, .98), (clear, .98), (staff, .98)]
            frame = _records_frame(3, all_tab=True)
            self.assertEqual(records_panel(frame), (425, 304, 787, 899))
            events = log.fresh(frame, 1.2)
            self.assertEqual([(e["kind"], e["channel"], e["records_time"]) for e in events],
                             [("通关", "战斗", "19:15"), ("获得", "系统", "19:15")])
            self.assertEqual(events[0]["duration"], 79)
            self.assertEqual(events[1]["loot"], "暴风之杖")
            self.assertEqual(log.fresh(frame, 1.4), [])
            self.assertEqual(log.fresh(_records_frame(3, all_tab=True, scrollback=True), 1.6), [])

    def test_all_tab_real_replay_with_hero_bag_covering_history(self):
        before = ROOT / "replays" / "tbh" / "first-before.png"
        after = ROOT / "replays" / "tbh" / "t-post-pick.png"
        if not (before.exists() and after.exists()):
            self.skipTest("本机没有 19:15 的 TBH 实机样本")
        log = TBHLog()
        frames = [cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR) for p in (before, after)]
        before_events, complete, records = log._read_frame(frames[0])
        self.assertTrue(complete and records)
        self.assertEqual([(e["records_time"], e["channel"], e["duration"])
                          for e in before_events if e.get("duration") == 79], [("19:15", "战斗", 79)])
        after_events, complete, records = log._read_frame(frames[1])
        self.assertTrue(complete and records)
        self.assertEqual([(e["records_time"], e["channel"], e["loot"], e["quality"]) for e in after_events],
                         [("19:15", "系统", "暴风之杖", "罕见")])

    def test_all_tab_real_batch_keeps_receipts_with_a_clipped_clear(self):
        folder = ROOT / "replays" / "tbh"
        paths = [folder / name for name in ("t-check-route.png", "t-aim.png", "t-post-pick.png", "t-log-burst.png")]
        if not all(path.exists() for path in paths):
            self.skipTest("本机没有 19:15 的 TBH 日志回放")
        before, covered_clear, covered_staff, burst = [
            cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR) for path in paths
        ]
        log = TBHLog()
        self.assertEqual(log.fresh(before, 1), [])
        self.assertEqual(log.fresh(covered_clear, 2), [])
        self.assertEqual(log.fresh(covered_staff, 3), [])
        events = log.fresh(burst, 4)
        self.assertEqual([e["duration"] for e in events if e["kind"] == "通关"], [79])
        self.assertEqual([(e["loot"], e["quality"]) for e in events
                          if e["records_time"] == "19:15" and e["channel"] == "系统"],
                         [("永恒弩", "待核"), ("永恒头盔", "稀有"), ("次元弩", "稀有"), ("暴风之杖", "罕见")])
        self.assertFalse(any(e["records_time"] == "19:17" for e in events))
        self.assertEqual(log.fresh(burst, 5), [])

    def test_near_edge_trimmed_clear_preserves_loot_checkpoint(self):
        log = TBHLog()
        frame = np.zeros((300, 300, 3), np.uint8)
        clip = np.zeros((21, 332, 3), np.uint8)
        clip[8:12, 328] = 255
        trimmed = _trim_records_line(clip)
        self.assertEqual(trimmed.shape[1], 331)
        clip[8:12, 331] = 255
        other = np.zeros((21, 240, 3), np.uint8)
        history = [('[23:11][战斗]通关了折磨瘟疫之地20（81', .982), ('[23:13][系统]获得了银锭', .98)]
        gain = ('[23:14][系统]获得了暴风之杖', .99)
        with patch('deskrawl.tbh_log._transparent_records') as transparent, \
                patch.object(log, '_read_record_text') as ocr:
            transparent.return_value = ([trimmed, other], (0, 0, 332, 60))
            ocr.return_value = history
            checkpoint, initial = log.harvest_window(log.harvest_view(frame), None)
            self.assertIsNotNone(checkpoint)
            self.assertEqual(initial, [])

            transparent.return_value = ([clip, other, other, other], (0, 0, 332, 120))
            ocr.return_value = history + [gain, gain]
            checkpoint, added = log.harvest_window(log.harvest_view(frame), checkpoint)
            self.assertEqual([event['loot'] for event in added], ['暴风之杖', '暴风之杖'])
            self.assertEqual(log.harvest_window(log.harvest_view(frame), checkpoint)[1], [])

    def test_worker_does_not_receive_a_new_transparent_clear_anchor(self):
        log = TBHLog()
        frame = np.zeros((300, 300, 3), np.uint8)
        row = np.zeros((21, 331, 3), np.uint8)
        row[5:15, -3] = 255
        history = [('[23:11][系统]获得了银锭', .99), ('[23:12][系统]获得了铁锭', .99)]
        clipped = ('[23:13][战斗]通关了折磨瘟疫之地20（81', .99)
        with patch('deskrawl.tbh_log._transparent_records') as transparent, \
                patch.object(log, '_read_record_text') as ocr:
            transparent.return_value = ([row, row], (0, 0, 332, 60))
            ocr.return_value = history
            self.assertEqual(len(log.update(frame)), 2)

            transparent.return_value = ([row, row, row], (0, 0, 332, 90))
            ocr.return_value = history + [clipped]
            self.assertEqual(log.update(frame), [])
            self.assertTrue(log.harvest_view(frame)[0][-1]['anchor_only'])

    def test_records_and_compact_views_rebaseline_at_layout_changes(self):
        log = TBHLog()
        staff = {"kind": "获得", "detail": "暴风之杖", "loot": "暴风之杖", "channel": "系统"}
        compact = np.zeros((1115, 1212, 3), dtype=np.uint8)
        with patch.object(log, "_decoded", return_value=([staff], True)), patch.object(log, "_read_record_text") as ocr:
            self.assertEqual(log.fresh(compact, 1), [])
            ocr.return_value = [("[20:15]获得了暴风之杖", 0.98)]
            self.assertEqual(log.fresh(_records_frame(1), 1.2), [])
            ocr.return_value.append(("[20:15]获得了暴风之杖", 0.98))
            self.assertEqual([row["loot"] for row in log.fresh(_records_frame(2), 1.4)], ["暴风之杖"])
            self.assertEqual(log.fresh(compact, 1.6), [])

    def test_transparent_records_replay_through_hero_bag_coverage(self):
        paths = [ROOT / "replays" / "tbh" / "transparent-before.png",
                 ROOT / "replays" / "tbh" / "transparent-covered.png",
                 ROOT / "v2" / "tbh" / "layout-review" / "post27log.png"]
        if not all(path.exists() for path in paths):
            self.skipTest("本机没有 TBH 透明日志实机样本")
        before, covered, after = [cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR) for path in paths]
        self.assertIsNotNone(transparent_records_panel(before))
        self.assertIsNone(transparent_records_panel(covered))
        self.assertEqual(log_evidence(after).shape[:2], (510, 332))
        log = TBHLog()
        self.assertEqual(log.fresh(before, 1), [])
        self.assertEqual(log.fresh(covered, 2), [])
        events = log.fresh(after, 4)
        self.assertEqual(len(events), 17)
        self.assertTrue(all(event["records_time"] == "20:27" for event in events))
        self.assertEqual(events[-2]["kind"], "提示")
        self.assertIn("挑战失败(19/23)", events[-2]["detail"])
        self.assertEqual(events[-1]["loot"], "普通宝箱（木头人）")
        items = [(event["loot"], event["quality"]) for event in events[:-2]]
        self.assertEqual(len(items), 15)
        self.assertEqual(items.count(("次元权杖", "稀有")), 2)
        self.assertIn(("永恒护甲", "罕见"), items)
        self.assertIn(("次元斧", "传奇"), items)
        self.assertIn(("恶魔之血", "不朽"), items)
        self.assertEqual(log.fresh(after, 4.1), [])

    def test_records_cache_ocr_runs_only_for_distinct_changed_rows(self):
        log = TBHLog()
        first = np.full((21, 200, 3), 73, dtype=np.uint8)
        changed = first.copy()
        changed[10, 120] = 255
        with patch.object(log._reader, "_ocr", side_effect=[[("a", .99)], [("b", .99)]]) as ocr:
            self.assertEqual(log._read_record_text([first, first.copy()]), [("a", .99), ("a", .99)])
            self.assertEqual(log._read_record_text([first, changed]), [("a", .99), ("b", .99)])
            self.assertEqual([len(call.args[0]) for call in ocr.call_args_list], [1, 1])

    def test_records_quality_checks_ink_ratio_and_keeps_other_colors_unknown(self):
        row = np.zeros((21, 170, 3), dtype=np.uint8)
        row[5:16, 120:130] = (120, 75, 38)
        self.assertEqual(_records_quality(row), "稀有")
        row[5:16, 120:130] = (120, 40, 110)
        self.assertEqual(_records_quality(row), "待核")

    def test_real_log_scroll_and_same_frame(self):
        reader = TBHLog()
        first = _sample("081008")
        events = reader.update(first)
        self.assertEqual([row.get("loot") for row in events[:2]], ["永恒护甲", "次元权杖"])
        self.assertEqual(events[2]["duration"], 77)
        self.assertEqual(reader.update(_sample("081018")), [])
        next_frame = _sample("081020")
        events = reader.update(next_frame)
        self.assertEqual([entry["kind"] for entry in events], ["通关", "获得"])
        self.assertEqual(events[0]["duration"], 78)
        self.assertEqual(events[1]["loot"], "关卡宝箱（食尸鬼）")
        self.assertEqual(reader.update(next_frame), [])
        self.assertEqual(reader.update(_sample("081026"))[0]["loot"], "普通宝箱（恶魔军团长）")

    def test_chest_cards_in_real_screens(self):
        self.assertEqual(visible_chests(_sample("081019")), ())
        self.assertEqual(visible_chests(_sample("081020")), ("蓝色宝箱",))
        self.assertEqual(visible_chests(_sample("081026")), ("蓝色宝箱", "棕色宝箱"))
        self.assertEqual(visible_chests(_sample("081345")), ("蓝色宝箱", "棕色宝箱"))

    def test_dark_progress_pips_are_recognised_only_in_order_and_with_an_icon(self):
        from deskrawl.tbh_log import _brown_pips
        frame=np.zeros((1115,1212,3),np.uint8)
        for i,(label,card) in enumerate((next((name,t) for name,t in _chest_templates() if name==kind)
                                           for kind in ("蓝色宝箱","棕色宝箱"))):
            card=card.copy()
            card[31:46,12:59]=192
            card[32:37,33:38]=(25,48,69)
            self.assertFalse(_brown_pips(card))
            for x in (15,24,33,42,50):
                card[32:37,x:x+5]=(25,48,69)
            self.assertTrue(_brown_pips(card))
            h,w=card.shape[:2]
            x=300+i*100
            frame[900:900+h,x:x+w]=card
        self.assertEqual(visible_chests(frame),("蓝色宝箱","棕色宝箱"))
        frame[900:930]=0
        self.assertEqual(visible_chests(frame),())

    def test_chest_types_ignore_blank_cards_and_same_color_duplicates(self):
        brown = next(image for label, image in _chest_templates() if label == "棕色宝箱")
        frame = np.zeros((1115, 1212, 3), dtype=np.uint8)
        h, w = brown.shape[:2]
        frame[900:900 + h, 300:300 + w] = 250
        self.assertEqual(visible_chests(frame), ())
        frame[900:900 + h, 300:300 + w] = brown
        frame[900:900 + h, 800:800 + w] = brown
        self.assertEqual(visible_chests(frame), ("棕色宝箱",))


if __name__ == "__main__":
    unittest.main()
