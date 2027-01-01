"""Daily storage whitelist and visual checks for the hovered inventory item."""

from __future__ import annotations

import re
import unicodedata

import cv2
import numpy as np

from . import vision as vis
from .itemcheck import Card, PARTS, point
from .lootreader import _runs, _text_bounds


_GEAR = PARTS | {"装备", "仆从装备"}
_MATERIAL = {"材料", "制作材料", "合成材料", "锻造材料", "炼金材料", "强化材料"}
_NAMED_MATERIAL = {"开光石", "金条", "黄金条"}
_GOLD_BAR = ("金条", "传奇商品")
MYTHIC_CHEST = ("神话宝箱", "稀有宝箱")
SEALED_CHEST = "未开宝箱原样入库"
_NON_GEAR = _MATERIAL | {"宝石", "符文", "套装符文", "符文套装", "缰绳", "宝箱",
                         "消耗品", "道具", "其他"}
_GEAR_GRADE = r"(?:普通|优秀|稀有|传奇|传说|神圣|远古(?:传奇|传说)|黑雾(?:传奇|传说|神圣)|神圣(?:传奇|传说)|黑雾)"
_OTHER_GRADE = r"(?:普通|优秀|稀有|传奇|传说|神圣|宏伟)"
_GEAR_KIND = re.compile(rf"({_GEAR_GRADE})({'|'.join(sorted(_GEAR, key=len, reverse=True))})")
_OTHER_KIND = re.compile(rf"({_OTHER_GRADE})?({'|'.join(sorted(_NON_GEAR, key=len, reverse=True))})")
_NAME = re.compile(r"[\u3400-\u9fffA-Za-z0-9·()+'\-]{2,36}")
_HAN = re.compile(r"[\u3400-\u9fff]")
_ORDINARY_ACTIONS = {"装备", "使用", "拆分堆叠"}


def _compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def _valid_name(name: str) -> bool:
    return (name not in ("角色", "已装备", "名称待核") and _NAME.fullmatch(name) is not None
            and len(_HAN.findall(name)) >= 2)


def stash_category(name: str, kind: str) -> str | None:
    """Apply the user's whitelist to independently verified tooltip text."""
    if not isinstance(name, str) or not isinstance(kind, str):
        return None
    name, kind = _compact(name), _compact(kind)
    if not _valid_name(name):
        return None
    if (name, kind) == MYTHIC_CHEST:
        return "神话宝箱原样入库"
    if kind.endswith("宝箱"):
        # Classification is stable across preference changes so an already
        # submitted deposit can still be reconciled. Authorization is checked
        # at planning time and again immediately before a new click.
        from .chest_open import FREE_CHESTS
        spec = FREE_CHESTS.get(name)
        return SEALED_CHEST if spec and spec[0] == kind else None
    if (name, kind) == _GOLD_BAR:
        return "材料"
    gear = _GEAR_KIND.fullmatch(kind)
    if gear:
        grade, part = gear.groups()
        if grade.startswith("黑雾"):
            return "黑雾装备"
        if grade.startswith("神圣"):
            return "神圣装备"
        if grade.startswith("远古"):
            return "远古传奇装备"
        if part == "仆从装备" and grade in ("传奇", "传说"):
            return "传奇仆从装备"
        return None
    item = _OTHER_KIND.fullmatch(kind)
    if not item:
        return None
    grade, item_type = item.groups()
    if item_type == "缰绳" and grade in ("传奇", "传说"):
        return "传奇缰绳"
    if item_type == "符文套装" and grade is None:
        # This exact kind label denotes the distinct set-rune tier.
        return "宏伟及以上符文"
    if item_type in ("符文", "套装符文", "符文套装") and grade in ("宏伟", "神圣"):
        return "宏伟及以上符文"
    if item_type in _MATERIAL or (name in _NAMED_MATERIAL and
                                 item_type in ("其他", "道具", "消耗品")):
        return "材料"
    return None


def _ocr(reader, crops, thresholds=None):
    images = [cv2.resize(crop.max(axis=2), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
              for crop in crops]
    thresholds = thresholds or (0.91,) * len(images)
    return [_compact(text) if score >= threshold else ""
            for (text, score), threshold in zip(reader._ocr(images), thresholds)]


def _footers(frame, x, y):
    left = x - 206
    region = frame[y - 43:y - 20, left:x + 206, :3].astype(np.int16)
    blue, _, red = cv2.split(region)
    for row in range(len(region) - 4, 1, -1):
        # Gold commodity cards have a brighter bottom rail than gear.
        rails = ((blue[row] >= 33) & (red[row] >= 40) & (red[row] <= 120)
                 & (red[row] - blue[row] >= 4) & (red[row] - blue[row] <= 50)
                 & (red[row] - red[row - 2] >= 19) & (red[row] - red[row + 3] >= 19))
        joined = cv2.morphologyEx(rails[None, :].astype(np.uint8), cv2.MORPH_CLOSE,
                                  np.ones((1, 5), np.uint8))[0]
        for start, end in _runs(joined):
            l, r = left + int(start), left + int(end)
            if 325 <= r - l < 355:
                if abs(l + 180 - x) <= 2:
                    r = l + 361
                elif abs(r - 181 - x) <= 2:
                    l = r - 361
            if 255 <= r - l <= 385 and abs((l + r) / 2 - x) <= 5:
                yield l, r, y - 43 + row


def _header_rows(frame, l, r, b):
    first = max(0, b - 820)
    blue, _, red = cv2.split(frame[first:b - 108, l + 24:r - 24, :3].astype(np.int16))
    rail = ((blue >= 60) & (red >= 85) & (red <= 198)
            & (red - blue >= 1) & (red - blue <= 63))
    rail[2:] &= red[2:] - red[:-2] >= 29
    rail[:-3] &= red[:-3] - red[3:] >= 18
    coverage = rail.mean(axis=1)
    for begin, end in _runs(coverage >= 0.74):
        yield first + begin + int(np.argmax(coverage[begin:end]))


def _header(frame, l, r, b, reader, slot):
    readings = set()
    for t in _header_rows(frame, l, r, b):
        kind_lines = _ocr(reader, [frame[t + 57:t + 82, l + 86:r - 18],
                                   frame[t + 35:t + 56, l + 91:r - 30],
                                   frame[t + 55:t + 81, l + 86:l + 236]])
        title = frame[t + 9:t + 44, l + 57:r - 16]
        kinds = {kind for kind in kind_lines if _GEAR_KIND.fullmatch(kind) or _OTHER_KIND.fullmatch(kind)}
        if _GOLD_BAR[1] in kind_lines and not kinds:
            # A short title on a gold header can fail the contrast crop. For
            # this exact commodity, require both the card and bag illustrations
            # in addition to the text. Never use this path for an equipment card.
            x, y = point(slot)
            if (vis.near(frame, "gold-bar-card", l + 19, t + 70, 7, 0.94)
                    and vis.near(frame, "gold-bar-slot", x - 13, y - 9, 4, 0.85)
                    and _ocr(reader, [title]) == [_GOLD_BAR[0]]):
                readings.add(_GOLD_BAR)
            continue
        if len(kinds) != 1:
            continue
        signal = title.max(axis=2).astype(np.int16)
        contrast = signal - signal.min(axis=0)
        bounds = _text_bounds(contrast, threshold=31)
        if bounds is None:
            continue
        independent = np.clip(contrast[bounds] * 2, 0, 255).astype(np.uint8)
        (name,) = _ocr(reader, [title])
        (check, score), = reader._ocr([independent])
        if score >= 0.87 and name == _compact(check) and _valid_name(name):
            readings.add((name, next(iter(kinds))))
    return next(iter(readings)) if len(readings) == 1 else None


def mythic_card(frame, x, y, reader, *, bank):
    """Verify a sealed mythic chest, never authorise opening one.

    Coordinates are relative to the hovered slot, also valid on saved review
    crops. This chest has a taller header than the free chest family.
    """
    if y < 300 or x < 184 or x+184 > frame.shape[1]:
        return None
    title=frame[y-282:y-254,x-55:x+60]
    # Yellow title over a dark header. Reject most unrelated cards before OCR.
    blue,green,red=cv2.split(title)
    if np.count_nonzero((green>145)&(red>145)&(blue<110)) < 90:
        return None
    title1,title2,kind,lock=_ocr(reader, [
        title, frame[y-286:y-253,x-68:x+68], frame[y-241:y-214,x-101:x+4],
        frame[y-62:y-36,x-150:x-42]], (.92,.89,.91,.94))
    if (title1,kind)!=MYTHIC_CHEST or title2!=title1 or lock!="标记为锁定":
        return None
    if bank:
        action,=_ocr(reader,[frame[y-86:y-59,x-148:x-53]],(.89,))
        if not _deposit_action(frame,x-178,y-33,action):
            # On half-pixel rows the deposit strip falls between two sample
            # points. Check its physical centre and read the label again.
            score,center=vis.locate(frame,"deposit-one",(x-180,y-96,x-34,y-52))
            if (not center or score<.87 or center[0]-x not in (-122,-121)
                    or center[1]-y!=-73 or action not in ("", "存入仓库", "存人仓库")):
                return None
            cx,cy=center
            ref=vis.template("deposit-one")
            sample=cv2.getRectSubPix(frame,ref.shape[1::-1],((cx+x-121.5)/2,cy-.5))
            if cv2.matchTemplate(sample,ref,cv2.TM_CCOEFF_NORMED)[0,0]<.93:
                return None
            label,=_ocr(reader,[frame[cy-12:cy+12,cx-25:cx+43]],(.95,))
            if label not in ("存入仓库","存人仓库"):
                return None
        action="存入仓库"
    else:
        action,=_ocr(reader,[frame[y-89:y-58,x-150:x-86]],(.94,))
        if action!="使用":
            return None
    return Card(title1,kind,"保留",stash_category(title1,kind),action)


def _deposit_action(frame, l, b, action):
    if action not in ("存入仓库", "存人仓库"):
        return False
    score, pt = vis.locate(frame, "deposit-one", (l + 3, b - 58, l + 141, b - 22))
    if score >= .90:
        return True
    # Half-pixel sampling can shift the small mouse icon. Require exact OCR,
    # its expected centre and a second match on the anti-aliased icon + text.
    if (score < .89 or action != "存入仓库" or pt is None
            or abs(pt[0] - l - 55) > 2 or abs(pt[1] - b + 39) > 2):
        return False
    ref = vis.template("deposit-one")
    h, w = ref.shape[:2]
    x, y = pt[0] - w // 2, pt[1] - h // 2
    crop = frame[y:y + h, x:x + w]
    if crop.shape != ref.shape:
        return False
    def smooth(image):
        return cv2.GaussianBlur(image, (3, 3), .85)
    return cv2.matchTemplate(smooth(crop), smooth(ref), cv2.TM_CCOEFF_NORMED)[0, 0] >= .97


def _sealed_deposit_action(frame, left, bottom):
    score, center = vis.locate(frame, "deposit-one", (left + 3, bottom - 58, left + 141, bottom - 22))
    if (center is None or score < .85 or abs(center[0] - left - 55) > 2
            or abs(center[1] - bottom + 39) > 2):
        return False
    reference = vis.template("deposit-one")
    ref = cv2.GaussianBlur(reference, (3, 3), .85)
    x, y = center
    # Preserve the half-pixel bounds while sampling the glyph edges finely.
    offsets = (0, -.5, .5, -.25, .25, -.125, .125, -.375, .375)
    for dx in offsets:
        for dy in offsets:
            sample = cv2.getRectSubPix(frame, reference.shape[1::-1], (x + dx, y + dy))
            smooth = cv2.GaussianBlur(sample, (3, 3), .85)
            # Match the full command and its text on the same registration.
            # The antialiased 入 can be misread by OCR as 人 or 大.
            if (cv2.matchTemplate(smooth, ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= .98
                    and cv2.matchTemplate(smooth[:, 19:], ref[:, 19:], cv2.TM_CCOEFF_NORMED)[0, 0] >= .98):
                return True
    return False


def sealed_chest_card(frame, x, y, reader, *, bank):
    """Read a known non-mythic chest relative to its hovered slot, including in a crop."""
    from .chest_open import FREE_CHESTS
    from .chest_withdraw import _chest_footers

    if not (300 <= y < frame.shape[0] and 184 <= x <= frame.shape[1] - 184):
        return None
    footers = list(_chest_footers(frame, x, y))
    # Merchant evidence crops can be narrower than the generic rail scan.
    if 206 <= x <= frame.shape[1] - 206:
        footers.extend(_footers(frame, x, y))

    matches = set()
    for left, right, bottom in dict.fromkeys(footers):
        lock, = _ocr(reader, [frame[bottom - 27:bottom - 3, left + 29:left + 153]], (.94,))
        if lock != "标记为锁定":
            continue
        if bank:
            if not _sealed_deposit_action(frame, left, bottom):
                continue
            action = "存入仓库"
        else:
            action, = _ocr(reader, [frame[bottom - 52:bottom - 26, left + 28:left + 109]], (.94,))
            if action != "使用":
                continue
        for top in _header_rows(frame, left, right, bottom):
            if not 175 <= bottom - top <= 530:
                continue
            name, second, kind = _ocr(reader, [
                frame[top + 5:top + 42, left + 45:right - 40],
                frame[top + 9:top + 44, left + 65:right - 53],
                frame[top + 53:top + 81, left + 82:right - 5],
            ], (.92, .89, .91))
            known = FREE_CHESTS.get(name)
            if name == second and known and kind == known[0] and (name, kind) != MYTHIC_CHEST:
                matches.add((name, kind, action))
    if len(matches) != 1:
        return None
    name, kind, action = matches.pop()
    return Card(name, kind, "保留", stash_category(name, kind) or "未列入日常入库白名单", action)


def read_stash_card(frame, slot: int, reader) -> Card | None:
    """Read the exact hovered left-side bag slot, including its unlocked action."""
    if (frame.ndim != 3 or frame.shape[:2] != vis.SHAPE or frame.shape[2] != 3
            or type(slot) is not int or not 0 <= slot < 60):
        return None
    x, y = point(slot)
    # A large card can cover the role title. The bag footer remains visible.
    if not vis.near(frame, "bagfoot", 812, 1028, 5, 0.74):
        return None
    if vis.scan_grid(frame, 499, 767).cells[slot] != 1:
        return None
    from .town import right_panel
    in_stash = right_panel(frame)
    chest = mythic_card(frame, x, y, reader, bank=in_stash)
    if chest:
        return chest
    valid = set()
    for l, r, b in _footers(frame, x, y):
        action, lock = _ocr(reader, [frame[b - 52:b - 26, l + 28:l + 129],
                                     frame[b - 27:b - 3, l + 29:l + 153]], (0.89, 0.92))
        if lock != "标记为锁定":
            continue
        gold_lock = not in_stash and action in ("2500000", "2,500,000")
        if in_stash:
            if not _deposit_action(frame, l, b, action):
                continue
            action = "存入仓库"
        elif action not in _ORDINARY_ACTIONS and not gold_lock:
            continue
        header = _header(frame, l, r, b, reader, slot)
        if header is None:
            continue
        if gold_lock:
            if header != _GOLD_BAR:
                continue
            action = lock
        valid.add((*header, action))
    if not valid:
        return sealed_chest_card(frame, x, y, reader, bank=in_stash)
    if len(valid) != 1:
        return None
    name, kind, action = next(iter(valid))
    if kind.endswith("宝箱") and (name, kind) != MYTHIC_CHEST:
        return sealed_chest_card(frame, x, y, reader, bank=in_stash)
    category = stash_category(name, kind)
    return Card(name, kind, "保留", category or "未列入日常入库白名单", action)
