"""Read existing AFK Throne statistics without changing the selected report."""
from __future__ import annotations

import re
import unicodedata

import cv2
import numpy as np

from .throne_panels import Panel, _close_mark, integer, norm

_WIDTH = 405
_TITLES = {"统计", "战斗统计", "战报统计"}
_TABS = {"战斗": "battle", "日志": "logs", "效率": "efficiency", "战利品": "loot"}
_HERO = r"(?:狂战士|圣光祭司|赤焰法师|暗夜游侠)"
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d{1,8})"
_TIME = re.compile(r"^\s*\[?\s*([01]?\d|2[0-3])\s*:\s*([0-5]\d)(?![\d:.])\s*\]?\s*[:·]?\s*(.+)$")
_STAGE = re.compile(
    r"(?<![\d-])(?:(简单|普通|困难|噩梦|地狱|折磨)(\d{1,2}(?=\s))?[\s·]*)?"
    r"([1-9]\d{0,2})\s*[-–—−]\s*(10|[1-9])(?!\d)"
)
_DURATION = re.compile(r"(?<!\d)(\d{1,2})\s*:\s*([0-5]\d)\s*\.\s*(\d{2})(?!\d)")
_LABELED_DURATION = re.compile(r"(?:用时|耗时)\s*:?\s*(\d{1,2})\s*:\s*([0-5]\d)(?![\d.]|\s*\.)")
_GOLD = (
    re.compile(rf"金币\s*:?\s*\+\s*({_AMOUNT})(?![\d,])"),
    re.compile(rf"\+\s*({_AMOUNT})\s*金币"),
)
_DEATH = re.compile(rf"({_HERO})\s*(?:阵亡|被.+?击倒|被.+?击败|被.+?击杀)|阵亡\s*:?\s*({_HERO})")
_ATTACKER = re.compile(r"被\s*([^的\s]{2,16})\s*的\s*(.{2,16}?)\s*击(?:倒|败|杀)")
_SKILL = re.compile(r"[「『“【]([^」』”】]{2,16})[」』”】]")
_DAMAGE = re.compile(rf"伤害\s*:?\s*[-−]?\s*({_AMOUNT})(?![\d,])|({_AMOUNT})\s*点伤害")
_GAIN = re.compile(r"^(?:自动)?获得\s*:?\s*(.+)$")
_GAIN_FIRST = re.compile(rf"^({_AMOUNT})\s*(?:个|件|张|本|把|枚|份)\s*(.+)$")
_GAIN_LAST = re.compile(rf"^(.+?)\s*[×xX+*]\s*({_AMOUNT})$")
_ITEM = re.compile(r"[\u4e00-\u9fffA-Za-z0-9·()\[\]「」『』]{2,32}\Z")
_QUALITY = re.compile(
    rf"(普通|优秀|稀有|史诗|传奇|神话)(?:装备)?\s*:?\s*({_AMOUNT})(?![\d,]|\s*[级/%])"
)


def _settlement(body, kinds):
    stages = list(_STAGE.finditer(body))
    if len(kinds) != 1 or len(stages) != 1:
        return None
    if any(label in body for label in ("通关奖励", "通关条件", "通关率", "通关次数")):
        return None
    difficulty, tier, chapter, stage = stages[0].groups()
    prefix = f"{difficulty}{tier or ''} " if difficulty else ""
    row = {"kind": kinds[0], "level": f"{prefix}{chapter}-{stage}"}
    if clock := _DURATION.search(body):
        minutes, seconds, hundredths = map(int, clock.groups())
        elapsed = minutes * 60 + seconds + hundredths / 100
        if elapsed > 0:
            row["seconds"] = round(elapsed, 2)
    elif clock := _LABELED_DURATION.search(body):
        minutes, seconds = map(int, clock.groups())
        if elapsed := minutes * 60 + seconds:
            row["seconds"] = elapsed
    for pattern in _GOLD:
        if (match := pattern.search(body)) and (gold := integer(match[1])) is not None:
            row["gold"] = gold
            break
    return row


def _death(body):
    match = _DEATH.search(body)
    if match is None:
        return None
    row = {"kind": "阵亡", "hero": match[1] or match[2]}
    if attack := _ATTACKER.search(body):
        row["monster"], row["skill"] = (part.strip("「」『』“”【】[] ") for part in attack.groups())
    else:
        quoted = _SKILL.findall(body)
        if len(quoted) == 1:
            row["skill"] = quoted[0]
    if (damage := _DAMAGE.search(body)) and (value := integer(damage[1] or damage[2])) is not None:
        row["damage"] = value
    if stage := _STAGE.search(body):
        difficulty, tier, chapter, step = stage.groups()
        prefix = f"{difficulty}{tier or ''} " if difficulty else ""
        row["level"] = f"{prefix}{chapter}-{step}"
    return row


def _gain(payload):
    payload = payload.strip(" 。")
    quantity = None
    if match := _GAIN_FIRST.fullmatch(payload):
        quantity, name = integer(match[1]), match[2]
    elif match := _GAIN_LAST.fullmatch(payload):
        name, quantity = match[1], integer(match[2])
    else:
        name = payload
    name = norm(name).strip("[]「」『』 ")
    if not _ITEM.fullmatch(name):
        return None
    row = {"kind": "获得", "name": name}
    if quantity:
        row["count"] = quantity
    if name.startswith(("绑定", "非绑定")):
        row["bound"] = name.startswith("绑定")
    return row


def _log_row(line):
    line = unicodedata.normalize("NFKC", line)
    match = _TIME.fullmatch(line)
    if match is None:
        return None
    hour, minute, body = match.groups()
    outcomes = re.findall(r"通关|战败", body)
    if outcomes:
        row = _settlement(body, outcomes)
    elif death := _death(body):
        row = death
    elif reward := _GAIN.fullmatch(body):
        row = _gain(reward[1])
    elif body.startswith(("成长", "自动")):
        row = {"kind": body[:2], "detail": body}
    else:
        return None
    return {**row, "time": f"{int(hour):02d}:{minute}"} if row is not None else None


def _equipment_counts(lines):
    seen = {}
    for line in lines:
        for quality, raw in _QUALITY.findall(norm(line)):
            if (count := integer(raw)) is not None:
                seen.setdefault(quality, set()).add(count)
    return {quality: values.pop() for quality, values in seen.items() if len(values) == 1}


def _recognize(gray, boxes, reader, minimum):
    crops = [gray[y0:y1, x0:x1] for x0, y0, x1, y1 in boxes]
    return [(text.strip(), box) for (text, score), box in zip(reader._ocr(crops), boxes)
            if text.strip() and score >= minimum] if crops else []


def _center(box):
    x0, y0, x1, y1 = box
    return (x0 + x1) // 2, (y0 + y1) // 2


def _header(image, gray, reader):
    top = gray[: min(len(gray), 100)]
    strokes = cv2.inRange(top, 160, 255)
    strokes[:, :5] = strokes[:, -5:] = 0
    joined = cv2.dilate(strokes, np.ones((3, 7), dtype=np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(joined)
    boxes = [(x, y, x + w, y + h) for x, y, w, h, _ in components[1:]
             if 7 <= w <= 130 and 7 <= h <= 29 and y + h <= len(top)]
    recognized = [(norm(text), box) for text, box in _recognize(gray, sorted(boxes, key=lambda b: (b[1], b[0])),
                                                               reader, .89)]
    titles = [box for text, box in recognized
              if text in _TITLES and 85 < _center(box)[0] < 320 and _center(box)[1] <= 43]
    if len(titles) != 1:
        return None
    title_y = _center(titles[0])[1]
    candidates = [(text, box) for text, box in recognized
                  if text in _TABS and 9 <= _center(box)[1] - title_y <= 60]
    navigation = {
        tuple((text, box) for text, box in candidates if abs(_center(box)[1] - _center(anchor)[1]) <= 7)
        for _, anchor in candidates
    }
    verified = []
    for row in navigation:
        labels = {text for text, _ in row}
        if not {"战斗", "日志"} <= labels or len(labels) < 3 or len(labels) != len(row):
            continue
        buttons = {_TABS[text]: _center(box) for text, box in row if text in ("战斗", "日志")}
        if buttons["battle"][0] < buttons["logs"][0]:
            verified.append((buttons, max(box[3] for _, box in row) + 3))
    if len(verified) != 1:
        return None

    buttons, top = verified[0]
    def in_close_area(point):
        return point[0] > _WIDTH * .8 and abs(point[1] - title_y) <= 9

    closes = {_center(box) for text, box in recognized if text == "关闭" and in_close_area(_center(box))}
    if not closes:
        closes = {point for box in boxes if in_close_area(point := _center(box)) and _close_mark(image, point)}
    if len(closes) == 1:
        buttons["close"] = closes.pop()
    return buttons, top


def _content(gray, top, reader):
    body = gray[top:-6, 12:-16]
    occupied = np.flatnonzero((body >= 154).sum(axis=1) >= 4)
    groups = np.split(occupied, np.flatnonzero(np.diff(occupied) > 3) + 1)
    boxes = [(12, max(top, top + rows[0] - 2), _WIDTH - 16, min(len(gray), top + rows[-1] + 3))
             for rows in groups[:24] if len(rows) and 6 <= rows[-1] - rows[0] <= 28]
    return [text for text, _ in _recognize(gray, boxes, reader, .82)]


def read_report(frame, reader):
    """Return the identified statistics panel and only visible, verified buttons."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.dtype != np.uint8:
        return None
    height, width, channels = frame.shape
    if channels not in (3, 4) or not .65 * _WIDTH <= width <= 1.8 * _WIDTH:
        return None
    scale = width / _WIDTH
    if not 100 <= height / scale <= 1000:
        return None
    image = frame[:, :, :3]
    if channels == 4:
        image = np.where(frame[:, :, 3:4] != 0, image, 0)
    if width != _WIDTH:
        image = cv2.resize(image, (_WIDTH, round(height / scale)), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    header = _header(image, gray, reader)
    if header is None:
        return None

    buttons, top = header
    lines = _content(gray, top, reader)
    log_rows = [row for line in lines if (row := _log_row(line)) is not None]
    visible = "".join(norm(line) for line in lines)
    counts = _equipment_counts(lines)
    battle_scope = any(label in visible for label in ("本关", "上一场", "今日"))
    battle_stat = any(label in visible for label in ("输出", "承伤", "治疗"))
    if log_rows or sum(label in visible for label in ("全部", "掉落", "自动", "成长", "阵亡")) >= 3:
        page = "logs"
    elif battle_scope and battle_stat:
        page = "battle"
    elif counts and any(label in visible for label in ("装备", "战利品", "已合成")):
        page = "loot"
    else:
        page = "other"
    return Panel("report", page, scale,
                 data={"logs": log_rows, "combat": lines if page == "battle" else [],
                       "equipment_counts": counts if page == "loot" else {}},
                 buttons=buttons)
