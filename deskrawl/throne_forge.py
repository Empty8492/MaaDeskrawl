"""Read the registered Throne forge window without issuing any input."""
from __future__ import annotations

import cv2
import numpy as np

from .throne_panels import CLOSE, SIZES, Panel, _close_mark, norm


_SIZE = (553, 616)
_CLOSE = (531, 21)
_FILL = (250, 452)
_COMBINE = (460, 548)
_SMITH = (62, 705)
_SLOTS = tuple((x, y) for y in (97, 167, 237) for x in (254, 324, 394))
_ODDS = {
    "普通": ("优秀", "95%", "稀有", "5%"),
    "优秀": ("稀有", "96%", "史诗", "4%"),
}


def _normalize(frame, size):
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.dtype != np.uint8:
        return None
    height, width, channels = frame.shape
    cw, ch = size
    scale = width / cw
    if channels not in (3, 4) or not .65 * cw - .5 <= width <= 1.75 * cw + .5:
        return None
    if abs(height - ch * scale) > max(3, ch * .009):
        return None
    image = frame[:, :, :3]
    if channels == 4:
        image = np.where(frame[:, :, 3:4] != 0, image, 0)
    if (width, height) != size:
        interpolation = cv2.INTER_AREA if scale > 1 else cv2.INTER_CUBIC
        image = cv2.resize(image, size, interpolation=interpolation)
    return image, scale


def _cover(image, lower, upper):
    return cv2.countNonZero(cv2.inRange(image, lower, upper)) / (image.shape[0] * image.shape[1])


def _text(reader, gray, boxes):
    crops = [gray[y:v, x:u] for x, y, u, v in boxes]
    return _ocr(reader, crops, .90)


def _ocr(reader, crops, minimum):
    return tuple(norm(text) if score >= minimum else "" for text, score in reader._ocr(crops))


def _rim(cell, quality):
    # The colored rail belongs to the slot behind the icon. Ignore the rounded
    # corners and the end of the bottom and right edges with the level badge.
    b, g, r = np.moveaxis(cell.astype(np.int16), -1, 0)
    if quality == "普通":
        rail = (b >= 80) & (b <= 168) & (g - b >= 6) & (g - b <= 26) & (r - g >= 3) & (r - g <= 19)
    elif quality == "优秀":
        rail = (g >= 104) & (g - b >= 43) & (g - r >= 43) & (abs(b - r) <= 22)
    elif quality == "稀有":
        rail = (b >= 143) & (b - g >= 48) & (g - r >= 32)
    else:
        rail = (b >= 130) & (b - g >= 44) & (r - g >= 23) & (b - r >= 12)
    return all(edge.mean() >= .66 for edge in (
        rail[1:5, 10:-16].any(axis=0), rail[-5:-1, 10:-19].any(axis=0),
        rail[10:-16, 1:5].any(axis=1), rail[10:-16, -5:-1].any(axis=1),
    ))


def _background(cell, quality):
    if quality == "普通":
        return cv2.inRange(cell, (36, 46, 57), (80, 90, 102)) != 0
    if quality == "优秀":
        return cv2.inRange(cell, (32, 64, 43), (62, 111, 71)) != 0
    if quality == "稀有":
        return cv2.inRange(cell, (87, 65, 41), (151, 109, 69)) != 0
    return cv2.inRange(cell, (91, 49, 77), (136, 77, 112)) != 0


def _empty_slot(cell, *, material=False):
    inset = cell[8:-8, 8:-8].copy()
    if material:
        # Both arms of the faint plus must remain over the empty brown pocket.
        if min(_cover(cell[28:37, 31:34], (64, 79, 98), (128, 147, 165)),
               _cover(cell[31:34, 27:37], (64, 79, 98), (128, 147, 165))) < .62:
            return False
        inset[16:34, 16:34] = (40, 58, 82)
    return _cover(inset, (34, 51, 74), (47, 65, 90)) >= .97


def _clear_corners(cell, quality):
    # Equipment art extends into the middle of an edge. Check the reserved
    # corner regions separately from the level badge and from the art.
    corners = ((cell[6:14, 5:12], .55), (cell[6:11, 57:61], .30), (cell[50:59, 4:9], .25))
    if any(_background(corner, quality).mean() < coverage for corner, coverage in corners):
        return False
    for corner in (cell[5:19, 5:20], cell[5:19, 45:60], cell[43:60, 5:20]):
        b, g, r = np.moveaxis(corner.astype(np.int16), -1, 0)
        red = (r >= 145) & (r - g >= 70) & (r - b >= 66)
        green = (g >= 135) & (g - r >= 39) & (g - b >= 43)
        if np.count_nonzero(red | green) >= 7:
            return False
    # A lock in the far top right will usually be amber or a dark badge.
    b, g, r = np.moveaxis(cell[5:17, 51:61].astype(np.int16), -1, 0)
    return np.count_nonzero((r >= 143) & (r - b >= 74) & (g - b >= 37)) < 7


def _badge(cell):
    size = len(cell)
    gray = cv2.cvtColor(cell[size - 16:size, size - 24:size], cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)


def _signature(cell):
    # Keep a coarse, ordered description of the artwork inside the rail.
    # Text, the bottom-right badge, and mouse-over rails are outside this crop.
    interior = cv2.cvtColor(cell[8:50, 8:57], cv2.COLOR_BGR2GRAY)
    samples = cv2.resize(interior, (5, 4), interpolation=cv2.INTER_AREA)
    return "".join("0123"[bucket] for bucket in np.searchsorted((80, 128, 176), samples).flat)


def _empty_odds(image):
    card = image[523:572, 198:382]
    if _cover(card, (23, 27, 36), (37, 42, 51)) < .98:
        return False
    light = (card[:, :, 2] > 116).astype(np.uint8)
    x, y, width, height = cv2.boundingRect(light)
    return 80 <= x <= 88 and 22 <= y <= 26 and 10 <= width <= 18 and 1 <= height <= 4


def _question(cell, quality):
    rim_inside = _background(cell[8:-8, 8:-8], quality)
    rim_inside[15:56, 20:47] = True
    if rim_inside.mean() < .94:
        return False
    light = (cell.min(axis=2) > 170).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(light)
    glyphs = [(x, y, w, h, area) for x, y, w, h, area in stats[1:] if area >= 12]
    if len(glyphs) != 2:
        return False
    (x, y, w, h, _), (dot_x, dot_y, dot_w, dot_h, _) = glyphs
    return (29 <= x <= 36 and 23 <= y <= 30 and 12 <= w <= 20 and 17 <= h <= 25
            and 33 <= dot_x <= 40 and 47 <= dot_y <= 53 and 5 <= dot_w <= 10 and 5 <= dot_h <= 10)


def read_forge(frame, reader) -> Panel | None:
    """Return only forge controls supported by evidence in this frame."""
    normalized = _normalize(frame, _SIZE)
    if normalized is None:
        return None
    image, scale = normalized
    if not _close_mark(image, _CLOSE):
        return None

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    title, tab, mode = _text(reader, gray, ((230, 7, 325, 37), (216, 64, 292, 86), (454, 66, 489, 82)))
    if title != "铁匠铺":
        return None
    panel = Panel("forge", "other", scale, buttons={"close": _CLOSE})
    if (tab, mode) != ("装备升阶", "9合1") or not _forge_layout(image):
        return panel

    cells = [image[y:y + 65, x:x + 65] for x, y in _SLOTS]
    output = image[321:404, 315:398]
    if all(_empty_slot(cell, material=True) for cell in cells):
        _read_empty(image, gray, reader, output, panel)
    else:
        _read_preview(image, gray, reader, cells, output, panel)
    return panel


def _forge_layout(image):
    return (_cover(image[84:109, 105:151], (30, 38, 138), (89, 102, 199)) >= .90
            and _cover(image[306:315, 346:367], (116, 144, 162), (178, 199, 222)) >= .34)


def _read_empty(image, gray, reader, output, panel):
    if not _empty_odds(image) or _cover(image[443:462, 198:216], (126, 176, 201), (205, 235, 252)) < .90:
        return
    fill, details = _text(reader, gray, ((211, 443, 287, 464), (310, 405, 373, 427)))
    if (fill, details) != ("一键放入", "概率详情"):
        return
    if not _empty_slot(output):
        quality = next((quality for quality in ("优秀", "稀有", "史诗") if _rim(output, quality)), None)
        if quality is None or _question(output, quality) or _ocr(reader, [_badge(output)], .95) != ("10",):
            return
        panel.data.update(result_quality=quality, result_level=10)
    panel.page = "empty"
    panel.buttons["fill"] = _FILL


def _read_preview(image, gray, reader, cells, output, panel):
    quality = next((quality for quality in _ODDS if all(_rim(cell, quality) for cell in cells)), None)
    if quality is None or not all(_clear_corners(cell, quality) for cell in cells):
        return
    first, _, second, _ = _ODDS[quality]
    if not _rim(output, first) or not _question(output, first):
        return
    if (_background(image[530:539, 206:215], first).mean() < .45
            or _background(image[555:564, 206:215], second).mean() < .45
            or _cover(image[525:568, 265:334], (22, 26, 35), (38, 44, 55)) < .96
            or _cover(image[525:570, 410:429], (30, 37, 140), (91, 105, 201)) < .90):
        return
    labels = _text(reader, gray, ((432, 533, 492, 565), (315, 407, 373, 426),
                                  (222, 526, 264, 546), (333, 526, 379, 546),
                                  (222, 551, 264, 569), (340, 551, 379, 569)))
    if labels != ("合成", "装等10", *_ODDS[quality]):
        return
    if _ocr(reader, [_badge(cell) for cell in cells], .95) != ("10",) * len(cells):
        return

    panel.page = "ready"
    panel.buttons["combine"] = _COMBINE
    panel.data.update(quality=quality, item_level=10, signature=[_signature(cell) for cell in cells])


def smith_icon(frame) -> tuple[int, int] | None:
    """Locate the anvil button in the registered inventory window."""
    normalized = _normalize(frame, SIZES["items"])
    if normalized is None:
        return None
    image, scale = normalized
    if not _close_mark(image, CLOSE["items"]):
        return None
    if any(_cover(part, (126, 178, 203), (218, 242, 255)) < .85 for part in
           (image[691:718, 25:38], image[691:718, 88:98], image[690:721, 124:136])):
        return None
    if _cover(image[678:683, 19:491], (18, 17, 17), (58, 65, 79)) < .92:
        return None
    b, g, r = np.moveaxis(image[686:723, 44:82].astype(np.int16), -1, 0)
    steel = (b > 85) & (g > 72) & (r > 58) & (b - r >= 5) & (b - r < 52) & (b - g >= 3) & (g - r >= 2)
    gold = (r > 158) & (r - g > 30) & (g - b > 32)
    if (np.max(steel[19:28].sum(axis=1)) < 21 or steel[4:20, 13:29].sum() < 53
            or steel[28:37, 8:28].sum() < 46 or gold[:15, 24:].sum() < 18):
        return None
    return tuple(round(value * scale) for value in _SMITH)
