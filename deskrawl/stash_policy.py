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
        rails = ((blue[row] >= 33) & (red[row] >= 40) & (red[row] <= 110)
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
    valid = set()
    for l, r, b in _footers(frame, x, y):
        action, lock = _ocr(reader, [frame[b - 52:b - 26, l + 28:l + 129],
                                     frame[b - 27:b - 3, l + 29:l + 153]], (0.89, 0.92))
        if lock != "标记为锁定":
            continue
        gold_lock = not in_stash and action in ("2500000", "2,500,000")
        if in_stash:
            template_score = vis.locate(frame, "deposit-one", (l + 3, b - 58, l + 141, b - 22))[0]
            if template_score < 0.90 or action not in ("存入仓库", "存人仓库"):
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
    if len(valid) != 1:
        return None
    name, kind, action = next(iter(valid))
    category = stash_category(name, kind)
    return Card(name, kind, "保留", category or "未列入日常入库白名单", action)
