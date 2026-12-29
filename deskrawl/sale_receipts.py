"""Read the Chinese carriage sale notices visible during a Grey 4 fight."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
import re
import unicodedata

import cv2
import numpy as np

from .lootreader import LootReader, _BRACKETS, _runs, _visible_quality
from .vision import SHAPE, lava


_SALE = re.compile(r"出售\[([\u3400-\u9fff·]{2,16})\]获得([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,8})金币")
_NAME = re.compile(r"\[([\u3400-\u9fff·]{2,16})\]")


def _clean(text):
    return "".join(unicodedata.normalize("NFKC", text).translate(_BRACKETS).split())


def _banners(frame):
    # The HUD adds a dark metal border above and below each toast. Read the
    # entire height between them: a single wrapped 币 is meaningful.
    region = frame[475:920, :210]
    blue, green, red = np.moveaxis(region.astype(np.int16), -1, 0)
    rail = ((red >= 27) & (red <= 135) & (red - green >= 3) & (green - blue >= 2))
    panel = ((blue >= 14) & (blue <= 62) & (blue - green >= 3) & (blue - red >= 4))
    across = rail[:, 8:176].mean(axis=1)
    tops = np.flatnonzero((across > .78) & (rail[:, 181:208].mean(axis=1) > .75))
    last = -50
    for top in tops:
        if top - last < 36 or top + 41 >= len(region):
            continue
        if (panel[top+2, 8:176].mean() < .8 or panel[top+2, 181:208].mean() < .8
                or across[top+37:top+41].max() < .28):
            continue
        last = top
        yield region[top+5:top+38, 4:178]


def _text_rows(band):
    bright = band.max(axis=2).astype(np.int16)
    bright[24:, :37] = 0  # The HUD position handle can overlap this corner.
    mask = bright >= 84
    rows = _runs(mask.sum(axis=1) >= 3)
    result = []
    for start, stop in rows:
        if stop - start < 5:
            continue
        columns = np.flatnonzero(mask[start:stop].any(axis=0))
        line = bright[start:stop, columns[0]:columns[-1]+1]
        raster = np.pad(np.clip((line-35)*2, 0, 255).astype(np.uint8), ((2, 2), (3, 3)))
        result.append((raster, band[start:stop]))
    return result


def _signature(band):
    # Only the text area. Ignore the animated compass and the item illustration.
    bright = np.maximum(band.max(axis=2).astype(np.int16) - 50, 0).astype(np.uint8)
    bright[24:, :37] = 0
    return bright


def _same_text(before, after):
    if np.count_nonzero(after) < 32:
        return False
    # As a toast moves by one row, subpixel rendering or fading may cause OCR
    # to miss it for a frame. Keep its former receipt only on a visual match.
    sample = after[2:-2, 2:-2]
    return cv2.matchTemplate(before, sample, cv2.TM_CCOEFF_NORMED).max() >= .991


class SaleReceipts:
    """Return new visible sales in top-to-bottom order, keeping duplicate counts.

    With baseline_first=True the first valid battle frame seeds the tracker.
    Two identical sales replacing each other without any visible change cannot
    be distinguished by this input. Interruptions outside a battle preserve
    the previous view so an old banner is not replayed on return.
    """

    def __init__(self, *, baseline_first=False):
        self.reader = LootReader()
        self.baseline = baseline_first
        self.previous = Counter()
        self.visible = []
        # Keep models and observations scoped to this game instance.
        self._cached_decode = lru_cache(maxsize=64)(self._decode)

    def _known_name(self, glyphs, guesses):
        # Pickup and sale notices render the same client font at slightly
        # different widths. Compare the coloured name including its brackets.
        choices = {}
        for name, plate in self.reader._plates:
            if any(abs(len(name) - len(guess)) <= 1 and
                   SequenceMatcher(None, name, guess).ratio() >= .56 for guess in guesses):
                choices.setdefault(name, []).append(plate)
        if not choices:
            return None
        scores = {name: 0. for name in choices}
        h, w = glyphs.shape
        for dx, dy in ((0, 0), (2, 0), (3, 0), (3, 1), (4, 1), (5, 1), (4, 0)):
            raster = cv2.resize(glyphs, (w+dx, h+dy), interpolation=cv2.INTER_CUBIC)
            for name, plates in choices.items():
                for plate in plates:
                    if plate.shape[0] >= h+dy and plate.shape[1] >= w+dx:
                        score = cv2.matchTemplate(plate, raster, cv2.TM_CCOEFF_NORMED).max()
                        scores[name] = max(scores[name], float(score))
        ranked = sorted(scores, key=scores.get, reverse=True)
        best = ranked[0]
        return best if scores[best] >= .86 and (len(ranked) == 1 or
                        scores[best] - scores[ranked[1]] >= .09) else None

    def _decode(self, data):
        band = np.frombuffer(data, np.uint8).reshape(33, 174, 3)
        rows = _text_rows(band)
        if not 1 <= len(rows) <= 2:
            return None
        readings = self.reader._ocr([raster for raster, _ in rows])
        if min(score for _, score in readings) < .84:
            return None
        match = _SALE.fullmatch(_clean("".join(text for text, _ in readings)))
        if not match:
            return None
        name = match[1]
        first = rows[0][1]
        _, saturation, value = np.moveaxis(cv2.cvtColor(first, cv2.COLOR_BGR2HSV), -1, 0)
        columns = np.flatnonzero(((saturation > 90) & (value > 90)).sum(axis=0) >= 1)
        if len(columns) >= 13:
            lo, hi = max(0, columns[0]-1), min(len(value[0]), columns[-1]+2)
            glyphs = np.maximum(value[:, lo:hi].astype(np.int16)-46, 0).astype(np.uint8)
            enlarged = np.pad(cv2.resize(glyphs, None, fx=2, fy=2), ((4, 4), (4, 4)))
            (title, confidence), = self.reader._ocr([enlarged])
            bracketed = _NAME.fullmatch(_clean(title))
            second = bracketed[1] if bracketed and confidence >= .88 else ""
            confirmed = self._known_name(glyphs, (name, second))
            if confirmed is None and (name != second or readings[0][1] < .90):
                return None
            name = confirmed or second
            quality = _visible_quality(first[:, lo:hi])
        else:
            # With no coloured span, take a separate upscaled reading and
            # require both complete sale messages to agree.
            if min(score for _, score in readings) < .93:
                return None
            again = self.reader._ocr([cv2.resize(image, None, fx=2, fy=2,
                                      interpolation=cv2.INTER_CUBIC) for image, _ in rows])
            if min(score for _, score in again) < .90 or _clean("".join(t for t, _ in again)) != match[0]:
                return None
            quality = _visible_quality(first)
        return name, int(match[2].replace(",", "")), quality

    def update(self, frame) -> list[dict]:
        if (not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.dtype != np.uint8
                or frame.shape[:2] != SHAPE or frame.shape[2] != 3 or not lava(frame)):
            return []
        current, visible = [], []
        unused = self.visible.copy()
        for band in _banners(frame):
            signature = _signature(band)
            sale = self._cached_decode(band.tobytes())
            for index, (previous_signature, old) in enumerate(unused):
                if (sale == old or sale is None) and _same_text(previous_signature, signature):
                    unused.pop(index)
                    sale = old
                    break
            if sale is not None:
                current.append(sale)
                visible.append((signature, sale))
        # A multiset handles either stack direction. Remove only the old
        # occurrences; the second identical receipt in one frame is a new sale.
        previous = self.previous.copy()
        self.previous = Counter(current)
        self.visible = visible
        if self.baseline:
            self.baseline = False
            return []
        result = []
        for sale in current:
            if previous[sale]:
                previous[sale] -= 1
            else:
                result.append(dict(zip(("name", "gold", "quality"), sale)))
        return result
