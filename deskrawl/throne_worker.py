"""AFK Throne. Capture is independent of the opt-in, leased panel jobs."""
from __future__ import annotations

from collections import deque
from datetime import datetime
from pathlib import Path
import statistics
import time

import cv2
import numpy as np

from .automation import ROOT, stamp
from .device import Blocked
from .lootreader import LootReader
from .throne_ledger import Ledger, _next_level, snapshot
from .throne_panels import Panels
from .throne_vision import BattleVision


_BANNER_WINDOW = 6.5


def _instant(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


class ThroneWorker:
    def __init__(self, dev, emit, *, folder=None, vision=None, panels=None):
        self.dev, self.emit = dev, emit
        self.folder = Path(folder or ROOT)
        reader = LootReader()
        self.vision = vision or BattleVision(reader)
        self.panels = panels or Panels(reader)
        self.state = {"phase": "等待王座战场", "frame_stale": True, "hold": False}
        self.ledger = self.session = None
        self._level = self._follower = self._last_full_level = None
        self._last_frame = self._last_sample = self._last_panel = 0
        self._clear_banner()
        self._last_motion = time.monotonic()
        self._sample = None
        self._open = False
        self._seen_panels = {}
        self._detail = {}
        self._times = {}
        self._due = {}
        self._task = None
        self._stall = None
        self._durations = deque(maxlen=10)
        self._has_battle = False
        self._notice = None
        self._settled = None
        self._follower_since = None
        self._first = True
        self._alerted = set()

    def close(self):
        if self.ledger is not None:
            self.ledger.close()
            self.ledger = None

    def configure(self, settings, session):
        self.cfg = settings.copy()
        self.mode = settings["throne_mode"]
        self.state["mode"] = self.mode
        if self.ledger is not None and self.session == session:
            return
        self.close()
        self.session = session
        self.ledger = Ledger(self.folder, session)
        self.started = time.time()
        self._first = True
        self._last_full_level = None
        self._clear_banner()
        book = snapshot(self.folder)
        self._stall = book.get("stall")
        self.state["last_result_at"] = book.get("last_result_at")
        for row in book.get("runs",[])[:10]:
            if row.get("seconds"):
                self._durations.append(row["seconds"])
        for k, obs in book.get("observations", {}).items():
            self._times[k] = obs["when"]
            self._detail[k] = obs["value"]
        self.state.update(self._public(self._detail))
        self._load_jobs()
        self._pending()

    def _load_jobs(self):
        self._due = {}
        for name in ("核账", "战报", "育蛋", "开荒", "整理"):
            last = self._detail.get("checked_"+name, {})
            same = last.get("session") == self.session
            self._due[name] = float(last["next"]) if same else time.time()
        self._due["补收"] = time.time()
        self._due["补窝"] = float("inf")

    def _pending(self):
        pending = self.ledger.pending_action()
        if pending:
            detail = pending["operation"]+"回执不完整，保留现场，不重发"
            if pending["operation"] == "破壳" and (pending.get("after") or {}).get("phase") == "register_started":
                detail = "破壳已核实，图鉴收录结果待核对，不重发"
            self.state.update(hold=True, phase="操作待核对", next_at=None, next_kind=None,
                              detail=detail)
            self._task = None
            return True
        return False

    def _notify(self, kind, msg, **info):
        if self._notice != (kind, msg):
            self.emit(kind, msg, **info)
            self._notice = (kind, msg)

    @staticmethod
    def _public(values):
        keys = ("follower","follower_capacity","bag_used","capacity","bank_used","bank_capacity",
                "material_used","material_capacity","auto_collect","protect_trade","each_stage",
                "collected_total","last_audit_at","eggs_at","combat","eggs","keys","gold","heroes")
        return {key: values[key] for key in keys if values.get(key) is not None}

    def _details(self, **values):
        if not values:
            return
        saved = self.ledger.observe_details(values)
        for key in values:
            if key in saved:
                self._detail[key] = saved[key]["value"]
                self._times[key] = saved[key]["when"]
        self.state.update(self._public(self._detail))

    def _results(self, rows):
        for row in rows:
            if row.get("kind") not in ("通关", "战败") or row.get("baseline"):
                continue
            self.state["last_result_at"] = row.get("when") or stamp()
            self._last_motion = time.monotonic()
            if row.get("seconds"):
                self._durations.append(row["seconds"])
            self._settled = time.time()
            self.emit(row["kind"], row["level"], duration=row.get("seconds"), gold=row.get("gold"),
                      source=row.get("source"))
            self._stall = snapshot(self.folder)["stall"]
            if self._stall and self._stall["level"] not in self._alerted:
                self._alerted.add(self._stall["level"])
                self.emit("提醒", self._stall["level"]+" 连续挑战失败，保留自动回刷")
            if row["kind"] == "通关":
                self._alerted.discard(row["level"])

    def _clear_banner(self):
        self._banner = self._initial_banner = None
        self._last_banner = self._banner_frames = 0
        self._banner_confirmed = False
        if self.ledger is not None:
            self.ledger.observe_banner(None)

    def _result_banner(self, banner, level, now):
        if not banner or not banner.get("level") or banner.get("kind") not in ("通关","战败"):
            return
        row = {k:v for k,v in banner.items() if v is not None}
        if row["kind"] == "通关" and level != row["level"] and not _next_level(row["level"], level):
            self._clear_banner()
            return
        old = self._banner
        same = (old and now - self._last_banner <= _BANNER_WINDOW and
                all(old.get(k)==row.get(k) for k in ("kind","level")) and
                not any(k in old and k in row and old[k]!=row[k] for k in ("seconds","gold")))
        if same:
            row = {**old, **row}
        else:
            self._banner_confirmed = False
        if same and old.get("seconds") and old.get("gold") == row.get("gold"):
            self._banner_frames += 1
        else:
            self._banner_frames = 1 if row.get("seconds") else 0
        self._last_banner, self._banner = now, row
        if not row.get("seconds") and row.get("detail")=="战斗失败":
            # Death of a single character is not this screen-wide outcome.
            self.state["result_hint"] = row["level"]+" 战败，等战报核对用时"
        if self._first:
            self._initial_banner = row["kind"], row["level"]
        if self._initial_banner == (row["kind"],row["level"]):
            return
        results = self.ledger.observe_banner(row, current_level=level)
        self._banner_confirmed |= bool(results)
        self._results(results)

    def _confirm_cached_win(self, level, previous_level):
        row = self._banner
        if not row or row["kind"] != "通关" or level == row["level"]:
            return
        if not _next_level(row["level"], level):
            self._clear_banner()
            return
        # Both sign frames were already observed and handed to the ledger.
        # Only the independently confirmed stage transition was still missing.
        if (previous_level == level and self._banner_frames >= 2 and row.get("seconds")
                and not self._banner_confirmed and self._initial_banner != (row["kind"], row["level"])):
            self._banner_confirmed = True
            self._results(self.ledger.observe_banner(row, current_level=level))

    def _movement(self, frame, now):
        if now-self._last_sample < 1:
            return
        self._last_sample = now
        a = cv2.resize(frame, (100,30), interpolation=cv2.INTER_AREA)[8:]
        if self._sample is None or cv2.absdiff(a,self._sample).mean()>2:
            self._last_motion = now
        self._sample = a

    def observe(self, frame, mode):
        now = time.monotonic()
        seen = self.vision.read(frame)
        level = getattr(seen, "level", None)
        stale = now-self._last_frame > 8
        if stale:
            self._clear_banner()
            self._first = True
        if not level or stale:
            self._has_battle = False
            self._level = self._follower = self._last_full_level = None
            self._task = None
        if not level:
            self.state.update(phase="等待有效画面", frame_stale=True, next_at=None, next_kind=None,
                              detail="未确认王座战场，保留上次读数")
            if now-self._last_panel>3:
                self._last_panel=now
                self._passive_panels()
            return
        self._last_frame = now
        self._movement(frame, now)
        if self._level == level:
            self._has_battle = True
            self.state.update(self.ledger.observe_level(level), frame_stale=False)
        else:
            self._has_battle = False
            self._level = level
            self._last_motion = now
        if self._banner is not None and now-self._last_banner > _BANNER_WINDOW:
            self._clear_banner()
        partial = getattr(seen,"partial",False)
        if partial:
            self._last_full_level = None
        else:
            banner = seen.banner
            if (not banner and self._banner and getattr(seen,"banner_visible",False)
                    and getattr(seen,"banner_level",None)==self._banner["level"]):
                banner = self._banner
            if banner:
                self._result_banner(banner, level, now)
            else:
                self._confirm_cached_win(level, self._last_full_level)
            self._last_full_level = level
            self._first = False
        if seen.first_clear and self._detail.get("first_clear_hint") != seen.first_clear:
            self._details(first_clear_hint=seen.first_clear)
        pair = (seen.follower, seen.follower_capacity)
        if pair == self._follower and None not in pair and pair[0] <= pair[1]:
            if pair != (self.state.get("follower"), self.state.get("follower_capacity")):
                self._details(follower=pair[0], follower_capacity=pair[1])
            if pair[0] and not self._follower_since:
                self._follower_since = time.time()
            if not pair[0]:
                self._follower_since = None
        elif pair != self._follower:
            self._follower_since = None
        self._follower = pair
        if now-self._last_panel > 2:
            self._last_panel = now
            self._passive_panels()
        self._plan()
        if partial:
            self._task = None
            self.state.update(phase="战场部分可见",detail="仅记录可见区域，暂不请求前台",next_at=None,next_kind=None)

    def _passive_panels(self):
        # Looking at an already displayed panel gives no permission to navigate it.
        windows = self.dev.refresh()
        self._open = bool(windows)
        if not windows:
            self._seen_panels.clear()
            return
        current = {}
        for h, frame in self.dev.panel_frames().items():
            panel = self._identify(frame)
            if panel is None:
                continue
            current[h] = panel
            last = self._seen_panels.get(h)
            if (last and panel.data and last.kind == panel.kind and last.page == panel.page
                    and all(last.data.get(k)==v for k,v in panel.data.items()
                            if k not in ("gold","nests","timers","eggs","combat"))):
                self.accept(panel)
        self._seen_panels = current

    def _identify(self, frame):
        panel = self.panels.identify(frame)
        if panel is None and frame.shape[1] <= 710:
            from .throne_report import read_report
            panel = read_report(frame, self.panels.reader)
        return panel

    def accept(self, panel):
        data = panel.data.copy()
        now = stamp()
        if panel.kind == "items" and panel.page in ("equipment","materials"):
            if "bag_used" in data:
                self.ledger.observe_inventory(bag_used=data["bag_used"],capacity=data["capacity"],
                                              source="装备背包")
                data["last_audit_at"] = now
            if "materials" in data:
                self.ledger.observe_inventory(materials=data["materials"],source="材料背包")
        if panel.kind == "report":
            if panel.page == "logs" and data.get("logs") == []:
                self.ledger.observe_logs([])
            data = {key:val for key,val in data.items() if val}
            if data.get("logs"):
                rows = [r.copy() for r in data.pop("logs")]
                difficulty = self.state.get("level","").partition(" ")[0]
                for row in rows:
                    if difficulty and row.get("level","")[:1].isdigit():
                        row["level"] = difficulty+" "+row["level"]
                self._results(self.ledger.observe_logs(rows))
                if any(r.get("kind") in ("战败","通关") for r in rows):
                    self.state.pop("result_hint",None)
                    self.state["last_result_at"] = snapshot(self.folder).get("last_result_at")
            if data.get("equipment_counts"):
                self.ledger.observe_inventory(equipment_counts=data["equipment_counts"], source="战利品")
        if panel.page == "nursery":
            data["eggs_at"] = now
        if panel.page == "history" and "collected_total" in data:
            self._collections(data)
        if panel.page == "skills" and data.get("heroes"):
            roster = self._detail.get("hero_readings",{}).copy()
            roster[data["hero"]] = data["heroes"][0]
            data.update(heroes=list(roster.values()),hero_readings=roster)
        self._details(**data)

    def _collections(self, data):
        """A cumulative butler count measures transfers, not new drops."""
        old = self._detail.get("collection_cursor") or {}
        total = data["collected_total"]
        used = self.state.get("bag_used")
        when = datetime.now().astimezone()
        day = when.date().isoformat()
        if (old.get("session")==self.session and old.get("day")==day
                and old.get("pid")==self.dev.pid and total>old.get("count",total)):
            gain = total-old["count"]
            released = self.ledger.forged_space(old.get("at"),self.state.get("last_audit_at"))
            aligned = (type(used) is int and type(old.get("used")) is int and used-old["used"]+released==gain
                       and _instant(self.state.get("last_audit_at"))>=self.started
                       and _instant(self.state.get("last_audit_at"))>_instant(old.get("at")))
            item = dict(name="装备", kind="进包", count=gain, verified=aligned, unit="件",
                        detail="管家增量与背包一致" if aligned else "管家收取增量，背包待核")
            key = f"{day}-{self.dev.pid}-{old.get('epoch',0)}-{total}"
            if self.ledger.observe_loot([item], "星辉管家", capture_id=key):
                self.emit("进包",f"管家收取 {gain} 件 · "+item["detail"],count=gain)
        epoch = old.get("epoch",0) + int(total < old.get("count",0))
        data["collection_cursor"] = dict(session=self.session,day=day,pid=self.dev.pid,
                                          count=total,used=used,epoch=epoch,at=stamp())

    def _plan(self):
        self._task = None
        self.state.update(next_at=None,next_kind=None)
        if self.state.get("hold"):
            return
        if not self._has_battle:
            self.state.update(phase="复核战场",detail="等待连续两帧一致")
            return
        cfg = self.cfg
        idle = time.monotonic()-self._last_motion
        advice = "保持主线推进，等待下一场结算"
        if self.state.get("result_hint"):
            advice=self.state["result_hint"]
        if self._stall:
            death = self._stall.get("first_death") or {}
            advice = self._stall["level"]+" 反复退关，先检查"+(death.get("hero") or "前排")+"的生存与站位"
            if death.get("skill"):
                advice += "，注意「"+death["skill"]+"」"
        if idle >= max(360, 2*statistics.median(self._durations or [0])):
            advice = "战场长时间没有可见变化，请检查游戏"
            self._notify("提醒",advice)
        used, cap = self.state.get("bag_used"), self.state.get("capacity")
        if type(used) is int and cap and cap-used <= cfg["throne_free"]:
            advice = f"上次确认装备包还剩 {cap-used} 格，" + (
                "等待核验低品质装备" if cfg.get("throne_forge") and self.mode!="observe" else "请核对仓库余量")
            self._notify("容量提醒",advice)
        if self.mode=="push" and not self._stall and self._detail.get("skills"):
            hero = self._detail.get("hero")
            candidates = [k.split("/")[-1] for k,v in self._detail["skills"].items()
                          if v.get("price") and v["level"]<self._detail.get("hero_level",0)]
            if hero and candidates and advice.startswith("保持主线"):
                advice=hero+"可提升"+"、".join(candidates)+"，下一场复核表现"
        self.state.update(phase="观察战场",detail=advice,advice=advice)
        if self.mode == "observe" or not self.dev.control or self._open:
            if self._open:
                self.state["detail"] = "已有王座面板，保留当前界面"
            return
        tasks = []
        if cfg.get("throne_forge") and (not cfg["throne_audit"] or
                (type(used) is int and cap and 0 <= cap-used <= cfg["throne_free"])):
            tasks.append("整理")
        if cfg["throne_audit"]:
            tasks += ["核账","战报"]
            if self.mode == "push":
                tasks.append("开荒")
        if cfg["throne_eggs"]:
            tasks += ["育蛋","补窝"]
        if self.skill_enabled() and "开荒" not in tasks:
            tasks.append("开荒")
        if self.can_collect():
            tasks.append("补收")
        tasks = [t for t in tasks if self._due[t]<float("inf")]
        if tasks:
            self._task = min(tasks,key=self._due.get)
            self.state.update(next_kind=self._task,next_at=self._due[self._task])

    def skill_enabled(self):
        s = self.cfg
        return bool(self.mode == "push" and s["throne_skills"] and s["throne_skill_once"]>0
                    and s["throne_skill_daily"]>0 and s["throne_skill_allow"])

    def can_collect(self):
        return bool(self.cfg["throne_collect"] and self._settled and self._follower_since
                    and self._follower_since <= self._settled < time.time()-12
                    and self._detail.get("protect_trade") is True
                    and self._detail.get("auto_collect") is True
                    and self._detail.get("each_stage") is True
                    and self._detail.get("protected_count")==0)

    def priority(self):
        return int(bool(self._task and self._has_battle and not self.state.get("hold")
                        and self.mode != "observe" and self.dev.control and not self._open
                        and self._due[self._task]<=time.time() and time.monotonic()-self._last_frame<5))

    def act(self, pickup=False):
        if pickup or not self.priority() or self._pending():
            return False
        from .throne_jobs import Jobs
        job, self._task = self._task, None
        now = time.time()
        self._due[job] = now + 60*self.cfg["throne_minutes"]
        self._details(**{"checked_"+job:{"session":self.session,"next":self._due[job]}})
        if self.dev.refresh():
            self._open = True
            return False
        self.state.update(phase="王座"+job,detail="正在复核当前面板")
        try:
            Jobs(self).perform(job)
        except Blocked as exc:
            self._notify("任务延期",job+" · "+str(exc))
            if self.dev.guard.interrupted:
                raise
        finally:
            self._pending()
        return False
