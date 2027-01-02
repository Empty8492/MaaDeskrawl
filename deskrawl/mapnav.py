"""Recognize the Chinese world map and the Inferno Gray Crown 4 detail card."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import TypedDict

import cv2
import numpy as np


Point = tuple[int, int]
Rect = tuple[int, int, int, int]


class MapObservation(TypedDict):
    map: bool
    inferno: bool
    snowtown: bool
    gray4: bool
    hover4: bool
    hero4: bool
    go: Point | None
    node: Point | None
    candidates: list[Point]
    pan: Point | None


_ASSETS = Path(__file__).resolve().parents[1] / "assets" / "map"

# Reference coordinates describe the map at its native UI scale. The map shell
# and its independently pannable terrain are localized separately in each frame.
_MAP_RECT = (529, 21, 1389, 620)
_TERRAIN = {
    "terrain_shore": (989, 168),
    "terrain_ridge": (1101, 305),
    "terrain_inlet": (1274, 267),
    "terrain_hills": (1103, 501),
    "terrain_west_coast": (537, 175),
    "terrain_snow": (566, 263),
    "terrain_cape": (869, 56),
    "terrain_west_woods": (539, 458),
}
# The live world-map marker at (960, 666) was independently confirmed by its
# hover card and selected detail. Terrain alignment places it here in the reference.
_GRAY4_PIN = (961, 224)
_COAST_VOLCANO_PIN = (1003, 606)
_VOLCANO_PINS = (
    _GRAY4_PIN, (1142, 247), (1294, 220), _COAST_VOLCANO_PIN, (1075, 295),
    (1226, 343), (1059, 376), (1173, 422), (1025, 462),
)
# Along the channel east of the volcano the viewport can cut off the western
# rings. These two ordinary stages have a third landmark on the volcanic side.
_COAST_RINGS = ((1179, 689), (1163, 861))
_COAST_LAND = ((1090, 744), (1205, 744), (1230, 789), (1130, 834))
_COAST_WATER = ((1230, 744), (1275, 789), (1350, 834))
# Ordinary stage rings in Kings Woods, Kings Woods South, and Crimson Valley,
# at the same terrain scale as _GRAY4_PIN. They cover the route from Aldenreach
# while the volcano terrain is out of view.
_MARKET_STAGE_MARKS = (
    (1851, 1027), (1851, 870), (1998, 983), (2273, 1064),
    (1708, 1194), (1690, 1318), (1822, 1331), (2057, 1315), (2193, 1391),
    *_COAST_RINGS, (953, 998), (932, 843), (953, 713),
)


@lru_cache(maxsize=None)
def _template(name: str, *, color: bool = False) -> np.ndarray | None:
    try:
        data = np.frombuffer((_ASSETS / f"{name}.png").read_bytes(), np.uint8)
    except OSError:
        return None
    if not data.size:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR if color else cv2.IMREAD_GRAYSCALE)


def _shift(point: Point, offset: Point) -> Point:
    return point[0] + offset[0], point[1] + offset[1]


def _translate(rect: Rect, offset: Point) -> Rect:
    x, y = offset
    left, top, right, bottom = rect
    return left + x, top + y, right + x, bottom + y


def _clip(frame: np.ndarray, rect: Rect) -> Rect:
    left, top, right, bottom = rect
    height, width = frame.shape[:2]
    return max(left, 0), max(top, 0), min(right, width), min(bottom, height)


def _find(
    frame: np.ndarray, name: str, threshold: float, region: Rect | None = None
) -> Point | None:
    template = _template(name)
    if template is None:
        return None
    height, width = template.shape
    frame_height, frame_width = frame.shape
    left, top, right, bottom = _clip(frame, region or (0, 0, frame_width, frame_height))
    if right - left < width or bottom - top < height:
        return None
    scores = cv2.matchTemplate(frame[top:bottom, left:right], template, cv2.TM_CCOEFF_NORMED)
    _, maximum, _, (x, y) = cv2.minMaxLoc(scores)
    if maximum < threshold:
        return None
    return x + left, y + top


def _near(
    frame: np.ndarray, name: str, threshold: float, point: Point, tolerance: Point = (4, 4)
) -> Point | None:
    template = _template(name)
    if template is None:
        return None
    height, width = template.shape
    x, y = point
    dx, dy = tolerance
    return _find(frame, name, threshold, (x - dx, y - dy, x + width + dx, y + height + dy))


def _map_offset(frame: np.ndarray) -> Point | None:
    title = _find(frame, "world_map", 0.89)
    if title is not None:
        offset = _shift(title, (-900, -9))
        close = _near(frame, "map_close", 0.86, _shift((1358, 28), offset))
        corner = _near(frame, "map_corner", 0.83, _shift((532, 22), offset))
        if close is not None or corner is not None:
            return offset

    # A hover card can cover the world-map caption. The realm name and both
    # opposite ends of the top frame still identify the same map viewport.
    realm = _find(frame, "realm_name", 0.84)
    if realm is None:
        return None
    offset = _shift(realm, (-1231, -577))
    close = _near(frame, "map_close", 0.90, _shift((1358, 28), offset))
    corner = _near(frame, "map_corner", 0.88, _shift((532, 22), offset))
    if close is not None and corner is not None:
        return offset
    # A pin tooltip may partly hide the title. Register both ends of the
    # frame against the realm, without inferring the map from the pin alone.
    if (_registered(frame,_template("map_close"),_shift((1358,28),offset),.94)
            and _registered(frame,_template("map_corner"),_shift((532,22),offset),.88)):
        return offset
    return None


def _inferno_label_strokes(patch: np.ndarray, ref: np.ndarray) -> bool:
    # The label is translucent over the moving terrain. Compare each bright
    # glyph separately, allowing one pixel of antialiasing around its strokes.
    middle = ref.shape[1] // 2
    kernel = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    for section in (slice(None, middle), slice(middle, None)):
        expected = ref[:, section] >= 155
        actual = patch[:, section] >= 155
        overlap = np.count_nonzero(expected & actual)
        if overlap < .55 * np.count_nonzero(expected | actual):
            return False
        for first, second in ((expected, actual), (actual, expected)):
            edges = cv2.dilate(first.astype(np.uint8), kernel)
            if np.count_nonzero(edges & second) < .96 * np.count_nonzero(second):
                return False
    return True


def _is_inferno(frame: np.ndarray, offset: Point, color: np.ndarray | None = None) -> bool:
    icon = _near(frame, "inferno_icon", 0.84, _shift((698, 43), offset))
    label = _near(frame, "inferno_label", 0.88, _shift((647, 94), offset))
    if icon is not None and label is not None:
        return True
    # A fractional UI origin changes the fine strokes in both anchors. Only
    # accept a joint match at their exact locations relative to the map frame.
    for name, point, raw, smooth in (("inferno_icon", (698, 43), .86, .96),
                                     ("inferno_label", (647, 94), .85, .97)):
        ref = _template(name)
        x, y = _shift(point, offset)
        if ref is None or min(x, y) < 0:
            return False
        h, w = ref.shape
        patch = frame[y:y+h, x:x+w]
        if patch.shape != ref.shape:
            return False
        if name == "inferno_icon":
            # The translucent rim picks up the terrain while panning. Check
            # the lit center of the selected skull, independent of the coast.
            patch, ref = patch[6:18, 12:33], ref[6:18, 12:33]
        difference = abs(patch.mean()-ref.mean())
        if difference > 13 or not .75 * ref.std() <= patch.std() <= 1.25 * ref.std():
            # The moving terrain varies from dark sea to bright lava.
            # Require the selected skull plus both glyphs, local contrast
            # and the registered shapes before accepting either background.
            if (name != "inferno_label" or difference > 29
                    or not .70 * ref.std() <= patch.std() <= 1.25 * ref.std()
                    or not _inferno_label_strokes(patch, ref)):
                return False
            a, b = (cv2.GaussianBlur(im, (0, 0), 1.2) for im in (patch, ref))
            return bool(cv2.matchTemplate(patch, ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= .81
                        and cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0] >= .96)
        if cv2.matchTemplate(patch, ref, cv2.TM_CCOEFF_NORMED)[0, 0] >= raw:
            a, b = (cv2.GaussianBlur(im, (0, 0), 1.2) for im in (patch, ref))
            if cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0] >= smooth:
                continue
        if name != "inferno_label":
            return False
        if _inferno_label_strokes(patch, ref):
            return True
        # The gold ring of a completed level may overlap the translucent
        # difficulty label. Its bright pixels are not white text.
        if color is None:
            return False
        label=color[y:y+h,x:x+w]
        return label.shape==(h,w,3) and _inferno_label_strokes(label.min(axis=2),ref)
    return True


def _centered_on_snowtown(frame: np.ndarray, offset: Point) -> bool:
    name = _near(frame, "snowtown_name", 0.88, _shift((899, 346), offset), (18, 18))
    if name is None:
        return False
    castle = _near(frame, "snowtown_castle", 0.86, _shift(name, (25, -158)), (4, 4))
    return castle is not None


def _caption_pixels(crop: np.ndarray, white: bool) -> np.ndarray:
    blue, green, red = cv2.split(crop)
    if white:
        return (blue >= 145) & (green >= 145) & (red >= 145)
    return (red >= 155) & (green >= 85) & (blue < 0.6 * green)


def _extra_title_text(
    frame: np.ndarray, title: Point, digit: Point, white: bool, *, banner: Point | None = None
) -> bool:
    x, y = title
    # The caption may contain a separator and spacing between the name and the
    # stage number. A second digit or prefix outside the caption is disqualifying.
    left_x = max(0, x - 46)
    left = frame[y:y + 23, left_x:x]
    digit_width = 14 if white else 13
    right = frame[y:y + 23, digit[0] + digit_width:digit[0] + digit_width + 41]
    if min(left.shape[1], right.shape[1]) < 32:
        return True
    prefix = _caption_pixels(left, white)
    if banner is not None:
        ref = _template("world_map", color=True)
        if ref is not None:
            bx, by = banner
            h, w = ref.shape[:2]
            x0, y0 = max(left_x, bx), max(y, by)
            x1, y1 = min(x, bx + w), min(y + 23, by + h)
            if x0 < x1 and y0 < y1:
                # Subtract only the registered banner glyphs in the prefix
                # area, allowing one pixel of antialiasing at their edges.
                glyphs = cv2.dilate(_caption_pixels(ref, False).astype(np.uint8),
                                    np.ones((3, 3), dtype=np.uint8)).astype(bool)
                prefix[y0-y:y1-y, x0-left_x:x1-left_x] &= ~glyphs[y0-by:y1-by, x0-bx:x1-bx]
    return bool(np.count_nonzero(prefix) > 4 or np.count_nonzero(_caption_pixels(right, white)) > 4)


def _registered(gray, ref, point, minimum, *, smooth=False):
    """Match a small label at subpixel precision, within one native pixel."""
    x, y = point
    if ref is None or min(x,y) < 3:
        return False
    h,w = ref.shape
    patch = gray[y-3:y+h+3,x-3:x+w+3]
    if patch.shape != (h+6,w+6):
        return False
    area, glyph = (cv2.resize(im, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
                   for im in (patch,ref))
    if smooth:
        area, glyph = (cv2.GaussianBlur(im,(0,0),4) for im in (area,glyph))
    scores = cv2.matchTemplate(area,glyph,cv2.TM_CCOEFF_NORMED)
    return bool(scores[8:17,8:17].max() >= minimum)


def _compact_banner(gray: np.ndarray, region: Rect) -> Point | None:
    # The banner can obscure the corner as well as the first eight rows.
    # Require four independent labels in the layout of the selected card.
    left, top, _, _ = region
    enemy = _find(gray,"detail_enemy",.84,(left,top+60,left+616,top+92))
    if not enemy:
        return None
    x,y = _shift(enemy,(-3,-52))
    if not (left+452 <= x <= left+601 and y == top+16):
        return None
    # The exposed right edge still shows both horizontal trim lines.
    trim = gray[y-9:y+2,x+134:x+160]
    if trim.shape != (11,26) or not (trim[0].mean()>125 and trim[3].mean()<60
                                     and trim[4].mean()>120 and trim[5].mean()<45):
        return None
    for name,dx,dy,cut,score in (("gray_crown_name",0,0,8,.95), ("stage_four",82,2,6,.96),
                                 ("detail_enemy",3,52,0,.94), ("special_drops",12,253,0,.95)):
        ref = _template(name)
        if ref is None or not _registered(gray,ref[cut:],(x+dx,y+dy+cut),score):
            return None
    return x,y


def _under_banner(gray: np.ndarray, region: Rect) -> Point | None:
    """At the upper map edge the World Map banner covers 8 title rows."""
    left, top, _, _ = region
    enemy = _find(gray, "detail_enemy", .95, (left, top + 60, left + 616, top + 92))
    if enemy is None:
        return None
    x, y = _shift(enemy, (-3, -52))
    if not (left + 252 <= x <= left + 601 and y == top + 16):
        return None
    if not _near(gray, "card_corner", .93, (x + 101, y - 9), (2, 2)):
        return None
    # Compare every row below the banner independently for the name and 4.
    for name, dx, dy in (("gray_crown_name", 0, 0), ("stage_four", 82, 2)):
        t = _template(name)
        if t is None:
            return None
        patch = gray[y + 8:y + dy + t.shape[0], x + dx:x + dx + t.shape[1]]
        ref = t[8 - dy:]
        if patch.shape != ref.shape or cv2.matchTemplate(patch, ref, cv2.TM_CCOEFF_NORMED)[0, 0] < .97:
            return None
    return x, y


def _gray4_title(frame: np.ndarray, gray: np.ndarray, region: Rect, *, hover: bool = False) -> Point | None:
    name, number, digit_offset, name_width = (
        ("hover_name", "hover_four", (85, 0), 76)
        if hover else ("gray_crown_name", "stage_four", (82, 2), 74)
    )
    title = _find(gray, name, 0.91, region)
    digit = _near(gray, number, 0.94, _shift(title, digit_offset), (9, 2)) if title else None
    banner = None
    if not hover and not digit:
        # The name and digit can both fall between pixel rows. A weaker
        # candidate is only a search origin for the four registered labels.
        candidate = title or _find(gray, name, .88, region)
    else:
        candidate = None
    if candidate is not None:
        title = candidate
        point = _shift(title, digit_offset)
        if (_registered(gray,_template(name),title,.96)
                and _registered(gray,_template(number),point,.97)
                and _registered(gray,_template("detail_enemy"),_shift(title,(3,52)),.94)
                and _registered(gray,_template("special_drops"),_shift(title,(12,253)),.95)):
            digit = point
    if not hover and digit is None:
        left, top, _, _ = region
        banner = _near(gray, "world_map", .90, (left + 371, top - 12), (2, 2))
        if banner is not None:
            title = _under_banner(gray, region) or _compact_banner(gray, region)
            digit = _shift(title, digit_offset) if title else None
    if title is None or digit is None or _extra_title_text(frame, title, digit, hover, banner=banner):
        return None
    start_x = title[0] + name_width
    if digit[0] > start_x:
        # A colon can contribute a few pixels across two lines, while another
        # digit spans most of the title height, including the middle rows.
        separator = frame[title[1]:title[1] + 23, start_x:digit[0]]
        if np.any(np.count_nonzero(_caption_pixels(separator, hover), axis=0) > 9):
            return None
    return title


def _hovering_gray4(frame: np.ndarray, gray: np.ndarray, region: Rect) -> bool:
    title = _gray4_title(frame, gray, region, hover=True)
    if title is None:
        return False
    materials = _near(gray, "hover_materials", 0.85, _shift(title, (-101, 45)))
    drops = _near(gray, "hover_drops", 0.85, _shift(title, (32, 44)))
    if materials is not None and drops is not None:
        return True
    # Compact tooltips put the two headings at different offsets. Keep the
    # exact title and digit checks, then align the narrow 材料 strokes.
    drop_point = _shift(title, (86, 44))
    if _near(gray, "hover_drops", .93, drop_point, (2, 2)) is None:
        # On a fractional camera offset the compact two-column tooltip
        # shifts both headings. Check all four anchors at subpixel scale.
        return all(_registered(gray, _template(name), _shift(title, delta), threshold)
                   for name, delta, threshold in (
                       ("hover_name", (0, 0), .96), ("hover_four", (85, 0), .97),
                       ("hover_drops", (86, 44), .95), ("hover_materials", (-65, 45), .93)))
    ref = _template("hover_materials")
    x, y = _shift(title, (-65, 45))
    if ref is None or min(x, y) < 2:
        return False
    h, w = ref.shape
    patch = gray[y-2:y+h+2, x-2:x+w+2]
    if patch.shape != (h+4, w+4):
        return False
    area, glyph = (cv2.resize(im, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
                   for im in (patch, ref))
    return bool(cv2.matchTemplate(area, glyph, cv2.TM_CCOEFF_NORMED).max() >= .92)


def _active_button(frame: np.ndarray, gray: np.ndarray, title: Point) -> Point | None:
    button = _near(gray, "go_label", 0.91, _shift(title, (23, 336)), (8, 7))
    if button is None:
        # Hover expands the label around its centre. Preserve the same click
        # point across the preflight and the fresh, hovered-frame check.
        ref = _template("go_label")
        if ref is None:
            return None
        x, y = _shift(title, (23, 336))
        big = cv2.resize(ref, None, fx=1.04, fy=1.04, interpolation=cv2.INTER_CUBIC)
        patch = gray[y - 1:y - 1 + big.shape[0], x - 1:x - 1 + big.shape[1]]
        if (patch.shape != big.shape or cv2.matchTemplate(patch, big, cv2.TM_CCOEFF_NORMED)[0, 0] < .94
                or not _near(gray, "go_corner", .90, (x - 91, y - 8), (2, 2))):
            small = cv2.resize(ref, None, fx=1.02, fy=1.02, interpolation=cv2.INTER_CUBIC)
            trim = _template("go_corner")
            if (trim is None or not _registered(gray,small,(x,y-1),.96)
                    or not _registered(gray,trim,(x-91,y-8),.96,smooth=True)
                    or not _registered(gray,cv2.flip(trim,1),(x+116,y-8),.96,smooth=True)):
                return None
        button = x, y
    corner = _near(gray, "go_corner", 0.84, _shift(button, (-89, -7)), (5, 4))
    if corner is None:
        ref = _template("go_corner")
        if ref is None:
            return None
        # At the wider position the ends move apart while the center stays
        # fixed. Never mix the left corner of one size with another size.
        right = cv2.flip(ref,1)
        if not any(_registered(gray,ref,_shift(button,(-89-pad,-7)),.94,smooth=True)
                   and _registered(gray,right,_shift(button,(114+pad,-7)),.92,smooth=True)
                   for pad in (0,2)):
            return None
    x, y = button
    blue, green, red = cv2.split(frame[y:y + 28, x:x + 48])
    gold = (red >= 170) & (green >= 135) & (blue < 0.6 * green)
    if np.count_nonzero(gold) < 60:
        return None
    return x + 24, y + 14


def _terrain_offset(gray: np.ndarray, region: Rect) -> Point | None:
    offsets = []
    for name, (reference_x, reference_y) in _TERRAIN.items():
        found = _find(gray, name, 0.86, region)
        if found is not None:
            offsets.append((found[0] - reference_x, found[1] - reference_y))

    for x, y in offsets:
        agreeing = [point for point in offsets if abs(point[0] - x) <= 2 and abs(point[1] - y) <= 2]
        if len(agreeing) >= 2 and len(agreeing) > len(offsets) / 2:
            center_x, center_y = np.round(np.median(agreeing, axis=0)).astype(int)
            return int(center_x), int(center_y)
    return None


def _within(point: Point, region: Rect, margin: int) -> bool:
    x, y = point
    left, top, right, bottom = region
    return left + margin <= x < right - margin and top + margin <= y < bottom - margin


def _pan_toward(point: Point, region: Rect) -> Point | None:
    x, y = point
    left, top, right, bottom = region
    direction = (
        int(x < left + 14) - int(x >= right - 14),
        int(y < top + 14) - int(y >= bottom - 14),
    )
    return direction if direction != (0, 0) else None


def _coastal_terrain(frame: np.ndarray, region: Rect, offset: Point) -> bool:
    # Verify both sides of the shoreline at more than one latitude. Water
    # and earth have opposite red/blue ordering at these reference points.
    for water, points in ((False, _COAST_LAND), (True, _COAST_WATER)):
        for point in points:
            x, y = _shift(point, offset)
            if not _within((x, y), region, 13):
                return False
            blue, green, red = cv2.split(frame[y-12:y+13, x-12:x+13].astype(np.int16))
            if water:
                match = (blue >= red + 10) & (green >= red + 10) & (np.abs(blue - green) <= 18)
                minimum = .75
            else:
                match = (red >= 65) & (red >= green + 8) & (green >= blue + 20)
                minimum = .63
            if match.mean() < minimum:
                return False
    return True


def _coastal_pan(frame: np.ndarray, region: Rect, centers: np.ndarray) -> Point | None:
    # Two generic rings do not determine a location on their own. Require the
    # green check at the third, non-collinear volcano pin and the nearby shore.
    points = [(int(x), int(y)) for x, y in centers]
    checked = [point for point in points if _visible_check(frame, point, region)]
    offsets = set()
    for first in checked:
        x, y = first[0] - _COAST_RINGS[0][0], first[1] - _COAST_RINGS[0][1]
        expected_x, expected_y = _shift(_COAST_RINGS[1], (x, y))
        second = [point for point in checked if abs(point[0] - expected_x) <= 3
                  and abs(point[1] - expected_y) <= 3]
        if len(second) != 1:
            continue
        sx, sy = second[0]
        offset = (round(x + (sx - expected_x) / 2), round(y + (sy - expected_y) / 2))
        if (_visible_check(frame, _shift(_COAST_VOLCANO_PIN, offset), region)
                and _coastal_terrain(frame, region, offset)):
            offsets.add(offset)
    if len(offsets) != 1:
        return None
    return _pan_toward(_shift(_GRAY4_PIN, offsets.pop()), region)


def _market_pan(frame: np.ndarray, region: Rect) -> Point | None:
    left, top, right, bottom = region
    hsv = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (0, 0, 98), (179, 38, 200))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    components = cv2.connectedComponentsWithStats(mask)[2][1:]
    centers = np.array([
        (left + x + width // 2, top + y + height // 2)
        for x, y, width, height, area in components
        if 24 <= width <= 56 and 24 <= height <= 46 and area >= 300
    ], dtype=np.int32)
    if len(centers) < 3:
        return _coastal_pan(frame, region, centers) if len(centers) == 2 else None

    # An ordinary ring alone has no location. Require three spatially
    # separated rings to register at a single translation of the known map.
    offsets = centers[:, None, :] - np.asarray(_MARKET_STAGE_MARKS)
    matches = set()
    for offset in offsets.reshape(-1, 2):
        agrees = np.all(np.abs(offsets - offset) <= 3, axis=2)
        if np.count_nonzero(agrees) < 3:
            continue
        landmarks = centers[agrees.any(axis=1)]
        if cv2.contourArea(cv2.convexHull(landmarks)) < 1500:
            continue
        x, y = np.rint(np.median(offsets[agrees], axis=0)).astype(int)
        matches.add((int(x), int(y)))

    if not matches:
        return _coastal_pan(frame, region, centers)
    locations = np.array(list(matches))
    if np.ptp(locations, axis=0).max() > 3:
        return None
    x, y = np.rint(np.median(locations, axis=0)).astype(int)
    return _pan_toward(_shift(_GRAY4_PIN, (int(x), int(y))), region)


def _visible_check(frame: np.ndarray, point: Point, region: Rect) -> bool:
    if not _within(point, region, 11):
        return False
    x, y = point
    blue, green, red = cv2.split(frame[y - 10:y + 11, x - 10:x + 11].astype(np.int16))
    green_check = (green >= 105) & (green - red >= 38) & (green - blue >= 38)
    return bool(np.count_nonzero(green_check) >= 20)


def analyze(frame: np.ndarray) -> MapObservation:
    """Inspect a BGR uint8 frame and return coordinates in that frame.

    The stage's detail card authorizes only the visually confirmed button.
    ``snowtown`` marks the starting map view centered on Veldark.
    ``hero4`` marks the visible player avatar at Gray Crown 4's map pin.
    ``pan`` suggests the terrain drag direction when that pin is off-screen.
    """
    result: MapObservation = {
        "map": False, "inferno": False, "snowtown": False, "gray4": False, "hover4": False,
        "hero4": False, "go": None, "node": None, "candidates": [], "pan": None,
    }
    if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8:
        return result
    if frame.ndim != 3 or frame.shape[2] != 3 or not frame.size:
        return result

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    offset = _map_offset(gray)
    if offset is None:
        return result
    result["map"] = True
    result["snowtown"] = _centered_on_snowtown(gray, offset)
    result["inferno"] = _is_inferno(gray, offset, frame)
    if not result["inferno"]:
        return result

    map_region = _translate(_MAP_RECT, offset)
    title = _gray4_title(frame, gray, map_region)
    if title is not None:
        card = _near(gray, "card_corner", 0.86, _shift(title, (101, -9)), (8, 4))
        enemy = _near(gray, "detail_enemy", 0.86, _shift(title, (3, 52)))
        special_drops = _near(gray, "special_drops", 0.86, _shift(title, (12, 253)), (8, 7))
        if (card is not None or enemy is not None or _registered(
                gray,_template("detail_enemy"),_shift(title,(3,52)),.94)) and special_drops is not None:
            result["gray4"] = True
            result["go"] = _active_button(frame, gray, title)

    result["hover4"] = _hovering_gray4(frame, gray, map_region)
    terrain_offset = _terrain_offset(gray, map_region)
    visible_map = _clip(frame, map_region)
    if terrain_offset is None:
        if not (result["snowtown"] or result["gray4"] or result["hover4"]):
            result["pan"] = _market_pan(frame, visible_map)
        return result

    point = _shift(_GRAY4_PIN, terrain_offset)
    if _within(point, visible_map, 14):
        avatar = _near(gray, "hero_marker", 0.87, _shift(point, (-15, -5)), (6, 6))
        result["hero4"] = avatar is not None
        if result["hero4"] or _visible_check(frame, point, visible_map):
            result["node"] = point
            # A tooltip floats above the pin, even outside the map border.
            # Only search the verified terrain pin's own caption rectangle.
            if not result["hover4"]:
                px,py=point
                result["hover4"]=_hovering_gray4(frame,gray,(px-59,py-155,px+61,py-93))
    else:
        result["pan"] = _pan_toward(point, visible_map)

    if result["node"] is None and result["pan"] is None and not result["gray4"] and not result["hover4"]:
        points = [_shift(point, terrain_offset) for point in _VOLCANO_PINS]
        result["candidates"] = [point for point in points if _visible_check(frame, point, visible_map)]
    return result
