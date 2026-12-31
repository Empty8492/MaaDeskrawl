"""Reconcile an interrupted v2 item transaction using its original screenshots."""

import re

import cv2
import numpy as np

from . import vision
from .device import Blocked


def missed_clear(runs, observed, decrease):
    """One missing settlement needs both adjacent totals and independent skull evidence."""
    if observed < 2 or len(runs) != observed + 1 or decrease != 3 * (observed + 1):
        return None
    gap = None
    for i, (key, stamp, row) in enumerate(runs):
        if (not isinstance(key, str) or not re.fullmatch(r"rift-[0-9a-f]{32}", key)
                or row.get("mode") != "rift50" or row.get("tier") != 50
                or row.get("result") != "通关" or type(row.get("cumulative")) is not int
                or row["cumulative"] < 1):
            return None
        if i == 0:
            continue
        prev_key, previous_time, previous = runs[i-1]
        step = row["cumulative"] - previous["cumulative"]
        elapsed = stamp - previous_time
        if not 0 < elapsed <= 905 * step:
            return None
        if step == 1:
            continue
        # Require the following settlement as well. A single misread count
        # at the end of a sequence is insufficient to establish a gap.
        if step != 2 or gap is not None or i == len(runs)-1:
            return None
        a, b = previous.get("total_seconds"), row.get("total_seconds")
        if (type(a) is not int or type(b) is not int or not 0 < a < b
                or not 0 < b-a <= 1800 or abs(elapsed - (b-a)) > 8):
            return None
        gap = dict(cumulative=previous["cumulative"]+1, evidence_keys=[prev_key, key],
                   interval_seconds=b-a, skull_decrease=decrease)
    return gap


def saved(app, name):
    if not re.fullmatch(r"[0-9a-zA-Z.-]+", name):
        raise Blocked("操作凭证文件名待核")
    p = app.evidence / (name + ".png")
    if not p.is_file():
        raise Blocked("缺少原操作凭证 " + name)
    im = cv2.imdecode(np.fromfile(p, np.uint8), 1)
    if im is None or im.shape[:2] != vision.SHAPE:
        raise Blocked("原始截图尺寸不符")
    return im


def confirm(app):
    from . import bulk_sale, merchant, stash
    from .stash_policy import stash_category

    s = app.session
    txn = s.get("pending_item")
    deposit = s.get("pending_deposit")
    if bool(txn) == bool(deposit):
        raise Blocked("未确认唯一的在途操作")
    if deposit:
        label = deposit.get("label", "")
        if not re.fullmatch(r"stash-\d+", label):
            raise Blocked("入库凭证编号错误")
        slot = deposit.get("slot")
        if type(slot) is not int or not 1 <= slot <= 60:
            raise Blocked("原格待核")
        slot -= 1
        before = saved(app, label + "-before")
        entry = stash.planned(s, slot, stash_category)
        if not entry or entry.get("source_key") != deposit.get("source_key"):
            raise Blocked("该格与入库计划身份不符")
        info = deposit["before"]
        card = stash._stash_card(
            saved(app, label + "-detail"), slot, entry, app.reader, info["page"]
        )
        if not card:
            raise Blocked("原入库物品卡待核")
        stash.confirm_deposit(app.stash, before, info, slot, entry, card, label)
        return
    key = txn.get("key", "")
    if not key.startswith(s["id"] + "-"):
        raise Blocked("操作凭证不属于当前趟次")
    op = txn["operation"]
    if op == "出售":
        merchant.confirm_sale(app, saved(app, key + "-grid"), key)
    elif op == "开箱":
        merchant.confirm_open(app, saved(app, key + "-after"), key)
    elif op == "一键出售":
        before = saved(app, key + "-before")
        pre = merchant.normalized(before)
        grid = merchant.grid(app, pre)
        money = merchant.balance(app, before)
        generation = bulk_sale.generation_id(s)
        if (
            key != s["id"] + "-bulk-" + generation
            or grid.cells != tuple(txn["before_cells"])
            or money is None
            or money != txn["before"]
        ):
            raise Blocked("一键出售前的格数、批号或金币不符")
        bulk_sale.confirm_batch(app, key, generation, pre, grid, money, recovery=True)
    else:
        raise Blocked("未支持该操作的回执核验")
