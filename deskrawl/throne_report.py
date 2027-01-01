"""Read existing AFK Throne statistics without changing the selected report."""
from __future__ import annotations

import re
import unicodedata

import cv2
import numpy as np

from .throne_panels import Panel, integer, norm

_WIDTH = 405
_TABS = (
    ("battle", "战斗", (16, 13, 46, 33)),
    ("efficiency", "效率", (53, 13, 90, 33)),
    ("loot", "战利品", (94, 13, 142, 33)),
    ("offline", "离线", (150, 13, 183, 33)),
    ("logs", "日志", (189, 13, 224, 33)),
)
_CLOSE = (382, 23)
_LOG_FILTERS = ((18, 67, 89, 89), (171, 67, 235, 89), (243, 67, 305, 89), (316, 67, 385, 89))
_BATTLE_STATS = ((14, 68, 61, 88), (61, 68, 109, 88), (109, 68, 157, 88))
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
_VICTORY_GOLD = re.compile(
    rf"通关\s*\(\s*(?P<duration>{_DURATION.pattern})\s*·\s*\+\s*(?P<gold>{_AMOUNT})\s*\)\s*$"
)
_DEATH = re.compile(rf"({_HERO})\s*(?:阵亡|被.+?击倒|被.+?击败|被.+?击杀)|阵亡\s*:?\s*({_HERO})")
_ATTACKER = re.compile(r"被\s*([^的\s]{2,16})\s*的\s*(.{2,16}?)\s*击(?:倒|败|杀)")
_DEATH_CARD = re.compile(rf"阵亡\s*:\s*([一-鿿A-Za-z0-9·]{{2,18}})\s*[-−]\s*({_AMOUNT})$")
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
    # The native victory log renders its gold as a signed amount next to the duration.
    if "gold" not in row and "seconds" in row and clock is not None:
        card = _VICTORY_GOLD.search(body)
        if card and card.start("duration") == clock.start() and (gold := integer(card["gold"])) is not None:
            row["gold"] = gold
    return row


def _death(body):
    match = _DEATH.search(body)
    if match is None:
        return None
    row = {"kind": "阵亡", "hero": match[1] or match[2]}
    if card := _DEATH_CARD.search(body):
        row["monster"] = card[1]
        if (damage := integer(card[2])) is not None:
            row["damage"] = damage
    elif attack := _ATTACKER.search(body):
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


def _crop(gray, box):
    x0, y0, x1, y1 = box
    return gray[y0:y1, x0:x1]


def _read(gray, boxes, reader, minimum=.89):
    crops = [cv2.resize(_crop(gray, box), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC) for box in boxes]
    return [text.strip() if score >= minimum else "" for text, score in reader._ocr(crops)] if crops else []


def _close_mark(gray):
    # The small cream-coloured X has four arms in a dark, inset button.
    patch = gray[19:28, 378:387]
    mark = patch >= max(95, int(np.median(patch)) + 55)
    if not all(patch.sum() >= 2 for patch in (mark[:3, :3], mark[:3, -3:], mark[-3:, :3], mark[-3:, -3:])):
        return False
    y, x = np.ogrid[-4:5, -4:5]
    off_diagonal = np.abs(np.abs(x) - np.abs(y)) > 1
    return bool(mark[3:6, 3:6].sum() >= 3 and mark[off_diagonal].sum() <= 5)


def _selected_tab(image):
    highlights = []
    for key, _, (x0, _, x1, _) in _TABS:
        underline = cv2.inRange(image[34:38, x0:x1], (0, 120, 165), (95, 255, 255))
        if np.count_nonzero(underline, axis=1).max() >= (x1 - x0) * .75:
            highlights.append(key)
    return highlights[0] if len(highlights) == 1 else None


def _header(image, gray, reader):
    page = _selected_tab(image)
    if page is None or not _close_mark(gray):
        return None
    labels = _read(gray, [box for _, _, box in _TABS], reader)
    if [norm(label) for label in labels] != [label for _, label, _ in _TABS]:
        return None
    return page


def _ink_rows(gray, box, limit):
    x0, y0, x1, y1 = box
    occupied = np.flatnonzero(np.count_nonzero(gray[y0:y1, x0:x1] < 150, axis=1) >= 3) + y0
    bands = np.split(occupied, np.flatnonzero(np.diff(occupied) > 2) + 1)
    return [(int(band[0]), int(band[-1])) for band in bands if 5 <= len(band) <= 15][:limit]


def _log_boxes(gray, start, end):
    y0, y1 = start - 4, end + 5
    # The body occupies only part of a wide row. Trim the unused horizontal
    # space so the recognizer retains the original glyph proportions.
    ink = np.flatnonzero(np.any(gray[y0:y1, 95:379] < 145, axis=0))
    if not len(ink):
        return []
    x0, x1 = 95 + int(ink[0]), 95 + int(ink[-1])
    return [(18, y0, 54, y1), (max(95, x0 - 4), y0, min(379, x1 + 5), y1)]


def _read_logs(gray, reader):
    if len(gray) < 185:
        return None
    log_body = gray[98:-18, 17:388]
    if np.count_nonzero(log_body >= 175) < log_body.size * .65:
        return None
    filters = _read(gray, _LOG_FILTERS, reader)
    if [norm(label) for label in filters] != ["全部", "自动", "成长", "阵亡"]:
        return None
    boxes = []
    for start, end in _ink_rows(gray, (19, 99, 50, len(gray) - 18), 20):
        boxes.extend(_log_boxes(gray, start, end))
    texts = _read(gray, boxes, reader, .90)
    rows = [row for clock, body in zip(texts[::2], texts[1::2])
            if clock and body and (row := _log_row(f"{clock} {body}")) is not None]
    if not rows:
        # At midnight Engine clears the log and shows a centered notice.
        # A blank capture or unreadable events cannot prove a reset.
        if boxes:
            return None
        mid = 98 + log_body.shape[0] // 2
        notice, = _read(gray, [(158, mid-12, 248, mid+13)], reader)
        if norm(notice) != "暂无重要事件":
            return None
    return rows


def _read_battle(gray, reader):
    if len(gray) < 235:
        return None
    buttons = _read(gray, _BATTLE_STATS, reader)
    if [norm(label) for label in buttons] != ["输出", "承伤", "治疗"]:
        return None
    boxes = [(12, 41, 281, 59), (313, 41, 393, 59)]
    for y in (110, 141, 172, 202):
        boxes.extend(((49, y - 11, 174, y + 11), (279, y - 11, 391, y + 11)))
    summary, total, *values = _read(gray, boxes, reader, .78)
    if not any(norm(summary).startswith(label) for label in ("本关", "上一场", "今日")):
        # The timer and summary change during battle. Three distinct team
        # rows plus all three statistic selectors still identify the page,
        # but don't publish a stat without its time range.
        names = {m[0] for hero in values[::2] if (m := re.match(_HERO, hero))}
        return [] if len(names) >= 3 else None
    combat = [" · ".join(text for text in (summary, total) if text)]
    combat.extend(f"{hero} · {stat}" for hero, stat in zip(values[::2], values[1::2])
                  if re.match(_HERO, hero) and re.search(r"\d", stat))
    return combat


def _read_loot(gray, reader):
    # Engine sizes this page to the number of quality rows. Just after
    # midnight the report can contain only one or two visible qualities.
    if len(gray) < 232:
        return None
    title, = _read(gray, [(13, 151, 142, 169)], reader)
    if not norm(title).startswith("装备掉落"):
        return None
    boxes = []
    for start, end in _ink_rows(gray, (22, 191, 53, len(gray) - 14), 10):
        boxes.extend(((22, start - 4, 55, end + 5), (337, start - 4, 388, end + 5)))
    texts = _read(gray, boxes, reader, .83)
    counters = []
    for label, value in zip(texts[::2], texts[1::2]):
        if re.fullmatch(rf"{_AMOUNT}拾取", norm(value)):
            counters.append(norm(label) + norm(value))
    return _equipment_counts(counters)


def read_report(frame, reader, *, close_only=False):
    """Return the verified statistics panel and visible main navigation targets."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.dtype != np.uint8:
        return None
    height, width, channels = frame.shape
    if channels not in (3, 4) or not .65 * _WIDTH <= width <= 1.8 * _WIDTH:
        return None
    scale = width / _WIDTH
    if not 180 <= height / scale <= 1000:
        return None
    image = frame[:, :, :3]
    if channels == 4:
        image = np.where(frame[:, :, 3:4] != 0, image, 0)
    if width != _WIDTH:
        image = cv2.resize(image, (_WIDTH, round(height / scale)), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    selection = _header(image, gray, reader)
    if selection is None:
        return None
    if close_only:
        # Counters and the current battle summary change even while the
        # cursor is over X. This path can neither record data nor navigate.
        return Panel("report", selection, scale, data={}, buttons={"close":_CLOSE})

    data = {"logs": [], "combat": [], "equipment_counts": {}}
    readers = {"logs": ("logs", _read_logs), "battle": ("combat", _read_battle), "loot": ("equipment_counts", _read_loot)}
    if selection not in readers:
        return Panel("report", "other", scale, data=data)
    field, read_content = readers[selection]
    content = read_content(gray, reader)
    if content is None:
        return None

    data[field] = content
    buttons = {key: ((x0 + x1) // 2, (y0 + y1) // 2)
               for key, _, (x0, y0, x1, y1) in _TABS if key in readers}
    buttons["close"] = _CLOSE
    return Panel("report", selection, scale, data=data, buttons=buttons)
