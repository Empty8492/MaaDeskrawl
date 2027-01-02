"""One verified 9-to-1 upgrade per shared foreground lease."""
from __future__ import annotations

import time
from uuid import uuid4

from .device import Blocked, save


_OUTPUTS = {"普通": ("优秀", "稀有"), "优秀": ("稀有", "史诗")}
_BAG = ("bag_used", "capacity")
_PREVIEW = ("quality", "levels", "signature")


def _occupancy(panel):
    if not panel or panel.kind != "items" or panel.page != "equipment":
        return None
    used, size = (panel.data.get(key) for key in _BAG)
    if type(used) is int and type(size) is int and 0 <= used <= size and size >= 40:
        return used, size
    return None


def _read_inventory(job, hwnd, expected, label, folder):
    """The smith stays foreground. Read its sibling without focusing it."""
    dev = job.dev
    end = time.monotonic()+15
    previous = None
    while True:
        dev._permission()
        windows = dev.refresh()
        if (len(job.created)!=2 or job.created[0]!=(hwnd,"items") or
                job.created[-1]!=(dev.hwnd,"forge") or set(windows)!={hwnd,dev.hwnd}):
            raise Blocked("铁匠铺与背包的窗口归属已变化")
        frame = dev._view(hwnd).frame()
        panel = job.w.panels.identify(frame)
        dev._permission()
        if _occupancy(panel)==expected:
            if previous==windows[hwnd] and dev.refresh()==windows:
                save(folder/(label+".png"),frame)
                return panel
            previous = windows[hwnd]
        else:
            previous = None
        if time.monotonic() >= end:
            save(folder/(label+"-unverified.png"),frame)
            raise Blocked("合成前后装备包数量或容量不符，停止本轮整理")
        time.sleep(.2)


def _eligible(panel):
    if not panel or panel.kind!="forge" or panel.page!="ready" or "combine" not in panel.buttons:
        return False
    d=panel.data
    levels=d.get("levels")
    return (d.get("quality") in _OUTPUTS and isinstance(levels,list) and len(levels)==9
            and all(type(n) is int and n in (1,10,20,30) for n in levels)
            and isinstance(d.get("signature"),list) and len(d["signature"])==9
            and all(d["signature"]))


def sort_equipment(job):
    w=job.w
    if (not w.cfg.get("throne_forge") or w.mode not in ("daily","push")
            or w.ledger.pending_action() or not job.dev.control):
        return
    if w._detail.get("protect_trade") is False:
        raise Blocked("保护可交易装备已关闭，跳过自动合成")
    # Never switch a user's existing tab or open the smith over another panel.
    h=job._show("I","items")
    p=job._read(h,"items",stable=_BAG)
    if p.page=="materials" and "equipment" in p.buttons:
        job._click(p,"equipment")
        p=job._read(h,"items",stable=_BAG,test=lambda q:q.page=="equipment")
    bag=_occupancy(p)
    if not bag:
        raise Blocked("无法核实装备背包容量")
    w.accept(p)
    used, size=bag
    if size-used>w.cfg["throne_free"] or used<9:
        return
    if "smith" not in p.buttons:
        raise Blocked("未确认铁匠铺入口")
    job._click(p,"smith",fields=_BAG)
    smith=job._new("forge")
    page=job._read(smith,"forge")
    if page.page!="empty" or "fill" not in page.buttons:
        raise Blocked("铁匠铺非空或不是装备九合一，未投料")
    job._click(page,"fill")
    try:
        preview=job._read(smith,"forge",test=_eligible,stable=_PREVIEW)
    except Blocked:
        if job.dev.guard.interrupted:
            raise
        w.emit("整理跳过","未核实九件同品质普通或优秀的低阶装备，未提交合成")
        return
    if not _eligible(preview):
        raise Blocked("本批不符合低品质装备合成条件")
    evidence="forge-"+uuid4().hex
    folder=w.folder/"throne"/"evidence"/evidence
    save(folder/"preview.png",job.last_frame)
    _read_inventory(job,h,bag,"before",folder)
    quality=preview.data["quality"]
    levels=preview.data["levels"]
    before=dict(bag_used=used,capacity=size,quality=quality,levels=levels,
                signature=preview.data["signature"],count=9,evidence=evidence)
    job._click(preview,"combine",fields=_PREVIEW,
               intent=("装备合成",quality+"装备 9 合 1",before,0))
    # Never repeat the submit while waiting for the animation or receipts.
    def completed(q):
        return (q.page=="empty" and q.data.get("result_quality") in _OUTPUTS[quality]
                and type(q.data.get("result_level")) is int
                and min(levels)<=q.data["result_level"]<=max(levels))
    result=job._read(smith,"forge",until=time.monotonic()+22,test=completed,
                     stable=("result_quality","result_level"))
    if not completed(result):
        raise Blocked("合成结果待核")
    save(folder/"result.png",job.last_frame)
    final=_read_inventory(job,h,(used-8,size),"after",folder)
    output=result.data["result_quality"]
    level=result.data["result_level"]
    after=dict(bag_used=used-8,capacity=size,quality=output,item_level=level,count=1,
               freed=8,evidence=evidence)
    loot=[dict(name="装备",quality=quality,item_level=n,kind="合成消耗",
               count=levels.count(n),unit="件",evidence=evidence) for n in sorted(set(levels))]
    loot.append(dict(name="装备",quality=output,item_level=level,kind="合成产物",count=1,
                     unit="件",evidence=evidence))
    grades="、".join(f"{n} 级×{levels.count(n)}" for n in sorted(set(levels)))
    job._confirm(after,f"{quality}装备 9 件（{grades}）合成{output} {level} 级装备 1 件，装备包 {used} → {used-8} 格",loot=loot)
    w.accept(final)
    if size-used+8<=w.cfg["throne_free"]:
        w._due["整理"]=time.time()+30
        w._details(checked_整理={"session":w.session,"next":w._due["整理"]})
