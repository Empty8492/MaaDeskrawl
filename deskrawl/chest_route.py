"""Find the smith and the salvage menu using only visible town labels."""
from functools import lru_cache
import re

from . import chest_salvage, combat_recovery, merchant, town

from .device import Blocked
from .farm import pause
from .tbh_vision import PanelText


class SmithNotFound(Blocked):
    """Nothing was selected, and the original town view is still visible."""


@lru_cache(maxsize=1)
def _text():
    return PanelText()


def _smith(words, pos):
    x,y=pos
    matches=[w for w in words if w.score>=.92 and abs(w.x-x)<96 and y-214<w.y<y-8
             and re.fullmatch(r'(?:铁匠|锻造师|武器匠|分解师|装备分解师)[·\u4e00-\u9fff]{0,8}',w.text)]
    if any(w.text in ("交易","离开","购买","出售") for w in words):
        return None
    return matches[0].text if len(matches)==1 else None


def _menu(words):
    option=[w for w in words if w.text in ("分解","分解装备","装备分解") and w.score>=.94]
    leave=[w for w in words if w.text=="离开" and w.score>=.92]
    if len(option)!=1 or len(leave)!=1:
        return None
    a,b=option[0],leave[0]
    if abs(a.x-b.x)>13 or not 15<=b.y-a.y<=182:
        return None
    return a.x,a.y


def _read_menu(frame):
    return _menu(_text().words(frame,(210,460,1700,978)))


def enter(f,ctx):
    """Navigation may fail closed; no coordinate-only operation is allowed."""
    frame=f.frame()
    if chest_salvage.is_panel(frame,f.reader):
        return True
    if ctx.get("smith_selected"):
        if not ctx.get("menu_selected"):
            p=_read_menu(frame)
            if p:
                def same(im):
                    current=_read_menu(im)
                    return bool(current and max(abs(a-b) for a,b in zip(p,current))<=3)
                def mark():
                    ctx["menu_selected"]=True
                    f.persist()
                f.dev.click(p,same,mark)
                pause(.8)
                if chest_salvage.is_panel(f.frame(),f.reader):
                    return True
        raise Blocked("等待核实铁匠菜单与四档分解按钮，未重复选择")
    if not combat_recovery.clear_town(frame) or merchant.trade_menu(frame):
        raise Blocked("等待可核实的雪城画面")
    x,y=town.roof(frame)
    # The snowtown workshop is between the merchant and the warehouse.
    # Candidate points are for hovering only; a named NPC is mandatory.
    for dx,dy in ((-232,4),(-108,-6),(-240,-19),(-111,-24),(-214,16),(-261,6)):
        pos=(x+dx,y+dy)
        if not (135<=pos[0]<=1780 and 420<=pos[1]<=1000):
            continue
        f.dev.hover(pos)
        pause(.21)
        area=(pos[0]-162,pos[1]-228,pos[0]+162,pos[1]+6)
        view=f.frame()
        name=_smith(_text().words(view,area),pos)
        if not name or not f.dev.owns(pos):
            continue
        def verify(im):
            return town.roof(im)==(x,y) and _smith(_text().words(im,area),pos)==name
        def sent():
            ctx["smith_selected"]=True
            f.persist()
        f.dev.click(pos,verify,sent)
        pause(.95)
        if chest_salvage.is_panel(f.frame(),f.reader):
            return True
        return False
    if combat_recovery.clear_town(f.frame()) and not ctx.get("smith_selected"):
        raise SmithNotFound("未能核实铁匠身份，本批不分解，保留入库")
    raise Blocked("城镇画面变化，等待核实分解入口")
