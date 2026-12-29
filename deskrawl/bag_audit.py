"""Read-only second proof for the equipment-only vendor filter.

A partial frame must never certify an individual sale or open a chest. For
the native filter we can also prove the entire uninterrupted acquisition
sequence against a clear town frame, with all five protected originals.
"""
import json
import re
import cv2
import numpy as np

from . import vision as vis
from .itemcheck import icon, point
from .stash import _tile, _same_item


def load_picture(path, shape):
    if not path.is_file():
        return None
    im = cv2.imdecode(np.fromfile(path, np.uint8), 1)
    return im if im is not None and im.shape[:2] == shape else None


def replay(app, town_frame):
    s = app.session
    if (s.get("baseline") != list(range(5)) or s.get("protected_baseline") != list(range(5))
            or s.get("bag_rearranged") or s.get("sold") or s.get("opened")
            or s.get("pending_item") or s.get("pending_deposit") or not s.get("returned")
            or not vis.role(town_frame)):
        return None
    start = load_picture(app.evidence/"start.png", vis.SHAPE)
    if start is None or not vis.role(start):
        return None
    base = vis.scan_grid(start,499,767)
    current = vis.scan_grid(town_frame,499,767)
    if (base.count != 5 or base.occupied != list(range(5)) or vis.counter(start,app.reader) != 5
            or current.count is None or current.count != app.last_count
            or vis.counter(town_frame,app.reader) != current.count):
        return None
    for i in base.occupied:
        if cv2.absdiff(icon(start,i)[:17], icon(town_frame,i)[:17]).mean() > 2:
            return None
    sources = {}
    snapshots = []
    previous = base
    for key, raw in app.db._db.execute(
            "SELECT event_key,data FROM events WHERE kind='pickup' AND event_key LIKE ? ORDER BY id",
            (s["id"]+'-%',)):
        if not re.fullmatch(re.escape(s["id"])+r'-\d+-\d+-\d+',key):
            return None
        item = json.loads(raw)
        if item.get("trip") != s["id"] or item.get("mode") != s["mode"]:
            return None
        crop = load_picture(app.evidence/(key+'-bag.png'), (332,494))
        if crop is None:
            return None
        grid = vis.scan_grid(crop,37,31)
        added = vis.new_slots(previous,grid)
        if (not added or added != item.get("slots") or previous.count != item.get("before")
                or grid.count != item.get("after")):
            return None
        for i in added:
            sources[i] = key
        snapshots.append((crop,grid))
        previous = grid
    for receipt in s.get("receipts",[]):
        i = receipt["source_slot"]-1
        if (receipt.get("freed") != 1 or not receipt.get("destination")
                or not sources.get(i) or sources.pop(i) != receipt.get("source_key")):
            return None
    if not sources or set(current.occupied) != set(base.occupied) | set(sources):
        return None
    # Every added item must match a later clear picture. Partial frames
    # have to retain the same textured majority and two other exact reads.
    for i in sources:
        target = icon(town_frame,i)[:17]
        if target.std() < 10:
            return None
        clean = 0
        first = None
        for crop,grid in snapshots:
            if not grid.cells[i]:
                continue
            error = cv2.absdiff(icon(crop,i,True)[:17],target).max(axis=2)
            if first is None:
                first = (error <= 2).mean()
            if (error <= 2).mean() >= .99:
                clean += 1
        if first is None or first < .75 or clean < (1 if first >= .99 else 2):
            return None
    return {str(i):key for i,key in sources.items()}


def matches_counter(town_frame, normalized_shop):
    a,b = [vis.scan_grid(im,499,767) for im in (town_frame,normalized_shop)]
    if a.count is None or a.cells != b.cells:
        return False
    def smooth(patch, y):
        pixels = cv2.getRectSubPix(patch,(28,17),(15.5,y))
        return cv2.resize(cv2.GaussianBlur(pixels,(5,5),1.15),(14,8),interpolation=cv2.INTER_AREA)
    for i in a.occupied:
        first = smooth(icon(town_frame,i),10)
        second = smooth(icon(normalized_shop,i),10.5)
        score = cv2.matchTemplate(first,second,cv2.TM_CCOEFF_NORMED)[0,0]
        diff = cv2.absdiff(first,second).mean()
        if first.std() <= 10:
            return False
        if score > .96 and diff < 6:
            continue
        if (score < .94 or diff >= 4 or
                not _same_item(_tile(town_frame,point(i)),_tile(normalized_shop,point(i)))):
            return False
    return True
