"""Scan the full seven-column TBH backpack through the game viewport."""
import cv2
import numpy as np
import time
from .device import Blocked
from . import tbh_vision as V


def fingerprint(frame,x,y):
    tile=frame[y+5:y+40,x+5:x+40]
    return cv2.resize(tile,(12,12),interpolation=cv2.INTER_AREA)


def view(frame):
    o=V.hero(frame)
    if o is None:raise Blocked('请等待 TBH 英雄背包面板')
    x,y=V.offset(o,(434,569))
    # Consecutive frames can both contain the *same* equipment tooltip.
    # Verify the neutral seams between slots before considering the contents.
    area=frame[y:y+145,x:x+345,:3]
    if area.shape!=(145,345,3):
        raise Blocked('背包不完整')
    seams=np.vstack((area[[47,97],:].reshape(-1,3),area[:,47::50].reshape(-1,3)))
    if np.count_nonzero((seams.max(axis=1)>62) | (np.ptp(seams,axis=1)>7))>8:
        raise Blocked('物品卡遮挡背包格')
    cells=V.grid(frame,x,y,3)
    if cells is None:raise Blocked('背包格出现遮挡或边框不清晰')
    tiles=tuple(fingerprint(frame,x+50*c,y+50*r) for r in range(3) for c in range(7))
    return cells,tiles


def equivalent(old,new):
    return all(np.mean(cv2.absdiff(a,b))<6 for a,b in zip(old,new))


def scroll_shift(old,new):
    hits=[n for n in (1,2) if equivalent(old[n*7:],new[:(3-n)*7])]
    return hits[0] if len(hits)==1 else None


def open_hero(dev):
    f=dev.frame()
    o=V.hero(f)
    if o is not None:return o
    expand=V.locate(f,'panels-expand',minimum=.97)
    if expand:
        dev.click(expand,lambda im: V.near(im,'panels-expand',expand,4,.97))
        time.sleep(.35)
        f=dev.frame()
        o=V.hero(f)
        if o is not None:return o
    title=V.locate(f,'hero')
    if title:
        for dx in (0,52,-52):
            dev.hover((title[0]+dx,title[1]))
            time.sleep(.18)
            f=dev.frame()
            o=V.hero(f)
            if o is not None:return o
            if not V.near(f,'hero',title):break
        words=V.PanelText().words(f,(title[0]-190,title[1]+372,title[0]+185,title[1]+454))
        tab=V.PanelText.exactly(words,'背包')
        if tab is not None:
            p=tab.x,tab.y
            dev.click(p,lambda im:V.near(im,'hero',title) and any(
                q.text=='背包' for q in V.PanelText().words(im,(p[0]-45,p[1]-23,p[0]+45,p[1]+23))))
            o=V.hero(dev.frame())
            if o is not None:return o
    raise Blocked('展开面板后仍未确认英雄背包')


# The embossed separators are not scrollable in Unity. Aim well inside a
# 45px slot (including when the row is empty) and never at the "+" cell.
BAG_SCROLL = (656, 691)
BAG_SCROLL_RETRY = (556, 591)


def scan_bag(dev, snapshot=None, *, observe=None):
    o=open_hero(dev)
    # Never mix rows from two passes or act on a partial scan.
    for attempt, anchor in enumerate((BAG_SCROLL, BAG_SCROLL_RETRY)):
        point=V.offset(o,anchor)
        try:
            if not _scan_wheel(dev,point,22,o):
                continue
            before,old,tiles=settled_view(dev,o,observe=observe)
            # If the first reset was swallowed one middle page can look like
            # the top. Confirm the same top after a second upward gesture.
            if not _scan_wheel(dev,point,22,o):
                continue
            before,again,confirmed=settled_view(dev,o,observe=observe)
            if again!=old or not equivalent(tiles,confirmed):
                raise ScanDrift('背包尚未稳定在顶部')
            return scan_native(dev,point,again,confirmed,o,first_frame=before,snapshot=snapshot,observe=observe)
        except ScanDrift:
            if attempt:raise
    raise Blocked('完整背包待核')


class ScanDrift(Blocked):
    pass


def settled_view(dev,o,*,observe=None):
    """Do not count an item comparison card as inventory after scrolling."""
    previous=None
    for n in range(6):
        if n:
            time.sleep(.12)
        f=dev.frame()
        if observe is not None:observe(f)
        if V.hero(f)!=o:
            previous=None
            if n==2 and V.origin(f,'hero',(606,331))==o:
                dev.hover(V.offset(o,(606,332)))
            continue
        try:
            cells,tiles=view(f)
        except Blocked:
            previous=None
            if n in (1,3):
                dev.hover(V.offset(o,(658 if n==1 else 552,332)))
            continue
        if previous is not None and cells==previous[0] and equivalent(previous[1],tiles):
            return f,cells,tiles
        previous=cells,tiles
    raise ScanDrift('背包滚动后未确认两帧清晰且一致的格子')


def wheel(dev,point,steps,o):
    dev.scroll(point,steps)
    dev.hover(V.offset(o,(606,332)))
    time.sleep(.16)


def _scan_wheel(dev, point, steps, o):
    dev.check()
    frame = dev.frame()
    anchors = tuple(V.offset(o, anchor) for anchor in (BAG_SCROLL, BAG_SCROLL_RETRY))
    visible = {anchor for anchor in anchors if dev.owns(anchor)}
    if not visible:
        raise Blocked('TBH 背包的两个滚轮锚点均被遮挡')
    if V.hero(frame) != o:
        raise ScanDrift('滚动前未确认原英雄背包面板')
    if point not in visible and (point in anchors or not dev.owns(point)):
        return False
    wheel(dev, point, steps, o)
    return True


def scan_native(dev,point,first,first_tiles,o,*,first_frame=None,snapshot=None,observe=None):
    """A wheel notch scrolls 37.5 native pixels; four notches reveal three rows.
    Read complete slices and stop at the physical expansion cell, excluding it.
    """
    result=list(first)
    previous_tiles=first_tiles
    rowbase=0
    other=V.offset(o,BAG_SCROLL_RETRY if point==V.offset(o,BAG_SCROLL) else BAG_SCROLL)
    anchors=(point,other,V.offset(o,(606,641)))
    x,y=V.offset(o,(434,569))
    def page_pixels(frame):
        return [frame[y+50*r:y+50*r+45,x+50*c:x+50*c+45].copy()
                for r in range(3) for c in range(7)]
    images=page_pixels(first_frame) if snapshot is not None else []
    f=first_frame if first_frame is not None else dev.frame()
    while True:
        if V.hero(f)!=o:raise ScanDrift('背包面板在滚动期间变化')
        marker=V.locate(f,'bag-end',(x+290,y-12,x+352,y+150),.92)
        if marker:
            if rowbase==0:raise ScanDrift('滚动重置后仍看到扩容按钮，不能把底部 20 格当成全包')
            col=round((marker[0]-x-22)/50)
            localrow=round((marker[1]-y-22)/50)
            if col!=6 or localrow not in range(3):raise Blocked('扩容标志位置待核')
            capacity=(rowbase+localrow)*7+col
            if capacity!=104 or len(result)!=105:
                raise ScanDrift('当前布局应为 104 个背包格和 1 个扩容格，滚动复核失败')
            for anchor in anchors:
                if not _scan_wheel(dev,anchor,22,o):
                    continue
                reset,reset_cells,reset_tiles=settled_view(dev,o,observe=observe)
                if not V.locate(reset,'bag-end',(x+290,y-12,x+352,y+150),.92):
                    break
            else:
                raise ScanDrift('复扫未离开背包底部')
            if reset_cells!=first or not equivalent(reset_tiles,first_tiles):
                raise ScanDrift('背包复扫期间顶部物品发生变化')
            if snapshot is not None:
                snapshot[:] = images[:capacity]
            return tuple(result[:capacity])
        if rowbase>=12:
            raise ScanDrift('滚动未达扩容标志，不计入重复行')
        # Unity occasionally drops one wheel gesture. Retry only a proven
        # stationary, occupied page, never append duplicate rows or resend Space.
        for anchor in anchors:
            if not _scan_wheel(dev,anchor,-4,o):
                continue
            f,new,tiles=settled_view(dev,o,observe=observe)
            if not any(new) or not equivalent(previous_tiles,tiles):
                break
        else:
            raise ScanDrift('背包滚动后仍是上一屏，不计入重复行')
        previous_tiles=tiles
        if snapshot is not None:
            images.extend(page_pixels(f))
        result.extend(new)
        rowbase+=3
