"""Single warehouse chest use with receipts for both its original slot and the new loot."""
from __future__ import annotations

import re
import unicodedata
from uuid import uuid4

import cv2
import numpy as np

from . import desk_harvest, itemcheck, merchant, stash, town as town_ui, vision
from .device import Blocked, DATA, save
from .farm import pause


FREE_CHESTS = {
    "普通宝箱": ("普通宝箱", ""),
    "银色宝箱": ("优秀宝箱", "一个镀金箱子。打开后释放若干物品，有机会掉落高稀有度道具。"),
    "黄金宝箱": ("稀有宝箱", "一个装满战利品的镀金宝箱，打开后释放大量物品，有机会获得高稀有度的掉落物。"),
    "神话宝箱": ("稀有宝箱", "一个以符文封印、来自神话裂隙的宝箱。打开后可获得强力物品，并有机会掉落高稀有度的物品。"),
    "符文宝箱": ("稀有宝箱", "打开可获得随机符文。"),
    "英雄宝箱": ("稀有宝箱", "打开可获得金币和物品，并有机会获得高稀有度物品。"),
    "皇室宝箱": ("稀有宝箱", "一个满载金币与珍宝的皇室宝箱。打开后释放大量物品，有机会获得高稀有度的掉落物。"),
}
FREE_CHESTS["金色宝箱"] = FREE_CHESTS["黄金宝箱"]
for _boss in ("深渊利维坦", "南瓜王"):
    for _difficulty, _rarity in (("普通", "优秀"), ("噩梦", "稀有"), ("炼狱", "传奇")):
        FREE_CHESTS[f"{_boss}宝箱({_difficulty})"] = (_rarity + "宝箱", f"击败{_boss}获得的战利品。打开可获得金币和物品。")


def _compact(value):
    return "".join(unicodedata.normalize("NFKC", value).split()) if isinstance(value, str) else ""


def supports(spec):
    if not isinstance(spec, dict) or type(spec.get("inside")) is not int or not 1 <= spec["inside"] <= 9:
        return False
    known = FREE_CHESTS.get(_compact(spec.get("name")))
    return bool(known and _compact(spec.get("quality")) == known[0])


def _words(reader, patches):
    images = [cv2.resize(p.max(2), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC) for p in patches]
    return [(_compact(text), confidence) for text, confidence in reader._ocr(images)]


def _free_strip(frame, x, y):
    ref = vision.template("freezero")
    window = frame[y-112:y-85, x-174:x-123]
    smooth = lambda image: cv2.GaussianBlur(image, (3, 3), .75)
    score = cv2.minMaxLoc(cv2.matchTemplate(smooth(window), smooth(ref), cv2.TM_CCOEFF_NORMED))[1]
    rest = frame[y-108:y-91, x-133:x+153]
    return score >= .93 and np.count_nonzero(rest.max(2) > 125) < 3


def inspect_at(frame, x, y, spec, reader):
    """Read title, full use description, quantity, lock and zero-cost strip on the same card."""
    if (not supports(spec) or y < 340 or x < 184 or x+184 > frame.shape[1] or y >= frame.shape[0]
            or not _free_strip(frame, x, y)):
        return False
    name, kind = _compact(spec["name"]), _compact(spec["quality"])
    act, lock, count = _words(reader, [
        frame[y-89:y-58, x-150:x-86], frame[y-62:y-36, x-150:x-42],
        frame[y-139:y-114, x-98:x+166],
    ])
    if (act[0] != "使用" or act[1] < .93 or lock[0] != "标记为锁定" or lock[1] < .94
            or itemcheck.exact_chest_count(count[0]) != spec['inside'] or count[1] < .92):
        return False
    description = FREE_CHESTS[name][1]
    if not description:
        return False
    # The bottom line is the contents count. Read successive baselines upwards.
    expected = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]", "", description)
    suffix = ""
    for i in range(1, 6):
        cy = y - 127 - round(21.5*i)
        (line, score), = _words(reader, [frame[cy-10:cy+11, x-96:x+167]])
        plain = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]", "", line)
        suffix = plain + suffix
        if score < .86 or not plain or not expected.endswith(suffix):
            return False
        if suffix != expected:
            continue
        radius = 68 if len(name)<=5 else 170
        title, variant, tier = _words(reader, [
            frame[cy-94:cy-61, x-150:x+150], frame[cy-94:cy-60, x-radius:x+radius],
            frame[cy-50:cy-23, x-101:x+4],
        ])
        return (title[0] == variant[0] == name and max(title[1], variant[1]) >= .93
                and min(title[1], variant[1]) >= .85 and tier[0] == kind and tier[1] >= .90)
    return False


def _card(frame, slot, spec, reader):
    if spec["name"] in itemcheck.CHESTS:
        known = itemcheck.chest_card(frame, slot, reader)
        if (known and known.action == "使用" and not known.price and known.inside == spec["inside"]
                and (known.name, known.quality) == (spec["name"], spec["quality"])):
            return True
    return inspect_at(frame, *itemcheck.point(slot), spec, reader)


def _load(app, label):
    if not isinstance(label, str) or not re.fullmatch(r"[\w-]{1,160}", label):
        raise Blocked("仓库箱回执的截图标识无效")
    path = app.evidence / (label + ".png")
    if not path.is_file() or path.stat().st_size == 0:
        raise Blocked("仓库箱回执截图缺失")
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if image is None or image.shape != (*vision.SHAPE, 3):
        raise Blocked("仓库箱回执截图尺寸不符")
    return image


def _context(raw, shifted):
    if (merchant.shop(raw) or merchant.trade_menu(raw) or town_ui.right_panel(raw)
            or town_ui.channel(raw) or vision.lava(raw)):
        return False
    if shifted:
        return (vision.near(raw, "bagfoot", 1547, 990, 5, .78)
                and (raw[350:715:4,500:1170:4,2] > 18).mean() < .05)
    return merchant.opened_context(raw)


def _normalize(frame, shifted):
    return merchant.translated(frame) if shifted else frame


def _hovered_art(original, hovered):
    if stash._same_item(original, hovered, hover=True):
        return True
    # The backpack and bank can render the illustration on opposite halves
    # of a pixel. Fit only that half-pixel shift and a pale hover highlight.
    def sample(tile, dy):
        smoothed = cv2.GaussianBlur(tile[:38,4:41], (5,5), 1.15)
        return cv2.getRectSubPix(smoothed, (27,25), (18.,17.+dy)).reshape(-1,3).astype(np.float32)
    target = sample(hovered, 0)
    for dy in (-.5, 0, .5):
        source = sample(original, dy)
        variance = source.var(axis=0)
        if variance.min() < 100:
            continue
        gain = ((source-source.mean(0))*(target-target.mean(0))).mean(0) / variance
        bias = target.mean(0) - source.mean(0)*gain
        residual = (target-source*gain-bias).std(0)
        if (np.all((gain>=.75)&(gain<=.96)) and np.ptp(gain)<.14
                and np.all((bias>=16)&(bias<=40)) and residual.max()<5.2):
            return True
    return False


def _valid_spec(app, slot, spec, ctx):
    if any(app.session.get(k) for k in ("pending_item", "pending_deposit", "navigation_intent", "pickup_intent")):
        raise Blocked("已有物品或导航操作待核，开箱等待")
    if (app.session.get("chest_job") is not ctx or type(slot) is not int or not 0 <= slot < 60
            or not supports(spec) or type(spec.get("bag_slot")) is not int or spec["bag_slot"] != slot
            or not ctx.get("pending_boxes") or ctx["pending_boxes"][0] != spec
            or not isinstance(spec.get("label"), str)):
        raise Blocked("本批取仓回执与待开箱原格不符")


def _stable(app, shifted, park):
    first = merchant.park(app, shifted) if park else app.frame()
    pause(.22)
    second = app.frame()
    if not all(_context(raw, shifted) and town_ui.roof(raw) for raw in (first, second)):
        raise Blocked("等待城镇的一般背包与可见储物箱")
    a,b = (_normalize(f,shifted) for f in (first,second))
    first_grid, grid = (merchant.grid(app, f) for f in (a,b))
    if first_grid.cells != grid.cells or not itemcheck.previous_intact(a,b,first_grid.cells,grid.cells):
        raise Blocked("开箱背包连续两帧的物品格不一致")
    return second, b, grid


def open_one(town, slot, spec, ctx):
    app = town.app
    _valid_spec(app, slot, spec, ctx)
    if ctx.get("intent") or (DATA/"DISABLE_CHESTS").exists():
        raise Blocked("开箱已停用或有待核回执")
    source = _load(app, spec["label"]+"-after")
    if not town_ui.storage(source) or vision.scan_grid(source,499,767).cells[slot] != 1:
        raise Blocked("原始仓库画面未核实箱子进包")
    shifted = vision.near(app.frame(), "bagfoot", 1547, 990, 5, .78)
    original, before, grid = _stable(app, shifted, True)
    xy = itemcheck.point(slot)
    tile = stash._tile(before, xy)
    if (grid.count != app.last_count or grid.cells[slot] != 1
            or not stash._same_item(stash._tile(source, xy), tile)):
        raise Blocked("背包原格或图标与取仓回执不符")
    if 60 - grid.count < spec["inside"]:
        raise Blocked("剩余空格放不下箱内的全部物品")
    pos = merchant.shop_point(slot) if shifted else xy
    dev = app.dev
    dev.hover(pos)
    pause(.35)

    def verify():
        shot = app.frame()
        if not _context(shot, shifted) or not stash._present(app, pos):
            raise Blocked("开箱前鼠标或背包画面发生变化")
        normalized = _normalize(shot,shifted)
        if not _hovered_art(tile,stash._tile(normalized,xy)) or not _card(normalized,slot,spec,app.reader):
            raise Blocked("箱子的名称、用途、内含件数或未锁定状态待核")
        return shot

    detail = verify()
    label = "chest-open-" + uuid4().hex
    app.evidence_frame(label+"-before",original)
    app.evidence_frame(label+"-detail",detail)
    fresh = verify()
    ctx["intent"] = dict(kind="open", label=label, bag_slot=slot, spec=dict(spec),
                         shifted=shifted, before_count=grid.count)
    app.persist()
    dispatch = verify()
    if (not itemcheck.same_icon(itemcheck.icon(_normalize(fresh,shifted),slot),
                                itemcheck.icon(_normalize(dispatch,shifted),slot))
            or not stash._present(app,pos)):
        raise Blocked("发送前箱子图标或指针变化")
    if (DATA/"DISABLE_CHESTS").exists():
        raise Blocked("开箱已停用")
    if not dev.ctrl.post_click(*pos, contact=1).wait().succeeded:
        raise Blocked("仓库箱使用结果未知，等待核验")
    dev.sent()
    pause(.65)
    observed = app.frame()
    app.evidence_frame(label+"-banners",observed)
    return _settle(town,ctx,observed,park=True)


def _result_slots(before, after, slot, inside, reader):
    first, last = (vision.scan_grid(frame,499,767) for frame in (before,after))
    if (first.count is None or last.count is None or first.cells[slot]!=1
            or not first.count-1 <= last.count <= first.count-1+inside
            or not itemcheck.previous_intact(before,after,first.cells,last.cells,except_slot=slot)):
        raise Blocked("开箱后来源格之外的物品或容量变化待核")
    if last.cells[slot] and stash._same_item(stash._tile(before,itemcheck.point(slot)),stash._tile(after,itemcheck.point(slot))):
        raise Blocked("仓库箱仍可能在原格，等待开箱回执")
    delta = desk_harvest.changes(before,after,reader,replacement=slot)
    if not 1<=len(delta)<=inside:
        raise Blocked("开箱新增物品和堆叠未能与背包对应")
    slots=[i for i,(stacked,_) in delta.items() if not stacked]
    return slots, delta, last.count


def _settle(town,ctx,observed,*,park):
    app = town.app
    intent = ctx["intent"]
    label, slot, spec, shifted = (intent[k] for k in ("label","bag_slot","spec","shifted"))
    _valid_spec(app,slot,spec,ctx)
    initial = _load(app,label+"-before")
    before = _normalize(initial,shifted)
    current,after,grid = _stable(app,shifted,park)
    slots,delta,count = _result_slots(before,after,slot,spec["inside"],app.reader)
    if grid.count!=count or merchant.grid(app,before).count!=intent["before_count"]:
        raise Blocked("仓库开箱的前后计数待核")
    banner_items = desk_harvest._fresh(app.reader.read(observed),app.reader.read(initial))
    prior_result = app.evidence / (label+"-after.png")
    if not park and not banner_items:
        if not prior_result.is_file():
            raise Blocked("开箱回执缺少获得提示或已核实的结果截图")
        saved = _normalize(_load(app,label+"-after"), shifted)
        saved_grid = vision.scan_grid(saved,499,767)
        if (saved_grid.cells != grid.cells
                or not itemcheck.previous_intact(saved,after,saved_grid.cells,grid.cells)):
            raise Blocked("当前背包与原开箱结果截图不一致")
    amounts=[number for _,number in delta.values()]
    if not (len(delta)==spec["inside"] or len(banner_items)==spec["inside"]
            or (all(type(n) is int for n in amounts) and sum(amounts)==spec["inside"])):
        raise Blocked("箱子已使用，暂未核实全部掉落或堆叠")
    app.evidence_frame(label+"-after",current)
    save(app.evidence/(label+"-bag.png"),after[736:1068,462:956])
    detail = None
    if park:
        def detail(i,expected):
            try:
                return app.hover_harvest_detail(i,expected,after,shifted=shifted,label=label)
            except Blocked:
                return None
    items=desk_harvest.reconcile(before,after,app.reader,raw_before=initial,observed=observed,
                                 detail=detail,evidence=label+"-after.png",replacement=slot)
    return dict(label=label,bag_slot=slot,source_label=spec["label"],name=spec["name"],
                quality=spec["quality"],inside=spec["inside"],before_count=intent["before_count"],
                after_count=count,loot_slots=slots,items=items,banner_items=banner_items,shifted=shifted)


def recover_open(town, ctx):
    """Read the outstanding result. Never click or hover during recovery."""
    intent=ctx.get("intent")
    if not isinstance(intent,dict) or intent.get("kind")!="open":
        raise Blocked("没有可核对的仓库开箱操作")
    app=town.app
    label=intent["label"]
    observed=(_load(app,label+"-banners") if (app.evidence/(label+"-banners.png")).is_file()
              else app.frame())
    return _settle(town,ctx,observed,park=False)
