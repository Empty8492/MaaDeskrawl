"""Recognize the single locked automatic potion layout on a daily return."""

from . import itemcheck, vision
from .device import Blocked
from .rift_receipt import saved


def locked(frame, slot, *, right=False):
    x, y = itemcheck.point(slot)
    if right:
        x, y = x + 735, y - 38
    if any(vision.near(frame, f"locked{k}", x + 9, y - 22, 3, .80)
           for k in range(4)):
        return True
    if slot!=0 or not vision.near(frame,"starter-potion",x-14,y-21,3,.85):
        return False
    # Only the first potion can use fractional registration. Preserve the
    # lock correlation threshold and require two templates at its corner.
    import cv2
    patch=frame[y-25:y,x+6:x+26]
    if patch.shape!=(25,20,3):return False
    def enlarge(im):
        return cv2.resize(im,None,fx=4,fy=4,interpolation=cv2.INTER_CUBIC)
    area=enlarge(patch)
    votes=0
    for k in range(4):
        scores=cv2.matchTemplate(area,enlarge(vision.template(f"locked{k}")),cv2.TM_CCOEFF_NORMED)
        if scores[8:17,8:17].max()>=.80:
            votes+=1
    return votes>=2


def first_potion(frame, *, right=False):
    x, y = (1220, 708) if right else (485, 746)
    return (vision.near(frame, "starter-potion", x, y, 3, .85)
            and locked(frame, 0, right=right))


def started_with_potion_only(farm):
    # Never infer a shorter protected prefix from an obscured shop or
    # warehouse. Require the original trip screenshot and both counters.
    s = farm.session
    if (s.get("initial") != 1 or s.get("baseline") != [0]
            or s.get("protected_baseline") != [0] or s.get("bag_rearranged")):
        return False
    try:
        start = saved(farm, "start")
    except Blocked:
        return False
    grid = vision.bag(start)
    return bool(grid and grid.count == 1 and grid.occupied == [0]
                and first_potion(start) and vision.counter(start, farm.reader) == 1)


def prefix(session):
    job = session.get("chest_job") or {}
    if (session.get("stage") == "warehouse_chests" and job.get("active")
            and job.get("daily") and job.get("potion_only") is True
            and session.get("protected_baseline") == [0]
            and session.get("baseline") == [0] and session.get("initial") == 1
            and not session.get("bag_rearranged")):
        return 1
    return 5


def receipt_prefix(intent):
    """Use only for reconciling a submitted transaction, never for a new click."""
    size = intent.get("protected_prefix", 5)
    if type(size) is not int or size not in (1, 5):
        raise Blocked("原操作的保护格数无效，保留回执")
    return size
