"""Full-backpack visual harvest receipts. Ledger slots are one-based."""
from collections import Counter
from pathlib import Path
import re
import time

import cv2
import numpy as np

from .device import Blocked
from . import tbh_vision as V
from .tbh_inventory import BAG_SCROLL, wheel

QUALITIES = ('普通','罕见','稀有','传奇','不朽','至宝','奥秘','超凡','天界','神圣','宇宙')
UNKNOWN = '待核'


def _repeated_sprite_pixels(patch):
    same_rows = np.all(patch[1:] == patch[:-1], axis=(1, 2))
    same_columns = np.all(patch[:, 1:] == patch[:, :-1], axis=(0, 2))
    return np.count_nonzero(same_rows) >= 6 and np.count_nonzero(same_columns) >= 5


def _quantity_ocr(masks, reader, confidence, pattern):
    images = []
    for mask in masks:
        glyph = np.pad(mask, ((3, 3), (4, 4)))
        images.extend(cv2.resize(glyph, None, fx=scale, fy=scale) for scale in (3, 4))
    votes = reader._ocr(images)
    if len(votes) != len(images):
        return None
    value = votes[0][0]
    if re.fullmatch(pattern, value) and all(text == value and score >= confidence for text, score in votes):
        return int(value)
    return None


def _retry_single_digit(roi, neutral, anchor, reader):
    left, top, right, _ = anchor
    if left < 29 or not 3 <= top <= 5 or right > 37:
        return None
    # The sprite must still be intact where a preceding digit would be drawn.
    if not _repeated_sprite_pixels(roi[3:15, 19:27]):
        return None

    corner = roi[3:15, 28:37]
    ink = neutral[3:15, 28:37]
    if np.count_nonzero(ink >= 245) < 2 or _repeated_sprite_pixels(corner):
        return None
    # Keep the whole digit box, including faint strokes beyond the core mask.
    binary = (ink >= 110).astype(np.uint8) * 255
    gray = np.clip((ink - 85) * 3, 0, 255).astype(np.uint8)
    return _quantity_ocr((binary, gray), reader, .97, r'[2-9]')


def _read_spaced_badge(neutral, mask, parts, bounds, reader):
    x, y, right, bottom = bounds
    if x < 29 or not 3 <= y <= 5:
        return False, None
    last_core = np.count_nonzero(neutral[y:bottom, x:right] >= 245)
    # A narrow 1 can leave four columns, or five between two narrow ones.
    for left, top, end, base in parts:
        twin = x - end == 5 and right - x <= 4
        if (x - end != 4 and not twin) or end - left > 4 or abs(top - y) > 1 or abs(base - bottom) > 1:
            continue
        if not twin and last_core < 2:
            continue
        if np.count_nonzero(neutral[top:base, left:end] >= 245) < 2:
            continue
        if (neutral[2:15, max(0, left - 8):left] >= 110).any():
            continue
        if _quantity_ocr((mask[top:base, left:end] * 255,), reader, .98, r'1') != 1:
            if twin and last_core < 2:
                return True, None
            continue
        if last_core < 2:
            # The dim second 1 must agree on its own before checking the complete badge.
            last_mask = mask[y:bottom, x:right] * 255
            if last_core != 1 or _quantity_ocr((last_mask,), reader, .98, r'1') != 1:
                return True, None
        rows = slice(min(top, y) - 1, max(base, bottom))
        ink = neutral[rows, left:right]
        gray = np.clip((ink - 85) * 3, 0, 255).astype(np.uint8)
        masks = (mask[rows, left:right] * 255, gray)
        return True, _quantity_ocr(masks, reader, .98, '11' if twin else r'1[0-9]')
    return False, None


def read_quantity(tile, reader):
    roi = tile[26:42, 3:42].astype(np.int16)
    minimum = roi.min(2)
    neutral = np.where(roi.max(2) - minimum < 38, minimum, 0)
    mask = (neutral >= 150).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    parts = [(x, y, x + w, y + h) for x, y, w, h, area in stats[1:]
             if 7 <= h <= 14 and 2 <= w <= 24 and 12 <= y + h <= 15 and area >= 7]
    last = [p for p in parts if 34 <= p[2] <= 38]
    if len(last) != 1:
        if not last and not mask[2:15, 34:38].any():
            # A native digit interrupts the pixel runs of the scaled item sprite.
            same_columns = all(np.array_equal(roi[3:15, c], roi[3:15, c + 1])
                               for c in (29, 30, 32, 34, 35))
            pale_corner = neutral[3:15, 27:38].max() < 225
            if same_columns or (pale_corner and _repeated_sprite_pixels(roi[3:15, 27:38])):
                return 1
        return None if mask[10:15, 30:38].sum() > 2 else 1
    x, y, r, b = last[0]
    for a, c, d, e in sorted(parts, reverse=True):
        if d <= x and x - d <= 3 and abs(e - b) <= 2:
            x, y, b = a, min(y, c), max(b, e)
    spaced, amount = _read_spaced_badge(neutral, mask, parts, (x, y, r, b), reader)
    if spaced:
        # An uncertain two-digit badge cannot safely fall back to its last digit.
        return amount
    value = _quantity_ocr((mask[y:b, x:r] * 255,), reader, .91, r'[1-9]\d{0,6}')
    if value is not None:
        return value
    return _retry_single_digit(roi, neutral, last[0], reader)


def same_art(a,b):
    # Ignore the quantity, top-right marker and bottom-right red cross.
    return (cv2.absdiff(a[6:26,5:37],b[6:26,5:37]).mean()<4 and
            cv2.absdiff(a[26:38,5:22],b[26:38,5:22]).mean()<4)


def save_snapshot(worker,cells,tiles):
    if len(cells)!=104 or len(tiles)!=104:
        raise Blocked('整包快照不完整')
    sheet=np.zeros((15*46,7*45,3),np.uint8)
    for i,(occupied,tile) in enumerate(zip(cells,tiles)):
        y,x=(i//7)*46,(i%7)*45
        sheet[y:y+45,x:x+45]=tile
        sheet[y+45,x:x+45]=255 if occupied else 0
    return worker.evidence('背包全格',sheet)


def load_snapshot(root,filename):
    if not isinstance(filename,str):return None
    p=(Path(root)/filename).resolve()
    if p.parent!=(Path(root)/'evidence').resolve() or not p.is_file():return None
    im=cv2.imdecode(np.fromfile(p,np.uint8),1)
    if im is None or im.shape!=(15*46,7*45,3):return None
    cells=[]; tiles=[]
    for i in range(104):
        y,x=(i//7)*46,(i%7)*45
        cells.append(bool(im[y+45,x,0]))
        tiles.append(im[y:y+45,x:x+45])
    return tuple(cells),tiles


def inventory_changes(pre,post,reader):
    """Pair retained slots, then cancel transfers and splits of identical artwork."""
    c0,t0=pre
    c1,t1=post
    if not (len(c0)==len(t0)==len(c1)==len(t1)):
        raise ValueError('前后背包容量不一致')
    gains=[];losses=[]
    for i,(old,new) in enumerate(zip(c0,c1)):
        if not old and not new:continue
        a,b=t0[i],t1[i]
        if old and new and same_art(a,b):
            if np.array_equal(a[27:41,3:42], b[27:41,3:42]):continue
            n0,n1=read_quantity(a,reader),read_quantity(b,reader)
            if None in (n0,n1):
                if cv2.absdiff(a[28:41,30:40], b[28:41,30:40]).mean()>5:
                    gains.append([i,b,None,True])
                continue
            if n1>n0:gains.append([i,b,n1-n0,True])
            if n1<n0:losses.append([a,n0-n1])
        else:
            if old:losses.append([a,read_quantity(a,reader)])
            if new:gains.append([i,b,read_quantity(b,reader),False])
    result=[]
    for i,tile,qty,stacked in gains:
        for loss in losses:
            if loss[1]==0 or not same_art(tile,loss[0]):continue
            if qty is None or loss[1] is None:
                qty=None
                break
            removed=min(qty,loss[1])
            qty-=removed
            loss[1]-=removed
            if not qty:break
        if qty!=0:result.append(dict(slot=i+1,count=qty,stacked=stacked))
    return result


def visible_snapshot(frame):
    """Recover the visible 21 cells in a historic top-of-bag receipt.

    Verified native scan returns to the top before saving an opening receipt.
    Frames taken during scrolling should not be passed to this function.
    """
    if frame is None:return None
    o=V.hero(frame)
    if o is None:return None
    x,y=V.offset(o,(434,569))
    occupied=V.grid(frame,x,y,3)
    if occupied is None or V.locate(frame,'bag-end',(x+290,y-12,x+352,y+150),.92):
        return None
    return occupied,[frame[y+r*50:y+r*50+45,x+c*50:x+c*50+45].copy()
                     for r in range(3) for c in range(7)]


def replay_visible(before_path,after_path,reader):
    def load(path):
        p=Path(path)
        return visible_snapshot(cv2.imdecode(np.fromfile(p,np.uint8),1)) if p.is_file() else None
    pre,post=load(before_path),load(after_path)
    if pre is None or post is None:return []
    # Historic pairs omit rows 4 to 15. If a visible slot was removed or
    # sorted, an apparent top-row gain could have come from the hidden part.
    if any(old and (not new or not same_art(pre[1][i],post[1][i]))
           for i,(old,new) in enumerate(zip(pre[0],post[0]))):
        return []
    return [dict(**delta,icon=post[1][delta['slot']-1],before=(
                read_quantity(pre[1][delta['slot']-1],reader) if pre[0][delta['slot']-1] else 0),
                 after=read_quantity(post[1][delta['slot']-1],reader))
            for delta in inventory_changes(pre,post,reader)]


def valid_name(name):
    return (isinstance(name,str) and 2<=len(name)<=56 and bool(re.search(r'[\u3400-\u9fff]',name))
            and not name.startswith(('之','获得','系统','已装备')) and name not in ('待核','名称待核')
            and '\ufffd' not in name and name.count('(')==name.count(')'))


def verified_text(reader,patch):
    if not patch.size:return ''
    gray=patch.max(2)
    votes=reader._ocr([cv2.resize(gray,None,fx=s,fy=s) for s in (2,3)])
    if len(votes)==2 and min(v[1] for v in votes)>=.88 and votes[0][0]==votes[1][0]:
        return votes[0][0].strip()
    # Coloured quality ribbons alter the background luminance. Remove
    # the per-row background and crop to the full visible glyph extent.
    signal=np.max(np.abs(patch.astype(np.int16)-np.median(patch,axis=1)[:,None,:]),axis=2)
    ys,xs=np.where(signal>max(26,signal.max()*.29))
    if len(xs)<12:return ''
    cropped=signal[max(0,min(ys)-2):max(ys)+3,max(0,min(xs)-3):max(xs)+4].astype(np.uint8)
    checks=reader._ocr([cv2.resize(cropped,None,fx=z,fy=z) for z in (2,3)])
    if len(checks)==2 and checks[0][0]==checks[1][0] and min(v[1] for v in checks)>=.93:
        return checks[0][0].strip()
    return ''


def read_card(frame,xy,icon,reader):
    from .tbh_items import card_bounds
    bounds=card_bounds(frame,xy,icon)
    if bounds is None:return None
    l,r,y=bounds
    name=verified_text(reader,frame[y-6:y+17,l+16:r-16])
    if not valid_name(name):return None
    printed=verified_text(reader,frame[y+24:y+49,l+60:min(r-9,l+180)])
    quality=next((q for q in QUALITIES if printed in (q,q+'级',q+'級')),UNKNOWN)
    category=verified_text(reader,frame[y+48:y+74,l+60:r-12])
    if '材料' in category or '材料' in printed:kind='材料'
    elif re.search(r'攻击|防御|伤害|法力|护甲|生命|智力|力量|敏捷|冷却缩减',category):kind='装备'
    elif re.search(r'(头盔|护甲|法杖|权杖|手套|铠甲|之剑|之弓|项链|护腕|之斧|盾|戒指|之杖|长靴|鞋|弩)$',name):kind='装备'
    elif re.search(r'(灵魂石|矿石|碎片|锭|孢子|材料|雷鸣石|瘟疫之果)',name):kind='材料'
    elif '宝箱' in name:kind='宝箱'
    else:kind=UNKNOWN
    return dict(name=name,quality=quality,kind=kind),frame[max(0,y-12):min(frame.shape[0],y+118),max(0,l-8):r+9]


def page_matches(frame,origin,pack,page):
    x,y=V.offset(origin,(434,569))
    live=V.grid(frame,x,y,3)
    if live is None:return False
    cells,tiles=pack
    start=page*21
    length=min(21,len(cells)-start)
    if length<1 or live[:length]!=cells[start:start+length]:return False
    for n in range(length):
        if not live[n]:continue
        r,c=divmod(n,7)
        here=frame[y+50*r:y+50*r+45,x+50*c:x+50*c+45]
        if not same_art(here,tiles[start+n]):return False
    return True


def items_for(w,pre,post,source,*,inspect=True):
    changes=inventory_changes(pre,post,w.log._reader)
    results=[dict(**d,name='名称待核',kind=UNKNOWN,quality=UNKNOWN,verified=False,evidence=source)
             for d in changes]
    for row in results:
        tile=post[1][row['slot']-1]
        row['icon']=w.evidence('物品图标-'+str(row['slot']),tile)
    if not inspect or not results:return results
    return inspect_rows(w,post,results)


def inspect_rows(w,post,results):
    """Read only unchanged slots on a complete, freshly verified page."""
    o=V.hero(w.dev.frame())
    if o is None:return results
    page=0
    try:
        for row in results:
            i=row['slot']-1
            page_now=i//21
            if page_now!=page:
                wheel(w.dev,V.offset(o,BAG_SCROLL),-4*(page_now-page),o)
                page=page_now
            f=w.dev.frame()
            if V.hero(f)!=o:break
            if not page_matches(f,o,post,page):
                # The scroll may still be settling. Never scroll a second
                # page blindly or attach the adjacent page's tooltip.
                time.sleep(.25)
                w.dev.check()
                f=w.dev.frame()
                if V.hero(f)!=o or not page_matches(f,o,post,page):continue
            x,y=V.offset(o,(434+(i%7)*50,569+(i//7%3)*50))
            current=f[y:y+45,x:x+45]
            center=x+22,y+22
            if current.shape!=(45,45,3) or not same_art(current,post[1][i]) or not w.dev.owns(center):
                continue
            w.dev.hover(center)
            time.sleep(.32)
            w.dev.check()
            frame=w.dev.frame()
            icon=current[6:39,6:39]
            proof=read_card(frame,center,icon,w.log._reader)
            if not proof or proof[0]['quality']==UNKNOWN:
                time.sleep(.2)
                w.dev.check()
                frame=w.dev.frame()
                retry=read_card(frame,center,icon,w.log._reader)
                if retry and (not proof or proof[0]['name']==retry[0]['name']):
                    proof=retry
            if proof:
                info,card=proof
                row.update(info)
                row['verified']=row['count'] is not None and row['quality']!=UNKNOWN
                row['evidence']=w.evidence('物品卡-'+str(i+1),card)
            else:
                row['evidence']=w.evidence('待核物品卡-'+str(i+1),frame)
            w.dev.hover(V.offset(o,(606,332)))
    except Blocked:
        return results
    finally:
        if page and w.dev.front():
            try:wheel(w.dev,V.offset(o,BAG_SCROLL),22,o)
            except Blocked:pass
    return results


def summary(rows):
    return '、'.join(r['name']+(f" ×{r['count']}" if r['count'] and r['count']>1 else '')
                    for r in rows) or '本次没有核实的背包增量'


def calibrate(worker,limit=None):
    """Take a read-only all-slot sample for the evidence gallery."""
    from .tbh_inventory import scan_bag
    worker.dev.check()
    if V.hero(worker.dev.frame()) is None:
        raise Blocked('校准需要当前可见英雄背包')
    tiles=[]
    cells=scan_bag(worker.dev,snapshot=tiles)
    path=save_snapshot(worker,cells,tiles)
    retained=tuple(flag and limit is not None and i>=limit for i,flag in enumerate(cells))
    return items_for(worker,(retained,tiles),(cells,tiles),path)


def review_unchanged(worker,current):
    """One later attempt while the original card is still in the same slot."""
    pending=worker.s.get('review_cards') or []
    if not pending:return
    if worker.s.get('harvest_session')!=worker.harvest_session:
        worker.persist(review_cards=[])
        return
    candidates=[]
    for task in pending:
        original=load_snapshot(worker.path,task['after'])
        if original is None:continue
        for raw in task['items']:
            i=raw['slot']-1
            if not (0<=i<len(current[0]) and current[0][i] and original[0][i]):continue
            # A matching picture alone is insufficient after a sort.
            if not np.array_equal(original[1][i],current[1][i]):continue
            candidates.append({**raw,'review_key':task['key'],'prior_name':raw['name']})
    if candidates:
        chosen=sorted(candidates,key=lambda row:row['slot'])[:6]
        for row in inspect_rows(worker,current,chosen):
            if (row['name']=='名称待核' or row['quality']==UNKNOWN or
                    row['prior_name'] not in ('名称待核',row['name'])):continue
            worker.emit('进包复核',row['name']+' · '+row['quality'],
                        review_key=row['review_key'],card={k:row.get(k) for k in
                        ('slot','name','quality','kind','evidence','icon')})
    worker.persist(review_cards=[])


def legacy_rows(event):
    if 'loot_items' in event:return event['loot_items']
    if event.get('kind')!='开箱':return []
    quantities=event.get('identified')
    if not isinstance(quantities,dict):quantities=dict(Counter(event.get('items') or []))
    rows=[]
    for raw,n in quantities.items():
        ok=valid_name(raw)
        rows.append(dict(name=raw if ok else '名称待核',count=n if ok and type(n) is int and n>0 else None,
                         slot=None,quality=UNKNOWN,kind=UNKNOWN,verified=False,stacked=None,
                         evidence=event.get('evidence'),raw_name=raw))
    missing=event.get('unknown_slots')
    if missing is None and isinstance(event.get('count'),int):
        missing=max(0,event['count']-sum(n for n in quantities.values() if type(n) is int))
    if type(missing) is int and missing>0:
        rows.append(dict(name='名称待核',count=None,unknown_slots=missing,kind=UNKNOWN,
                         quality=UNKNOWN,slot=None,verified=False,stacked=None,evidence=event.get('evidence')))
    return rows
