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
        dev.hover(title)
        time.sleep(.18)
        f=dev.frame()
        o=V.hero(f)
        if o is not None:return o
        words=V.PanelText().words(f,(title[0]-190,title[1]+372,title[0]+185,title[1]+454))
        tab=V.PanelText.exactly(words,'背包')
        if tab is not None:
            p=tab.x,tab.y
            dev.click(p,lambda im:V.near(im,'hero',title) and any(
                q.text=='背包' for q in V.PanelText().words(im,(p[0]-45,p[1]-23,p[0]+45,p[1]+23))))
            o=V.hero(dev.frame())
            if o is not None:return o
    raise Blocked('展开面板后仍未确认英雄背包')


def scan_bag(dev, snapshot=None):
    o=open_hero(dev)
    # Use two different columns on a retry. A tooltip may have swallowed
    # a wheel event. Never mix rows from two passes or act on a partial scan.
    for attempt, column in enumerate((637,537)):
        point=V.offset(o,(column,688))
        wheel(dev,point,22,o)
        before=dev.frame()
        old,tiles=view(before)
        try:
            return scan_native(dev,point,old,tiles,o,first_frame=before,snapshot=snapshot)
        except ScanDrift:
            if attempt:raise
    raise Blocked('完整背包待核')


class ScanDrift(Blocked):
    pass


def wheel(dev,point,steps,o):
    dev.scroll(point,steps)
    dev.hover(V.offset(o,(606,332)))
    time.sleep(.16)


def scan_native(dev,point,first,first_tiles,o,*,first_frame=None,snapshot=None):
    """A wheel notch scrolls 37.5 native pixels; four notches reveal three rows.
    Read complete slices and stop at the physical expansion cell, excluding it.
    """
    result=list(first)
    pages=[first_tiles]
    rowbase=0
    x,y=V.offset(o,(434,569))
    def page_pixels(frame):
        return [frame[y+50*r:y+50*r+45,x+50*c:x+50*c+45].copy()
                for r in range(3) for c in range(7)]
    images=page_pixels(first_frame) if snapshot is not None else []
    while True:
        f=dev.frame()
        if V.hero(f)!=o:raise Blocked('背包面板在滚动期间变化')
        marker=V.locate(f,'bag-end',(x+290,y-12,x+352,y+150),.92)
        if marker:
            if rowbase==0:raise Blocked('滚动重置后仍看到扩容按钮，不能把底部 20 格当成全包')
            col=round((marker[0]-x-22)/50)
            localrow=round((marker[1]-y-22)/50)
            if col!=6 or localrow not in range(3):raise Blocked('扩容标志位置待核')
            capacity=(rowbase+localrow)*7+col
            if capacity!=104 or len(result)!=105:
                raise ScanDrift('当前布局应为 104 个背包格和 1 个扩容格，滚动复核失败')
            wheel(dev,point,22,o)
            reset=dev.frame()
            if V.locate(reset,'bag-end',(x+290,y-12,x+352,y+150),.92) or not equivalent(view(reset)[1],first_tiles):
                raise ScanDrift('背包复扫期间顶部物品发生变化')
            if snapshot is not None:
                snapshot[:] = images[:capacity]
            return tuple(result[:capacity])
        if rowbase>=12:
            raise ScanDrift('滚动未达扩容标志，不计入重复行')
        wheel(dev,point,-4,o)
        f=dev.frame()
        new,tiles=view(f)
        if any(new) and equivalent(pages[-1],tiles):
            raise ScanDrift('背包滚动后仍是上一屏，不计入重复行')
        pages.append(tiles)
        if snapshot is not None:
            images.extend(page_pixels(f))
        result.extend(new)
        rowbase+=3
