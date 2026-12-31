"""Visual evidence for the Chinese client's mythic rift. All coordinates are client pixels."""

import itertools
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from . import vision as vis

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "rift"
RIFT = "神话裂隙 50 层"
RUN_LIMIT = 15 * 60
SINGLE_CLOCK = (665, 756, 90, 19)
TOTAL_CLOCK = (670, 797, 81, 17)


@lru_cache(maxsize=32)
def template(name):
    return cv2.imdecode(
        np.fromfile(ASSETS / (name + ".png"), np.uint8), cv2.IMREAD_COLOR
    )


def locate(im, name, box=None, score=0.92):
    if im is None or im.ndim != 3:
        return None
    l, t, r, b = box or (0, 0, im.shape[1], im.shape[0])
    l, t = max(0, l), max(0, t)
    crop = im[t:b, l:r]
    ref = template(name)
    h, w = ref.shape[:2]
    if crop.shape[0] < h or crop.shape[1] < w:
        return None
    _, best, _, (x, y) = cv2.minMaxLoc(
        cv2.matchTemplate(crop, ref, cv2.TM_CCOEFF_NORMED)
    )
    if best < score:
        return None
    return l + x + w // 2, t + y + h // 2


def at(im, name, x, y, tol=4, score=0.91):
    h, w = template(name).shape[:2]
    return locate(im, name, (x - tol, y - tol, x + w + tol, y + h + tol), score)


def hud(im):
    if im.shape[:2] != vis.SHAPE:
        return False
    # Font colour is constant even when combat numbers cross the HUD.
    rng = ((98, 5, 84), (186, 99, 200))
    patch = im[995:1015, 1627:1668]
    target = cv2.inRange(template("hud50"), *rng) > 0
    seen = cv2.inRange(patch, *rng) > 0
    # Restrict to the three glyphs, avoiding the animated gauge to the right.
    a, b = target[4:18, 5:36], seen[4:18, 5:36]
    if (a & b).sum() / max(1, (a | b).sum()) > 0.81:
        return True
    # Fractional HUD scaling changes which antialiased pixels cross the
    # purple mask. Keep the same location and require both digits separately.
    if not 55 <= b.sum() <= 95:
        return False

    def ink(tile):
        blue, green, _ = cv2.split(tile.astype(np.float32))
        return cv2.GaussianBlur(np.maximum(0, blue - green), (5, 5), 1.1)

    ref, image = template("hud50"), patch
    if cv2.matchTemplate(image[4:16, 6:36], ref[4:16, 6:36], cv2.TM_CCOEFF_NORMED)[0, 0] < .83:
        return False
    ref, image = ink(ref), ink(image)
    return all(cv2.matchTemplate(image[4:16, x:end], ref[4:16, x:end],
                                 cv2.TM_CCOEFF_NORMED)[0, 0] >= minimum
               for x, end, minimum in ((6, 16, .86), (17, 24, .94), (25, 35, .94)))


def win(im):
    return bool(
        at(im, "win", 879, 438)
        and at(im, "fifty", 680, 528)
        and at(im, "town", 786, 850)
    )


def settlement_town(im):
    """The adjacent controls are replay and next tier. Verify the whole button group."""
    return (
        win(im)
        and at(im, "retry", 987, 850)
        and at(im, "next51", 1167, 479)
        and at(im, "town", 786, 850)
    )


def line(reader, im, box, kind="white"):
    x, y, w, h = box
    crop = im[y : y + h, x : x + w]
    if not crop.size:
        return "", 0.0
    b, g, r = cv2.split(crop)
    if kind in ("white", "dim-white"):
        min_light, max_chroma = (70, 30) if kind == "dim-white" else (146, 64)
        light = crop.min(axis=2)
        mask = (light >= min_light) & (crop.max(axis=2) - light <= max_chroma)
    elif kind == "green":
        mask = (
            (g > 100)
            & (g.astype(int) > r.astype(int) * 1.5)
            & (g.astype(int) > b.astype(int) * 1.5)
        )
    elif kind == "gold":
        mask = (r > 123) & (g > 60) & (b.astype(int) < g * 0.8)
    else:
        mask = crop.max(2) > 112
    ys, xs = np.where(mask)
    if len(xs) < 4:
        return "", 0.0
    roi = mask[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1].astype("uint8") * 255
    roi = cv2.copyMakeBorder(roi, 2, 2, 3, 3, cv2.BORDER_CONSTANT, value=0)
    text, confidence = reader._ocr(
        [cv2.resize(roi, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)]
    )[0]
    return unicodedata.normalize("NFKC", text).replace(" ", ""), confidence


def _clock_seconds(text, score, total=False):
    pattern = r"(\d{1,6})[:：](\d{2})" if total else r"(\d{1,2})[:：](\d{2})"
    match = re.fullmatch(pattern, text)
    if match and score >= 0.84 and int(match[2]) < 60:
        return int(match[1]) * 60 + int(match[2])
    return None


def _settlement_total(reader, im):
    x, y, w, h = TOTAL_CLOCK
    # The top rows of the old crop include the baseline of the 总耗时 label.
    timer = (x, y + 3, w, h - 3)
    crop = im[y + 3 : y + h, x : x + w]
    if not crop.size:
        return None, None
    b, g, r = cv2.split(crop.astype(np.int16))
    gold = (r > 100) & (g > 65) & (g - b > 20) & (r - b > 40)
    if np.count_nonzero(gold) >= 6:
        # A gold pickup toast can dim the leading glyph into a different digit.
        # Recover neutral strokes, but require independent timing to use the reading.
        return None, _clock_seconds(*line(reader, im, timer, "dim-white"), total=True)
    text, score = line(reader, im, timer)
    return (_clock_seconds(text, score, total=True) if score >= 0.92 else None), None


def clock(reader, im, box=(1755, 974, 65, 22)):
    if box == TOTAL_CLOCK:
        return _settlement_total(reader, im)[0]
    seconds = _clock_seconds(*line(reader, im, box))
    if box == SINGLE_CLOCK and (seconds is None or not 0 < seconds <= RUN_LIMIT):
        return None
    return seconds


def waves(im):
    if not hud(im):
        return None
    # Read the filled purple portion between the T50 plate and boss marker.
    b, g, r = cv2.split(im[1005:1009, 1668:1895])
    filled = ((r > 70) & (b > 75) & (g.astype(float) < 0.73 * np.minimum(r, b))).any(0)
    fraction = np.convolve(filled.astype(float), np.ones(12) / 12, "valid")
    active = np.where(fraction > 0.66)[0]
    return min(10, 1 + int((active[-1] + 6) * 10 / 227)) if len(active) else 1


def login_bag(im):
    """Standalone right panel after login. Never use its coordinates for sales."""
    return (im.shape[:2] == vis.SHAPE and vis.near(im, "role", 1554, 322, 3, .94)
            and vis.near(im, "bagfoot", 1695, 1009, 3, .94))


def login_bag_view(im):
    if not login_bag(im):
        raise ValueError("未核实独立角色面板")
    out = np.zeros_like(im)
    out[19:, :1036] = im[:1049, 884:]
    return out


def skulls(reader, im):
    if not vis.role(im) or not (at(im, "skull", 601, 1030, 6, 0.80)
                                or at(im, "skull-right", 601, 1030, 4, .93)):
        return None
    txt, sc = line(reader, im, (622, 1034, 73, 19), "gold")
    return (
        int(txt.replace(",", ""))
        if sc >= 0.92 and re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d{1,8})", txt)
        else None
    )


def settlement(reader, im):
    if not win(im):
        return None
    n, sc = line(reader, im, (652, 623, 117, 31), "green")
    total, occluded_total = _settlement_total(reader, im)
    return {
        "map": RIFT,
        "mode": "rift50",
        "tier": 50,
        "result": "通关",
        "wave": 10,
        "duration": clock(reader, im, SINGLE_CLOCK),
        "cumulative": int(n) if sc >= 0.88 and n.isdigit() else None,
        "total_seconds": total,
        "occluded_total": occluded_total,
    }


def entry(im):
    # The screenshot provided by the user is vertically cropped. Anchor every
    # dependent field to the actual dialog header, including the row list.
    anchor = locate(im, "dialog", (735, 0, 1190, 650))
    if not anchor:
        return None
    dx, dy = anchor[0] - 954, anchor[1] - 47

    def relative(name, x, y, tol=6):
        return at(im, name, x + dx, y + dy, tol)

    area = (695 + dx, 87 + dy, 919 + dx, 490 + dy)
    row = locate(im, "row-live", area, .92) or locate(im, "row", area, .90)
    return {
        "row": row,
        "selected": bool(relative("selected", 1058, 49)),
        "cost": bool(relative("cost", 976, 402) and relative("price", 1203, 413)),
        "go": relative("go", 1039, 456) or relative("go-entry", 1068, 464),
        "origin": (dx, dy),
    }


def arrival_walk(im):
    """The far-left login camera has the memorial entirely off-screen."""
    if (im.shape[:2] != vis.SHAPE or hud(im) or vis.overlay(im)
            or vis.role(im) or login_bag(im)):
        return None
    if not (at(im, "arrival-awning", 715, 815, 3, .92)
            and at(im, "arrival-smith", 954, 797, 3, .92)
            and at(im, "arrival-chest", 1243, 900, 3, .92)):
        return None
    # Only the unobstructed strip of snow below the stalls is walkable.
    snow = im[980:1002, 1540:1580]
    if snow.min() > 120 and snow.std(axis=(0, 1)).max() < 15:
        return 1560, 991
    return None


def statue(im):
    match = (locate(im, "statue", (150, 635, 1920, 1008), 0.86)
             or locate(im, "statue-edge", (1730, 715, 1920, 910), 0.91))
    if match:
        return match
    # The camera angle changes as the hero walks from the warehouse.
    # Match the exposed metal torso above the transparent background.
    upper = locate(im, "statue-turn", (1260, 726, 1850, 860), .91)
    if upper:
        return upper[0],upper[1]+33
    return at(im, "arrival-memorial", 1699, 765, 5, .92)


def travel_warning(im):
    return bool(locate(im, "travel-warning", (0, 515, 250, 944), .89))


def portal_tip(im, pos):
    x,y=pos
    if x > 1820:
        # At the merchant, Unity clamps the portal tooltip to the window edge.
        title = locate(im,"portal-title",(1680,705,1920,885),.90)
        if not title:
            return False
        return bool(at(im,"portal-sub",title[0]-70,title[1]+13,9,.88))
    return bool(at(im, "portal-title", x-5, y-134, 9, .90)
                and at(im, "portal-sub", x-19, y-112, 9, .88))


def active_portal(im):
    """The paid entrance appears between two braziers below the monument."""
    pos = statue(im)
    if not pos:
        title = locate(im, "portal-title", (200, 715, 1920, 918), .90)
        if title and portal_tip(im, (title[0]-51,title[1]+125)):
            pos = (title[0]-42, title[1]+28)
    if not pos or entry(im) or hud(im):
        return None
    x,y = pos
    if x > 1820:
        b,g,r = cv2.split(im[875:985,1855:].astype(np.int16))
        violet = (b > 150) & (b > g+45) & (r > g+40) & (b > r-10)
        return (1898,934) if violet.sum() >= 485 else None
    patch = im[y+45:y+153,x-45:x+50]
    if patch.shape[:2] != (108,95):
        return None
    b,g,r = cv2.split(patch.astype(np.int16))
    violet = (b > 150) & (b > g+45) & (r > g+40) & (b > r-10)
    if (violet.sum() < 650 or violet[:54,40:].sum() < 95 or
            violet[54:,:44].sum() < 95):
        return None
    return x-9, y+97


@lru_cache(maxsize=1)
def _detector():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)


def death_dialog(im, reader):
    if (
        vis.role(im)
        or win(im)
        or (im[395:735:8, 670:1210:8].max(2) > 75).mean() < 0.022
    ):
        return None
    crop = im[270:970, 385:1535]
    result, _ = _detector()(crop)
    words = []
    for quad, text, score in result or ():
        if score >= 0.92:
            middle = np.asarray(quad).mean(axis=0)
            words.append(
                (
                    unicodedata.normalize("NFKC", text).replace(" ", ""),
                    (round(middle[0]) + 385, round(middle[1]) + 270),
                )
            )
    titles = (
        "你死了",
        "你已死亡",
        "战斗失败",
        "神话裂隙失败",
        "裂隙失败",
        "挑战失败",
        "挑战超时",
    )
    headings = [point for text, point in words if text in titles]
    if not headings:
        return None
    visible = [(text, point) for text, point in words if point[1] > headings[0][1] + 20]
    return {
        key: next((p for t, p in visible if t in labels), None)
        for key, labels in [
            ("free", ("免费重试", "免费重新挑战", "免费复活并重试")),
            ("town", ("返回城镇", "返回主城", "城镇", "回城")),
        ]
    }


def tier50_label(im, reader, point):
    x,y=point
    text, score = line(reader, im, (x-35, y-12, 70, 24), "bright")
    if text != "层级50" or score < .90:
        return False
    if score >= .93:
        return True
    # A fractional scroll blurs the prefix. Verify the numerals on three
    # consecutive rows independently before accepting the middle one.
    for delta, expected in ((-39, "49"), (0, "50"), (39, "51")):
        digits, confidence = line(reader, im, (x+7, y+delta-12, 29, 24), "bright")
        if digits != expected or confidence < .98:
            return False
    return True


def list_bounds(im, reader, origin):
    dx, dy = origin
    levels = []
    # The Unity list can stop halfway between rows. Derive the centres
    # from the violet glyphs instead of assuming a fixed scrolling phase.
    strip=im[88+dy:487+dy,750+dx:874+dx]
    b,g,r=cv2.split(strip.astype(np.int16))
    ink=(b>110)&(b>g+40)&(r>g+18)
    active=(ink.sum(axis=1)>=3).astype(np.uint8)
    spans=np.flatnonzero(np.diff(active,prepend=0,append=0)).reshape(-1,2)
    centres=[88+int((lo+hi)//2) for lo,hi in spans if 10<=hi-lo<=20]
    for mid in centres:
        txt, conf = line(reader, im, (750 + dx, mid-12 + dy, 123, 24), "bright")
        match = re.fullmatch(r"层级(\d{1,3})", txt)
        if match and conf > 0.85:
            levels.append(int(match[1]))
    if len(levels) >= 3 and all(a < b <= a + 2 for a, b in itertools.pairwise(levels)):
        return min(levels), max(levels)
    return None


def insufficient_price(im, panel, reader):
    dx, dy = panel["origin"]
    if not panel["selected"] or not at(im, "cost", 976 + dx, 402 + dy):
        return False
    chip = im[406 + dy : 435 + dy, 1194 + dx : 1225 + dx]
    if chip.shape[:2] != (29, 31):
        return False
    b, g, r = cv2.split(chip)
    red = ((r > 130) & (g.astype(int) < r * 0.45) & (b.astype(int) < r * 0.50)).astype(
        "uint8"
    ) * 255
    if red.sum() < 255 * 6:
        return False
    ys, xs = np.where(red > 0)
    glyph = cv2.copyMakeBorder(
        red[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1],
        2,
        2,
        3,
        3,
        cv2.BORDER_CONSTANT,
        value=0,
    )
    text, score = reader._ocr([cv2.resize(glyph, None, fx=3, fy=3)])[0]
    return text.strip() == "3" and score >= 0.90


def memorial_menu(im):
    # Anchor to both static neighbours. Hover changes the colour of the
    # middle line. OCR can confuse 进入 and 进人.
    anchor = locate(im, "memorial", (160, 375, 1920, 820), .92)
    if not anchor:
        return None
    x,y = anchor
    if not at(im, "tokens", x-29, y+41, 3, .93):
        return None
    return (at(im, "rift-menu", x-43, y+15, 3, .93)
            or at(im, "rift-menu-lit", x-43, y+15, 3, .93))


def leave_memorial(im):
    pos=memorial_menu(im)
    if not pos:
        return None
    return at(im,"leave",pos[0]-17,pos[1]+45,3,.77)


def portal_labels(im):
    """Only a full exact UI label can identify a gate, menu entry or portal."""
    pos = memorial_menu(im)
    if pos:
        return {"进入神话裂隙":pos}
    labels = {"神话裂隙入口", "神话裂隙传送门", "巨龙雕像", "神话裂隙"}
    words, _ = _detector()(im[230:1030, 180:1850])
    out = {}
    for quad, text, score in words or ():
        name = unicodedata.normalize("NFKC", text).replace(" ", "")
        if score > 0.91 and name in labels:
            point = np.asarray(quad).mean(axis=0)
            out[name] = (180 + round(point[0]), 230 + round(point[1]))
    return out


def stable_bag(first, read_frame, reader, delay, battle, attempts=14):
    """Require two independently visible 60-cell layouts and matching capacity.

    Prefer complete raw frames. A floating green healing number can cover the
    same slot in an entire burst. For that slot, recover only pixels actually
    seen in the same position without the green overlay in adjacent frames.
    Keep the original frame everywhere else, including the capacity counter.
    """
    if not vis.role(first) or vis.overlay(first):
        return first, None
    samples = []
    first_grid = None
    first_count = None
    groups = []
    for k in range(attempts):
        frame = first if k == 0 else read_frame()
        if not battle(frame) or not vis.role(frame) or vis.overlay(frame):
            samples.clear()
            groups.clear()
            first_grid = None
            if k:
                delay(0.075)
            continue
        count = vis.counter(frame, reader)
        if count is None or not 0 <= count <= 60:
            delay(0.075)
            continue
        if first_count != count:
            first_count = count
            first_grid = None
            samples.clear()
            groups.clear()
        grid = vis.bag(frame)
        if grid is None:
            continue
        if grid.count == count:
            if first_grid and first_grid.cells == grid.cells:
                return frame, grid
            first_grid = grid
        region = frame[741:1025, 470:941]
        samples.append(region.copy())
        if len(samples) == 5:
            patches = np.stack(samples)
            b = patches[:, :, :, 0].astype("int16")
            g = patches[:, :, :, 1].astype("int16")
            r = patches[:, :, :, 2].astype("int16")
            neon = (g > 55) & (g > r * 1.7 + 20) & (g > b * 1.7 + 20)
            # Only replace transients seen both with and without the effect.
            recover = neon[-1] & (np.sum(~neon, axis=0) >= 2)
            unoccluded = np.argmax(~neon, axis=0)
            yy, xx = np.where(recover)
            cleaned = region.copy()
            cleaned[yy, xx] = patches[unoccluded[yy, xx], yy, xx]
            candidate = frame.copy()
            candidate[741:1025, 470:941] = cleaned
            fixed = vis.bag(candidate)
            if fixed and fixed.count == count:
                if any(p.cells == fixed.cells for p in groups) or (
                    first_grid and first_grid.cells == fixed.cells
                ):
                    return candidate, fixed
                groups.append(fixed)
            samples.clear()
        delay(0.075)
    return first, None
