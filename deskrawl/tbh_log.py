"""Read TaskBarHero's visible Chinese messages and chest cards from an isolated BGR frame."""

from functools import cache
from pathlib import Path
import re
import unicodedata

import cv2
import numpy as np

from .lootreader import LootReader


_SOURCE = re.compile(r"^\[(系统|战斗)\](.+)$")
_CLEAR = re.compile(r"通关了\s*(.+?)\s*\(\s*(\d{1,4})\s*秒\s*\)")
_HANS = re.compile(r"[\u3400-\u9fff]")
_HAN_SPACING = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
_LEVEL_SPACING = re.compile(r"(?<=[\u3400-\u9fff])\s*(?=[0-9]+$)")
_NOISY_NAME = re.compile(r"[!?#@|=<>*�]")
_VERTICAL = np.ones((9, 1), dtype=np.uint8)
_CHEST_TYPES = (("blue", "蓝色宝箱"), ("brown", "棕色宝箱"))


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
        name = re.sub(r"\s*\(\s*([^()]+?)\s*\)", r"（\1）", name)
        return {"kind": "获得", "detail": name, "loot": name}
    # A broken clear message cannot establish a clear or update the route.
    if body.startswith("通关"):
        return None
    if score >= 0.94:
        return {"kind": "提示", "detail": body}
    return None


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


def _is_subsequence(values: list[tuple[str, str]], history: list[tuple[str, str]]) -> bool:
    cursor = iter(history)
    return all(value in cursor for value in values)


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
            if score < 0.90:
                break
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

    def __init__(self) -> None:
        self._reader = LootReader()
        self._visible: list[tuple[str, str]] = []

    def update(self, frame: np.ndarray) -> list[dict]:
        rows = _log_rows(frame)
        if not rows:
            return []
        readings = self._reader._ocr([row for _, row in rows])
        events = [event for (source, _), (text, score) in zip(rows, readings)
                  if (event := _read_event(text, score, source)) is not None]
        current = [(event["kind"], event["detail"]) for event in events]
        previous = self._visible
        if not current or _is_subsequence(current, previous):
            # Keep the last coherent snapshot when lines are temporarily
            # covered, the log hides or a single row has poor OCR.
            return []
        self._visible = current
        for overlap in range(min(len(previous), len(current)), 0, -1):
            if _is_subsequence(current[:overlap], previous):
                return events[overlap:]
        return events
