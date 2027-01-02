"""Short, foreground-only jobs. No direct clicks outside the scheduler's lease."""
from __future__ import annotations

import re
import time

from .device import Blocked, USER, save


def _observed(data, key):
    value = data.get(key)
    if key == "nests" and value:
        # A live countdown can tick between frames. Retain each egg's identity
        # and position, including the transition to a hatchable or empty nest.
        return tuple(re.sub(r"\d{1,2}:[0-5]\d$", "", s) for s in value)
    return value


def _refilled(before, after):
    old, new = _observed(before, "nests"), _observed(after, "nests")
    if not old or not new or len(old)!=len(new):
        return False
    expected = min(old.count("空窝"), before["waiting"])
    if not expected or after.get("waiting") != before["waiting"]-expected:
        return False
    changed = 0
    for a, b in zip(old, new):
        if a == b:
            continue
        if a != "空窝" or not (b.endswith("蛋") or b == "孵化中"):
            return False
        changed += 1
    return changed == expected and len(after.get("timers", [])) >= expected


class Jobs:
    def __init__(self, worker):
        self.w, self.dev = worker, worker.dev
        self.created = []
        self.root = self.dev.root.hwnd
        self.started = time.monotonic()
        self.last = None
        self.receipt = None
        self.last_frame = None

    def perform(self, job):
        fn = {"核账": self.audit, "战报": self.report, "育蛋": self.eggs, "补窝": self.eggs,
              "补收": self.collect, "开荒": self.heroes, "整理": self.forge}[job]
        if not self.dev.control or self.w.mode == "observe" or self.dev.refresh():
            return
        self.dev._permission()
        seen = self.w.vision.read(self.dev.frame())
        if not seen or not seen.level or seen.level != self.w.state.get("level") or getattr(seen,"partial",False):
            raise Blocked("王座关卡切换中")
        try:
            fn()
        finally:
            if self.receipt:
                self.w.ledger.note_action(self.receipt, "未能完成双帧确认，禁止重发")
            if not self.dev.guard.interrupted and not self.receipt:
                try:
                    self._cleanup()
                except Blocked:
                    self.w.emit("提醒","面板未完全收起，停止操作并保留现场")
                    raise

    def _sample(self, h, frame, expected=None, *, closing=False):
        if expected=="forge":
            from .throne_forge import read_forge
            return read_forge(frame,self.w.panels.reader)
        if closing and expected=="report" and self.created and self.created[-1]==(h,"report"):
            from .throne_report import read_report
            return read_report(frame,self.w.panels.reader,close_only=True)
        panel = self.w._identify(frame)
        if panel is None or (expected and panel.kind != expected):
            return None
        if (expected=="items" and panel.page=="equipment"
                and self.w.cfg.get("throne_forge") and not closing):
            from .throne_forge import smith_icon
            point=smith_icon(frame)
            if point:
                panel.buttons["smith"]=tuple(round(n/panel.scale) for n in point)
        return panel

    def _evidence(self, label, frame):
        # Client-only images. Retain a bounded ring of local calibration evidence.
        folder = self.w.folder/"throne"/"evidence"
        if label not in ("items","bank","butler","heroes","pets","report","map","forge"):
            return
        save(folder/(label+"-latest.png"),frame)

    def _read(self, h, kind, *, until=None, test=None, stable=(), closing=False):
        start = time.monotonic()
        end = until or start+12
        grace = False
        prior = None
        frame = None
        while True:
            self.dev._permission()
            panels = self.dev.refresh()
            if self.dev.hwnd != h or set(panels) != {key for key, _ in self.created}:
                raise Blocked("王座面板集合或前台已变化")
            if h in panels:
                try:
                    frame = self.dev._view(h).frame()
                except Blocked:
                    # Engine repositions a new panel after creating its HWND.
                    # Discard both samples and re-register. Never repeat input.
                    if time.monotonic() >= end or self.dev.guard.interrupted:
                        raise
                    prior = None
                    time.sleep(.15)
                    continue
                panel = self._sample(h,frame,kind,closing=closing)
                self.dev._permission()
                if panel and (not test or test(panel)):
                    signature = (panels[h],panel.kind,panel.page,panel.scale,panel.buttons,
                                 tuple(_observed(panel.data,k) for k in stable))
                    if signature == prior:
                        if panels != self.dev.refresh():
                            raise Blocked("读取期间王座面板发生变化")
                        self._evidence(kind, frame)
                        self.last = panel
                        self.last_frame = frame
                        return panel
                    # OCR can finish a valid first sample just after the
                    # deadline on a busy machine. Allow one confirmation
                    # frame, never another click, within a bounded interval.
                    if not grace and time.monotonic() >= end-.3:
                        grace = True
                        end = min(start+24, time.monotonic()+.4)
                    prior = signature
                else:
                    prior = None
            if time.monotonic() >= end:
                if frame is not None:
                    self._evidence(kind,frame)
                raise Blocked(kind+" 未取得稳定面板证据")
            time.sleep(.14)

    def _new(self, kind):
        old = {h for h,_ in self.created}
        until = time.monotonic()+9
        candidate = None
        since = 0
        background = None
        requested = False
        while time.monotonic() < until:
            known = self.dev.refresh()
            fresh = set(known)-old
            if not old.issubset(known) or len(fresh)>1:
                raise Blocked("王座面板来源不唯一，保留现场")
            foreground = self.dev.transition({self.dev.hwnd, *fresh}, opening=True)
            if old.issubset(known) and len(fresh)==1:
                h, = fresh
                if (kind == "report" and not old and not requested
                        and foreground == self.root and self.dev.hwnd == self.root):
                    if background != known[h]:
                        background, since = known[h], time.monotonic()
                    elif time.monotonic()-since >= .8:
                        requested = True
                        frame = self.dev._view(h).frame()
                        panel = self._sample(h,frame,kind)
                        if panel and panel.page in ("battle","logs","loot"):
                            self.dev.focus_report(known[h])
                            until = time.monotonic()+3
                    candidate = None
                    time.sleep(.10)
                    continue
                background = None
                if foreground != h:
                    candidate = None
                elif known[h] == candidate and time.monotonic()-since >= .55:
                    self.dev.adopt({h})
                    self.created.append((h,kind))
                    return h
                elif candidate != known[h]:
                    candidate = known[h]
                    since = time.monotonic()
            else:
                candidate = background = None
            time.sleep(.10)
        raise Blocked("未取得唯一新面板，保留现场")

    def _show(self, key, kind):
        if self.dev.refresh() or self.dev.hwnd != self.root:
            raise Blocked("检测到原有面板，未发送快捷键")
        self.dev.key(key)
        return self._new(kind)

    def _click(self, p, button, *, fields=(), intent=None):
        if button not in p.buttons or not self.created:
            raise Blocked("未确认操作按钮")
        h, kind = self.created[-1]
        def verify(frame):
            f = self._sample(h,frame,kind,closing=button=="close")
            if button in ("smith","fill","combine","register","hatch0","hatch1","hatch2") and set(self.dev.refresh())!={k for k,_ in self.created}:
                return False
            return (f is not None and f.page==p.page and button in f.buttons
                    and f.point(button)==p.point(button)
                    and all(_observed(f.data,k)==_observed(p.data,k) for k in fields))
        def begin():
            if button == "register":
                action = self.w.ledger.pending_action()
                if (not self.receipt or not action or action["id"] != self.receipt
                        or action["target"] not in ("1","2","3")
                        or not self.w.ledger.reserve_registration(self.receipt, int(action["target"]), p.data)):
                    raise Blocked("图鉴收录已有记录或与本次破壳不符，未重发")
                return
            if not intent:
                return
            op, target, before, cost = intent
            limit = self.w.cfg["throne_skill_daily"] if op == "技能升级" else None
            self.receipt = self.w.ledger.begin_action(op,before,target,cost,daily_limit=limit)
            if not self.receipt:
                raise Blocked("已有待核操作或已达每日预算")
        self.dev.click(h,p.point(button),verify,on_send=begin if intent or button=="register" else None)
        time.sleep(.32)

    def _confirm(self, after, message, *, loot=()):
        if not self.receipt:
            raise Blocked("缺少王座操作凭据")
        row = self.w.ledger.finish_action(self.receipt,after,detail=message,loot=loot)
        self.receipt = None
        self.w.emit(row["operation"],message,operation_id=row["id"])

    def forge(self):
        from .throne_sort import sort_equipment
        sort_equipment(self)

    def _close(self):
        h, kind = self.created[-1]
        p = self._read(h,kind,closing=True)
        self._click(p,"close")
        prior = self.created[-2][0] if len(self.created)>1 else self.root
        until = time.monotonic()+5
        expected = {key for key,_ in self.created[:-1]}
        while time.monotonic()<until:
            current = set(self.dev.refresh())
            if current not in (expected,expected|{h}):
                raise Blocked("王座面板关闭期间出现其他变化")
            if self.dev.transition({h,prior}) == prior and current == expected:
                self.dev.adopt({prior})
                self.created.pop()
                return
            time.sleep(.10)
        raise Blocked("王座面板关闭后前台未确认")

    def _cleanup(self):
        while self.created:
            h, kind = self.created[-1]
            if (self.dev.guard.interrupted or USER.GetForegroundWindow()!=h or
                    set(self.dev.refresh())!={k for k,_ in self.created}):
                return
            self._close()

    def audit(self):
        h = self._show("I","items")
        p = self._read(h,"items",stable=("bag_used","capacity"))
        self.w.accept(p)
        if p.page == "materials" and "equipment" in p.buttons:
            self._click(p,"equipment")
            p = self._read(h,"items",test=lambda q:q.page=="equipment",stable=("bag_used","capacity"))
            self.w.accept(p)
        if "bag_used" not in p.data or "butler" not in p.buttons:
            raise Blocked("仅保留已读背包，管家入口待复核")
        self._click(p,"butler")
        b = self._new("butler")
        q = self._read(b,"butler")
        if "protect" in q.buttons:
            self._click(q,"protect")
            q = self._read(b,"butler",test=lambda x:x.page in ("settings","history"))
        original = q.page
        if q.page=="history":
            self._click(q,"settings")
        settings = self._read(b,"butler",test=lambda x:x.page=="settings",
                              stable=("auto_collect","protect_trade","each_stage"))
        self.w.accept(settings)
        self._click(settings,"history")
        log = self._read(b,"butler",test=lambda x:x.page=="history" and
                         "collected_total" in x.data,stable=("collected_total",))
        self.w.accept(log)
        if original=="settings":
            self._click(log,"settings")
        self.w.emit("核账",f"装备包 {p.data['bag_used']}/{p.data['capacity']} · 管家累计收取 {log.data['collected_total']} 件")

    def report(self):
        h = self._show("D","report")
        p = self._read(h,"report",stable=("logs",))
        self.w.accept(p)
        q = p
        observed = {p.page:p.data}
        for target in ("logs", "loot", "battle"):
            if p.page==target or target not in q.buttons:
                continue
            self._click(q,target)
            q = self._read(h,"report",test=lambda x:x.page==target,stable=("logs","equipment_counts"))
            self.w.accept(q)
            observed[q.page] = q.data
        if q.page!=p.page and p.page in q.buttons:
            self._click(q,p.page)
        checked = [label for page,key,label in (("logs","logs","日志"),("loot","equipment_counts","战利品"),
                                                ("battle","combat","战斗统计")) if observed.get(page,{}).get(key)]
        self.w.emit("战报核验","已读到"+"、".join(checked) if checked else "本轮无可核实的记录")

    def eggs(self):
        # One egg, its receipt and the associated registration are one transaction.
        frame = self.dev.frame()
        from .throne_panels import pet_icon
        point = pet_icon(frame)
        if not point or self.dev.refresh():
            raise Blocked("未确认育蛋入口")
        def entry_visible(image):
            if pet_icon(image) != point:
                return False
            panels = self.dev.refresh()
            if not panels:
                return True
            # Hovering the pet icon creates a separate, non-activating
            # Engine tooltip immediately below it. It never receives input.
            if len(panels) != 1 or USER.GetForegroundWindow() != self.root:
                return False
            popup, = panels.values()
            x, y = (i + n for i,n in zip(self.dev.root.origin, point))
            left, top = popup.origin
            return (popup.pid == self.dev.pid and popup.size == (414,240)
                    and left < x < left+414 and 10 <= top-y <= 20)
        self.dev.click(self.root,point,entry_visible)
        h = self._new("pets")
        p = self._read(h,"pets")
        if p.page == "result":
            self.created.clear()
            raise Blocked("育蛋棚已有其他破壳结果，保留现场")
        if p.page!="nursery" and "nursery" in p.buttons:
            self._click(p,"nursery")
        p = self._nursery(h)
        nests = p.data["nests"]
        if "可破壳" in nests:
            index = nests.index("可破壳")
            self._click(p,"hatch"+str(index),fields=("nests","waiting"),
                        intent=("破壳",str(index+1),dict(nests=nests,waiting=p.data["waiting"]),0))
            result = self._read(h,"pets",until=time.monotonic()+20,
                                test=lambda x:x.page=="result" and "register" in x.buttons,
                                stable=("pet","quality","new"))
            self._click(result,"register",fields=("pet","quality","new"))
            end = self._nursery(h,lambda data:data["nests"][index]=="空窝")
            row = self.w.ledger.confirm_registration(self.receipt, end.data)
            if not row or row["outcome"] != "confirmed":
                raise Blocked("尚未确认指定蛋窝清空")
            self.receipt = None
            self.w.emit(row["operation"],row["detail"],operation_id=row["id"])
            p = end
        if "refill" in p.buttons:
            before = p.data
            empty = before["nests"].count("空窝")
            count = min(empty,before["waiting"])
            self._click(p,"refill",fields=("waiting","nests"),
                        intent=("补窝","育蛋棚",dict(nests=before["nests"],waiting=before["waiting"]),0))
            p = self._nursery(h,lambda data:_refilled(before,data))
            if not _refilled(before,p.data):
                raise Blocked("补窝后库存和计时未能匹配")
            self._confirm(p.data,f"已补入 {count} 枚蛋")
        if "可破壳" in p.data["nests"]:
            self.w._due["育蛋"] = time.time()+8
        elif p.data["timers"]:
            self.w._due["育蛋"] = time.time()+max(8,min(p.data["timers"])+2)
        self.w._details(checked_育蛋={"session":self.w.session,"next":self.w._due["育蛋"]})

    def _nursery(self,h,expected=None):
        p = self._read(h,"pets",test=lambda x:(
                       x.page=="nursery" and "待核" not in x.data["nests"]
                       and (expected is None or expected(x.data))),
                       stable=("waiting","nests"))
        self.w.accept(p)
        return p

    def heroes(self):
        h = self._show("H","heroes")
        p = self._read(h,"heroes",stable=("hero","roster","roster_above","skills"))
        self.w.accept(p)
        if p.page!="skills":
            raise Blocked("英雄页不是技能页，保持当前选择")
        initial = p.data["hero"]
        # Engine may move only one row per wheel event. A second event
        # requires positive visual progress, never a blind retry.
        while p.data.get("roster_above") in (1,2,3,4):
            above = p.data["roster_above"]
            self.dev.scroll_heroes_up(h,self.w.panels)
            p = self._read(h,"heroes",test=lambda q:q.page=="skills" and
                           q.data.get("hero")==initial and
                           (0<q.data.get("roster_above",0)<above or
                            (not q.data.get("roster_above") and len(q.data.get("roster",[]))==4)),
                           stable=("hero","roster","roster_above","skills"))
            if p.data.get("roster_above",0)>=above:
                raise Blocked("滚动后未确认名单向上移动，停止本轮操作")
            self.w.accept(p)
        # Include the original selection in the rotation. Otherwise restoring
        # that tab at the end of every visit permanently skips one active hero.
        roster = p.data.get("roster",[])
        if len(roster)!=4 or len(set(roster))!=4:
            raise Blocked("未核实顶部四名上阵英雄，保持当前选择")
        candidates = [name for name in roster if "hero/"+name in p.buttons]
        selected = None
        if initial in candidates and len(candidates)>1:
            index = self.w._detail.get("next_hero_index", 0) % len(candidates)
            if candidates[index]!=initial:
                selected = candidates[index]
                self._click(p,"hero/"+selected,fields=("hero","roster"))
                p = self._read(h,"heroes",test=lambda q:q.data.get("hero")==selected
                               and q.data.get("roster")==roster,stable=("hero","roster","skills"))
                self.w.accept(p)
            self.w._details(next_hero_index=(index+1)%len(candidates))
        self._upgrade(p,h)
        if selected and "hero/"+initial in p.buttons and self.receipt is None:
            self._click(p,"hero/"+initial,fields=("hero","roster"))

    def _upgrade(self,p,h):
        if not self.w.skill_enabled():
            return
        cfg = self.w.cfg
        allowed = cfg["throne_skill_allow"]
        hero = p.data['hero']
        keys = [k for k in allowed if k in p.data["skills"] and "skill/"+k in p.buttons]
        if not keys:
            return
        key = keys[0]
        before = p.data["skills"][key]
        price, gold = before["price"], p.data.get("gold")
        if not price or price>cfg["throne_skill_once"] or gold is None or gold-price<cfg["throne_gold_floor"]:
            return
        self._click(p,"skill/"+key,fields=("hero","skills","gold"),
                    intent=("技能升级",key,dict(hero=hero,gold=gold,**before),price))
        # The upgrade animation briefly obscures the selected rank. Repeated
        # partial pages are not evidence that the paid operation failed.
        q = self._read(h,"heroes",test=lambda x:(
            x.data.get("hero")==hero and
            x.data.get("skills",{}).get(key,{}).get("level")==before["level"]+1 and
            x.data.get("gold") is not None),stable=("skills","gold"))
        other = q.data.get("skills",{}).get(key,{})
        if other.get("level")!=before["level"]+1 or q.data.get("gold")!=gold-price:
            raise Blocked("技能级别或金币变化待核，停止后续消费")
        self._confirm(dict(level=other["level"],gold=q.data["gold"],actual_cost=price),
                      f"{key} 已升至 {other['level']} 级，消耗 {price} 金币")
        self.w.accept(q)

    def collect(self):
        # Never infer a missed collection from a follower count alone.
        w = self.w
        if not w.can_collect():
            return
        h = self._show("I","items")
        p = self._read(h,"items",stable=("bag_used","capacity","carried"))
        carried = p.data.get("carried")
        if not carried or "collect" not in p.buttons or "bag_used" not in p.data:
            return
        if (not w.can_collect() or w.state.get("follower")!=carried or
                p.data["capacity"]-p.data["bag_used"]<carried or
                any(time.time()-_age(w,k)>60 for k in ("protect_trade","auto_collect","each_stage",
                                                       "protected_count","collected_total"))):
            return
        seen = w.vision.read(self.dev.frame())
        if not seen or seen.follower != carried:
            return
        self._click(p,"collect",fields=("bag_used","capacity","carried"),
                    intent=("补收","跟班",dict(bag_used=p.data["bag_used"],carried=carried,
                                               total=w._detail["collected_total"]),0))
        q = self._read(h,"items",test=lambda x:x.data.get("bag_used")==p.data["bag_used"]+carried,
                       stable=("bag_used","capacity"))
        seen = w.vision.read(self.dev.frame())
        if not seen or seen.follower!=0 or "butler" not in q.buttons:
            raise Blocked("补收后跟班数量待核")
        self._click(q,"butler")
        b = self._new("butler")
        m = self._read(b,"butler")
        if m.page=="settings":
            self._click(m,"history")
        log = self._read(b,"butler",test=lambda x:x.page=="history",stable=("collected_total",))
        if log.data.get("collected_total")!=w._detail["collected_total"]+carried:
            raise Blocked("管家收取日志与跟班、背包变化不一致")
        self._confirm(dict(bag_used=q.data["bag_used"],carried=0,total=log.data["collected_total"]),
                      f"已核实补收 {carried} 件")
        w.accept(q)
        w.accept(log)


def _age(worker,key):
    from .throne_worker import _instant
    return _instant(worker._times.get(key))
