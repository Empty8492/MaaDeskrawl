"""One authorised backpack item per storage transfer, with pixel receipts."""
from __future__ import annotations

import re
from contextlib import nullcontext

import cv2
import numpy as np

from . import vision as vis
from .device import Blocked, DATA, USER, ct, wt
from .farm import pause
from .itemcheck import origin, point, previous_intact


def planned(session, slot, category):
    """A merchant review alone cannot add an existing item to this trip."""
    key = str(slot)
    plan = session.get('stash_plan')
    entry = plan.get(key) if isinstance(plan, dict) else None
    if not isinstance(entry, dict) or type(slot) is not int or not 0 <= slot < 60:
        return None
    name, kind, source = (entry.get(k) for k in ('name', 'quality', 'source_key'))
    if (not all(isinstance(v, str) and v for v in (name, kind, source))
            or source != session.get('new_slots', {}).get(key)
            or not category(name, kind)):
        return None
    return entry


def _present(app, pos):
    app.dev.check()
    cursor = wt.POINT()
    target = app.dev.point(pos)
    return (USER.GetCursorPos(ct.byref(cursor)) and abs(cursor.x-target.x) <= 4
            and abs(cursor.y-target.y) <= 4 and app.dev.owns(pos))


def _tile(frame, xy):
    x, y = xy
    return frame[y-22:y+23, x-22:x+23]


def _same_item(first, second, *, hover=False):
    # Compare the item illustration away from the quantity and corner badges.
    def smooth(tile):
        return cv2.GaussianBlur(tile[7:29, 8:37], (3, 3), .75)
    a, b = smooth(first), smooth(second)
    interior = a[2:-2, 2:-2]
    if interior.std() < 10:
        return False
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(b, interior, cv2.TM_CCOEFF_NORMED))
    target = b[y:y+interior.shape[0], x:x+interior.shape[1]]
    if score >= .86 and cv2.absdiff(interior, target).mean() < 12:
        return True
    if not hover or score < .96:
        return False
    # The inventory applies a pale tint to the item under the pointer.
    # Only compare through that tint when acquiring a hover, never for receipts.
    delta = target.astype(np.float32) - interior
    shifts = delta.mean(axis=(0, 1))
    if np.all((shifts >= 0) & (shifts <= 38)) and delta.std(axis=(0, 1)).max() < 9:
        return True
    # Unity also blends a translucent highlight. With a bright accent on
    # dark metal that reduces contrast instead of adding a uniform offset.
    # Require a close spatial match and a plausible blend in every channel.
    if score < .985:
        return False
    source = interior.astype(np.float32).reshape(-1,3)
    sample = target.astype(np.float32).reshape(-1,3)
    mean = source.mean(axis=0)
    variance = source.var(axis=0)
    if variance.min() < 64:
        return False
    # On strongly saturated art (e.g. gold), Unity's white hover tint is
    # nonlinear in screen RGB. Check the fixed 4% blend in linear light,
    # rather than permitting a larger arbitrary gain or per-channel offset.
    if score >= .995:
        residual = np.abs(np.sqrt(.96 * source**2 + .04 * 255**2) - sample)
        if residual.mean(axis=0).max() < 2 and residual.max() < 11:
            return True
    gain = ((source-mean)*(sample-sample.mean(axis=0))).mean(axis=0) / variance
    bias = sample.mean(axis=0)-gain*mean
    error = (sample-source*gain-bias).std(axis=0)
    return bool(np.all((gain >= .65) & (gain <= 1.01)) and np.ptp(gain)<.14
                and np.all((bias >= 5) & (bias <= 48)) and error.max()<6)


def _quantity(tile, reader):
    """Require two equal numeric readings, or a clearly empty number area."""
    patch = tile[25:43, :44].astype(np.int16)
    low, high = patch.min(axis=2), patch.max(axis=2)
    white = (low > 138) & (high - low < 28)
    if np.count_nonzero(white[:, 30:43]) < 4:
        return 1
    _, _, stats, _ = cv2.connectedComponentsWithStats(white.astype(np.uint8))
    pieces = sorted(((x, y, x+w, y+h) for x, y, w, h, area in stats[1:]
                     if 9 <= h <= 16 and 2 <= w <= 13 and area >= 14 and 11 <= y+h <= 16),
                    reverse=True)
    if not pieces or not 38 <= pieces[0][2] <= 43:
        return None
    left, top, right, bottom = pieces[0]
    for x, y, end, base in pieces[1:]:
        if not -1 <= left-end <= 3 or abs(base-bottom) > 2:
            break
        left, top, bottom = x, min(top, y), max(base, bottom)
    if left < 1:
        return None
    letter = white[top:bottom, left:right].astype(np.uint8)*255
    gray = np.clip((low[top:bottom, left:right] - 70)*2, 0, 255).astype(np.uint8)
    images = [np.pad(cv2.resize(im, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
                     ((4, 4), (5, 5))) for im in (letter, gray)]
    raw = reader._ocr(images)
    votes = [int(v) for v, confidence in raw
             if confidence >= .92 and re.fullmatch(r'[1-9]\d{0,5}', v)]
    if len(votes) == 2 and votes[0] == votes[1]:
        return votes[0]
    # A tight crop can turn the tail of a digit into punctuation. Never
    # strip it and accept the result. Require a fresh full-corner consensus.
    if len(raw)!=2 or left<31 or np.count_nonzero(white[:14,:31])>3:
        return None
    (digit,score),(other,weak)=sorted(raw,key=lambda vote:vote[1],reverse=True)
    if (not re.fullmatch(r'[2-9]',digit) or score<.97 or weak>=.92
            or other!=digit+'.' or np.count_nonzero(low[:,30:43]>210)<18):
        return None
    corner=low[:,30:43]
    neutral=high[:,30:43]-corner<28
    broad=[((corner>limit)&neutral).astype(np.uint8)*255 for limit in (160,179)]
    broad.append(np.clip((corner-70)*2,0,255).astype(np.uint8))
    reread=reader._ocr([np.pad(cv2.resize(im,None,fx=3,fy=3,interpolation=cv2.INTER_CUBIC),
                               ((4,4),(5,5))) for im in broad])
    if len(reread)==3 and all(text==digit and confidence>=.97 for text,confidence in reread):
        return int(digit)
    return None


def warehouse_grid(frame):
    return vis.scan_grid(frame, 1009, 733, 5)


def _same_page(a, b):
    first, second = warehouse_grid(a), warehouse_grid(b)
    if first.count is None or first.cells != second.cells:
        return False
    for i in first.occupied:
        p, q = _tile(a, first.point(i)), _tile(b, second.point(i))
        if cv2.absdiff(p, q).mean() > 1 and (
                not _same_item(p, q) or cv2.absdiff(p[25:43], q[25:43]).mean() > 1.5):
            return False
    return True


def _bag_moved(before, after, slot):
    bag0, bag1 = (vis.scan_grid(f, 499, 767) for f in (before, after))
    if None in (bag0.count, bag1.count) or bag0.cells[slot] != 1:
        return False
    expected = list(bag0.cells)
    expected[slot] = 0
    return tuple(expected) == bag1.cells and previous_intact(before, after, bag0.cells, bag1.cells, slot)


def receipt(before, after, slot, reader):
    """Return destination and quantity only for one uniquely observed move."""
    st0, st1 = (warehouse_grid(f) for f in (before, after))
    if None in (st0.count, st1.count) or not _bag_moved(before, after, slot):
        return None
    source = _tile(before, point(slot))
    added, stacks = [], []
    units = _quantity(source, reader)
    for i, (old, new) in enumerate(zip(st0.cells, st1.cells)):
        if not old and not new:
            continue
        target0, target1 = (_tile(f, st0.point(i)) for f in (before, after))
        if not new:
            return None
        if not old:
            if not _same_item(source, target1):
                return None
            added.append(i)
            continue
        if cv2.absdiff(target0, target1).mean() > .75 and not _same_item(target0, target1):
            return None
        # An unrelated stack changing, or two stacks changing together, leaves
        # no defensible destination for this transfer.
        digits0, digits1 = target0[25:43, 10:44], target1[25:43, 10:44]
        if cv2.absdiff(digits0, digits1).mean() > 1.5:
            if not _same_item(source, target1) or units is None:
                return None
            n0, n1 = _quantity(target0, reader), _quantity(target1, reader)
            if n0 is None or n1 is None or n1 - n0 != units:
                return None
            stacks.append(i)
    if len(added) + len(stacks) != 1:
        return None
    if added:
        i = added[0]
        dest_units = _quantity(_tile(after, st1.point(i)), reader)
        units = units if units is not None and units == dest_units else None
        return dict(destination=i+1, increase=1, units=units, stacked=False)
    return dict(destination=stacks[0]+1, increase=0, units=units, stacked=True)


def _with_page(frame, directory, prefix, number):
    path = directory / f'{prefix}-page{number}.png'
    if not path.is_file():
        return None
    crop = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if crop is None or crop.shape != (443, 509, 3):
        return None
    result = frame.copy()
    result[625:1068, 965:1474] = crop
    return result


def _other_page(town, before, after, now, slot, label):
    """Some materials merge on another page. Read every page, never re-click an item."""
    app, session = town.app, town.s
    if not _bag_moved(before, after, slot) or not _same_page(before, after):
        raise Blocked('原格及当前仓页变化不符合单件转移')
    snapshots = session.get('stash_snapshots', {})
    if set(snapshots) != {str(i) for i in range(1, 9)}:
        raise Blocked('缺少仓页原始画面，不能核实跨页转移')
    prefix = label+'-check'
    pages = town.available_pages(now, prefix)
    if set(pages) != set(snapshots):
        raise Blocked('跨页转移后仓页计数不全')
    matches = []
    for number in range(1, 9):
        key = str(number)
        original = _with_page(before, app.evidence, snapshots[key], number)
        latest = _with_page(after, app.evidence, prefix, number)
        if original is None or latest is None:
            raise Blocked('缺少转移前后仓页画面')
        old_count = session['stash_pages'][key]
        if warehouse_grid(original).count != old_count or warehouse_grid(latest).count != pages[key]:
            raise Blocked('仓页计数与可见格子不一致')
        if _same_page(original, latest):
            continue
        change = receipt(original, latest, slot, app.reader)
        if change is None or pages[key]-old_count != change['increase']:
            raise Blocked('另一仓页发生了无法归属的变化')
        matches.append((number, change))
    if len(matches) != 1:
        raise Blocked('没有唯一可确认的目标物品或堆叠')
    number, change = matches[0]
    session['stash_snapshots'] = dict.fromkeys(pages, prefix)
    return number, change


def _stash_card(frame, slot, entry, reader, page_no):
    from .town import right_panel, highlighted_page
    from .stash_policy import read_stash_card, stash_category
    if not right_panel(frame) or highlighted_page(frame) != page_no:
        return None
    card = read_stash_card(frame, slot, reader)
    if (card is None or card.name != entry['name'] or card.quality != entry['quality']
            or card.action != '存入仓库' or not stash_category(card.name, card.quality)):
        return None
    return card


def _skip(town, slot, entry, reason):
    session = town.s
    session.setdefault('stash_skipped', []).append(dict(slot=slot+1, **entry, reason=reason))
    session['stash_plan'].pop(str(slot), None)
    town.app.persist()
    town.app.db.note(f"留在背包 · 第 {slot+1} 格 · {entry.get('name','名称待核')} · {reason}")


def deposit_sealed(town, before, info, slot, *, expected_name=None):
    """Inspect one new slot in storage. Never use a chest or touch old gear."""
    from . import daily_chests, protected_bag
    from .stash_policy import read_stash_card, stash_category, SEALED_CHEST
    from .town import storage, highlighted_page
    app, s = town.app, town.s
    if (type(slot) is not int or not 0 <= slot < 60 or daily_chests.enabled()
            or slot in s.get('baseline', []) or slot in s.get('protected_baseline', [])
            or not s.get('new_slots', {}).get(str(slot)) or s.get('bag_rearranged')
            or any(s.get(k) for k in ('pickup_intent','navigation_intent','pending_item',
                                      'pending_deposit','field_burst','stash_plan'))
            or (s.get('chest_job') or {}).get('intent')):
        return False
    if (not storage(before) or highlighted_page(before) != info['page']
            or info['bag'] != app.last_count or info['occupied'] >= 50
            or s.get('stash_pages', {}).get(str(info['page'])) != info['occupied']
            or warehouse_grid(before).count != info['occupied']):
        raise Blocked('宝箱入库前仓页或剩余格数变化')
    if not origin(app,slot,before) or protected_bag.locked(before,slot):
        return False
    pos = point(slot)
    app.dev.hover(pos)
    pause(.45)
    hovered = app.frame()
    if not _present(app,pos) or highlighted_page(hovered) != info['page']:
        raise Blocked('宝箱悬停位置或仓页变化')
    card = read_stash_card(hovered,slot,app.reader)
    if (not card or card.action != '存入仓库' or (expected_name and card.name != expected_name)
            or stash_category(card.name,card.quality) not in (SEALED_CHEST,'神话宝箱原样入库')):
        return False
    entry = dict(name=card.name,quality=card.quality,source_key=s['new_slots'][str(slot)])
    s['stash_plan'] = {str(slot): entry}
    app.persist()
    _one(town,before,info,slot,entry)
    return app.last_count == info['bag']-1 and not s.get('pending_deposit')


def _one(town, before, info, slot, entry):
    from . import daily_chests
    from .stash_policy import stash_category, SEALED_CHEST
    app, session, pos = town.app, town.s, point(slot)
    dev = app.dev
    if (session.get('pending_item') or session.get('pending_deposit') or
            planned(session, slot, stash_category) != entry):
        raise Blocked('计划或来源已变化，未开始单件入库')
    sealed=stash_category(entry['name'],entry['quality'])==SEALED_CHEST
    if sealed and (daily_chests.enabled() or slot in session.get('protected_baseline',[])
                   or slot in session.get('baseline',[]) or session.get('bag_rearranged')
                   or session.get('pickup_intent') or session.get('navigation_intent')):
        return _skip(town,slot,entry,'开箱设置、物品来源或保护状态不允许此次入库')
    if (info['bag'] != app.last_count or warehouse_grid(before).count != info['occupied']
            or vis.scan_grid(before, 499, 767).cells[slot] != 1):
        raise Blocked('入库前容量或占用不一致')
    if not origin(app, slot, before):
        _skip(town, slot, entry, '未核实本趟新增物品的原格与图标')
        return
    dev.check()
    if not dev.owns(pos):
        _skip(town, slot, entry, '格位被遮挡')
        return
    dev.hover(pos)
    pause(.38)
    hovered = app.frame()
    card = _stash_card(hovered, slot, entry, app.reader, info['page'])
    if card is None:
        app.evidence_frame(f"stash-unverified-{slot+1}", hovered)
        _skip(town, slot, entry, '仓库中的品级、锁定或存入动作未能独立确认')
        return
    label = 'stash-' + str(len(session.get('receipts', [])) + 1)
    app.evidence_frame(label+'-before', before)
    app.evidence_frame(label+'-detail', hovered)
    pause(.16)
    final = app.frame()
    if not _present(app, pos):
        raise Blocked('入库前鼠标或窗口已变化，未点击')
    if _stash_card(final, slot, entry, app.reader, info['page']) != card:
        return _skip(town,slot,entry,'入库前物品卡或仓页变化，未点击')
    if not _same_item(_tile(before, pos), _tile(final, pos), hover=True):
        return _skip(town,slot,entry,'入库前悬停图标无法核实，未点击')
    if not _same_item(_tile(hovered, pos), _tile(final, pos)):
        return _skip(town,slot,entry,'入库前两帧悬停图标不一致，未点击')
    dispatch = app.frame()
    if (_stash_card(dispatch, slot, entry, app.reader, info['page']) != card or
            not _same_item(_tile(final, pos), _tile(dispatch, pos)) or
            not _present(app, pos)):
        raise Blocked('入库键发送前失去目标窗口')
    # Serialize a new sealed-chest transfer with preference saves. Existing
    # receipts must remain verifiable even if the user subsequently opts in.
    with daily_chests.permit_click() if sealed else nullcontext(False) as opening:
        if opening:
            return _skip(town,slot,entry,'已开启自动开箱，取消尚未提交的宝箱入库')
        dev.check()
        if not _present(app,pos) or planned(session,slot,stash_category)!=entry:
            raise Blocked('入库前来源或鼠标已变化')
        session['pending_deposit'] = dict(label=label, slot=slot+1, page=info['page'],
                                          before=info, **entry)
        app.persist()
        dev.check()
        if not dev.ctrl.post_click(*pos, contact=1).wait().succeeded:
            raise Blocked('单件入库返回未知，保留记录，不重发')
    dev.sent()
    pause(.9)
    confirm_deposit(town,before,info,slot,entry,card,label)


def confirm_deposit(town,before,info,slot,entry,card,label):
    """Read and correlate bag and destination evidence after an existing intent."""
    app,session=town.app,town.s
    after, now = town.stable_bank()
    app.evidence_frame(label+'-after', after)
    if now['page'] != info['page'] or now['bag'] != info['bag']-1:
        raise Blocked('单件入库后来源格、仓页或容量不符，保留现场')
    pages = session['stash_pages']
    dest = now['page']
    outcome = receipt(before, after, slot, app.reader)
    if not outcome:
        dest, outcome = _other_page(town, before, after, now, slot, label)
    else:
        from .device import save
        if now['occupied']-info['occupied'] != outcome['increase']:
            raise Blocked('目标格变化与仓页计数不符')
        save(app.evidence / f'{label}-page{dest}.png', after[625:1068, 965:1474])
        session['stash_snapshots'][str(dest)] = label
    dest0 = dict(info, page=dest, occupied=pages[str(dest)])
    dest1 = dict(now, page=dest, occupied=dest0['occupied']+outcome['increase'])
    step = dict(label=label, before=dest0, after=dest1, freed=1, name=card.name,
                quality=card.quality, source_key=entry['source_key'], source_slot=slot+1,
                pages_before={str(dest):dest0['occupied']},
                pages_after={str(dest):dest1['occupied']}, **outcome)
    if app.db.event('store', step, session['id']+label):
        quantity = f" ×{outcome['units']}" if outcome['units'] is not None else ''
        app.db.note(f"已核实入库 · {card.name}{quantity} · 背包第 {slot+1} 格 → "
                    f"仓库第 {dest} 页第 {outcome['destination']} 格")
    session.setdefault('receipts', []).append(step)
    session['new_slots'].pop(str(slot), None)
    session['stash_plan'].pop(str(slot), None)
    pages[str(dest)] = dest1['occupied']
    # Before declaring every page full, read all current counters once again.
    if min(pages.values()) == 50:
        session.pop('stash_pages')
    session.pop('pending_deposit')
    app.last_count = now['bag']
    app.persist()


def run_bank(town, frame):
    from .town import storage, right_panel, PARK, confirmed_full
    from .stash_policy import stash_category
    app, session = town.app, town.s
    if session.get('pending_deposit') or session.get('pending_item'):
        return town.hold('已有未确认物品操作，禁止再次提交')
    if session.get('merchant_checked') is not True or not isinstance(session.get('stash_plan'), dict):
        return town.hold('缺本趟白名单审查记录；旧版进度不能直接开始存仓')
    if (right_panel(frame) and not storage(frame)
            and vis.near(frame, 'bagfoot', 812, 1028, 5, .74)):
        # A comparison tooltip can hide the role header. Unity updates
        # pointer hit testing only after movement. Never click to dismiss it.
        town.dev.hover(PARK)
        pause(.4)
        if not town.dev.owns(PARK):
            raise Blocked('仓库标题被遮挡')
        frame = app.frame()
    if not storage(frame):
        return town.wait_state('等候完整仓库面板与背包')
    baseline, info = town.stable_bank()
    if info['bag'] != app.last_count:
        return town.hold('仓库背包占用与本趟来源记录不一致')
    if 'stash_pages' not in session:
        prefix = 'stash-bank-'+str(session.get('batch', 0))+'-'+str(len(session.get('receipts', [])))
        pages = town.available_pages(info, prefix)
        session['stash_pages'] = pages
        session['stash_snapshots'] = dict.fromkeys(pages, prefix)
        app.persist()
        baseline, info = town.stable_bank()
    pages = session['stash_pages']
    if confirmed_full(pages):
        session['no_space'] = True
        app.db.note('8 个仓页均满，交回原生续战。')
        return town.close_bank(baseline, info)
    if not any(value < 50 for value in pages.values()):
        return town.hold('可读仓页均已满，但未核实全部仓页，保留现场')
    plan = session['stash_plan']
    for key in list(plan):
        idx = int(key) if isinstance(key, str) and key.isascii() and key.isdecimal() else -1
        if key != str(idx) or not planned(session, idx, stash_category):
            plan.pop(key)
            app.db.note('保留未经核实的计划项 · 背包格标识 '+str(key))
    if not plan:
        session['stash_reviewed'] = True
        if info['bag'] == 60:
            # v2 can safely leave the bank and resume native combat.
            # The legacy tool has no independent travel-only branch.
            if not callable(getattr(type(town), 'leave_full_bag', None)):
                return town.hold('背包仍满，未发现可核实的入库目标或可用空间')
            return town.leave_full_bag(baseline,info)
        return town.close_bank(baseline, info)
    usable = [int(k) for k, value in pages.items() if value < 50]
    selected = info['page'] if info['page'] in usable else min(usable, key=lambda i: pages[str(i)])
    if info['page'] != selected:
        town.change_page(selected)
        baseline, info = town.stable_bank()
    if info['page'] != selected or info['occupied'] != pages[str(selected)]:
        return town.hold('仓页占用与刚才的逐页扫描不同')
    slot = min(map(int, plan))
    try:
        _one(town, baseline, info, slot, plan[str(slot)])
    except Blocked as exc:
        from .farm import action_guard
        if not town.dev.front() or (action_guard.get() is None and (DATA/'PAUSE').exists()
                                    and not session.get('pending_deposit')):
            raise
        return town.hold(str(exc))
