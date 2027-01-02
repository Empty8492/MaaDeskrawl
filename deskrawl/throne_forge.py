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
_MATERIAL_LEVELS = ("1", "10", "20", "30")
_RESULT_LEVELS = tuple(str(level) for level in range(1, 31))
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


def _empty_slot(cell, *, material=False, notice=False):
    inset = cell[8:-8, 8:-8].copy()
    if material:
        # Both arms of the faint plus must remain over the empty brown pocket.
        if min(_cover(cell[28:37, 31:34], (64, 79, 98), (128, 147, 165)),
               _cover(cell[31:34, 27:37], (64, 79, 98), (128, 147, 165))) < .62:
            return False
        inset[16:34, 16:34] = (40, 58, 82)
    if notice:
        # A fading acquisition notice can tint the top of the bottom row.
        # Keep both plus arms and the untinted part under the usual checks.
        if _cover(inset[:17], (32, 47, 68), (56, 72, 95)) < .98:
            return False
        inset = inset[17:]
    return _cover(inset, (34, 51, 74), (47, 65, 90)) >= .97


def _clear_corners(cell, quality):
    # Equipment art extends into the middle of an edge. Check the reserved
    # corner regions separately from the level badge and from the art.
    corners = ((cell[6:14, 5:12], .55), (cell[6:11, 57:61], .30))
    if any(_background(corner, quality).mean() < coverage for corner, coverage in corners):
        return False
    lower_left_clear = _background(cell[50:59, 4:9], quality).mean() >= .25
    if not lower_left_clear and (quality != "优秀" or not _axe_grip(cell, quality)):
        return False
    for location, corner in (("top_left", cell[5:19, 5:20]), ("top_right", cell[5:19, 45:60]),
                             ("bottom_left", cell[43:60, 5:20])):
        b, g, r = np.moveaxis(corner.astype(np.int16), -1, 0)
        red = (r >= 145) & (r - g >= 70) & (r - b >= 66)
        green = (g >= 135) & (g - r >= 39) & (g - b >= 43)
        if np.count_nonzero(red | green) < 7:
            continue
        if location == "top_right" and quality == "优秀" and not green.any() and _set_stone(cell, red, quality):
            continue
        if location != "bottom_left" or not lower_left_clear:
            return False
        if green.any():
            if red.any() or quality != "优秀" or not _bow_limb(cell, green, quality):
                return False
        elif not _sword_grip(cell, red, g - b):
            return False
    # A lock in the far top right will usually be amber or a dark badge.
    b, g, r = np.moveaxis(cell[5:17, 51:61].astype(np.int16), -1, 0)
    return np.count_nonzero((r >= 143) & (r - b >= 74) & (g - b >= 37)) < 7


def _sword_grip(cell, red, green_minus_blue):
    # The sword's orange grip enters the lower-left check from the blade.
    # The cluster must lead to the diagonal run of pale steel across the art.
    x, y, w, h = cv2.boundingRect(red.astype(np.uint8))
    if (not (6 <= x <= 9 and y <= 2 and 6 <= w <= 10 and 7 <= h <= 12)
            or not 15 <= np.count_nonzero(red) <= 55 or np.any(green_minus_blue[red] < 32)):
        return False
    blade = (cell[7:15, 46:56], cell[17:25, 36:46], cell[28:36, 25:35], cell[33:41, 19:29])
    return all(_steel(band).mean() >= .32 for band in blade)


def _steel(band):
    return (band.min(axis=2) >= 125) & (np.ptp(band, axis=2) <= 36)


def _set_stone(cell, corner, quality):
    # A red corner fragment can be the tip of a stone in the artwork. Verify
    # one connected stone crossing both inner edges, its bezel and clear space
    # toward the outer corner where separate markers appear.
    cx, cy, cw, ch = cv2.boundingRect(corner.astype(np.uint8))
    if cx != 0 or cw > 3 or cy < 6 or cy + ch != corner.shape[0]:
        return False
    if _background(cell[5:16, 49:60], quality).mean() < .77:
        return False
    b, g, r = np.moveaxis(cell.astype(np.int16), -1, 0)
    red = (r >= 145) & (r - g >= 70) & (r - b >= 66)
    _, components, stats, _ = cv2.connectedComponentsWithStats(red.astype(np.uint8))
    labels = np.unique(components[5:19, 45:60][corner])
    if len(labels) != 1:
        return False
    x, y, w, h, area = stats[labels[0]]
    if not (16 <= x <= 23 and 9 <= y <= 14 and 24 <= w <= 32 and 12 <= h <= 17
            and 245 <= area <= 390 and x + w <= 50):
        return False
    stone = components == labels[0]
    fringe = (cv2.dilate(stone.astype(np.uint8), np.ones((5, 5), np.uint8)) != 0) & ~stone
    gold = fringe & (r >= 151) & (g - b >= 65) & (r - g >= 10) & (r - g <= 91)
    return (np.count_nonzero(gold[:, :x + 2]) >= 11 and np.count_nonzero(gold[:, x + w - 2:]) >= 11
            and np.count_nonzero(gold[:y + 2]) >= 17 and np.count_nonzero(gold[y + h - 2:]) >= 17
            and _steel(cell[45:55, 13:44]).mean() >= .32)


def _bow_limb(cell, corner, quality):
    # The corner contains only the edge of one green curve. Find the whole
    # curve across the corner boundary and verify the upper limb and both tips.
    x, y, w, h = cv2.boundingRect(corner.astype(np.uint8))
    if not (x >= 12 and x + w == 15 and y <= 1 and 6 <= h <= 12):
        return False
    b, g, r = np.moveaxis(cell.astype(np.int16), -1, 0)
    green = (g >= 135) & (g - r >= 39) & (g - b >= 43)
    _, components, stats, _ = cv2.connectedComponentsWithStats(green.astype(np.uint8))
    labels = np.unique(components[43:60, 5:20][corner])
    if len(labels) != 1:
        return False
    x, y, w, h, area = stats[labels[0]]
    return (17 <= x <= 19 and 40 <= y <= 44 and 4 <= w <= 7 and 11 <= h <= 15 and 24 <= area <= 47
            and green[12:23, 29:37].mean() >= .30 and _steel(cell[6:13, 43:51]).mean() >= .42
            and _steel(cell[55:59, 21:31]).mean() >= .60
            and _background(cell[44:59, 5:10], quality).mean() >= .82
            and _background(cell[50:59, 12:16], quality).mean() >= .80)


def _axe_grip(cell, quality):
    # The diagonal shaft ends inside the usual blank region. Check the open
    # areas along its edge and the metal cap, shaft and opposing blades.
    clearance = ((cell[43:50, 5:10], .78), (cell[57:60, 4:6], .50), (cell[59:61, 5:8], .60))
    if any(_background(part, quality).mean() < minimum for part, minimum in clearance):
        return False
    metal = ((cell[49:55, 8:12], .46), (cell[54:59, 11:15], .35),
             (cell[12:23, 29:37], .55), (cell[22:31, 41:52], .37))
    if any(_steel(part).mean() < minimum for part, minimum in metal):
        return False
    b, g, r = np.moveaxis(cell.astype(np.int16), -1, 0)
    wood = (r >= 73) & (r - g >= 14) & (g - b >= 9)
    return wood[43:50, 16:22].mean() >= .54 and wood[35:43, 23:32].mean() >= .38


def _badge(cell):
    size = len(cell)
    gray = cv2.cvtColor(cell[size - 16:size, size - 24:size], cv2.COLOR_BGR2GRAY)
    # A lone right-aligned digit needs a narrower crop. Include the preceding
    # digit positions in the ink check before trimming, so 11 cannot become 1.
    ink = (cell[size - 13:size - 1, size - 28:size].min(axis=2) > 155).astype(np.uint8)
    left, _, width, height = cv2.boundingRect(ink)
    if (left >= 17 and 4 <= width <= 10 and 7 <= height <= 12) or _single_digit_plate(cell):
        gray = gray[3:, -11:]
    return cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)


def _single_digit_plate(cell):
    # The dark level plate widens with its digits. Require the native narrow
    # plate and a single baseline-aligned glyph before discarding bright art.
    part = cell[-17:, -31:]
    ph, pw = part.shape[:2]
    b, g, r = np.moveaxis(part.astype(np.int16), -1, 0)
    shade = cv2.inRange(part, (20, 27, 36), (32, 38, 48)) != 0
    shade &= (r - g >= 6) & (g - b >= 3)
    stats = cv2.connectedComponentsWithStats(shade.astype(np.uint8))[2][1:]
    limit = 15 if len(cell) == 65 else 17
    plates = [x for x, y, width, height, area in stats if
              10 <= width <= limit and 9 <= height <= 16 and area >= 48
              and y + height >= ph - 3 and x + width >= pw - 2]
    if len(plates) != 1:
        return False
    light = (part.min(axis=2) > 155).astype(np.uint8)
    stats = cv2.connectedComponentsWithStats(light)[2][1:]
    glyphs = [x for x, y, width, height, _ in stats if width >= 3 and height >= 7 and y + height >= ph - 3]
    return len(glyphs) == 1 and glyphs[0] >= pw - 11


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


def _preview_level_box(image):
    # The info icon moves with the label. Use its left edge so a longer level
    # range cannot lose its final digit in a crop sized for the expected level.
    left = 355
    light = (image[405:428, left:419].min(axis=2) > 172).astype(np.uint8)
    stats = cv2.connectedComponentsWithStats(light)[2][1:]
    icons = [x for x, y, w, h, area in stats if 12 <= w <= 18 and 11 <= h <= 17
             and 3 <= y <= 7 and area >= w * h * .65]
    if len(icons) != 1:
        return None
    return 296, 407, left + int(icons[0]) - 2, 426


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
    empty = [_empty_slot(cell, material=True) for cell in cells]
    if all(empty):
        _read_empty(image, gray, reader, output, panel)
    elif all(empty[:6]) and all(
        known or _empty_slot(cell, material=True, notice=True) for known, cell in zip(empty[6:], cells[6:])
    ):
        _read_empty(image, gray, reader, output, panel, notice=True)
    else:
        _read_preview(image, gray, reader, cells, output, panel)
    return panel


def _forge_layout(image):
    return (_cover(image[84:109, 105:151], (30, 38, 138), (89, 102, 199)) >= .90
            and _cover(image[306:315, 346:367], (116, 144, 162), (178, 199, 222)) >= .34)


def _read_empty(image, gray, reader, output, panel, *, notice=False):
    if not _empty_odds(image) or _cover(image[443:462, 198:216], (126, 176, 201), (205, 235, 252)) < .90:
        return
    fill, details = _text(reader, gray, ((211, 443, 287, 464), (310, 405, 373, 427)))
    if (fill, details) != ("一键放入", "概率详情"):
        return
    if not _empty_slot(output):
        quality = next((quality for quality in ("优秀", "稀有", "史诗") if _rim(output, quality)), None)
        if quality is None or _question(output, quality):
            return
        level, = _ocr(reader, [_badge(output)], .95)
        if level not in _RESULT_LEVELS:
            return
        panel.data.update(result_quality=quality, result_level=int(level))
    elif notice:
        return
    panel.page = "empty"
    if not notice:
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
    level_box = _preview_level_box(image)
    if level_box is None:
        return
    badges = _ocr(reader, [_badge(cell) for cell in cells], .95)
    if len(badges) != len(cells) or any(level not in _MATERIAL_LEVELS for level in badges):
        return
    levels = [int(level) for level in badges]
    low, high = min(levels), max(levels)
    expected = f"装等{low}" if low == high else f"装等{low}~{high}"
    combine, level, *odds = _text(reader, gray, ((432, 533, 492, 565), level_box,
                                                (222, 526, 264, 546), (333, 526, 379, 546),
                                                (222, 551, 264, 569), (340, 551, 379, 569)))
    if combine != "合成" or level.replace("〜", "~") != expected or tuple(odds) != _ODDS[quality]:
        return

    panel.page = "ready"
    panel.buttons["combine"] = _COMBINE
    panel.data.update(quality=quality, item_level=low if low == high else None, levels=levels,
                      signature=[_signature(cell) for cell in cells])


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
