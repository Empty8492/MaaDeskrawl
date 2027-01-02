"""Recover the battle route independently of failed inventory work.

Observation may queue recovery, but only a foreground lease can execute it.
This code never retries a transaction, a portal, or a paid tier selection.
"""
import time

from . import merchant, rift_vision as rv, vision as vis
from .farm import pause
from .mapnav import analyze
from .town import roof, right_panel, channel, uncover_difficulty


STAGES = frozenset({"farm", "full", "return", "route_return", "wait_town", "wait_end",
                    "town", "sell", "bank", "recheck", "map", "enter", "arrival",
                    "rift_gate", "portal_ready", "ground", "loss", "loss_sent", "native"})
IN_FLIGHT = ("pending_item", "pending_deposit", "pickup_intent")
NAV = {"打开裂隙", "选层菜单", "进入50", "穿过传送门", "回城", "结算回城", "town", "free"}


def eligible(s):
    stage = s.get("previous") if s.get("stage") == "hold" else s.get("stage")
    intent = s.get("navigation_intent")
    return (stage in STAGES and not (s.get("field_burst") or {}).get("intent")
            and not any(s.get(k) for k in IN_FLIGHT)
            and (not intent or intent.get("kind") in NAV))


def clear_town(frame):
    return (not rv.hud(frame) and not rv.win(frame) and not vis.role(frame)
            and not vis.overlay(frame) and not merchant.shifted_bag(frame) and not rv.login_bag(frame)
            and not channel(frame) and bool(roof(frame)))


def _prior_chest_receipts(s,j):
    """A prior town stop can have freed slots before this daily job began."""
    from .stash_policy import SEALED_CHEST, stash_category
    rows=s.get("receipts")
    if (not isinstance(rows,list) or not rows or not s.get("stash_reviewed")
            or j.get("store_offset")!=len(rows) or not s.get("id")):
        return False
    seen=set()
    for row in rows:
        if not isinstance(row,dict):
            return False
        source,slot=row.get("source_key"),row.get("source_slot")
        if (not isinstance(source,str) or not source.startswith(s["id"]+"-")
                or type(slot) is not int or not 1<=slot<=60 or (source,slot) in seen
                or row.get("freed")!=1 or not row.get("destination")
                or stash_category(row.get("name"),row.get("quality")) not in
                (SEALED_CHEST,"神话宝箱原样入库")
                or s.get("new_slots",{}).get(str(slot-1))==source):
            return False
        seen.add((source,slot))
    return True


def _unsubmitted_switch(w, reason):
    """Leave town only after a demonstrably unsubmitted first sale."""
    from .bulk_sale import UNVERIFIED_BASELINE
    f=w.farm
    s=f.session
    j=s.get("chest_job") or {}
    if (w.target!="gray4" or type(f.last_count) is not int
            or s.get("stage")!="warehouse_chests" or not s.get("returned")):
        return False
    switch=(f.mode=="rift50" and 0<f.last_count<60 and reason==UNVERIFIED_BASELINE
            and not s.get("receipts"))
    full=(f.mode=="gray4" and s.get("mode")=="gray4" and s.get("used")==f.last_count==60
          and reason in (UNVERIFIED_BASELINE,"未确认杂货商人悬停名称")
          and not any(s.get(k) for k in ("gate_recheck","route_only","bulk_skipped","salvaged",
                                         "merchant_checked","no_space"))
          and (not (s.get("receipts") or s.get("stash_reviewed")) or _prior_chest_receipts(s,j))
          and not any(j.get(k) for k in ("offers","reviewed","isolating","allow_store_all")))
    return ((switch or full)
            and j.get("daily") and j.get("active") and j.get("batch")==1
            and j.get("step")=="bulk" and j.get("town") and j.get("bulk_equipment")
            and not any(j.get(k) for k in ("intent","pending_boxes","opened","taken","sold","salvaged","stored"))
            and not any(s.get(k) for k in (*IN_FLIGHT,"navigation_intent","field_burst","chest_check",
                                           "bulk_checked","sold","stash_plan","bag_rearranged")))


def queue(w, reason):
    """Persist only the need to observe. Do not consume a map change yet."""
    f = w.farm
    if not f:
        return False
    s = f.session
    if not eligible(s):
        if not _unsubmitted_switch(w,reason):
            return False
        # No sale was submitted. Keep the inventory and source records intact.
        s["chest_job"].update(active=False,phase="保留背包，切换灰 4",detail=reason)
    stage = s.get("previous") if s["stage"] == "hold" else s["stage"]
    if stage == "arrival" and s.get("recovery_reason"):
        # A delayed arrival must not cause another travel submission.
        return False
    f.passive = False
    f.stash.advance("recover_gray", recovery_reason=reason, recovery_from=stage,
                    recovery_closed=[], recovery_attempts=s.get("recovery_attempts", 0)+1)
    w.state.update(hold=False, passive=False, phase="中断恢复", detail=reason)
    w.emit("恢复检查", reason, mode=f.mode, previous_stage=stage)
    w.recheck_at = 0
    return True


def _wait(w, detail, delay=5):
    w.state.update(phase="等待可核实画面", detail=detail)
    w.recheck_at = time.monotonic()+delay


def _close(w, kind, key, check):
    f=w.farm
    closed=f.session["recovery_closed"]
    if kind in closed or not check(f.frame()):
        return _wait(w,"等待面板关闭，不连续发送按键")
    closed.append(kind)
    f.persist()
    w.dev.key(key)
    pause(.65)


def step(w, frame):
    f=w.farm
    s=f.session
    if any(s.get(k) for k in IN_FLIGHT):
        return w._hold("存在未核实的物品操作，保留现场")
    intent=s.get("navigation_intent") or {}
    if rv.hud(frame) and not rv.win(frame):
        if intent.get("kind") in ("进入50","穿过传送门"):
            # Arrival was late but succeeded. Only read the receipt.
            return w._gate(frame)
        if rv.clock(f.reader,frame) is None:
            return _wait(w,"等待裂隙倒计时")
        if s["recovery_from"]=="loss" and rv.death_dialog(frame,f.reader):
            w.fallback("无法继续裂隙，回城改刷灰 4")
            f.stash.advance("loss")
            return
        if intent and time.time()-intent["when"] < 23:
            return _wait(w,"等待原回城回执")
        if intent:
            s["interrupted_navigation"]=s.pop("navigation_intent")
        w.fallback("裂隙流程中断，等本局结束后转灰 4")
        w.new_round=0
        f.stash.advance("wait_end",route_only=True)
        return
    if rv.win(frame) or channel(frame):
        return _wait(w,"等待结算或传送完成",1)
    if right_panel(frame):
        return _close(w,"仓库","ESC",right_panel)
    if merchant.shop(frame):
        return _close(w,"商店","ESC",merchant.shop)
    if rv.entry(frame):
        if intent.get("kind") in ("进入50","穿过传送门") and time.time()-intent["when"]<23:
            return _wait(w,"等待选层结果")
        return _close(w,"选层","ESC",rv.entry)
    if merchant.shifted_bag(frame) or rv.login_bag(frame) or (vis.role(frame) and not vis.overlay(frame)):
        return _close(w,"背包","I",lambda im: (vis.role(im) or merchant.shifted_bag(im) or rv.login_bag(im))
                      and not merchant.shop(im) and not right_panel(im))
    if vis.combat_log(frame):
        return _close(w,"战斗日志","C",vis.combat_log)
    if vis.lava(frame) and not vis.overlay(frame):
        # Already in battle: verify world map, never R from an unknown stage.
        if intent:
            return _wait(w,"等待上次导航结果，暂不改图")
        # Verifying the map alone cannot free inventory or settle a pickup.
        # Avoid a tight loop reopening the bag after repeated full checks.
        if (s.get("recovery_from")=="full" and f.mode==w.target=="gray4"
                and f.last_count==60 and s.get("used")==60):
            s["bag_blocked"]=True
        w.fallback("已在战斗，核对炼狱灰 4")
        f.stash.advance("arrival",route_only=True)
        return
    if intent and time.time()-intent["when"]<23:
        return _wait(w,"等待原导航请求返回，未重复点击")
    state=analyze(frame)
    if not intent and uncover_difficulty(w.dev,frame,state):
        frame=f.frame()
        state=analyze(frame)
    if not (clear_town(frame) or state["map"] and state["inferno"]):
        return _wait(w,"尚未确认雪城、地图或战场，保留当前界面",12)
    pause(.35)
    fresh=f.frame()
    again=analyze(fresh)
    if not ((clear_town(frame) and clear_town(fresh)) or
            (state["map"] and state["inferno"] and again["map"] and again["inferno"])):
        return _wait(w,"等待城镇或地图稳定")
    # An unrecognized arrival after the full-bag return is still the same
    # trip. Do not navigate away from the drops or send another return key.
    if (not intent and s.get("recovery_from")=="return" and s.get("previous")=="return"
            and s.get("recovery_reason")=="回城读条或场景不明" and s.get("returns") in (1,2,3)
            and f.mode==w.target==s.get("mode")=="gray4" and s.get("used")==f.last_count==60
            and s.get("new_slots") and not (s.get("field_burst") or {}).get("intent")
            and not (s.get("chest_job") or {}).get("active")
            and not any(s.get(k) for k in ("gate_recheck","route_only","returned","merchant_checked",
                                            "chest_check","bulk_checked","pending_item","pending_deposit"))
            and clear_town(frame) and clear_town(fresh) and roof(frame)==roof(fresh)):
        f.evidence_frame("recovered-full-arrival",fresh)
        s.pop("hold_reason",None)
        s.pop("recovery_reason",None)
        f.stash.advance("sell",returned=True)
        w.emit("恢复整理","两帧确认满包回城，沿用本趟背包和物品凭据",mode=f.mode)
        return
    # A missed visual anchor after leaving the shop has no pending input.
    # Resume this completed bulk check once. Preserve all protected slots and
    # never replay a sale, deposit, paid entry, or collect action.
    if (not intent and s.get("recovery_from")=="sell" and s.get("returned")
            and s.get("recovery_reason")=="尚未确认回城后的背包位置"
            and not s.get("shop_anchor_resumed") and not s.get("merchant_checked")
            and not s.get("gate_recheck") and not s.get("route_only")
            and f.last_count==60 and s.get("new_slots") and clear_town(frame)
            and clear_town(fresh) and roof(frame)==roof(fresh)):
        from .bulk_sale import generation_id
        gen=generation_id(s)
        if gen in s.get("bulk_checked",[]) and gen in s.get("bulk_skipped",[]):
            f.evidence_frame("recovered-shop-exit",fresh)
            s.pop("hold_reason",None)
            s.pop("recovery_reason",None)
            f.stash.advance("sell",shop_anchor_resumed=True)
            w.emit("恢复整理","两帧确认商店旁的仓库，继续核验本趟背包，跳过已检查的批量出售",mode=f.mode)
            return
    f.evidence_frame("gray-recovery-town",fresh)
    if intent:
        s["interrupted_navigation"]=s.pop("navigation_intent")
    if s.get("gate_recheck"):
        s["previous_gate"]=s.pop("gate_recheck")
    if f.last_count==60:
        s["bag_blocked"]=True
    w.fallback("中断后已确认城镇，改刷炼狱灰 4")
    f.stash.advance("map",returned=True,route_only=True,pans=0)
    w.emit("恢复导航","保留物品，前往炼狱灰 4",mode="gray4")
