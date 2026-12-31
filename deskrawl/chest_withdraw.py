"""Identify one warehouse chest and verify its transfer into the backpack."""

import re
import uuid
from difflib import SequenceMatcher

import cv2
import numpy as np

from . import stash, town as town_ui, vision as vis
from .device import Blocked
from .farm import pause
from .itemcheck import exact_chest_count
from .lootreader import _runs
from .stash_policy import _compact, _footers, _header_rows, _ocr


def _valid(frame):
    return isinstance(frame, np.ndarray) and frame.shape == (*vis.SHAPE, 3) and frame.dtype == np.uint8


def _page(frame):
    # A chest hovered in the warehouse can cover its title. Its navigation,
    # both transfer buttons and the bag footer are below the floating card.
    if not _valid(frame) or not vis.role(frame):
        return None
    if not all(vis.near(frame, key, x, y, 4, cutoff) for key, x, y, cutoff in (
            ('take', 990, 1021, .82), ('store', 1087, 1022, .77), ('bankfoot', 1169, 1019, .86))):
        return None
    active = []
    for index in range(8):
        x = 1001 + 39 * index
        b, g, r = cv2.split(frame[968:1010, x-19:x+19])
        if np.count_nonzero((r > 140) & (g > 125) & (b < 78)) > 35:
            active.append(index + 1)
    return active[0] if len(active) == 1 else None


def candidate_groups(frame, evidence_dir=None):
    """Prioritise purple rune-marked chests; keep every remaining occupied slot."""
    if not _valid(frame) or town_ui.page(frame) is None:
        return [], []
    grid = stash.warehouse_grid(frame)
    if grid.count is None:
        return [], []
    likely, other = [], []
    for index in grid.occupied:
        tile = stash._tile(frame, grid.point(index)).astype(np.int16)
        blue, green, red = cv2.split(tile)
        magenta = (blue > 90) & (blue > green + 30) & (red > green + 25)
        group = likely if magenta[4:20].mean() > .28 and magenta[18:33].mean() > .13 else other
        group.append(index)
    return likely, other


def candidates(frame, evidence_dir=None):
    likely, other = candidate_groups(frame, evidence_dir)
    return likely + other


def _zero_price(frame, x, y):
    score, center = vis.locate(frame, 'freezero', (x-180, y-120, x-122, y-80))
    if center is None or score < .76:
        return False
    cx, cy = center
    if not (-157 <= cx-x <= -148 and -104 <= cy-y <= -95):
        return False
    ref = vis.template('freezero')
    samples = (cv2.getRectSubPix(frame, ref.shape[1::-1], (cx+dx, cy+dy))
               for dx in (-.75, -.25, 0, .25) for dy in (-.5, 0, .5))
    return (max(cv2.matchTemplate(s, ref, cv2.TM_CCOEFF_NORMED)[0,0] for s in samples) >= .90
            and frame[cy-6:cy+7,cx+13:x+159].max() < 92)


def _description(frame, l, r, t, b, reader):
    left, right = l+82, r-8
    top, bottom = t+84, b-76
    section = frame[top:bottom, left:right].astype(np.int16)
    if not section.size:
        return None
    ink = (section.min(2) >= 115) & (section.max(2) - section.min(2) < 50)
    lines = [frame[max(top,top+int(start)-3):min(bottom,top+int(end)+3),left:right]
             for start, end in _runs(ink.sum(1)>2) if 8 <= end-start <= 23]
    if not 2 <= len(lines) <= 10:
        return None
    texts = _ocr(reader, lines, (.82,)*len(lines))
    count = exact_chest_count(texts[-1])
    if not count or not all(texts[:-1]):
        return None
    return ''.join(texts[:-1]), count


def _plain(text):
    return re.sub(r'[^A-Za-z0-9\u3400-\u9fff]+', '', text)


def _chest_footers(frame,x,y):
    yield from _footers(frame,x,y)
    # On warehouse row four Unity places the metallic base rail one pixel
    # lower and much brighter. Localise that whole rail about the hovered
    # slot, requiring both dark borders and near-complete horizontal coverage.
    for bottom in range(y-34,y-30):
        band=frame[bottom-2:bottom+4,x-173:x+174].astype(np.int16)
        b,g,r=band[2].T
        rail=((r>=85)&(r<=135)&(r-b>=4)&(r-b<=35)&(abs(g-b)<=14)
              &(r-band[0,:,2]>=19)&(r-band[5,:,2]>=19))
        if rail.mean()>.97 and rail[:16].sum()>=15 and rail[-16:].sum()>=15:
            yield x-178,x+177,bottom


def inspect_card(frame, slot, reader):
    """Read the exact hovered source and its right-click withdrawal action."""
    from .chest_open import FREE_CHESTS
    if type(slot) is not int or not 0 <= slot < 50 or _page(frame) is None:
        return None
    grid = stash.warehouse_grid(frame)
    if grid.cells[slot] != 1:
        return None
    x, y = grid.point(slot)
    if not _zero_price(frame,x,y):
        return None
    for l, r, b in _chest_footers(frame,x,y):
        action, lock = _ocr(reader, [frame[b-52:b-26,l+28:l+129],
                                     frame[b-27:b-3,l+29:l+153]], (.93,.94))
        if (action, lock) != ('取回背包','标记为锁定'):
            continue
        for t in _header_rows(frame,l,r,b):
            if not 175 <= b-t <= 530:
                continue
            name, quality = _ocr(reader, [frame[t+5:t+42,l+45:r-40],
                                          frame[t+53:t+81,l+82:r-5]], (.90,.91))
            entry = FREE_CHESTS.get(_compact(name))
            if not entry or quality != entry[0]:
                continue
            # Correlate against the known free box description, not just its
            # zero sale price. Reject extra conditions added to the tooltip.
            body = _description(frame,l,r,t,b,reader)
            if not body:
                continue
            description, inside = body
            if re.search('钥匙|消耗|需要|花费|购买|支付|兑换', description):
                continue
            expected = _plain(entry[1])
            if expected:
                if SequenceMatcher(None,_plain(description),expected,autojunk=False).ratio() < .91:
                    continue
            elif name != '普通宝箱' or not vis.near(frame,'chestbody',x-93,y-196,5,.86):
                # The legacy free-box visual is also used by the bag-side
                # reader for ordinary chests whose description has no catalog entry.
                continue
            return dict(name=name, quality=quality, inside=inside)
    return None


def _unchanged(before, after, grid, skipped):
    for index in grid.occupied:
        if index == skipped:
            continue
        old, new = (stash._tile(frame,grid.point(index)) for frame in (before,after))
        if cv2.absdiff(old,new).mean() > .75 and (
                not stash._same_item(old,new) or cv2.absdiff(old[25:43,10:44],new[25:43,10:44]).mean() > 1.5):
            return False
    return True


def same_art(source,target):
    if stash._same_item(source,target):
        return True
    # The two 46.5-pixel grids can be half a texel out of phase on
    # both axes. Require the same complete illustration and palette.
    ref=cv2.GaussianBlur(source,(5,5),1)[5:-5,5:-5]
    image=cv2.GaussianBlur(target,(5,5),1)
    if ref.std()<18:
        return False
    for dy in (-.5,0,.5):
        for dx in (-.5,0,.5):
            patch=cv2.getRectSubPix(image,(35,35),(22+dx,22+dy))
            if (cv2.absdiff(ref,patch).mean()<6.5 and
                    cv2.matchTemplate(ref,patch,cv2.TM_CCOEFF_NORMED)[0,0]>.97):
                return True
    return False


def receipt(before, after, slot):
    """Return zero-based source and backpack destination for one unambiguous move."""
    if type(slot) is not int or not 0 <= slot < 50:
        return None
    page = _page(before)
    if not page or page != _page(after):
        return None
    a, b = (stash.warehouse_grid(frame) for frame in (before,after))
    p, q = (vis.scan_grid(frame,499,767) for frame in (before,after))
    if None in (a.count,b.count,p.count,q.count) or a.cells[slot]!=1 or b.cells[slot]!=0:
        return None
    if b.count!=a.count-1 or q.count!=p.count+1:
        return None
    if [i for i in range(50) if a.cells[i]!=b.cells[i]] != [slot]:
        return None
    changed = [i for i in range(60) if p.cells[i]!=q.cells[i]]
    if len(changed)!=1 or p.cells[changed[0]]!=0:
        return None
    dest=changed[0]
    if not (_unchanged(before,after,a,slot) and _unchanged(before,after,p,None)
            and same_art(stash._tile(before,a.point(slot)),stash._tile(after,p.point(dest)))):
        return None
    return dict(page=page,slot=slot,bag_slot=dest,
                before=dict(page=page,occupied=a.count,bag=p.count),
                after=dict(page=page,occupied=b.count,bag=q.count))


def reconcile(town, ctx):
    """Read an existing input receipt without sending a second click."""
    intent=ctx.get('intent') or {}
    if intent.get('kind')!='withdraw' or not re.fullmatch(r'chest-take-[a-f0-9]{32}',str(intent.get('label'))):
        raise Blocked('未找到取箱回执的原始记录')
    app=town.app
    label=intent['label']
    path=app.evidence/(label+'-before.png')
    if not path.is_file() or not path.stat().st_size:
        raise Blocked('取箱前截图缺失，保留现场')
    before=cv2.imdecode(np.fromfile(path,np.uint8),cv2.IMREAD_COLOR)
    after,info=town.stable_bank()
    result=receipt(before,after,intent['slot'])
    if (not result or result['after']!=info or result['before']!=intent['before'] or result['page']!=intent['page']
            or stash._quantity(stash._tile(after,vis.scan_grid(after,499,767).point(result['bag_slot'])),app.reader)!=1):
        app.evidence_frame(label+'-unsettled',after)
        raise Blocked('取箱后仓库原格与唯一新增背包格尚未核实')
    app.evidence_frame(label+'-after',after)
    return {**result, **intent['spec'], 'label':label}


def withdraw(town, slot, spec, ctx):
    """Submit one native right-click, persisting intent before the input."""
    app,dev = town.app,town.dev
    from .chest_open import supports
    if (town.s.get('chest_job') is not ctx or not supports(spec) or ctx.get('intent') or
            any(town.s.get(k) for k in ('pending_item','pending_deposit','pickup_intent','navigation_intent'))):
        raise Blocked('还有操作待核实，不能提交取箱')
    before,info=town.stable_bank()
    if not 0 <= info['bag'] < 60 or type(slot) is not int or not 0 <= slot < 50:
        raise Blocked('取箱前背包或仓库格位待核')
    grid=stash.warehouse_grid(before)
    if (grid.count!=info['occupied'] or grid.cells[slot]!=1 or _page(before)!=info['page']
            or app.last_count is not None and app.last_count!=info['bag']):
        raise Blocked('取箱前仓页或背包与记录不一致')
    pos=grid.point(slot)
    if stash._quantity(stash._tile(before,pos),app.reader)!=1:
        raise Blocked('取箱前未能确认源格为单个箱子')
    dev.check()
    if not dev.owns(pos):
        raise Blocked('仓库格被其他窗口遮挡')
    dev.hover(pos)
    pause(.36)
    expected={k:spec.get(k) for k in ('name','quality','inside')}
    def verify(f):
        return (_page(f)==info['page'] and inspect_card(f,slot,app.reader)==expected and
                stash._same_item(stash._tile(before,pos),stash._tile(f,pos),hover=True))
    hovered=app.frame()
    if not verify(hovered):
        raise Blocked('取回背包的物品卡、原格图标或锁定状态未核实')
    pause(.16)
    if not verify(app.frame()) or not stash._present(app,pos):
        raise Blocked('取箱前指针或物品卡发生变化')
    label='chest-take-'+uuid.uuid4().hex
    app.evidence_frame(label+'-before',before)
    app.evidence_frame(label+'-detail',hovered)
    intent=dict(kind='withdraw',label=label,slot=slot,page=info['page'],spec=expected,before=info)
    final=app.frame()
    if not verify(final) or not stash._present(app,pos):
        raise Blocked('取箱提交前窗口或原格发生变化')
    ctx['intent']=intent
    app.persist()
    dev.check()
    if not stash._present(app,pos) or not dev.ctrl.post_click(*pos,contact=1).wait().succeeded:
        raise Blocked('取箱提交结果待核')
    dev.sent()
    pause(.8)
    return reconcile(town,ctx)
