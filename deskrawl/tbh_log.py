"""Read TaskBarHero's visible Chinese messages and chest cards from an isolated BGR frame."""

from collections import OrderedDict
from functools import cache
from pathlib import Path
import re
import time
import unicodedata

import cv2
import numpy as np

from .lootreader import LootReader


_SOURCE = re.compile(r"^\[(系统|战斗)\](.+)$")
_RECORD = re.compile(r"^\[((?:[01]\d|2[0-3]):[0-5]\d)\]\s*(.+)$")
_CLEAR = re.compile(r"通关了\s*(.+?)\s*\(\s*(\d{1,4})\s*秒\s*\)")
_CLIPPED_CLEAR = re.compile(r"(?:\[战斗\]\s*)?通关了\s*([^()]+?)\s*\(\s*(\d{1,4})\s*(?:秒\s*)?")
_PLAGUE20 = "折磨瘟疫之地 20"
_HANS = re.compile(r"[\u3400-\u9fff]")
_HAN_SPACING = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
_LEVEL_SPACING = re.compile(r"(?<=[\u3400-\u9fff])\s*(?=[0-9]+$)")
_NOISY_NAME = re.compile(r"[!?#@|=<>*�]")
_VERTICAL = np.ones((9, 1), dtype=np.uint8)
_CHEST_TYPES = (("blue", "蓝色宝箱"), ("brown", "棕色宝箱"))
_RECORDS_WIDTH = 362
_RECORDS_HEIGHT = 595
_RECORDS_LINE_WIDTH = 332
_RECORDS_ROWS = 17
_RECORDS_CACHE_SIZE = 128
_RECORDS_TABS = {5: ((30, 131, 199), (108, 108, 108), (17, 88, 145), (17, 88, 145)),
                 275: ((17, 88, 145), (108, 108, 108), (17, 88, 145), (30, 131, 199))}
_RECORDS_GRADES = (("稀有", (255, 159, 81)), ("罕见", (60, 255, 135)),
                   ("传奇", (0, 200, 255)), ("不朽", (98, 115, 255)))


def records_panel(frame: np.ndarray | None) -> tuple[int, int, int, int] | None:
    """Locate the All or System RECORDS tab at the calibrated UI scale."""
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3:
        return None
    height, width = frame.shape[:2]
    if height < _RECORDS_HEIGHT or width < _RECORDS_WIDTH:
        return None

    # The selected tab has a solid orange lower edge. Verify its position
    # relative to the other three tabs and the panel frame to reject HUD art.
    selected = cv2.inRange(frame[:, :, :3], (0, 89, 199), (4, 95, 207))
    contours, _ = cv2.findContours(selected, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if (w, h) != (82, 3):
            continue
        top, bottom = y - 61, y - 61 + _RECORDS_HEIGHT
        for edge, tab_colors in _RECORDS_TABS.items():
            left, right = x - edge, x - edge + _RECORDS_WIDTH
            if not (0 <= left < right <= width and 0 <= top < bottom <= height):
                continue
            panel = frame[top:bottom, left:right, :3]
            if (np.all(panel[39, [6, 96, 186, 276]] == tab_colors)
                    and np.all(panel[[1, 594], 32:330] == 85)):
                return left, top, right, bottom
    return None


def log_evidence(frame: np.ndarray) -> np.ndarray:
    """Return the active RECORDS panel or the compact message area for evidence."""
    bounds = records_panel(frame) or transparent_records_panel(frame)
    if bounds:
        left, top, right, bottom = bounds
        return frame[top:bottom, left:right]
    height = frame.shape[0]
    return frame[max(0, height - 470):height - 100]


def _read_event(text: str, score: float, source: str) -> dict | None:
    if score < 0.88:
        return None
    normalized = unicodedata.normalize("NFKC", text).strip()
    match = _SOURCE.fullmatch(normalized)
    if match is None or match[1] != source:
        return None
    body = _HAN_SPACING.sub("", match[2].strip())
    if not _HANS.search(body):
        return None
    if source == "战斗":
        clear = _CLEAR.fullmatch(body)
        if clear:
            level = _LEVEL_SPACING.sub(" ", clear[1].strip())
            duration = int(clear[2])
            if duration > 0 and _HANS.search(level) and not _NOISY_NAME.search(level):
                return {"kind": "通关", "detail": f"{level}（{duration} 秒）", "level": level,
                        "duration": duration}
            return None
    if re.search(r"背包(?:已满|空间不足|已装满)", body):
        return {"kind": "背包已满", "detail": body}
    if body.startswith("获得了"):
        name = body.removeprefix("获得了").strip()
        if score < 0.90 or len(_HANS.findall(name)) < 2 or _NOISY_NAME.search(name):
            return None
        # A clipped closing parenthesis on an old monster name can read
        # as "]" when it scrolls. Keep the monster and the channel intact.
        if source == "战斗" and re.fullmatch(r"(普通|关卡)宝箱\s*\([\u3400-\u9fff]+\]", name):
            name = name[:-1] + ")"
        name = re.sub(r"\s*\(\s*([^()]+?)\s*\)", r"（\1）", name)
        return {"kind": "获得", "detail": name, "loot": name}
    # A broken clear message cannot establish a clear or update the route.
    if body.startswith("通关"):
        return None
    if score >= 0.94:
        if source == "战斗" and "挑战失败" in body:
            # OCR can insert a space before the level number on scroll.
            # Keep a failure as a notice, never a completion.
            body = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=\d+\s*挑战失败)", "", body)
        return {"kind": "提示", "detail": body}
    return None


def _read_records_event(text: str, score: float, row: np.ndarray, *, require_channel=False) -> dict | None:
    match = _RECORD.fullmatch(unicodedata.normalize("NFKC", text).strip())
    if not match:
        return None
    clock, body = match.groups()
    tagged = _SOURCE.fullmatch(body)
    if tagged:
        channel = tagged[1]
    elif require_channel or body.startswith("["):
        # A broken channel tag could become a false anchor for the log window.
        return None
    else:
        channel = "战斗" if body.startswith("通关") else "系统"
        body = f"[{channel}]{body}"
    event = _read_event(body, score, channel)
    if event is None:
        return None
    if event["kind"] == "获得":
        event["quality"] = _records_quality(row)
    return {**event, "channel": channel, "records_time": clock}


def _clipped_records_clear(text: str, score: float, row: np.ndarray, *, for_observer=False) -> dict | None:
    width = row.shape[1]
    if score < .94 or width not in (_RECORDS_LINE_WIDTH - 1, _RECORDS_LINE_WIDTH):
        return None
    match = _RECORD.fullmatch(unicodedata.normalize("NFKC", text).strip())
    clipped = _CLIPPED_CLEAR.fullmatch(match[2]) if match else None
    if clipped is None:
        return None
    # The trimmer keeps two columns after the final stroke. The last
    # antialiased pixel may fade below 31 as the same row scrolls up.
    edge = cv2.cvtColor(row[:, -3:], cv2.COLOR_BGR2GRAY) >= 31
    if np.count_nonzero(edge) < 3 or (width == _RECORDS_LINE_WIDTH and not edge[:, -2:].any()):
        return None
    level = _LEVEL_SPACING.sub(" ", _HAN_SPACING.sub("", clipped[1]))
    if not _HANS.search(level) or _NOISY_NAME.search(level):
        return None
    event = {"kind": "通关", "detail": level, "level": level, "channel": "战斗",
             "records_time": match[1], "anchor_only": True}
    if (for_observer and level == _PLAGUE20 and match[1].isascii()
            and match[2].startswith("[战斗]") and re.fullmatch(r"[1-9][0-9]{1,2}", clipped[2])):
        event["observer_clear"] = score >= .97
        event["observer_digits"] = clipped[2]
    return event


def _records_quality(row: np.ndarray) -> str:
    # Exclude the clock and any colored channel label. The remaining
    # neutral characters in "获得了" do not vote toward an item's color.
    # Compare the item's ink ratios so the anti-aliased edges also vote.
    pixels = row[:, 116:, :3].reshape(-1, 3).astype(np.int32)
    peak = pixels.max(axis=1)
    pixels = pixels[(peak >= 85) & (peak - pixels.min(axis=1) >= 50)]
    if len(pixels) < 16:
        return "待核"
    peak = pixels.max(axis=1, keepdims=True)
    for quality, color in _RECORDS_GRADES:
        match = (np.abs(pixels * 255 - peak * color) <= peak * 5).all(axis=1)
        if match.mean() >= .85:
            return quality
    return "待核"


def _covered_gain(event: dict | None, row: np.ndarray) -> bool:
    if (not event or event["kind"] != "获得" or event["channel"] != "系统"
            or event["quality"] != "待核" or row.shape[0] != 21):
        return False
    # The item's name starts after the clock, channel and 获得了. A dense
    # sprite across the full row height is wider than a native glyph.
    name = row[:, 165:169 + 18 * len(event["loot"]), :3]
    ink = (name.max(axis=2) >= 120) & (np.ptp(name, axis=2) >= 50)
    if not ink[0].any() or not ink[-1].any():
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8))
    return any(height == row.shape[0] and width >= 24 and area * 2 >= width * height
               for _, _, width, height, area in stats[1:])


def _trim_records_line(row: np.ndarray) -> np.ndarray | None:
    gray = cv2.cvtColor(row, cv2.COLOR_BGR2GRAY)
    cols = np.flatnonzero((gray >= 31).sum(axis=0) >= 2)
    return row[:, :cols[-1] + 3] if cols.size and cols[-1] >= 56 else None


def _records_rows(panel: np.ndarray) -> list[np.ndarray] | None:
    """Return visible rows at the live end, or None while viewing scrollback."""
    scrollbar = panel[71:556, 345:358, :3]
    thumb = np.flatnonzero((scrollbar >= 220).all(axis=2).sum(axis=1) >= 4)
    # At the live end the white center of the thumb stops at panel row 538.
    if thumb.size and thumb[-1] + 71 < 537:
        return None

    rows = []
    for index in range(_RECORDS_ROWS):
        y = round(84 + 28.75 * index)
        line = _trim_records_line(panel[y - 10:y + 11, 10:10 + _RECORDS_LINE_WIDTH, :3])
        if line is not None:
            rows.append(line)
    if len(rows) == _RECORDS_ROWS and not thumb.size:
        return None
    return rows


def _transparent_line(row):
    """The borderless log can show eight more pixels of a coloured name."""
    end = _RECORDS_LINE_WIDTH
    if row.shape[1] > end:
        ink = row[:, end-3:end+8]
        colour = (np.ptp(ink, axis=2) >= 50) & (ink.max(axis=2) >= 85)
        if colour[:, :3].sum() >= 3 and colour[:, 3:].sum() >= 3:
            end += 8
    return _trim_records_line(row[:, :end])


def _transparent_records(frame: np.ndarray | None) -> tuple[list[np.ndarray], tuple[int, int, int, int]] | None:
    """Find the aligned clock prefixes where RECORDS has no chrome."""
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3 or min(frame.shape[:2]) < 300:
        return None
    height, width = frame.shape[:2]
    top = max(0, height - 780)
    area = frame[top:height - 205, :, :3]
    blue, green, red = cv2.split(area)
    neutral = (blue >= 44) & (cv2.absdiff(blue, green) <= 3) & (cv2.absdiff(green, red) <= 3)
    mask = neutral.astype(np.uint8)
    stems = cv2.erode(mask, _VERTICAL, anchor=(0, 0))
    starts = stems.copy()
    starts[1:] &= 1 - stems[:-1]
    starts[:, 1:] &= 1 - stems[:, :-1]
    columns: dict[int, list[int]] = {}
    for y, x in np.argwhere(starts):
        if not (5 <= x < width - 58 and 4 <= y < area.shape[0] - 17):
            continue
        if not stems[y - 1:y + 3, x + 50:x + 55].any():
            continue
        if (mask[y:y + 3, x + 2:x + 5].sum() < 2 or mask[y + 11:y + 17, x + 2:x + 5].sum() < 2
                or mask[y:y + 12, x - 3:x].sum() > 3):
            continue
        columns.setdefault(int(x), []).append(int(y))
    if not columns:
        return None

    # Clock brackets share a column and a 28.75-pixel row cadence. The
    # complete stems exclude the partial line clipped by the upper edge.
    spacing = 28.75
    for column, positions in columns.items():
        bottom = positions[-1]
        columns[column] = [y for y in positions
                           if abs(bottom - y - round((bottom - y) / spacing) * spacing) <= 1]
    x, lines = max(columns.items(), key=lambda column: len(column[1]))
    if len(lines) == 1:
        # When the hero bag covers the history, verify the isolated clock
        # against the adjacent colored channel before preferring its column.
        tags = {(y, x) for _, mask in _prefix_masks(area) for y, x in _brackets(mask)}
        labeled = next(((column, ys) for column, ys in columns.items()
                        if any(abs(y - ys[0]) <= 1 and abs(tag_x - column - 61) <= 2
                               for y, tag_x in tags)), None)
        if labeled:
            x, lines = labeled
    left = x - 5
    right = min(width, left + _RECORDS_LINE_WIDTH)
    rows = []
    for y in lines:
        line = _transparent_line(area[y - 4:y + 17, left:right + 8])
        if line is not None:
            rows.append(line)
    if not rows:
        return None
    right = max(right, left + max(row.shape[1] for row in rows))
    return rows, (left, top + lines[0] - 4, right, top + lines[-1] + 17)


def transparent_records_panel(frame: np.ndarray | None) -> tuple[int, int, int, int] | None:
    """Return the visible transparent log bounds when two or more rows agree."""
    transparent = _transparent_records(frame)
    return transparent[1] if transparent is not None and len(transparent[0]) >= 2 else None


def _prefix_masks(image: np.ndarray) -> tuple[tuple[str, np.ndarray], ...]:
    # The prefixes are color-coded. Proportional channels also retain
    # anti-aliased glyph edges over the transparent portion of the game.
    blue, green, red = cv2.split(image.astype(np.int16))
    system = ((green >= 91) & (np.abs(blue * 5 - green * 2) < 40)
              & (np.abs(red * 8 - green * 5) < 55))
    battle = ((red >= 91) & (np.abs(blue * 12 - red * 5) < 95)
              & (np.abs(green * 21 - red * 10) < 150))
    return ("系统", system.astype(np.uint8)), ("战斗", battle.astype(np.uint8))


def _brackets(mask: np.ndarray) -> list[tuple[int, int]]:
    stems = cv2.erode(mask, _VERTICAL, anchor=(0, 0))
    starts = stems.copy()
    starts[1:] &= 1 - stems[:-1]
    starts[:, 1:] &= 1 - stems[:, :-1]
    brackets = []
    for y, x in np.argwhere(starts):
        if x < 4 or x + 50 >= mask.shape[1] or y < 4 or y + 18 >= mask.shape[0]:
            continue
        # Both sides of a bracketed prefix have long thin stems, a short cap,
        # and a gap. Requiring the pair excludes most colored combat effects.
        if not (mask[y:y + 2, x + 2:x + 5].any() and
                mask[y + 10:y + 18, x + 2:x + 5].any()):
            continue
        if mask[y:y + 10, x - 3:x].sum() > 3:
            continue
        right = stems[y - 1:y + 3, x + 34:x + 48]
        if not right.any():
            continue
        if mask[y:y + 10, x + 49:x + 51].sum() > 4:
            continue
        brackets.append((int(y), int(x)))
    return brackets


def _log_rows(frame: np.ndarray) -> list[tuple[str, np.ndarray]]:
    if frame.ndim != 3 or frame.shape[2] < 3 or min(frame.shape[:2]) < 250:
        return []
    # TBH is anchored to the bottom of its own transparent client, including
    # when another application occupies the foreground. Keep the full width.
    height = frame.shape[0]
    region = frame[max(0, height - 470):height - 100, :, :3]
    candidates = []
    for source, mask in _prefix_masks(region):
        for y, x in _brackets(mask):
            candidates.append((y, x, source))
    rows = []
    for y, x, source in sorted(candidates):
        gray = cv2.cvtColor(region[y - 3:y + 17, x - 4:x + 520], cv2.COLOR_BGR2GRAY)
        cols = np.flatnonzero((gray >= 44).sum(axis=0) >= 2)
        if not cols.size or cols[-1] < 60:
            continue
        # Trim off unrelated UI to the right without cutting out the seconds
        # after a map name or the variant after a chest title.
        gaps = np.flatnonzero(np.diff(cols) > 17)
        right = min(gray.shape[1], cols[gaps[0] if gaps.size else -1] + 5)
        if right < 64 or (gray[:, :right] >= 44).mean() > 0.57:
            continue
        rows.append((source, np.pad(gray[:, :right], ((4, 4), (2, 4)))))
    return rows


def _is_subsequence(values: list[tuple], history: list[tuple]) -> bool:
    cursor = iter(history)
    return all(value in cursor for value in values)


def _records_keys(events: list[dict]) -> list[tuple]:
    # Matching a clear by its level keeps a partially occluded duration from
    # breaking the sequence of otherwise identical time-stamped rows.
    return [(event["records_time"], event["channel"], event["kind"], event.get("level", event["detail"]))
            for event in events]


def _new_suffix(current: list[tuple], previous: list[tuple], events: list[dict], *, minimum_overlap=1) -> list[dict]:
    if not previous:
        return events
    for overlap in range(min(len(previous), len(current)), minimum_overlap - 1, -1):
        if previous[-overlap:] == current[:overlap]:
            return events[overlap:]
    return []


@cache
def _chest_templates() -> tuple[tuple[str, np.ndarray], ...]:
    folder = Path(__file__).resolve().parents[1] / "assets" / "tbh"
    templates = []
    for color, label in _CHEST_TYPES:
        for suffix in ("card", "card-arriving", "card-v2"):
            path = folder / f"{color}-{suffix}.png"
            if path.is_file():
                image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
                if image is not None:
                    templates.append((label, image))
    return tuple(templates)


def _brown_pips(card):
    """TBH also fills the two five-pip rows in dark brown, left to right."""
    if card.shape[0]<46 or card.shape[1]<60:
        return False
    b,g,r=cv2.split(card[30:46].astype(np.int16))
    brown=(r>=52)&(r<=86)&(r-g>=12)&(r-g<=30)&(g-b>=12)&(g-b<=33)
    active=[np.count_nonzero(brown[y-1:y+2,x-1:x+2])>=8
            for y in (4,12) for x in (17,26,35,44,52)]
    return any(active) and active==sorted(active,reverse=True)


def visible_chests(frame: np.ndarray) -> tuple[str, ...]:
    """Return distinct visible card colors in a stable order at the calibrated UI scale."""
    if frame.ndim != 3 or frame.shape[2] < 3 or min(frame.shape[:2]) < 250:
        return ()
    height = frame.shape[0]
    area = frame[max(0, height - 275):height - 108, :, :3]
    if np.count_nonzero(cv2.inRange(area, (213, 213, 213), (255, 255, 255))) < 700:
        return ()

    # Match the entire icon and card together. White hit effects, chat text and
    # sprites alone are much less distinctive than this combined silhouette.
    peaks = []
    for label, template in _chest_templates():
        h, w = template.shape[:2]
        responses = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
        for _ in range(3):
            _, score, _, (x, y) = cv2.minMaxLoc(responses)
            if score < 0.79:
                break
            if score < 0.90:
                # Purple charge pips replace the template's grey ones as a
                # chest fills. Keep both the card silhouette and icon checks.
                card=area[y:y+h,x:x+w]
                top=cv2.matchTemplate(card[:30],template[:30],cv2.TM_CCOEFF_NORMED)[0,0]
                icon=cv2.matchTemplate(card[3:28,17:52],template[3:28,17:52],cv2.TM_CCOEFF_NORMED)[0,0]
                blue,green,red=cv2.split(card[30:46,12:w-12].astype(np.int16))
                charged=np.count_nonzero((blue>130)&(blue>green+60)&(red>green+35))
                if top<.93 or icon<.94 or (charged<10 and not _brown_pips(card)):
                    responses[max(0,y-20):y+21,max(0,x-30):x+31]=0
                    continue
                score=float(min(top,icon))
            peaks.append((score, x + w // 2, y + h // 2, label))
            responses[max(0, y - 20):y + 21, max(0, x - 30):x + 31] = 0
    found = set()
    remaining = sorted(peaks, reverse=True)
    while remaining:
        best, x, y, label = remaining.pop(0)
        competing = []
        separate = []
        for peak in remaining:
            if abs(peak[1] - x) < 30 and abs(peak[2] - y) < 23:
                competing.append(peak)
            else:
                separate.append(peak)
        if all(other[3] == label or best - other[0] >= 0.035 for other in competing):
            found.add(label)
        remaining = separate
    return tuple(label for _, label in _CHEST_TYPES if label in found)


class TBHLog:
    """Expose newly visible events in chronological order, including the initial rows."""

    def __init__(self, *, observe_clipped_clears=False) -> None:
        self._reader = LootReader()
        self._records_ocr: OrderedDict[tuple, tuple[str, float]] = OrderedDict()
        self._colour_reads = OrderedDict()
        self._visible: list[tuple] | None = []
        self._visible_records = None
        self._last_coherent = None
        self._last_at = None
        self._last_records = None
        self._observe_clipped_clears = observe_clipped_clears
        self._observer_latest_minute: int | None = None
        self._observer_latest_plague_clear: int | None = None
        self._observer_counted_clips: set[int] = set()
        self._observer_pending_clips: dict[int, tuple[str, int]] = {}

    def _decoded(self,frame):
        rows = _log_rows(frame)
        if not rows:
            return [], False
        readings = self._reader._ocr([row for _, row in rows])
        events = [{**event, "channel":source} for (source, _), (text, score) in zip(rows, readings)
                  if (event := _read_event(text, score, source)) is not None]
        return events, len(events)==len(rows)

    def _read_record_text(self, rows: list[np.ndarray]) -> list[tuple[str, float]]:
        gray = [cv2.cvtColor(row, cv2.COLOR_BGR2GRAY) for row in rows]
        keys = [(line.shape, line.tobytes()) for line in gray]
        missing = {key: line for key, line in zip(keys, gray) if key not in self._records_ocr}
        if missing:
            readings = self._reader._ocr([np.pad(line, ((4, 4), (2, 4))) for line in missing.values()])
            self._records_ocr.update(zip(missing, readings))
        results = []
        for key in keys:
            results.append(self._records_ocr[key])
            self._records_ocr.move_to_end(key)
        while len(self._records_ocr) > _RECORDS_CACHE_SIZE:
            self._records_ocr.popitem(last=False)
        return results

    def _check_obscured_gain(self, event, row):
        """Isolate a coloured item name from overlapping battle effects."""
        if (not event or event.get("channel")!="系统" or event.get("kind")!="获得"
                or event.get("quality")!="待核" or row.shape[0]!=21):
            return event
        from .market_catalog import catalog, EQUIPMENT
        name=event["loot"]
        names=catalog("tbh").by_name
        if not names or name in names or not re.fullmatch(r"[\u3400-\u9fff]{3,9}",name):
            return event
        # The clock, channel and 获得了 occupy the first 165 pixels.
        pixels=row[:,165:,:3].astype(np.int32)
        peak=pixels.max(axis=2)
        ink=(peak>=85)&(peak-pixels.min(axis=2)>=50)
        if ink.sum()<60:
            return event
        for grade,colour in _RECORDS_GRADES:
            match=(np.abs(pixels*255-peak[:,:,None]*colour)<=peak[:,:,None]*5).all(axis=2)
            if np.count_nonzero(ink&match)<.65*ink.sum():
                continue
            line=np.where(match & (peak>10),peak,0).astype(np.uint8)
            key=(line.shape,line.tobytes())
            if key not in self._colour_reads:
                images=[np.pad(cv2.resize(line,None,fx=z,fy=z),((4,4),(5,5))) for z in (1,2,3)]
                self._colour_reads[key]=self._reader._ocr(images)
                if len(self._colour_reads)>_RECORDS_CACHE_SIZE:
                    self._colour_reads.popitem(last=False)
            votes=self._colour_reads[key]
            if len(votes)!=3 or not all(text==votes[0][0] and score>=.97 for text,score in votes):
                return event
            candidate=votes[0][0]
            # Equipment listings omit some grades. Confirm the name and
            # category there, but take the grade only from the visible ink.
            versions=names.get(candidate)
            if (versions and all(item.group in EQUIPMENT for item in versions)
                    and len(name)==len(candidate) and sum(a!=b for a,b in zip(name,candidate))==1):
                return dict(event,loot=candidate,detail=candidate,quality=grade)
            return event
        return event

    def _read_frame(self, frame: np.ndarray, *, include_anchors=False) -> tuple[list[dict], bool | None, bool]:
        bounds = records_panel(frame)
        if bounds is None:
            transparent = _transparent_records(frame)
            if transparent is None:
                events, complete = self._decoded(frame)
                return events, complete, False
            rows, _ = transparent
            if len(rows) < 2:
                row = rows[0]
                text, score = self._read_record_text(rows)[0]
                event = _read_records_event(text, score, row, require_channel=True)
                if _covered_gain(event, row):
                    return [], None, True
                if event is not None:
                    return [self._check_obscured_gain(event,row)], True, True
                # A single unverified clock can be a covered old line.
                events, complete = self._decoded(frame)
                if complete:
                    return events, complete, False
                return [], None, True
        else:
            left, top, right, bottom = bounds
            rows = _records_rows(frame[top:bottom, left:right])
        if rows is None:
            return [], False, True
        events = []
        readable = 0
        for row, (text, score) in zip(rows, self._read_record_text(rows)):
            event = _read_records_event(text, score, row)
            if bounds is None:
                # Keep the prior checkpoint while the acquisition is covered.
                if _covered_gain(event, row):
                    return [], None, True
                event = self._check_obscured_gain(event,row)
            if event is None:
                event = _clipped_records_clear(text, score, row,
                                               for_observer=bounds is None and self._observe_clipped_clears)
            if event is not None:
                readable += 1
                if include_anchors or not event.get("anchor_only"):
                    events.append(event)
        return events, readable == len(rows), True

    def harvest_view(self, frame: np.ndarray) -> tuple[list[dict], bool | None, bool]:
        return self._read_frame(frame, include_anchors=True)

    @staticmethod
    def harvest_window(view, previous, *, rebase=False, minimum_overlap=1):
        """Compare a multi-row, live time-stamped log against a saved checkpoint."""
        events, complete, records = view
        if not records or not complete or len(events) < 2:
            return None, []
        keys = [list(key) for key in _records_keys(events)]
        if not previous:
            return keys, []
        if _is_subsequence(keys, previous):
            return previous, []
        added = _new_suffix(keys, previous, events, minimum_overlap=minimum_overlap)
        if not added and not rebase:
            return None, []
        # Battle effects can cover the last character of 获得了, leaving a
        # high-confidence generic notice. Commit the clean prefix only for
        # newly appended rows. A later clear frame can still confirm the gain.
        while (added and added[-1].get("channel")=="系统"
               and added[-1].get("kind")=="提示"
               and added[-1].get("detail","").startswith("获得")):
            added=added[:-1]
            keys=keys[:-1]
            if not added:
                return previous, []
        return keys, [event for event in added if not event.get("anchor_only")]

    def fresh(self, frame: np.ndarray, now: float | None = None, view=None) -> list[dict]:
        """Baseline history after any capture gap; accept only new visible suffixes."""
        now = time.monotonic() if now is None else now
        events, complete, records = self.harvest_view(frame) if view is None else view
        if complete is None:
            return []
        if not complete:
            self._last_coherent = None
            return []
        current = _records_keys(events) if records else [(e["channel"], e["kind"], e["detail"]) for e in events]
        old = self._last_coherent
        # A burst can require OCR on a full new viewport. The time-stamped
        # records still need a visible overlap to establish a new suffix.
        gap_limit = 8 if records else 2.5
        gap = self._last_at is None or not 0 <= now - self._last_at <= gap_limit
        switched = records != self._last_records
        self._last_at = now
        self._last_records = records
        if gap or switched or old is None:
            self._last_coherent = current
            return []
        if _is_subsequence(current, old):
            return []
        added = _new_suffix(current, old, events)
        if records and len(current) == 1 and len(old) > 1 and not added:
            # A panel can temporarily expose just the newest clock row.
            # Keep the overlapping history until the full log is visible.
            return []
        self._last_coherent = current
        if records or added:
            return [event for event in added if not event.get("anchor_only")]
        # In the compact HUD, Unity replaces its only row instead of
        # scrolling it. A prompt observed in two contiguous HUD samples is
        # distinguishable from the same message held across many frames.
        if len(old) == len(current) == 1:
            return events
        # Expanding the HUD can expose older rows above the previous suffix.
        anchors = [end for end in range(1, len(current) + 1) if current[end - 1] == old[-1]]
        if len(anchors) == 1 and len(old) == 1:
            return events[anchors[0]:]
        return []

    def _observer_record_minute(self, clock: str) -> int:
        hours, minutes = map(int, clock.split(":"))
        minute = hours * 60 + minutes
        latest = self._observer_latest_minute
        if latest is not None:
            # Resolve clock-only rows relative to the latest record, including
            # midnight. Reappearing older rows must not advance the clock.
            minutes_per_day = 24 * 60
            half_day = minutes_per_day // 2
            minute = latest + (minute - latest + half_day) % minutes_per_day - half_day
            if minute > latest:
                self._observer_counted_clips = {seen for seen in self._observer_counted_clips
                                                if seen >= minute - half_day}
                self._observer_pending_clips = {seen: proof for seen, proof in self._observer_pending_clips.items()
                                                if seen >= minute - 30}
        if latest is None or minute > latest:
            self._observer_latest_minute = minute
        return minute

    def _record_updates(self, events: list[dict], added: list[dict], *, confirm_clips=False) -> list[dict]:
        if not self._observe_clipped_clears:
            return [event for event in added if not event.get("anchor_only")]
        new_rows = {id(event) for event in added}
        updates = []
        for index, event in enumerate(events):
            minute = self._observer_record_minute(event["records_time"])
            is_new_row = id(event) in new_rows
            if event.get("level") != _PLAGUE20:
                if is_new_row and not event.get("anchor_only"):
                    updates.append(event)
                continue
            clipped = event.get("anchor_only")
            last_clear = self._observer_latest_plague_clear
            advances = last_clear is None or minute > last_clear
            if clipped:
                digits = event.get("observer_digits")
                if not digits or minute in self._observer_counted_clips:
                    continue
                # A weak reading on the newly exposed bottom row is not a
                # clear. Require the same clock, level and digit prefix again
                # after the text has moved up in a contiguous log viewport.
                pending = self._observer_pending_clips.get(minute)
                if pending and confirm_clips and index < pending[1] and digits == pending[0]:
                    self._observer_pending_clips.pop(minute)
                    self._observer_counted_clips.add(minute)
                    self._observer_latest_plague_clear = max(minute, last_clear or minute)
                    updates.append(event)
                    continue
                if not event.get("observer_clear"):
                    if is_new_row and confirm_clips and advances and minute == self._observer_latest_minute:
                        self._observer_pending_clips.setdefault(minute, (digits, index))
                    continue
            else:
                self._observer_pending_clips.pop(minute, None)
            if advances:
                self._observer_latest_plague_clear = minute
            if is_new_row and clipped and confirm_clips and advances and minute == self._observer_latest_minute:
                self._observer_counted_clips.add(minute)
                updates.append(event)
            elif is_new_row and not clipped and minute not in self._observer_counted_clips:
                updates.append(event)
        return updates

    def update(self, frame: np.ndarray) -> list[dict]:
        events, complete, records = self.harvest_view(frame)
        if complete is None:
            return []
        initial = self._visible_records is None
        switched = not initial and self._visible_records != records
        self._visible_records = records
        if records:
            previous = self._visible
            if not complete:
                self._visible = None
                return []
            current = _records_keys(events)
            if switched or previous is None:
                self._visible = current
                return self._record_updates(events, [])
            if _is_subsequence(current, previous):
                return []
            added = _new_suffix(current, previous, events)
            if len(current) == 1 and len(previous) > 1 and not added:
                return []
            self._visible = current
            return self._record_updates(events, added, confirm_clips=bool(previous) and len(current) - len(added) >= 2)
        current = [(event["kind"], event["detail"]) for event in events]
        if switched:
            self._visible = current if current else None
            return []
        previous = self._visible
        if previous is None:
            if current:
                self._visible = current
            return []
        if not current or _is_subsequence(current, previous):
            # Keep the last coherent snapshot when lines are temporarily
            # covered, the log hides or a single row has poor OCR.
            return []
        self._visible = current
        for overlap in range(min(len(previous), len(current)), 0, -1):
            if _is_subsequence(current[:overlap], previous):
                return events[overlap:]
        return events
