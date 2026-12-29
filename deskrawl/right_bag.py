"""Inventory pinned to the right after visiting a merchant.

The panel covers the battle tier. Always verify the uncovered battlefield
in the same foreground turn before opening this layout.
"""
import time
from . import merchant as m, vision as vis, rift_vision as rv
from .device import Blocked, DATA
from .farm import pause
from .town import roof


def visible(raw):
    return (m.shifted_bag(raw) and not m.shop(raw) and not roof(raw)
            and vis.combat_log(raw) and vis.repeat(raw) and not rv.win(raw)
            and (raw[360:712:5,545:1170:5,2]>20).mean() < .045)


def stable(f):
    previous=None
    for _ in range(7):
        pause(.16)
        raw=f.frame()
        if not visible(raw):
            raise Blocked("右侧角色面板、重复关卡或战斗日志待核")
        view=m.translated(raw)
        grid=vis.scan_grid(view,499,767)
        if grid.count is not None and grid.count==vis.counter(view,f.reader):
            if grid.cells==previous:
                return raw,view,grid
            previous=grid.cells
        else:
            previous=None
    raise Blocked("右侧背包两次读数不一致")


def stack_increases(before, after, reader):
    from .desk_harvest import changes
    return {str(slot+1):count for slot,(stacked,count) in changes(before,after,reader).items()
            if stacked and count is not None}


def process(f, confirmed_at, pickup):
    if time.monotonic()-confirmed_at>7:
        raise Blocked("右侧背包遮挡关卡，等待重新验证")
    m.park(f,True)
    raw,view,g=stable(f)
    s=f.session
    if f.last_count is None:
        f.last_count=g.count
        s["initial"]=g.count
    if g.count!=f.last_count:
        raise Blocked("右侧背包与上次计数不同，请检查")
    if "baseline" not in s and not s.get("new_slots"):
        s["baseline"]=g.occupied
        s.setdefault("protected_baseline",g.occupied)
        f.evidence_frame("start",view)
        f.persist()
    if s.get("chest_check") and not (DATA/"DISABLE_CHESTS").exists():
        for i in list(s["chest_check"]):
            if time.monotonic()-confirmed_at>12:
                break
            current=m.park(f,True)
            if not visible(current) or m.grid(f,m.translated(current)).count!=f.last_count:
                raise Blocked("开箱前的右侧背包待核")
            card=m.read_slot(f,i,current,shifted=True)
            if card.inside and card.inside<=60-f.last_count:
                m.collect_chest(f,i,card,shifted=True)
            s["chest_check"].remove(i)
            f.persist()
        raw,view,g=stable_after_hover(f)
    elif pickup and g.count<60:
        check=f.frame()
        if (not visible(check) or time.monotonic()-confirmed_at>10 or
                m.grid(f,m.translated(check)).cells!=g.cells):
            raise Blocked("空格前右侧背包发生变化")
        f.before_pickup(check,g,g.count)
        f.dev.key("SPACE")
        f.last_pick=time.monotonic()
        f.after_pickup_key()
        pause(.65)
        observed=f.frame()
        after,latest,post=stable(f)
        f.evidence_frame(s["pickup_intent"]["label"]+"-after",after)
        slots=vis.new_slots(g,post)
        if post.count<g.count or len(slots)!=post.count-g.count:
            raise Blocked("空格后背包发生非新增变化，保留回执")
        # Preserve native toast/log positions while comparing normalized bag grids.
        latest[520:918,:233]=observed[520:918,:233]
        items=f.record_harvest(view,latest,raw_before=check,observed=observed,shifted=True)
        if not items:
            f.owner.emit("拾取检查","已按一次空格，背包占格未变",before=g.count,after=g.count,mode=f.mode)
        s.pop("pickup_intent")
        raw,view,g=after,latest,post
    f.last_count=g.count
    f.last_grid,f.last_frame=g,view
    balance=rv.skulls(f.reader,view)
    if balance is not None:
        f.owner.state["skulls"]=balance
        f.owner.confirmed_skulls_at=time.monotonic()
    f.persist()
    if not visible(f.frame()):
        raise Blocked("收取后右侧面板未确认")
    f.dev.key("I")
    pause(.45)
    if g.count==60 and f.mode=="rift50":
        f.owner._dismiss_inventory(f.frame())
        f.owner.new_round=0.0
        f.stash.advance("wait_end")
        f.status("满包 · 等待本局结算","已两次核实 60/60，等待结算回城")
    elif g.count==60:
        # Both counts already matched. Do not reopen the right bag with
        # the left-only legacy full check on the next scheduler turn.
        f.stash.advance("full")
        f.stash.gray_full_verified(f.frame())


def stable_after_hover(f):
    m.park(f,True)
    return stable(f)
