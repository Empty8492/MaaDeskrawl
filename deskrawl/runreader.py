"""Track new Gray Crown 4 completions in the visible combat log."""

import re
import unicodedata

import cv2
import numpy as np

from . import vision
from .lootreader import LootReader, _normalize_crop, _REFERENCE_HEIGHT


# The screenshot displays 灰烬. The small log font produced these specific OCR variants.
_COMPLETION = re.compile(r"灰[烬烟爆炽炬]之冠:4通关,用时([0-9]{1,3}):([0-5][0-9])\.([0-9]{2})")
_MAP = "炼狱 · 灰烬之冠 4"
_ROW_BACKGROUND = np.array([79, 112, 141], dtype=np.int16)


def _duration(text: str) -> float | None:
    normalized = "".join(unicodedata.normalize("NFKC", text).split())
    match = _COMPLETION.fullmatch(normalized)
    if match is None:
        return None
    minutes, seconds, hundredths = map(int, match.groups())
    return (minutes * 6000 + seconds * 100 + hundredths) / 100


def _log_panel(frame: np.ndarray) -> np.ndarray | None:
    if frame.ndim != 3 or frame.shape[2] < 3:
        return None
    cropped = frame.shape[:2] == (233, 304)
    if cropped:
        panel = frame[:, :, :3]
    else:
        if frame.shape[0] < 600:
            return None
        scale = frame.shape[0] / _REFERENCE_HEIGHT
        left, right = round(150 * scale), round(454 * scale)
        if frame.shape[1] < right:
            return None
        top, bottom = round(425 * scale), round(658 * scale)
        panel = _normalize_crop(frame[top:bottom, left:right, :3], scale)

    # Two horizontal metal rails and the white 日志 heading inside a dark header
    # identify the log even when the inventory covers the right-hand scrollbar.
    top_rail = (panel[:8, 12:277, 0] >= 112).mean(axis=1).max()
    lower_rail = (panel[225:232, 12:277, 0] >= 108).mean(axis=1).max()
    title = panel[16:39, 145:189]
    bright = np.count_nonzero(title.min(axis=2) >= 165)
    surround = panel[16:39, 25:100]
    if top_rail < 0.82 or lower_rail < 0.82 or bright < 70 or (surround.max(axis=2) <= 65).mean() < 0.90:
        return None
    if cropped and (panel.dtype != np.uint8 or not vision.near(panel, "logtitle", 102, 5, 4, .90)):
        return None
    return panel


def _short_row_layout(delta, background):
    """Verify the short coloured body, dark separators and clear prefix."""
    if background.shape != (18, 297):
        return False
    right_body = background[1:16, 260:278].mean(axis=1)
    right_borders = (delta[[0, 16, 17], 260:278].max(axis=2) <= -6).mean(axis=1)
    return bool(right_body.min() >= .90 and right_borders.min() >= .90 and
                background[1, 9:71].mean() >= .80)


def _log_rows(panel: np.ndarray) -> tuple[np.ndarray, ...] | None:
    rows = tuple(panel[53 + row * 24:71 + row * 24, 5:302] for row in range(7))
    filled = []
    for row in rows:
        delta = row.astype(np.int16) - _ROW_BACKGROUND
        background = np.abs(delta).max(axis=2) <= 15
        coverage = background.mean()
        # A long line leaves less visible fill. Verify the intact frame of
        # the short row before accepting a small drop in the overall coverage.
        filled.append(coverage >= .38 or (.35 <= coverage and _short_row_layout(delta, background)))
    occupied = [index for index, has_background in enumerate(filled) if has_background]
    if not occupied:
        body = panel[51:217, 7:297]
        return () if np.mean(body.max(axis=2) <= 65) >= 0.90 else None
    start, end = occupied[0], occupied[-1] + 1
    if not all(filled[start:end]):
        return None
    return tuple(row.copy() for row in rows[start:end])


def _overlap(before: tuple[np.ndarray, ...], after: tuple[np.ndarray, ...]) -> int:
    for size in range(min(len(before), len(after)), 0, -1):
        if all(np.array_equal(left, right) or np.max(cv2.absdiff(left, right)) <= 3
               for left, right in zip(before[-size:], after[:size])):
            return size
    return 0


def _ocr_image(row: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(row, cv2.COLOR_BGR2GRAY).astype(np.int16)
    columns = np.flatnonzero((gray >= 147).sum(axis=0) >= 2)
    right = min(gray.shape[1], max(242, columns[-1] + 7)) if columns.size else 242
    signal = np.clip((gray[:, :right] - 106) * 2, 0, 255).astype(np.uint8)
    return np.pad(signal, ((4, 4), (0, 0)))


def rift_duration(text):
    text="".join(unicodedata.normalize("NFKC",text).split())
    m=re.fullmatch(r"神话裂隙\(层级50\)通关,用时(\d{1,2}):([0-5]\d)",text)
    return int(m[1])*60+int(m[2]) if m else None


class RunReader:
    """Keep one reader per observed session and feed frames in capture order.

    Call ``update`` on every sampled frame, including when the log is hidden.
    The first visible log establishes a baseline. The target difficulty must
    already have been verified by the session because the log omits it.
    """

    def __init__(self, reader: LootReader, *, rift=False) -> None:
        self.rift=rift
        self._reader = reader
        self._previous: tuple[np.ndarray, ...] | None = None

    def visible(self, frame: np.ndarray) -> bool:
        """Confirm the C log from its panel geometry without invoking OCR."""
        return _log_panel(frame) is not None

    def update(self, frame: np.ndarray) -> list[dict]:
        """Return newly observed completions, in oldest-first order."""
        panel = _log_panel(frame)
        current = _log_rows(panel) if panel is not None else None
        previous = self._previous
        if previous is None or current is None:
            self._previous = current
            return []
        if not current:
            self._previous = current
            return []

        if self.rift:
            overlap = _overlap
        else:
            # Use the same antialiasing checks as pickup logs in both
            # directions. Unchanged or backwards views never add a clear.
            from .chest_log import _overlap as same_rows, _scroll_overlap
            def overlap(first, second):
                shared = same_rows(first, second)
                if shared < 2 and len(first) == len(second) == 7:
                    return _scroll_overlap(first, second) or shared
                return shared
        forward = overlap(previous, current)
        if forward == len(current):
            return []
        backward = overlap(current, previous)
        if backward >= 2 and backward >= forward:
            # Scrolling up can expose older completions. Keep the last known tail.
            return []
        self._previous = current

        # An entirely replaced window is only a new baseline. When the log is
        # still filling, an append can also be proven from a shorter prefix.
        known_prefix = len(previous) < 7 and len(current) > len(previous) and forward == len(previous)
        if forward < 2 and not known_prefix:
            return []

        events = []
        for text, score in self._reader._ocr([_ocr_image(row) for row in current[forward:]]):
            decoder=rift_duration if self.rift else _duration
            duration = decoder(text) if score >= (0.93 if self.rift else 0.86) else None
            if duration is not None:
                events.append({"duration": duration, "result": "通关", "map": "神话裂隙 50 层" if self.rift else _MAP,
                               "exp": None, "gold": None, "loot": "—", "wave": "—"})
        return events
