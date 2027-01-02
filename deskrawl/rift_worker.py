"""Foreground work for Deskrawl and independent visual settlement observation."""

import json
import time
import uuid
from pathlib import Path

from . import daily_chests, rift_vision as rv
from . import combat_recovery as recovery
from . import vision as vis
from .device import DATA, Blocked, save
from .farm import TARGET, Farm, action_guard, game_only, pause, write_atomic
from .ledger import Ledger
from .runreader import RunReader
from .town import Town, channel, roof

LABEL = {"rift50": rv.RIFT, "gray4": TARGET}


class SessionFarm(Farm):
    def __init__(self, owner, mode):
        self.owner = owner
        self.mode = mode
        super().__init__(owner.dev, owner.db, statefile=owner.folder / (mode + ".json"))
        self.session.update(mode=mode, map=LABEL[mode])
        self.stash = SessionTown(self)
        self.due = False

    def status(self, phase, detail=""):
        self.owner.state.update(phase=phase, detail=detail)
        self.phase = phase

    def pick_due(self):
        return self.due

    def battlefield(self, im):
        if self.mode == "rift50":
            return rv.hud(im) and not rv.win(im)
        return not rv.hud(im) and vis.lava(im)

    def check_map(self):
        im = self.frame()
        if self.mode == "gray4":
            if rv.hud(im):
                raise Blocked("发现裂隙层级标记，等待灰 4 进图确认")
            return super().check_map()
        if not self.battlefield(im) or vis.overlay(im):
            raise Blocked("等待 T50 战斗画面")
        self.trusted = True
        self.last_confirmed = time.monotonic()

    def read_bag(self, frame):
        observed, grid = rv.stable_bag(frame, self.frame, self.reader, pause, self.battlefield)
        if grid is not None or self.mode != "gray4" or self.session.get("stage") != "farm":
            return observed, grid
        # A tooltip can stay over several rows when another window gains
        # focus. Do not recycle any samples or repeat a pending input.
        if any(self.session.get(k) for k in ("pickup_intent", "pending_item",
                "pending_deposit", "field_burst", "chest_check", "navigation_intent")):
            return observed, None
        def clear_view(im):
            return (self.battlefield(im) and vis.role(im) and vis.repeat(im)
                    and not vis.overlay(im))
        if not clear_view(observed) or not clear_view(self.frame()):
            return observed, None
        from . import merchant
        fresh = merchant.park(self)
        if not clear_view(fresh):
            return fresh, None
        return rv.stable_bag(fresh, self.frame, self.reader, pause, self.battlefield)

    def before_pickup(self, frame, grid, count):
        stage = self.session
        label = "pickup-" + uuid.uuid4().hex
        self.evidence_frame(label + "-before", frame)
        stage["pickup_intent"] = {"label": label, "before": count}
        self.persist()

    def after_pickup_key(self):
        sent = time.time()
        self.owner.state["pickup_sent_at"] = sent
        self.session["pickup_sent_at"] = sent
        self.persist()

    def pickup(self, frame, before, count):
        super().pickup(frame, before, count)
        intent = self.session.get("pickup_intent")
        if not intent:
            return
        after = self.frame()
        if not (self.evidence/(intent["label"]+"-after.png")).exists():
            self.evidence_frame(intent["label"] + "-after", after)
        grid = vis.bag(after)
        if (
            grid is None
            or grid.count is None
            or vis.counter(after, self.reader) != grid.count
        ):
            self.status("拾取结果待核", "已发送一次空格，等待下一次定时复查")
        elif grid.count == count and not intent.get("batch_key"):
            self.owner.emit(
                "拾取检查",
                "已发送空格，背包占格无变化",
                before=count,
                after=count,
                mode=self.mode,
            )
        self.session.pop("pickup_intent", None)
        self.persist()

    def add_batch(self, old, used, items, img, slots, prior=None, *, shifted=False, accounted=False):
        key=super().add_batch(old,used,items,img,slots,prior,shifted=shifted,accounted=accounted)
        if not key:
            return
        if shifted:
            known=self.session.setdefault("right_sources",[])
            for slot in slots:
                origin=self.session.get("new_slots",{}).get(str(slot))
                if origin and origin not in known:
                    known.append(origin)
            self.persist()
        self.owner.emit(
            "进包",
            "、".join(i.get("name", "待核")+(f" ×{i['count']}" if (i.get('count') or 0)>1 else "")
                     for i in items) or "名称待核",
            mode=self.mode,before=old,after=used,trip=self.session["id"],batch_key=key)
        return key


class SessionTown(Town):
    def leave_full_bag(self, frame, info):
        s=self.s
        if (not s.get("returned") or not s.get("stash_reviewed")
                or s.get("pending_item") or s.get("pending_deposit")
                or s.get("pickup_intent") or s.get("navigation_intent")):
            return self.hold("尚有未核实的操作，不能离开仓库")
        s["bag_blocked"]=True
        self.app.persist()
        self.app.owner.emit("提醒","背包仍满，未找到可安全处理的物品。返回灰 4 继续原生战斗，暂缓收存。",
                            mode=self.app.mode)
        self.close_bank(frame,info)

    def native_gray(self):
        f=self.app
        f.passive=True
        self.advance("native",bag_blocked=True)
        f.owner.state.update(passive=True,hold=False,mode="gray4",level=LABEL["gray4"],
                             phase="灰 4 · 原生战斗",detail="背包已满，暂缓收存。腾出空间后可点继续。")
        f.owner.emit("提醒","背包已满且没有能确认的处理对象，保留灰 4 原生重复战斗。",mode="gray4")

    def finish_arrival(self, frame):
        if self.s.get("bag_blocked"):
            # The caller verified the gray map, title and battle. Do not
            # record an inventory transaction or claim the warehouse is full.
            return self.native_gray()
        super().finish_arrival(frame)

    def gray_full_verified(self, frame):
        f=self.app
        frame=f.owner._dismiss_inventory(frame)
        # The right bag has already been counted twice. A transition or HUD
        # flash after closing C can hide the battlefield for a few frames.
        # Only reobserve it here. Reopening I alone loses the repeat witness.
        for attempt in range(7):
            if (f.battlefield(frame) and not vis.overlay(frame)
                    and not vis.role(frame) and not vis.combat_log(frame)):
                break
            if attempt<6:
                pause(.22)
                frame=f.frame()
        else:
            return self.wait_state("等待灰 4 满包后的战斗界面")
        if not f.trusted:
            f.check_map()
        if not self.s.get("new_slots"):
            return self.native_gray()
        self.advance("return",returns=0,last_return=0)

    def do_full(self,frame):
        from . import merchant, right_bag
        if self.app.mode != "gray4":
            return super().do_full(frame)
        if merchant.shifted_bag(frame):
            if not right_bag.visible(frame):
                return self.wait_state("等待灰 4 右侧背包和重复关卡")
            _,_,g=right_bag.stable_after_hover(self.app)
            if g.count!=60 or self.app.last_count!=60:
                return self.wait_state("右侧背包尚未核实满包")
            self.dev.key("I")
            pause(.45)
            return self.gray_full_verified(self.app.frame())
        if self.app.last_count==60 and not self.s.get("new_slots"):
            return self.gray_full_verified(frame)
        super().do_full(frame)

    def do_sell(self,frame):
        from .chest_job import start_daily
        if self.s.get("pending_item") or self.s.get("pending_deposit"):
            raise Blocked("先核实原有交易，不重复出售")
        start_daily(self.app.owner)

    def do_recheck(self, frame):
        # In v2 all pickups use the per-game timer. The legacy town loop
        # pressed Space several more times, immediately refilling small gaps.
        from .town import storage
        if storage(frame):
            self.dev.key("ESC")
            pause(.8)
            return
        if vis.role(frame) and not vis.overlay(frame):
            self.dev.key("I")
            pause(.5)
            return
        if not roof(frame):
            return self.wait_state("等待仓库面板关闭与城镇画面")
        s=self.s
        if s.get("repack_start") is not None:
            before=s.pop("repack_start")
            if (not s.get("stash_reviewed") or s.get("no_space")
                    or not isinstance(self.app.last_count,int) or self.app.last_count>=before
                    or len(s.get("receipts",[]))<=s.get("repack_receipts",0)):
                return self.hold("旅行受阻，未核实腾出背包格，未再次按空格")
            s.pop("ground_checked",None)
            s.pop("repack_map_closed",None)
            s.pop("bag_blocked",None)
            self.advance("ground",gate_recheck={"kind":"灰4旅行","closed":True})
            return
        self.advance("map")

    def _resume_unopened_storage(self, frame):
        """Reacquire a verified, never submitted storage plan once before grey fallback."""
        from . import stash
        from .stash_policy import stash_category
        from .mapnav import analyze
        s=self.s
        if (not s.get("returned") or not s.get("route_only") or not s.get("bag_blocked")
                or s.get("storage_rechecked") or not s.get("merchant_checked") or self.app.last_count!=60
                or s.get("recovery_from") not in ("town","map") or not s.get("stash_plan")
                or any(s.get(k) for k in ("navigation_intent","pending_item","pending_deposit",
                    "pickup_intent","no_space","receipts","stash_reviewed","stash_pages","gate_recheck"))
                or not all(isinstance(k,str) and k.isdecimal() and stash.planned(s,int(k),stash_category)
                           for k in s["stash_plan"])):
            return False
        if not recovery.clear_town(frame):
            state=analyze(frame)
            if s.get("storage_map_closed") or not (state["map"] and state["inferno"] and not state["gray4"]
                    and not state["go"] and state["node"] and not rv.hud(frame)):
                return False
            s["storage_map_closed"]=True
            self.app.persist()
            self.dev.key("M")
            pause(.78)
            frame=self.app.frame()
        if not recovery.clear_town(frame):
            return False
        pause(.36)
        fresh=self.app.frame()
        if not recovery.clear_town(fresh) or roof(frame)!=roof(fresh):
            return False
        s.pop("bag_blocked",None)
        s.pop("route_only",None)
        s.pop("recovery_reason",None)
        self.advance("town",storage_rechecked=True)
        self.app.owner.emit("恢复整理","已核实未提交的存仓计划，重新定位储物箱，完成后返回灰 4",mode=self.app.mode)
        return True

    def _resume_market_arrival(self, frame):
        """A failed grocer hover predates the merchant click and all sales."""
        from .town import market_vault
        from .chest_job import STAGE
        s=self.s
        j=s.get("chest_job") or {}
        if (not j.get("daily") or j.get("active") or j.get("step")!="bulk"
                or j.get("detail")!="未确认杂货商人悬停名称" or j.get("drops")!=s.get("new_slots")
                or not s.get("new_slots") or self.app.last_count!=60 or s.get("used")!=60
                or not s.get("bag_blocked") or not s.get("returned") or not s.get("route_only")
                or s.get("mode")!="gray4" or self.app.owner.target!="gray4"
                or any(j.get(k) for k in ("intent","sold","salvaged","opened","stored","taken","offers","reviewed"))
                or any(s.get(k) for k in ("market_resumed","pending_item","pending_deposit","navigation_intent",
                                           "pickup_intent","sold","bulk_checked","gate_recheck","receipts",
                                           "merchant_checked","stash_reviewed","chest_check","stash_plan"))
                or not recovery.clear_town(frame) or not market_vault(frame)):
            return False
        pause(.35)
        fresh=self.app.frame()
        if not recovery.clear_town(fresh) or market_vault(fresh)!=market_vault(frame):
            return False
        for key in ("bag_blocked","route_only","recovery_reason"):
            s.pop(key,None)
        j.update(active=True,phase="确认杂货商人",detail="仅恢复尚未进入商店的原趟整理")
        self.advance(STAGE,market_resumed=True)
        self.app.owner.emit("恢复整理","无雪集市与未提交记录一致，复核杂货商姓名",mode="gray4")
        return True

    def do_map(self, frame):
        owner = self.app.owner
        if self._resume_market_arrival(frame):
            return
        if self._resume_unopened_storage(frame):
            return
        if self.s.get("bag_blocked"):
            owner.fallback("背包无可安全处理的物品，返回灰 4 继续原生战斗")
        elif self.s.get("no_space"):
            owner.fallback("8 页仓库均满，交还灰 4 原生战斗")
        if owner.target == "gray4":
            return super().do_map(frame)
        if self.s.get("gate_recheck"):
            self.advance("ground" if not self.s.get("ground_checked") else "portal_ready")
            return
        if vis.overlay(frame):
            from .mapnav import analyze
            if analyze(frame)["map"] and not self.s.get("gate_closed_map"):
                self.s["gate_closed_map"]=True
                self.app.persist()
                self.dev.key("M")
                pause(.5)
                return
        self.s.pop("gate_balance", None)
        for key in ("gate_closed_map", "gate_inventory_requested", "scrolls", "last_bounds", "stationary"):
            self.s.pop(key, None)
        self.app.status("重返裂隙 50", "核实城镇入口和剩余头骨")
        self.advance("rift_gate")

    def _selected_gray_map(self,frame):
        from .mapnav import analyze
        info=analyze(frame)
        return bool(self.s.get("returned") and self.app.owner.target=="gray4"
                    and not rv.hud(frame) and info["map"] and info["inferno"] and info["gray4"])

    def do_enter(self, frame):
        if not self._retry_unsubmitted_cards(frame):
            return super().do_enter(frame)

    def _retry_unsubmitted_cards(self, frame):
        """Only re-read positively attributed, pre-click skips after a failed trip."""
        from .stash_policy import stash_category
        s=self.s
        before_travel = s.get("stage") == "enter"
        if (s.get("verified_card_review") or not s.get("merchant_checked")
                or not s.get("stash_skipped") or self.app.last_count!=s.get("used")
                or (not before_travel and (s.get("stage")!="arrival" or s.get("card_review_retried")
                    or time.time()-s.get("stage_at",time.time())<20))
                or any(s.get(k) for k in ("pending_item","pending_deposit","navigation_intent",
                    "pickup_intent","ground_checked","gate_recheck","no_space","stash_plan"))
                or not s.get("returned") or self.app.owner.target!="gray4"):
            return False
        if not self._selected_gray_map(frame):
            if before_travel:
                return False
            # Restoring the pointer can reveal a material tooltip over the
            # title. Move to a verified map heading without clicking.
            from .mapnav import analyze
            info=analyze(frame)
            if not info["map"] or not info["inferno"] or rv.hud(frame):
                return False
            self.dev.hover((960,380))
            pause(.35)
            if not self._selected_gray_map(self.app.frame()):return False
        done={r.get("source_slot")for r in s.get("receipts",[])}
        plan={}
        for item in s["stash_skipped"]:
            slot=item.get("slot")
            if (type(slot) is not int or not 1<=slot<=60 or slot in done
                    or item.get("reason")!="仓库中的品级、锁定或存入动作未能独立确认"
                    or not item.get("source_key")
                    or s.get("new_slots",{}).get(str(slot-1))!=item["source_key"]
                    or not stash_category(item.get("name"),item.get("quality"))):
                continue
            plan[str(slot-1)]={k:item[k] for k in ("name","quality","source_key")}
        if before_travel:
            # Review only if the saved pre-click evidence now independently
            # agrees. run_bank still validates origin and three fresh frames.
            import cv2
            import numpy as np
            from .stash import _stash_card
            from .town import highlighted_page
            for key in list(plan):
                src=self.app.evidence/f"stash-unverified-{int(key)+1}.png"
                image=cv2.imdecode(np.fromfile(src,np.uint8),1) if src.is_file() and src.stat().st_size else None
                page=highlighted_page(image) if image is not None and image.shape[:2]==vis.SHAPE else None
                if not page or not _stash_card(image,int(key),plan[key],self.app.reader,page):
                    del plan[key]
        if not plan or not self._selected_gray_map(self.app.frame()):return False
        if before_travel:
            s["verified_card_review"]=True
        s["card_review_retried"]=True
        self.app.persist()
        self.dev.key("M")
        pause(.8)
        first=self.app.frame()
        pause(.3)
        second=self.app.frame()
        if not recovery.clear_town(first) or not recovery.clear_town(second) or roof(first)!=roof(second):
            return self.wait_state("旅行受阻，未确认回到储物箱旁")
        s.pop("stash_reviewed",None)
        s.pop("stash_pages",None)
        self.advance("town",stash_plan=plan)
        self.app.owner.emit("恢复整理","只复核未发出存仓操作的白名单原格",mode=self.app.mode)
        return True

    def travel_interrupted(self,frame):
        if (not rv.hud(frame) and rv.travel_warning(frame)
                and self.app.owner.target == "gray4" and self.s.get("returned")
                and (roof(frame) or self._selected_gray_map(frame))):
            self.app.evidence_frame("gray-travel-warning",frame)
            s=self.s
            # A new trip warning and a verified post-pickup deposit together
            # authorise one more pickup. A warning alone never re-arms Space.
            prior=s.get("ground_receipts")
            if (s.get("ground_checked") and type(prior) is int
                    and not s.get("no_space") and not s.get("gate_recheck")
                    and not any(s.get(k) for k in ("pickup_intent","pending_item","pending_deposit","navigation_intent"))
                    and type(self.app.last_count) is int and self.app.last_count<60
                    and any(r.get("freed")==1 and r.get("destination")
                            and r.get("after",{}).get("bag")==self.app.last_count
                            for r in s.get("receipts",[])[prior:])):
                s.pop("ground_checked")
                s.pop("ground_receipts")
            if s.get("ground_checked") or s.get("no_space"):
                # Persist the stop first. A map left open covers TBH's bag.
                # Never submit travel or pickup again to clear an obstruction.
                self.hold("仍有地面物品，已停止旅行，不重复拾取")
                if (not any(self.s.get(k) for k in ("pending_item","pending_deposit",
                        "pickup_intent","navigation_intent","gate_recheck"))
                        and self._selected_gray_map(frame) and self._selected_gray_map(self.app.frame())):
                    self.dev.key("M")
                return True
            self.s["gate_recheck"]={"kind":"灰4旅行"}
            self.advance("ground")
            return True
        return False

    def do_arrival(self, frame):
        if self.travel_interrupted(frame):
            return
        if self._retry_unsubmitted_cards(frame):
            return
        if rv.hud(frame):
            return self.wait_state("等待进入灰 4")
        original = self.app.mode
        self.app.mode = "gray4"
        try:
            if self.s.get("route_only"):
                if not vis.lava(frame):
                    return self.wait_state("等待灰 4 战场")
                self.app.check_map()
                current=self.app.frame()
                if not vis.lava(current) or rv.hud(current) or vis.overlay(current):
                    return self.wait_state("等待灰 4 战斗画面")
                self.app.evidence_frame("gray-arrival",current)
                owner=self.app.owner
                recovering=self.s.get("recovery_reason")
                owner.arrived("gray4")
                if recovering and not owner.state.get("hold"):
                    owner.emit("恢复成功","已核实炼狱灰 4 地图头像和战斗画面",mode="gray4")
            else:
                super().do_arrival(frame)
                if self.s.get("stage") in ("farm", "native"):
                    self.app.owner.arrived("gray4")
        finally:
            self.app.mode = original


class DeskWorker:
    def __init__(self, dev, emit, *, folder=None, ledger_dir=None):
        self.dev = dev
        self.emit = emit
        self.folder = Path(folder or DATA / "v2" / "deskrawl")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.route_file = self.folder / "route.json"
        self.route = (
            json.loads(self.route_file.read_text(encoding="utf8"))
            if self.route_file.exists()
            else {}
        )
        prior = self.route.pop("await_skull_receipt", None)
        if type(prior) is int:
            self.route.setdefault("skull_balance", {"balance": prior, "clears": 0})
        self.configured = self.route.get("configured")
        self.target = self.route.get("target")
        self.db = Ledger(ledger_dir or DATA)
        self.db.strict_trip = True
        self.farm = None
        self.skull_sample = None
        self.state = {
            "phase": "等待目标画面",
            "capacity": 60,
            "mode": self.target,
            "failures": self.route.get("failures", 0),
        }
        self.clock = None
        self.clock_checked_at = 0.0
        self.clock_at = self.new_round = self.last_obs = self.last_gray_log = (
            self.loss_checked
        ) = 0.0
        self.loss_seen_at = 0.0
        self.in_win = False
        self.last_observed = None
        self.town_since=None
        self.stranded=False
        self.recheck_at=0

    def close(self):
        self.db.close()

    def _save(self):
        self.route.update(configured=self.configured, target=self.target)
        write_atomic(self.route_file, self.route)

    def _open(self, mode):
        self.farm = SessionFarm(self, mode)
        self.skull_sample = None
        if mode == "gray4":
            self.route.pop("skull_balance", None)
        self.gray_log_pending = mode == "gray4"
        self.log_reader = RunReader(self.farm.reader, rift=True)
        self.log_at = 0.0
        self.route["session_mode"] = mode
        self.db.map_name = LABEL[mode]
        self.state.update(
            mode=mode,
            bag_used=self.farm.last_count,
            pickup_sent_at=self.farm.session.get("pickup_sent_at"),
        )
        self._save()

    def resume(self):
        if self.farm is None and self.route.get("session_mode"):
            self._open(self.route["session_mode"])
        if not self.farm:
            return
        s = self.farm.session
        if any(s.get(k) for k in ("pending_item", "pending_deposit")):
            valid_deposit = (s.get("pending_deposit") or {}).get("label")
            valid_item = (s.get("pending_item") or {}).get("operation") in (
                "出售",
                "开箱",
                "一键出售",
            )
            if s["stage"] == "hold" and (valid_deposit or valid_item):
                self.farm.stash.advance("reconcile")
                self.state.update(hold=False)
            return
        if s["stage"] == "native":
            # Explicit resume after making space starts a new provenance baseline.
            f = self.farm
            write_atomic(self.folder / ("warehouse-full-" + s["id"] + ".json"), s)
            f.session = {
                "id": uuid.uuid4().hex,
                "start": time.time(),
                "stage": "farm",
                "mode": f.mode,
                "map": LABEL[f.mode],
            }
            f.last_count = f.last_grid = f.last_frame = None
            f.passive = False
            f.trusted = False
            f.evidence = f.evidence.parent / f.session["id"]
            f.evidence.mkdir(parents=True, exist_ok=True)
            f.persist()
            self.state.update(
                phase="等待重读背包", hold=False, passive=False, bag_used=None
            )
            self.emit("恢复", "已从仓满原生续战恢复，将重新核验背包", mode=f.mode)
            return
        if s["stage"] != "hold":
            return
        if (s.get("previous")=="arrival" and s.get("ground_checked") and
                s.get("hold_reason")=="仍有地面物品，已停止旅行，不重复拾取"
                and self.target=="gray4" and self.can_rejoin_gray()):
            self.farm.stash.advance("unload_ground")
            self.state.update(hold=False)
            return
        intent = s.get("navigation_intent")
        if intent:
            frame = self.dev.frame()
            if (
                intent["kind"] in ("结算回城", "回城", "town")
                and roof(frame)
                and not rv.hud(frame)
            ):
                s.pop("navigation_intent", None)
                self.farm.stash.advance(
                    "map" if s.get("route_only") else "sell", returned=True
                )
            elif (
                intent["kind"] in ("进入50", "穿过传送门")
                and rv.hud(frame)
                and not rv.win(frame)
                or intent["kind"] in ("进入50", "穿过传送门")
                and (roof(frame) or vis.role(frame)) and rv.active_portal(frame)
                or intent["kind"] in ("打开裂隙", "选层菜单")
                and rv.entry(frame)
                or intent["kind"] == "打开裂隙"
                and rv.memorial_menu(frame)
            ):
                self.farm.stash.advance("rift_gate")
            else:
                return
            self.state.update(hold=False)
            return
        self.route["failures"] = 0
        self._save()
        if s.pop("pickup_intent", None):
            self.emit(
                "拾取待核", "经人工复核恢复，保留上次现场图片", mode=self.farm.mode
            )
        self.farm.stash.advance(s.pop("previous", "farm"))
        self.state.update(hold=False)

    def fallback(self, why):
        if self.target != "gray4":
            self.target = "gray4"
            self._save()
            self.emit("切图", why, mode="gray4")
        self.state["detail"] = why

    def _fresh_baseline(self, f, prefix):
        """Keep the old evidence, but never reuse slot identities across trips."""
        s=f.session
        if any(s.get(key) for key in ("pending_item","pending_deposit","pickup_intent","navigation_intent")):
            raise Blocked("尚有未核实的操作，不能重建背包基线")
        write_atomic(self.folder/(prefix+s["id"]+".json"),s)
        original=s.get("mode",f.mode)
        f.session={"id":uuid.uuid4().hex,"start":time.time(),"stage":"farm",
                   "mode":original,"map":LABEL[original]}
        f.last_count=f.last_frame=f.last_grid=None
        f.trusted=f.passive=False
        f.evidence=f.evidence.parent/f.session["id"]
        f.evidence.mkdir(parents=True,exist_ok=True)
        f.persist()

    def arrived(self, mode):
        previous = self.farm
        bag_blocked = bool(previous.session.get("bag_blocked"))
        passive = bool(previous.session.get("no_space") or previous.passive or bag_blocked)
        if previous.session.get("route_only"):
            for key in ("route_only","gate_balance","returned","recovery_reason","recovery_from",
                        "recovery_attempts","recovery_closed","interrupted_navigation","previous_gate",
                        "ground_checked","closed_memorial","approached_gate","checked_dialog","scrolls",
                        "pans","hold_reason","previous"):
                previous.session.pop(key,None)
            previous.stash.advance("farm")
        if self.route["session_mode"] != mode:
            if passive and previous.session.get("stage")=="native":
                self._fresh_baseline(previous,"native-transfer-")
            self._open(mode)
            if self.farm.session["stage"] != "farm":
                self._hold("切换目标已有未完成事务，请核实")
                return
            self._fresh_baseline(self.farm,"previous-"+mode+"-")
        f = self.farm
        f.session.update(mode=mode, map=LABEL[mode])
        if passive:
            f.session["stage"] = "native"
            if bag_blocked:
                f.session["bag_blocked"]=True
                f.last_count=60
            f.passive = True
        f.persist()
        self.stranded=False
        self.town_since=None
        self.state.update(mode=mode, level=LABEL[mode], passive=passive,bag_used=f.last_count)
        if mode=="gray4":
            self.gray_log_pending=True
            self.state.update(phase="灰 4 · 战斗",detail="等待定时拾取",wave=None,seconds_left=None)
            f.trusted=True
            f.last_confirmed=time.monotonic()

    def _hold(self, why):
        s = self.farm.session
        self.farm.stash.advance("hold", previous=s["stage"], hold_reason=why)
        self.state.update(phase="需核实", detail=why, hold=True)
        snapshot = self.last_observed
        if snapshot is not None and game_only(snapshot):
            save(
                self.farm.evidence / ("hold-" + str(int(time.time())) + ".png"),
                snapshot,
            )
        self.emit("暂停", why, mode=self.farm.mode)

    def _record_skull_balance(self, balance):
        """Record the net difference of verified balances during observed clears."""
        self.state["skulls"] = balance
        prior = self.route.get("skull_balance")
        if prior and balance == prior["balance"]:
            return
        self.route["skull_balance"] = {"balance": balance, "clears": 0}
        self.route.pop("skull_gap",None)
        self._save()
        if prior and balance < prior["balance"] and prior["clears"]:
            net_decrease = prior["balance"] - balance
            if net_decrease == 3 * (prior["clears"] + 1) and self.farm.session.get("stage")=="farm":
                from .rift_receipt import missed_clear, record_gap
                runs = self.db.recent_settlements(prior["clears"] + 1)
                gap = missed_clear(runs,prior["clears"],net_decrease)
                if record_gap(self,runs,gap):
                    prior["clears"]+=1
                elif (gap is None and len(runs)==prior["clears"]+1 and self.farm.session.get("id")
                      and runs[-1][0]=="rift-"+self.route.get("win_key","")):
                    self.route["skull_gap"]=dict(observed=prior["clears"],decrease=net_decrease,
                                                 boundary=runs[-1][0],trip=self.farm.session["id"])
                    self._save()
            self.emit(
                "头骨余额",
                f"炼狱头骨净减 {net_decrease} 个，期间核实通关 {prior['clears']} 次",
                mode="rift50",
                before=prior["balance"],
                after=balance,
                net_decrease=net_decrease,
                observed_clears=prior["clears"],
            )

    def _record_clear(self, frame):
        rec = rv.settlement(self.farm.reader, frame)
        if not rec:
            return
        now, wall = time.monotonic(), time.time()
        count = rec["cumulative"]
        total = rec.get("total_seconds")
        occluded_total = rec.pop("occluded_total", None)
        if total is not None and (total <= 0 or count is not None and total > count * rv.RUN_LIMIT):
            total = None

        rec["duration_source"] = "单次耗时" if rec["duration"] is not None else None
        log_at, log_duration = getattr(self, "log_receipt", (-100, None))
        if rec["duration"] is None:
            if log_duration is not None and 0 < log_duration <= rv.RUN_LIMIT and 0 <= now - log_at < 3:
                rec.update(duration=log_duration, duration_source="本局新增战斗日志")
            elif count == 1 and total is not None:
                rec.update(duration=total, duration_source="首局结算总耗时")

        old_count = self.route.get("last_count")
        old_total = self.route.get("last_total")
        candidate = total if total is not None else occluded_total
        if (
            type(count) is int
            and type(old_count) is int and old_count >= 1 and count == old_count + 1
            and type(candidate) is int
            and type(old_total) is int
            and 0 < old_total <= old_count * rv.RUN_LIMIT
            and self.clock is not None
            and 0 <= now - self.clock_at < 2
            and 0 < candidate - old_total <= rv.RUN_LIMIT
            and abs((candidate - old_total) - (rv.RUN_LIMIT - self.clock)) <= 3
            and abs((candidate - old_total) - (wall - self.route.get("win_wall", 0))) <= 6
        ):
            total = candidate
            if rec["duration"] is None:
                rec.update(duration=total - old_total,
                           duration_source="连续结算总耗时差，末波倒计时已核对")
        rec["total_seconds"] = total
        ident = f"{count}-{total}"
        if self.route.get("win_id") != ident or (
            count is None
            and total is None
            and wall - self.route.get("win_wall", 0) > 40
        ):
            self.route.update(
                win_id=ident,
                win_wall=wall,
                win_key=uuid.uuid4().hex,
                failures=0,
                last_count=count,
                last_total=total,
            )
            self.skull_sample = None
            if "skull_balance" in self.route:
                self.route["skull_balance"]["clears"] += 1
            self._save()
        key = "rift-" + self.route["win_key"]
        inserted = self.db.event("run", rec, key)
        if inserted:
            save(self.folder / (key + ".png"), frame[425:900, 580:1335])
            if self.route.get("skull_gap"):
                from .rift_receipt import check_boundary
                check_boundary(self)
            self.emit(
                "通关",
                rv.RIFT,
                mode="rift50",
                duration=rec["duration"],
                duration_source=rec["duration_source"],
                wave=10,
            )
        self.clear_at = now
        self.clear_key = key if inserted else None
        self.clear_duration = rec["duration"]
        self.state["failures"] = 0
        self.state["last_duration"] = rec["duration"]

    def can_rejoin_gray(self):
        if not self.farm:
            return False
        s=self.farm.session
        if any(s.get(k) for k in ("pending_item","pending_deposit","pickup_intent",
                                  "navigation_intent","gate_recheck")):
            return False
        return bool(s.get("returned") and (
            (s.get("stage")=="hold" and s.get("previous")=="bank" and
             s.get("hold_reason") in ("单件入库前目标发生变化","背包仍满，未发现可核实的入库目标或可用空间"))
            or (s.get("stage")=="hold" and s.get("previous")=="arrival"
                and s.get("ground_checked")
                and s.get("hold_reason")=="仍有地面物品，已停止旅行，不重复拾取")
            or s.get("stage") in ("bank","verify_manual")))

    def _verify_manual(self,frame):
        """Adopt a manually restarted run without inheriting the old bag."""
        from .mapnav import analyze
        f=self.farm
        s=f.session
        if self.target!="gray4" or not self.can_rejoin_gray():
            return self._hold("手动恢复时目标已变化或有未核实的交易")
        if not vis.lava(frame) or rv.hud(frame) or vis.overlay(frame) or roof(frame):
            raise Blocked("等待手动恢复的灰 4 战场")
        self.dev.key("M")
        pause(.75)
        view=f.frame()
        info=analyze(view)
        if not info["map"]:
            return self._hold("未确认手动恢复的地图，未重试输入")
        f.evidence_frame("manual-world-map",view)
        self.dev.key("M")
        pause(.72)
        current=f.frame()
        if not (info["inferno"] and info["hero4"] and vis.lava(current)
                and not rv.hud(current) and not vis.overlay(current)):
            return self._hold("手动恢复关卡并非已核实的炼狱灰 4，保持原生战斗")
        if f.mode!="gray4":
            path=self.folder/"gray4.json"
            if path.exists():
                dst=json.loads(path.read_text(encoding="utf8"))
                if dst.get("stage")!="farm" or any(dst.get(k) for k in (
                        "pending_item","pending_deposit","pickup_intent","navigation_intent")):
                    return self._hold("灰 4 有未核实的操作，不覆盖进度")
        old_id=s["id"]
        if s.get("verified_manual_store") and s.get("receipts"):
            if (s.get("chest_job") or {}).get("intent"):
                return self._hold("手动恢复时仍有未核实的存入")
            f.stash.finish_arrival(current)
            if f.session.get("stage")!="farm":
                return
        else:
            self._fresh_baseline(f,"manual-recovery-")
        self.arrived("gray4")
        self.farm.trusted=True
        self.farm.last_confirmed=time.monotonic()
        self.route["failures"]=0
        self._save()
        self.state.update(hold=False,passive=False,level=TARGET,phase="灰 4 · 战斗",
                          detail="已确认手动恢复的灰 4，重新核验背包",bag_used=None)
        self.emit("恢复","已核实炼狱灰 4，原仓库进度已归档，不重放旧操作",
                  mode="gray4",previous_trip=old_id)

    def recover_interruption(self,reason):
        return recovery.queue(self,reason)

    def observe(self, frame, mode):
        if mode not in LABEL or frame.shape[:2] != vis.SHAPE:
            return
        self.last_observed = frame
        in_rift = rv.hud(frame)
        if self.configured != mode:
            self.configured = self.target = mode
            self.route["failures"] = 0
            self._save()
        if self.farm is None:
            actual = "rift50" if in_rift else ("gray4" if vis.lava(frame) else mode)
            self._open(self.route.get("session_mode") or actual)
        f = self.farm
        s = f.session
        now = time.monotonic()
        if s["stage"]=="farm" and (s.get("chest_check") or s.get("field_burst")):
            daily_chests.pending(f)
        if s.get("chest_job"):
            from .chest_job import publish
            publish(self)
            if s["stage"]=="warehouse_chests":
                return
        if s["stage"] not in ("hold", "reconcile") and any(
            s.get(k) for k in ("pickup_intent", "pending_item", "pending_deposit")
        ):
            # On startup these records predate the new worker. During an active transaction
            # observe is serialized with act and therefore only sees a finished receipt.
            self._hold("上次物品操作的回执待核")
            return
        # The leftmost login camera is different from a mid-run trip to town.
        # Start a new inventory baseline only here, never during a transaction.
        if (s["stage"] == "farm" and self.target == mode == "rift50"
                and not in_rift and self.clock is None and not f.trusted
                and not s.get("navigation_intent") and not s.get("chest_check")
                and not s.get("field_burst") and not (s.get("chest_job") or {}).get("active")
                and rv.arrival_walk(frame)):
            if f.last_count is not None or s.get("new_slots") or s.get("baseline"):
                self._fresh_baseline(f, "login-")
                s = f.session
            f.stash.advance("route_return", route_only=True)
        if (mode==self.target=="gray4" and s["stage"] in ("hold","bank")
                and self.can_rejoin_gray() and vis.lava(frame) and not in_rift
                and not roof(frame) and not vis.overlay(frame)):
            f.stash.advance("verify_manual")
            self.state.update(phase="核实手动恢复的地图",detail="等待核对灰 4 地图头像",hold=False)
        if s["stage"]=="hold" and s.get("previous") in (
                "rift_gate","town","bank","sell","recheck","wait_town","return","portal_ready"):
            self.recover_interruption(s.get("hold_reason","城镇流程中断"))
        if (
            s["stage"] == "farm"
            and self.target == mode
            and in_rift
            and f.mode == "gray4"
            and mode == "rift50"
        ):
            self._open("rift50")
            f = self.farm
            s = f.session
        if self.target != f.mode and s["stage"] == "farm":
            s["route_only"] = not bool(s.get("new_slots"))
            f.stash.advance("wait_end" if f.mode == "rift50" else "route_return")
        self.state.update(
            mode=f.mode,
            bag_used=f.last_count,
            passive=f.passive or s["stage"] == "native",
            hold=s["stage"] == "hold",
            failures=self.route.get("failures", 0),
        )
        if s["stage"] == "hold":
            self.state.update(phase="已暂停", detail=s.get("hold_reason", "待复核"))
            return
        elif s["stage"] == "verify_manual":
            self.state.update(phase="等待核实手动恢复的地图",level="当前地图待核",
                              detail="电脑空闲后检查世界地图，保留原生战斗")
            return
        elif s["stage"] == "native":
            if s.get("bag_blocked"):
                self.state.update(phase="灰 4 · 原生战斗",level=LABEL["gray4"],
                                  detail="背包已满，暂缓收存。腾出空间后可点继续。")
            else:
                self.state.update(phase="仓满 · 原生战斗", detail="收存已停止")
        if f.mode == "rift50" and now - self.log_at >= 0.45:
            self.log_at = now
            records = self.log_reader.update(frame)
            if len(records) == 1:
                duration = records[0]["duration"]
                self.log_receipt = (now, duration)
                if (
                    getattr(self, "clear_key", None)
                    and 0 < duration <= rv.RUN_LIMIT
                    and self.clear_duration is None
                    and 0 < now - getattr(self, "clear_at", -100) < 8
                ):
                    self.db.run_duration(self.clear_key, duration, "本局新增战斗日志")
                    self.clear_duration = duration
                    self.state["last_duration"] = duration
        if rv.win(frame):
            if not self.in_win:
                self.in_win = True
                self._record_clear(frame)
            elif getattr(self, "clear_key", None) and self.clear_duration is None:
                seconds = rv.clock(f.reader, frame, rv.SINGLE_CLOCK)
                if seconds is not None:
                    self.db.run_duration(self.clear_key, seconds)
                    self.emit(
                        "耗时核验",
                        f"裂隙 50 · 本局 {seconds} 秒",
                        mode="rift50",
                        duration=seconds,
                        key=self.clear_key,
                    )
                    self.state["last_duration"] = seconds
                    save(
                        self.folder / (self.clear_key + ".png"),
                        frame[425:900, 580:1335],
                    )
                    self.clear_duration = seconds
            return
        if not in_rift and s["stage"] in ("wait_end", "wait_town") and roof(frame):
            s.pop("navigation_intent", None)
            f.stash.advance("map" if s.get("route_only") else "sell", returned=True)
        if self.in_win and not in_rift and not roof(frame):
            return
        self.in_win = False
        if in_rift and now - self.clock_checked_at >= 0.48:
            self.clock_checked_at = now
            seconds = rv.clock(f.reader, frame)
            if seconds is not None and 0 <= seconds <= rv.RUN_LIMIT:
                if (
                    self.clock is not None
                    and seconds >= 895
                    and seconds - self.clock > 8
                ):
                    self.new_round = now - (900 - seconds)
                self.clock = seconds
                self.clock_at = now
                self.state.update(
                    level=rv.RIFT, seconds_left=seconds, wave=rv.waves(frame)
                )

        if (
            now - self.loss_checked >= 1
            and self.target == "rift50"
            and f.mode == "rift50"
            and self.clock is not None
            and now - self.clock_at < 20
            and s["stage"] in ("farm", "full", "wait_end", "loss", "loss_sent")
            and (frame[400:740:7, 680:1190:7].max(2) > 65).mean() > 0.022
        ):
            self.loss_checked = now
            info = rv.death_dialog(frame, f.reader)
            if (
                info
                and not self.route.get("loss_key")
                and s["stage"] not in ("native", "hold")
            ):
                self.loss_seen_at = now
                self.route.update(
                    failures=self.route.get("failures", 0) + 1,
                    loss_key=uuid.uuid4().hex,
                )
                self._save()
                self.db.event(
                    "run",
                    {
                        "map": rv.RIFT,
                        "mode": "rift50",
                        "result": "失败",
                        "duration": None,
                    },
                    self.route["loss_key"],
                )
                self.emit("失败", "裂隙 50 失败", mode="rift50")
                if self.route["failures"] >= 3:
                    self.fallback("裂隙连续失败 3 次，改刷灰 4")
                f.stash.advance("loss")
        if in_rift and self.route.get("loss_key") and s["stage"] == "farm":
            self.route.pop("loss_key", None)
            self._save()
        # A normal town visit has its own stage. A stable town in farming
        # mode indicates combat was interrupted, even between pickup timers.
        if (s["stage"] in ("farm","native") and not in_rift and not self.in_win
                and not vis.lava(frame) and recovery.clear_town(frame)):
            if self.town_since is None:
                self.town_since=now
            self.stranded=now-self.town_since>=4
            if self.stranded:
                self.state.update(passive=False,phase="检测到战斗中断",detail="等待空闲后核实雪城")
        else:
            self.town_since=None
            self.stranded=False
        if vis.role(frame) and now - self.last_obs >= 2:
            self.last_obs = now
            if f.mode == "rift50" and in_rift and not vis.overlay(frame):
                x = rv.skulls(f.reader, frame)
                previous = self.skull_sample
                self.skull_sample = (x, now) if x is not None else None
                if (x is not None and previous and previous[0] == x
                        and now - previous[1] <= 6):
                    self._record_skull_balance(x)
                    if x < 3 and self.target == "rift50" and s["stage"] == "farm":
                        self.fallback("两帧背包确认炼狱头骨不足 3 个，本局结束后转灰 4")
                        s["route_only"] = not bool(s.get("new_slots"))
                        f.stash.advance("wait_end")
            grid = vis.bag(frame)
            if (
                grid
                and grid.count is not None
                and grid.count == vis.counter(frame, f.reader)
            ):
                self.state["bag_used"] = grid.count
                if (
                    grid.count == 60
                    and s["stage"] == "farm"
                    and f.mode == "rift50"
                    and in_rift
                ):
                    f.stash.advance("full")
        if f.mode == "gray4" and not in_rift and now - self.last_gray_log > 2:
            self.last_gray_log = now
            for rec in f.runreader.update(frame):
                rec["mode"] = "gray4"
                self.db.event("run", rec)
                self.emit("通关", TARGET, mode="gray4", duration=rec.get("duration"))
        if (s["stage"]=="farm" and f.mode=="gray4" and not in_rift
                and not s.get("chest_check") and vis.lava(frame)):
            if f.trusted:
                self.state.update(level=TARGET)
            self.state.update(phase="灰 4 · 战斗" if f.trusted else "战斗中 · 等待定时核图",
                              detail="原生重复关卡 · 等待定时拾取")
        if s["stage"] == "farm" and in_rift:
            self.state.update(phase="裂隙 50 · 战斗", detail="等待定时收取")

    def _needs_gray_log(self, frame):
        if (not getattr(self,"gray_log_pending",False) or self.target!="gray4"
                or self.farm.mode!="gray4" or frame is None):
            return False
        if vis.combat_log(frame):
            self.gray_log_pending=False
            return False
        return (vis.lava(frame) and not rv.hud(frame) and not vis.overlay(frame)
                and not vis.role(frame) and frame[380:690:5,210:390:5].mean()<=6)

    def priority(self):
        if not self.farm:
            return 0
        stage = self.farm.session["stage"]
        if stage=="recover_gray":
            return 2 if time.monotonic()>=self.recheck_at else 0
        if stage=="warehouse_chests":
            job=self.farm.session["chest_job"]
            # At the end of a batch the shop has closed and no item
            # operation is outstanding. Hand any due pickup to TBH first.
            if (job.get("step")=="town" and job.get("settling")
                    and not job.get("intent") and not job.get("pending_boxes")):
                return 1
            return 2
        if self.stranded and stage in ("farm","native"):
            return 2
        if stage in ("hold", "native"):
            return 0
        if stage == "wait_end":
            return 3 if self.in_win or 0 < time.monotonic() - self.new_round <= 5 else 0
        if stage == "loss":
            return 3
        if stage != "farm":
            return 2
        if daily_chests.pending(self.farm):
            return 2
        return int(self._needs_gray_log(self.last_observed))

    def _pending(self, kind, **extra):
        self.farm.session["navigation_intent"] = dict(
            kind=kind, when=time.time(), **extra
        )
        self.farm.persist()

    def _dismiss_inventory(self, frame):
        f = self.farm
        if vis.role(frame):
            self.dev.key("I")
            pause(0.38)
            frame = f.frame()
        if vis.combat_log(frame):
            self.dev.key("C")
            pause(0.35)
            frame = f.frame()
        return frame

    def _return(self, frame):
        f = self.farm
        s = f.session
        stage = s["stage"]
        if (stage == "route_return" and self.target == "rift50" and s.get("route_only")
                and not s.get("navigation_intent") and not s.get("arrival_walk")):
            point = rv.arrival_walk(frame)
            if point:
                def leaving_spawn():
                    s["arrival_walk"] = time.time()
                    f.persist()
                self.dev.click(point, lambda im: rv.arrival_walk(im) == point, leaving_spawn)
                self.emit("切图", "雪城入口 · 向勇者纪念碑移动", mode="rift50")
                pause(2.5)
                return
        if not rv.hud(frame) and roof(frame):
            s.pop("arrival_walk", None)
            s.pop("navigation_intent", None)
            f.stash.advance("map" if s.get("route_only") else "sell", returned=True)
            return
        if stage == "route_return" and s.get("arrival_walk") and not s.get("navigation_intent"):
            if time.time() - s["arrival_walk"] > 8:
                raise Blocked("未核实雪城行走结果，未重复移动")
            return
        if s.get("navigation_intent"):
            intent=s["navigation_intent"]
            age=time.time()-intent["when"]
            if (intent["kind"]=="结算回城" and stage=="wait_town" and 1.0<=age<=7.0
                    and rv.hud(frame) and not rv.win(frame) and not channel(frame)
                    and not vis.overlay(frame)):
                # The panel was still present on mouse-down, but the server
                # started another run. Two fresh clocks distinguish this from
                # a delayed town portal. Never repeat the settlement click.
                first=rv.clock(f.reader,frame)
                if first is not None and 895<=first<=900:
                    pause(.18)
                    fresh=f.frame()
                    second=rv.clock(f.reader,fresh)
                    if (rv.hud(fresh) and not rv.win(fresh) and not channel(fresh)
                            and not vis.overlay(fresh) and second is not None
                            and 895<=second<=first and first-second<=1):
                        s.pop("navigation_intent")
                        f.stash.advance("wait_end")
                        self.new_round=time.monotonic()-(900-second)
                        self.emit("回城","结算窗口已过，连续两帧确认 T50 新局，按一次 R")
                        return self._return(fresh)
            if age > 23:
                self._hold("回城结果未确认")
            return
        if rv.win(frame):
            pos = rv.settlement_town(frame)
            if not pos:
                return
            try:
                self.dev.click(
                    pos,
                    lambda im: rv.settlement_town(im) == pos,
                    lambda: self._pending("结算回城"),
                )
            except Blocked:
                if s.get("navigation_intent") or stage != "wait_end":
                    raise
                # The one-second settlement may have vanished during hover.
                # Keep this idle lease only if no send intent exists. Do not
                # click the expired coordinates or wait for a second lease.
                self.dev.check()
                until = time.monotonic()+3.5
                while time.monotonic() < until:
                    pause(.11)
                    now = f.frame()
                    if rv.win(now) or not rv.hud(now) or vis.overlay(now):
                        continue
                    left = rv.clock(f.reader, now)
                    if left is None or not 895 <= left <= 900:
                        continue
                    self.new_round = time.monotonic() - (900-left)
                    self.emit("回城", "结算已切场，核对新局后按一次 R")
                    return self._return(now)
                return
        elif stage == "route_return" or (
            stage == "wait_end" and 0 < time.monotonic() - self.new_round <= 5
        ):
            frame = self._dismiss_inventory(frame)
            if not f.battlefield(frame) or vis.overlay(frame) or channel(frame):
                return
            if f.mode == "rift50":
                secs = rv.clock(f.reader, frame)
                if secs is None or not 895 <= secs <= 900:
                    return
            else:
                f.check_map()
            self._pending("回城")
            self.dev.key("R")
        else:
            return
        f.stash.advance("wait_town")

    def _full(self, frame):
        f = self.farm
        if not rv.hud(frame) or rv.win(frame):
            return
        if not vis.role(frame):
            if not vis.overlay(frame):
                self.dev.key("I")
                pause(0.4)
            return
        frame, g = f.read_bag(frame)
        if not g or g.count != 60 or vis.counter(frame, f.reader) != 60:
            raise Blocked("等待满包双重核实")
        self._dismiss_inventory(frame)
        self.new_round = 0.0
        f.stash.advance("wait_end")
        self.state.update(
            phase="满包 · 等待本局结算", detail="结算回城，错过后核实新局并按 R"
        )

    def _unload_ground(self,frame):
        """Explicit resume after a second warning. Do not replay travel or sales."""
        from .merchant import reviewed_chests
        f=self.farm
        s=f.session
        if (self.target!="gray4" or s.get("previous")!="arrival" or not s.get("returned")
                or not s.get("ground_checked") or not s.get("merchant_checked")
                or not s.get("stash_reviewed") or f.last_count!=60 or s.get("no_space")
                or any(s.get(k) for k in ("pending_deposit","pending_item","pickup_intent",
                                           "navigation_intent","gate_recheck","stash_plan","repack_start"))):
            return self._hold("旅行前整理条件不符，保留物品")
        if vis.lava(frame) and not rv.hud(frame) and not vis.overlay(frame):
            f.stash.advance("verify_manual")
            return
        if f.stash._selected_gray_map(frame):
            if s.get("repack_map_closed") or not f.stash._selected_gray_map(f.frame()):
                raise Blocked("等待旅行地图关闭")
            s["repack_map_closed"]=True
            f.persist()
            self.dev.key("M")
            pause(.85)
            frame=f.frame()
        if not recovery.clear_town(frame):
            raise Blocked("等待旅行受阻后的雪城")
        self.state.update(phase="旅行前整理",detail="核实本趟未锁定且可原样入库的宝箱")
        plan=reviewed_chests(f)
        fresh=f.frame()
        if not plan or not recovery.clear_town(fresh) or roof(fresh)!=roof(frame):
            return self._hold("缺少本趟可入库宝箱证据或城镇画面已变")
        s.pop("stash_reviewed",None)
        s.pop("stash_pages",None)
        f.stash.advance("town",stash_plan=plan,repack_start=f.last_count,
                        repack_receipts=len(s.get("receipts",[])))
        self.emit("恢复整理",f"复核本趟宝箱 {len(plan)} 格，原样入库后补收掉落物",mode=f.mode)

    def _ground(self, frame):
        """One town pickup only after the game explicitly blocked travel."""
        from . import merchant
        f=self.farm
        s=f.session
        intent=s.get("gate_recheck") or {}
        gray = intent.get("kind")=="灰4旅行" and self.target=="gray4"
        if (not s.get("returned") or (not gray and intent.get("kind")!="穿过传送门")
                or s.get("ground_checked") or s.get("pickup_intent")
                or (f.last_count is None and not s.get("route_only"))
                or (f.last_count is not None and (type(f.last_count) is not int or f.last_count>=60))):
            self._hold("旅行前拾取条件未核实或背包仍满")
            return
        self.state.update(phase="旅行前补收",detail="只在游戏提示地面有掉落物时补收一次")
        if gray and f.stash._selected_gray_map(frame):
            if intent.get("closed") or not f.stash._selected_gray_map(f.frame()):
                raise Blocked("等待旅行提示后的地图关闭")
            intent["closed"]=True
            f.persist()
            self.dev.key("M")
            pause(.8)
            frame=f.frame()
            if not recovery.clear_town(frame):
                raise Blocked("旅行提示后未核实城镇")
        if merchant.shop(frame) or rv.hud(frame) or (vis.overlay(frame) and not merchant.shifted_bag(frame)):
            raise Blocked("等待雪城普通背包")
        if not (vis.role(frame) or merchant.shifted_bag(frame)):
            if not roof(frame) or (not gray and not rv.active_portal(frame)):
                raise Blocked("未看到雪城与原裂隙传送门")
            self.dev.key("I")
            pause(.8)
            frame=f.frame()
        shifted=merchant.shifted_bag(frame)
        normalize=merchant.translated if shifted else lambda im:im
        base=merchant.park(f,shifted)
        before=normalize(base)
        g=merchant.grid(f,before)
        if f.last_count is None and s.get("route_only"):
            # After a map-only recovery there may have been no scheduled
            # pickup yet. Establish the existing bag as protected, not loot.
            pause(.3)
            check=f.frame()
            if (s.get("new_slots") or g.count>=60 or merchant.shop(check)
                    or merchant.grid(f,normalize(check)).cells!=g.cells):
                self._hold("旅行前背包未稳定或没有空位，不重复拾取")
                return
            f.last_count=g.count
            s.update(initial=g.count,baseline=g.occupied,protected_baseline=g.occupied)
            f.evidence_frame("start",before)
            f.persist()
        if (g.count!=f.last_count or merchant.shop(base)
                or (shifted and ((base[350:715:4,500:1170:4,2]>18).mean()>.05
                                 or not roof(base)))
                or (not gray and (type(intent.get("before")) is not int
                                  or rv.skulls(f.reader,before)!=intent["before"]))):
            self._hold("旅行前余额或背包不符，未按空格")
            return
        f.before_pickup(base,g,g.count)
        self.dev.key("SPACE")
        f.after_pickup_key()
        pause(.75)
        raw=f.frame()
        pause(.5)
        stable=f.frame()
        f.evidence_frame("ground-after",stable)
        final=normalize(stable)
        post=merchant.grid(f,final)
        slots=vis.new_slots(g,post)
        if (post.cells!=merchant.grid(f,normalize(raw)).cells
                or post.count-g.count!=len(slots) or merchant.shop(stable)):
            self._hold("旅行前已按空格，新增物品未核实，不再补按")
            return
        s["batch"]=s.get("batch",0)+1
        rows=f.record_harvest(before,final,raw_before=base,observed=raw,shifted=shifted)
        if not rows:
            self._hold("旅行前已按空格，未确认任何物品变化")
            return
        s.pop("pickup_intent",None)
        s["ground_checked"]=True
        if gray:
            s["ground_receipts"]=len(s.get("receipts",[]))
        f.persist()
        self.dev.key("I")
        pause(.55)
        if gray:
            s.pop("gate_recheck")
        f.stash.advance("sell" if post.count==60 else ("map" if gray else "portal_ready"))

    def _resume_portal(self,frame):
        s=self.farm.session
        old=s.get("gate_recheck") or {}
        if not (s.get("ground_checked") and old.get("kind")=="穿过传送门"
                and type(old.get("before")) is int and old["before"]>=3
                and roof(frame) and rv.active_portal(frame)):
            raise Blocked("旅行前已补收，等待原传送门")
        s["navigation_intent"]=dict(kind="进入50",before=old["before"],when=time.time())
        s.pop("gate_recheck")
        self.farm.stash.advance("rift_gate")

    def _gate(self, frame):
        f = self.farm
        s = f.session
        panel = rv.entry(frame)
        intent = s.get("navigation_intent") or {}
        if rv.hud(frame) and intent.get("kind") in ("进入50", "穿过传送门"):
            f.evidence_frame("rift-reentry", frame)
            s.pop("navigation_intent", None)
            before = intent.get("before")
            if type(before) is int:
                self.route.setdefault("skull_balance", {"balance": before, "clears": 0})
            self.skull_sample = None
            self._save()
            self.state["skulls"] = before if type(before) is int else None
            self.emit("入场", "已核实 T50 新局", mode="rift50")
            if not s.get("route_only"):
                f.stash.finish_arrival(frame)
            self.arrived("rift50")
            return
        if intent:
            if (intent["kind"] == "穿过传送门" and roof(frame) and
                    rv.travel_warning(frame) and not rv.hud(frame)):
                f.evidence_frame("travel-warning",frame)
                if s.get("ground_checked"):
                    self._hold("旅行前仍有掉落物，已补收过一次，保留现场")
                    return
                s["gate_recheck"]=s.pop("navigation_intent")
                f.stash.advance("ground")
                return
            if (intent["kind"] == "进入50" and roof(frame) and rv.active_portal(frame)
                    and time.time()-intent["when"] > .85):
                pos = rv.active_portal(frame)
                if pos[0] > 1820:
                    # At the grocer the portal is clipped by the right edge.
                    # Walk back to the monument without paying or reselecting.
                    if s.get("approached_gate"):
                        self._hold("原传送门在屏幕边缘，等待视角稳定")
                        return
                    marker=rv.statue(frame)
                    def approaching():
                        s["approached_gate"]=True
                        f.persist()
                    self.dev.click(marker, lambda im: rv.statue(im)==marker and
                                   rv.active_portal(im)==pos and bool(roof(im)), approaching)
                    pause(3)
                    return
                if rv.memorial_menu(frame):
                    leave=rv.leave_memorial(frame)
                    if not leave or s.get("closed_memorial"):
                        self._hold("等待离开纪念碑菜单")
                        return
                    def leaving():
                        s["closed_memorial"]=True
                        f.persist()
                    self.dev.click(leave,lambda im: rv.leave_memorial(im)==leave,leaving)
                    pause(.35)
                    return
                self._click_portal(pos, intent)
                return
            if intent["kind"] in ("打开裂隙", "选层菜单") and panel:
                s.pop("navigation_intent")
                f.persist()
            elif intent["kind"] == "打开裂隙" and time.time() - intent["when"] > 0.8:
                labels = rv.portal_labels(frame)
                for key in ("进入神话裂隙", "神话裂隙入口", "神话裂隙传送门"):
                    pos = labels.get(key)
                    if pos and pos[1] < 810:
                        self.dev.click(
                            pos,
                            lambda im, key=key, pos=pos: (
                                rv.portal_labels(im).get(key) == pos
                            ),
                            lambda: self._pending("选层菜单"),
                        )
                        return
                if time.time() - intent["when"] > 15:
                    self._hold("未能识别裂隙入口或选层面板")
                return
            elif time.time() - intent["when"] > 15:
                self._hold({"穿过传送门":"已左键点击传送门，未确认 T50 战场，不重发入场",
                            "进入50":"已选 50 层，未确认紫色传送门，不重选层级"}.get(
                                intent["kind"],"裂隙入口或入场回执未确认"))
                return
            else:
                return
        if panel:
            if s.get("gate_balance") is None and self.state.get("skulls") is None:
                if s.get("checked_dialog"):
                    raise Blocked("先核验城镇背包头骨余额")
                s["checked_dialog"] = True
                f.persist()
                self.dev.key("ESC")
                pause(0.4)
                return
            if not panel["selected"]:
                p = panel["row"]
                # The final zero makes the template match 30 as well as 50.
                # A rejected candidate still needs list navigation, not a click.
                if p and not rv.tier50_label(frame, f.reader, p):
                    p = None
                if not p:
                    dx, dy = panel["origin"]
                    bounds = rv.list_bounds(frame, f.reader, (dx, dy))
                    if bounds is None:
                        raise Blocked("缺少可见层级范围，暂停列表滚动")
                    if bounds[0] <= 50 <= bounds[1]:
                        raise Blocked("可见列表内的层级 50 标签待核")
                    s["stationary"] = (s.get("stationary", 0) + 1
                                       if list(bounds) == s.get("last_bounds") else 0)
                    s["last_bounds"] = list(bounds)
                    if s["stationary"] >= 3 or s.get("scrolls", 0) >= 24:
                        self._hold(f"裂隙列表停留在 {bounds[0]}–{bounds[1]} 层，未提交选层")
                        return
                    s["scrolls"] = s.get("scrolls", 0) + 1
                    f.persist()
                    distance = min(abs(50-bounds[0]), abs(50-bounds[1]))
                    steps = 3 if distance > 8 else 1
                    self.dev.scroll((817 + dx, 287 + dy), -steps if bounds[1] < 50 else steps)
                    pause(0.35)
                    return
                def row50(im):
                    panel_now = rv.entry(im) or {}
                    return panel_now.get("row") == p and rv.tier50_label(im, f.reader, p)
                self.dev.click(p, row50)
                pause(.4)
                return
            if not panel["cost"] or not panel["go"]:
                if rv.insufficient_price(frame, panel, f.reader):
                    self.dev.key("ESC")
                    pause(0.4)
                    self.fallback("面板显示炼狱头骨不足 3 个")
                    f.stash.advance("map")
                    return
                self._hold("仅允许 3 个炼狱头骨，当前费用或可用按钮待核")
                return
            p = panel["go"]

            def allowed(im):
                v = rv.entry(im)
                return v and v["selected"] and v["cost"] and v["go"] == p

            dx, dy = panel["origin"]

            def quoted(im):
                if not allowed(im):
                    return False
                n, confidence = rv.line(
                    f.reader, im, (1170 + dx, 402 + dy, 56, 36), "green"
                )
                return n == "3" and confidence >= 0.92

            if not quoted(frame):
                self._hold("炼狱头骨费用数字未确认为 3")
                return
            f.evidence_frame("rift-quote", frame)
            self.dev.click(
                p,
                quoted,
                lambda: self._pending("进入50", before=s.get("gate_balance", self.state.get("skulls"))),
            )
            self.emit("选层","已选神话裂隙 50 层，等待紫色传送门",mode="rift50")
            return
        from . import merchant
        shifted=merchant.shifted_bag(frame)
        standalone=rv.login_bag(frame)
        if shifted or standalone or (vis.role(frame) and not vis.overlay(frame)):
            def balance(im):
                if merchant.shop(im) or rv.hud(im) or rv.entry(im):
                    return None
                if standalone:
                    if not rv.login_bag(im) or not roof(im) or vis.overlay(im):
                        return None
                    im=rv.login_bag_view(im)
                elif shifted:
                    if (not merchant.shifted_bag(im) or not roof(im)
                            or (im[350:715:4,500:1170:4,2]>18).mean()>.05):
                        return None
                    im=merchant.translated(im)
                elif vis.overlay(im):
                    return None
                return rv.skulls(f.reader,im)
            count=balance(frame)
            pause(.2)
            if count is None or balance(f.frame())!=count:
                raise Blocked("等待读取炼狱头骨余额")
            self._record_skull_balance(count)
            s.pop("gate_inventory_requested", None)
            self.dev.key("I")
            pause(0.4)
            if count < 3:
                self.fallback("炼狱头骨不足 3 个")
                f.stash.advance("map")
            else:
                s["gate_balance"] = count
                f.persist()
            return
        if not roof(frame):
            raise Blocked("等待雪城或裂隙选层面板")
        if "gate_balance" not in s:
            if s.get("gate_inventory_requested") or vis.overlay(frame):
                raise Blocked("等待角色面板确认，未重复发送背包按键")
            s["gate_inventory_requested"]=True
            f.persist()
            self.dev.key("I")
            pause(0.5)
            return
        pos = rv.statue(frame)
        if not pos:
            raise Blocked("雪城裂隙入口待识别")
        def same_monument(im):
            current=rv.statue(im)
            return (bool(roof(im)) and current is not None and
                    max(abs(a-b) for a,b in zip(current,pos))<=3 and not rv.entry(im))
        self.dev.click(pos,same_monument,lambda: self._pending("打开裂隙"))

    def _click_portal(self, pos, intent):
        # The tier button spawns the portal. A separate left click enters it.
        # Never use the tier button to retry a missing portal or battle receipt.
        f=self.farm
        self.state.update(phase="裂隙 50 · 核对传送门",detail="核对门的名称和说明")
        def portal(im):
            return (rv.portal_tip(im,pos) and bool(roof(im)) and not rv.hud(im)
                    and not rv.entry(im) and not rv.memorial_menu(im))
        self.dev.hover(pos)
        for _ in range(5):
            pause(.2)
            hovered=f.frame()
            if portal(hovered):
                break
        else:
            return self._hold("传送门悬停提示未确认，未点击")
        f.evidence_frame("rift-portal",hovered)
        if not self.dev.owns(pos):
            raise Blocked("传送门被其他窗口遮挡")
        self.dev.click(pos,portal,lambda: self._pending(
            "穿过传送门",before=intent.get("before")))
        self.emit("进门","已左键点击神话裂隙传送门，等待 T50 战斗画面",mode="rift50")

    def _failure(self, frame):
        f = self.farm
        s = f.session
        if s["stage"] == "loss_sent":
            if (
                rv.hud(frame)
                and not rv.win(frame)
                and not rv.death_dialog(frame, f.reader)
            ):
                if self.target == "rift50":
                    s.pop("navigation_intent", None)
                    f.stash.advance("farm")
                elif self.new_round and time.monotonic() - self.new_round <= 5:
                    s.pop("navigation_intent", None)
                    s["route_only"] = not bool(s.get("new_slots"))
                    f.stash.advance("wait_end")
            elif roof(frame):
                s.pop("navigation_intent", None)
                s["route_only"] = not bool(s.get("new_slots"))
                f.stash.advance("map" if s["route_only"] else "sell", returned=True)
            if (
                s.get("navigation_intent")
                and time.time() - s["navigation_intent"]["when"] > 20
            ):
                self._hold("失败处理回执不明")
            return
        info = rv.death_dialog(frame, f.reader)
        if not info:
            if roof(frame) and not rv.hud(frame):
                self.fallback("失败后已回城，转入灰 4")
                s["route_only"] = not bool(s.get("new_slots"))
                f.stash.advance("map" if s["route_only"] else "sell", returned=True)
                return
            if rv.hud(frame) and self.new_round > self.loss_seen_at:
                self.fallback("失败结算已由游戏继续，免费重试未获确认，转灰 4")
                s["route_only"] = not bool(s.get("new_slots"))
                f.stash.advance("wait_end")
                return
            raise Blocked("等待死亡或超时确认")
        action = "free" if info.get("free") and self.target=="rift50" else "town"
        if not info.get(action):
            self._hold("免费重试与回城入口均不明确")
            return
        if action == "town":
            self.fallback("裂隙失败，无免费重试入口")
        pos = info[action]

        def sent():
            self._pending(action)
            f.stash.advance("loss_sent")

        self.dev.click(
            pos,
            lambda im: (rv.death_dialog(im, f.reader) or {}).get(action) == pos,
            sent,
        )

    def act(self, pickup=False):
        if self.farm is None:
            return False
        self.dev.check()
        token = action_guard.set(self.dev.check)
        try:
            return self._act(pickup)
        finally:
            action_guard.reset(token)

    def _act(self, pickup):
        f = self.farm
        s = f.session
        stage = s["stage"]
        if self.stranded and stage in ("native","farm"):
            if recovery.clear_town(f.frame()):
                self.recover_interruption("战斗中断后停留在雪城")
            return False
        if stage in ("hold", "native"):
            return False
        frame = f.frame()
        if stage=="warehouse_chests":
            from .chest_job import step
            return step(self,frame)
        if stage=="farm" and daily_chests.pending(f) and (s.get("field_burst") or {}).get("intent"):
            from .chest_burst import field_boxes
            field_boxes(f)
            return False
        if stage=="recover_gray":
            recovery.step(self,frame)
            return False
        if stage == "reconcile":
            from .rift_receipt import confirm

            try:
                confirm(f)
            except (Blocked, KeyError, OSError, ValueError) as exc:
                reason = "原操作回执仍待核 · " + str(exc)
                previous = s.get("previous")
                self._hold(reason)
                if previous:
                    s["previous"] = previous
                    f.persist()
                return False
            previous = s.pop("previous", "farm")
            f.stash.advance(
                previous if previous in ("sell", "bank", "farm") else "farm"
            )
            self.emit("回执核验", "已按原格与原始截图补录操作结果", mode=f.mode)
            return False
        if s.get("pickup_intent"):
            self._hold("上次空格之后未完成背包复核，先检查现场")
            return False
        if s.get("pending_item") or s.get("pending_deposit"):
            self._hold("前次物品操作回执待核")
            return False
        if stage == "verify_manual":
            self._verify_manual(frame)
            return False
        if stage == "full" and f.mode == "rift50":
            self._full(frame)
            return False
        if stage in ("route_return", "wait_end", "wait_town"):
            self._return(frame)
            return False
        if stage == "unload_ground":
            self._unload_ground(frame)
            return False
        if stage == "ground":
            self._ground(frame)
            return False
        if stage == "portal_ready":
            self._resume_portal(frame)
            return False
        if stage == "rift_gate":
            self.state.update(phase="重返裂隙 50", detail="核实层级、头骨费用与入场回执")
            self._gate(frame)
            return False
        if stage in ("loss", "loss_sent"):
            self._failure(frame)
            return False
        if (
            stage == "farm"
            and self.target == "rift50"
            and not rv.hud(frame)
            and roof(frame)
        ):
            # A temporary town frame must not open another paid portal.
            return False
        if stage != "farm":
            f.stash.step()
            return False
        if not pickup and not s.get("chest_check"):
            # A town recovery can postpone pickup by ten minutes. Start the
            # combat log immediately, independently of inventory and Space.
            if self._needs_gray_log(frame):
                if not f.trusted:
                    f.check_map()
                    self.state.update(level=TARGET)
                if self._needs_gray_log(f.frame()):
                    self.gray_log_pending=False
                    self.dev.key("C")
                    pause(.8)
                    if vis.combat_log(f.frame()):
                        self.emit("战斗日志","已恢复灰 4 通关记录",mode=f.mode)
            return False
        from . import right_bag, merchant
        if f.mode==self.target=="gray4" and pickup and right_bag.present(frame):
            # An interrupted check can leave the right bag over the lava.
            # Close only this verified panel before obtaining a fresh witness.
            if (any(s.get(k) for k in ("chest_check","field_burst","navigation_intent"))
                    or not right_bag.visible(frame) or not right_bag.visible(f.frame())):
                return False
            self.dev.key("I")
            pause(.55)
            frame=f.frame()
            if right_bag.present(frame) or vis.overlay(frame) or not f.battlefield(frame):
                return False
        elif (right_bag.present(frame) and s.get("restore_panels") is not None
                and not merchant.shop(frame) and not roof(frame)
                and vis.combat_log(frame) and vis.repeat(frame)):
            self.dev.key("I")
            pause(.55)
            frame=f.frame()
        if f.mode == "rift50" and (rv.win(frame) or not rv.hud(frame)):
            raise Blocked("等待 T50 战场")
        if "restore_panels" not in s and f.mode == "rift50":
            s["restore_panels"] = {"bag": vis.role(frame), "log": vis.combat_log(frame)}
            f.persist()
        old = f.last_pick
        previous_bag = f.last_frame
        f.due = bool(pickup)
        witnessed=time.monotonic() if f.battlefield(frame) and not vis.overlay(frame) else None
        f.step()
        if witnessed is not None and f.last_pick == old and f.session["stage"] == "farm":
            shifted_frame = f.frame()
            if right_bag.present(shifted_frame):
                right_bag.process(f, witnessed, pickup)
                if (f.mode == "rift50" and f.last_frame is not None
                        and f.last_frame is not previous_bag and right_bag.visible(shifted_frame)):
                    balance = rv.skulls(f.reader, right_bag.view_of(shifted_frame))
                    if balance is not None and rv.skulls(f.reader, f.last_frame) == balance:
                        self._record_skull_balance(balance)
        self.state.update(bag_used=f.last_count, hold=f.session["stage"] == "hold")
        if f.last_count == 60 and f.session["stage"] == "farm":
            f.stash.advance("full")
        consumed = f.last_pick != old
        if (
            f.mode == "rift50"
            and f.session["stage"] == "farm"
            and not s.get("chest_check")
            and (consumed or not pickup)
        ):
            im = f.frame()
            if f.battlefield(im):
                balance = None if vis.overlay(im) else rv.skulls(f.reader, im)
                if balance is not None:
                    first = f.last_frame
                    verified = (
                        first is not None and first is not previous_bag and first is not im
                        and f.battlefield(first) and not vis.overlay(first)
                        and rv.skulls(f.reader, first) == balance
                    )
                    if balance < 3 and not verified:
                        pause(0.18)
                        check = f.frame()
                        verified = (f.battlefield(check) and not vis.overlay(check)
                                    and rv.skulls(f.reader, check) == balance)
                    if verified:
                        self._record_skull_balance(balance)
                        if balance < 3:
                            self.fallback("已核实炼狱头骨不足 3 个，本局结束后转灰 4")
                            s["route_only"] = not bool(s.get("new_slots"))
                            f.stash.advance("wait_end")
                original = s.pop("restore_panels", {})
                if not original.get("bag") and vis.role(im):
                    self.dev.key("I")
                    pause(0.35)
                    im = f.frame()
                if not original.get("log") and vis.combat_log(im) and f.battlefield(im):
                    self.dev.key("C")
                    pause(0.35)
                f.persist()
        return consumed
