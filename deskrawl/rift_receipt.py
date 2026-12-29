"""Reconcile an interrupted v2 item transaction using its original screenshots."""

import re

import cv2
import numpy as np

from . import vision
from .device import Blocked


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
