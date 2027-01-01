"""Read AFK Throne's battle window from a supplied Maa screenshot."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

import cv2
import numpy as np

from .lootreader import LootReader


_WIDTH = 765
_HEIGHT = 213
_LEFT_TOOLBAR_END = 210
_DIFFICULTIES = r"(?:简单|普通|困难|噩梦|地狱|折磨)[0-9]{0,2}"
_STAGE_NUMBER = r"([1-9][0-9]{0,2})[-–—](10|[1-9])"
_DIFFICULTY = re.compile(_DIFFICULTIES + r"\Z")
_STAGE = re.compile(_STAGE_NUMBER + r"\Z")
_FOLLOWER = re.compile(r"([0-9]{1,3})/([1-9][0-9]{0,2})\Z")
_RESULT = re.compile(rf"({_DIFFICULTIES})?{_STAGE_NUMBER}(通关|战败|失败)\Z")
_CLOCK = re.compile(r"([0-9]{1,2}):([0-5][0-9])\.([0-9]{2})\Z")
_GOLD = re.compile(r"\+([0-9]{1,8}|[0-9]{1,3}(?:,[0-9]{3}){1,2})\Z")
_FIRST_CLEAR = re.compile(r"首通[·・:：]([\u4e00-\u9fffA-Za-z0-9]{1,20})\Z")
_SIGN_WIDTH = 225


@dataclass(frozen=True)
class BattleReading:
    level: str | None = None
    difficulty: str | None = None
    chapter: int | None = None
    stage: int | None = None
    follower: int | None = None
    follower_capacity: int | None = None
    banner: dict | None = None
    first_clear: dict | None = None
    banner_level: str | None = None
    banner_visible: bool = False
    partial: bool = False


def _normalize_frame(frame):
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.dtype != np.uint8:
        return None
    height, width, channels = frame.shape
    if channels not in (3, 4) or not _WIDTH * .7 <= width <= _WIDTH * 2:
        return None
    if abs(height - width * _HEIGHT / _WIDTH) > 2:
        return None
    image = frame[:, :, :3]
    if channels == 4:
        image = np.where(frame[:, :, 3:4] != 0, image, 0)
    if (height, width) != (_HEIGHT, _WIDTH):
        return cv2.resize(image, (_WIDTH, _HEIGHT), interpolation=cv2.INTER_AREA)
    return image


def _has_toolbar(image):
    # Notification bubbles cover the middle of the bar but leave its top
    # edge and the lower edge beneath the stage badge visible.
    top = cv2.inRange(image[23:26, 220:520], (163, 200, 220), (201, 232, 252))
    bottom = cv2.inRange(image[55:58, 14:210], (107, 155, 184), (151, 198, 230))
    return cv2.countNonZero(top) >= top.size * .58 and cv2.countNonZero(bottom) >= bottom.size * .5


def _has_left_toolbar(image):
    # The inventory can cover the middle and right of the main window while
    # leaving the stage badge and the left part of the frame exposed.
    top = cv2.inRange(image[23:26, 176:243], (163, 200, 220), (201, 232, 252))
    bottom = cv2.inRange(image[55:58, 14:_LEFT_TOOLBAR_END], (107, 155, 184), (151, 198, 230))
    return cv2.countNonZero(top) >= top.size * .58 and cv2.countNonZero(bottom) >= bottom.size * .7


def _stage_crops(image, gray):
    # The blue plate moves right when the map button unlocks. Its fill is
    # stable while the orange progress and the digits to its right change.
    left, top = 12, 26
    blue = cv2.inRange(image[top:52, left:134], (117, 90, 55), (172, 137, 110))
    _, _, stats, _ = cv2.connectedComponentsWithStats(blue)
    candidates = [(left + x, top + y, width, height) for x, y, width, height, area in stats[1:]
                  if 40 <= width <= 66 and 19 <= height <= 25 and area > width * height * .55]
    if len(candidates) != 1:
        return []
    x, y, width, height = candidates[0]
    end = x + width
    difficulty = gray[y:y + height, x + 2:end - 1]
    stage = gray[y:y + height, end + 3:end + 56]
    # Mask animated progress shading so unchanged stage glyphs reuse OCR cache.
    red = cv2.inRange(image[y:y + height, end + 3:end + 56], (15, 30, 158), (112, 119, 255))
    if cv2.countNonZero(red) > red.size * .25:
        _, digits = cv2.threshold(stage, 166, 255, cv2.THRESH_BINARY)
    else:
        _, digits = cv2.threshold(stage, 100, 255, cv2.THRESH_BINARY_INV)
    return [difficulty, digits]


def _panel_bottom(image):
    # Locate the long wood, shadow and outline rails of an overlapping
    # inventory footer. Below the outline the battle is visible again.
    top = 70
    footer = image[top:167, 270:735]
    width = footer.shape[1]
    wood = cv2.inRange(footer, (31, 49, 81), (50, 73, 109))
    shadow = cv2.inRange(footer, (19, 31, 50), (29, 42, 66))
    outline = cv2.inRange(footer, (24, 21, 23), (35, 32, 35))
    wood_rows = np.count_nonzero(wood, axis=1) >= width * .8
    shadow_rows = np.count_nonzero(shadow, axis=1) >= width * .8
    outline_rows = np.count_nonzero(outline, axis=1) >= width * .8
    matches = np.flatnonzero(wood_rows[:-6] & shadow_rows[3:-3] & outline_rows[6:])
    return top + int(matches[-1]) + 10 if matches.size else None


def _follower_crops(image, gray, *, partial=False):
    # Follow the dark rounded counter, which moves with the follower in world
    # space rather than occupying a fixed position in the toolbar.
    top = 72
    fill = cv2.inRange(image[top:203, :540], (23, 33, 48), (29, 39, 54))
    _, _, stats, _ = cv2.connectedComponentsWithStats(fill)
    lower_field = _panel_bottom(image) if partial else None
    crops = []
    for x, y, width, height, area in stats[1:]:
        if not (28 <= width <= 68 and 12 <= height <= 23 and area >= width * height * .42):
            continue
        y += top
        if partial and x + width >= _LEFT_TOOLBAR_END and (lower_field is None or y < lower_field):
            continue
        crops.append(gray[y:y + height, x + 1:x + width - 1])
    return crops if len(crops) <= 8 else []


def _settlement_origin(image):
    # The sign scrolls past the heroes. A red pin and the three horizontal
    # frame colours identify it even when characters hide its other pin.
    y0 = 89
    pins = cv2.inRange(image[y0:107], (36, 45, 142), (63, 77, 191))
    _, _, stats, centers = cv2.connectedComponentsWithStats(pins)
    candidates = []
    for (_, _, width, height, area), (pin_x, pin_y) in zip(stats[1:], centers[1:]):
        if not (4 <= width <= 9 and 4 <= height <= 9 and area >= 10):
            continue
        top = round(pin_y) + y0 - 14
        for offset in (14, 211):
            left = round(pin_x) - offset
            start, end = max(7, left + 3), min(758, left + _SIGN_WIDTH - 3)
            if not (78 <= top <= 93 and end - start >= 151):
                continue
            wood = cv2.inRange(image[top + 3:top + 6, start:end], (38, 55, 80), (53, 72, 101))
            rim = cv2.inRange(image[top + 8:top + 11, start:end], (141, 171, 188), (165, 193, 212))
            paper = cv2.inRange(image[top + 11:top + 38, start:end], (172, 207, 225), (192, 226, 244))
            weight = cv2.countNonZero(wood) / wood.size + cv2.countNonZero(rim) / rim.size
            if weight >= .72 and cv2.countNonZero(paper) > paper.size * .2:
                candidates.append((weight, left, top))
    if not candidates:
        return None
    _, left, top = max(candidates)
    if any(abs(x - left) > 4 or abs(y - top) > 3 for _, x, y in candidates):
        return None
    return left, top


def _first_clear_crop(image, gray, origin):
    # The first-clear loot tag sits above its sign. Read it separately from
    # the settlement and from the native coin and chest prompts.
    left, top = origin
    x0 = max(7, left - 18)
    x1 = min(758, left + _SIGN_WIDTH + 40)
    y0, y1 = top - 14, top + 21
    dark = cv2.inRange(image[y0:y1, x0:x1], (7, 5, 12), (58, 48, 63))
    _, _, stats, _ = cv2.connectedComponentsWithStats(dark)
    candidates = [(x0 + x, y0 + y, w, h) for x, y, w, h, area in stats[1:]
                  if 66 <= w <= 198 and 15 <= h <= 25 and area >= w * h * .49]
    if len(candidates) != 1:
        return []
    x, y, width, height = candidates[0]
    return [gray[y:y + height, x:x + width]]


def _settlement_crops(gray, origin):
    x, y = origin
    return [gray[y + 14:y + 34, max(7, x + 56):min(758, x + 171)],
            gray[y + 37:y + 55, max(7, x + 64):min(758, x + 126)],
            gray[y + 37:y + 55, max(7, x + 145):min(758, x + 207)]]


def _defeat_crop(image):
    # The terminal failure message is a large red line fixed at the center.
    # Damage numbers, ordinary skill labels and the chapter rollback map
    # lack this footprint. The matching text is still required by the caller.
    left, top = 313, 111
    red = cv2.inRange(image[top:154, left:452], (48, 58, 214), (102, 129, 255))
    if cv2.countNonZero(red) < 600:
        return None
    x, y, width, height = cv2.boundingRect(red)
    if not (94 <= width <= 124 and 20 <= height <= 33 and
            abs(left + x + width / 2 - 383) <= 9 and abs(top + y + height / 2 - 133) <= 7):
        return None
    glyphs = red[y:y + height, x:x + width]
    return cv2.copyMakeBorder(glyphs, 3, 3, 4, 4, cv2.BORDER_CONSTANT, value=0)


def _text(raw, minimum=.94):
    value, confidence = raw
    if not confidence >= minimum:
        return ""
    return "".join(unicodedata.normalize("NFKC", value).split()).replace("−", "-")


def _stage(reads):
    if not reads:
        return None, None, None
    difficulty = _text(reads[0])
    if not _DIFFICULTY.fullmatch(difficulty):
        difficulty = None
    number = _STAGE.fullmatch(_text(reads[1]))
    if number is None:
        return difficulty, None, None
    chapter, stage = map(int, number.groups())
    return difficulty, chapter, stage


def _follower(reads):
    accepted = set()
    for read in reads:
        if match := _FOLLOWER.fullmatch(_text(read)):
            used, capacity = map(int, match.groups())
            if used <= capacity:
                accepted.add((used, capacity))
    return accepted.pop() if len(accepted) == 1 else (None, None)


def _following(level):
    chapter, stage = level
    return (chapter + 1, 1) if stage == 10 else (chapter, stage + 1)


def _result(reads, difficulty, current):
    if not reads or not (title := _RESULT.fullmatch(_text(reads[0], .81))):
        return None
    label, chapter, stage, outcome = title.groups()
    label = label or difficulty
    if not label:
        return None
    if reads[0][1] < .89:
        # In real frames heroes can briefly occlude the sign as it scrolls
        # away. Accept a weaker complete title only when the independently
        # read stage agrees with the result or the immediate transition.
        reported = int(chapter), int(stage)
        prior, following = (reported, current) if outcome == "通关" else (current, reported)
        transition = None not in prior and _following(prior) == following
        if difficulty != label or not (prior == following or transition):
            return None
    receipt = {"kind": "通关" if outcome == "通关" else "战败", "level": f"{label} {chapter}-{stage}"}
    if elapsed := _CLOCK.fullmatch(_text(reads[1])):
        minutes, seconds, hundredths = map(int, elapsed.groups())
        duration = round(minutes * 60 + seconds + hundredths / 100, 2)
        if duration > 0:
            receipt["seconds"] = duration
    if gold := _GOLD.fullmatch(_text(reads[2])):
        receipt["gold"] = int(gold[1].replace(",", ""))
    return receipt


def _first_clear(reads, banner):
    if not reads or not (reward := _FIRST_CLEAR.fullmatch(_text(reads[0]))):
        return None
    notice = {"reward": reward[1]}
    if banner and banner["kind"] == "通关":
        notice["level"] = banner["level"]
    return notice


class BattleVision:
    """Read one frame with the cached, line-only LootReader OCR engine."""

    def __init__(self, reader=None):
        self.reader = LootReader() if reader is None else reader

    def read(self, frame: np.ndarray | None) -> BattleReading | None:
        image = _normalize_frame(frame)
        if image is None:
            return None
        partial = not _has_toolbar(image)
        if partial and not _has_left_toolbar(image):
            return None
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        stage = _stage_crops(image, gray)
        if partial and not stage:
            return None
        follower = _follower_crops(image, gray, partial=partial)
        origin = None if partial else _settlement_origin(image)
        banner = _settlement_crops(gray, origin) if origin else []
        first_clear = _first_clear_crop(image, gray, origin) if origin else []
        defeat = None if partial else _defeat_crop(image)
        lines = stage + follower + banner + first_clear
        if defeat is not None:
            lines.append(defeat)
        detected = self.reader._ocr([
            cv2.resize(line, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC) for line in lines
        ]) if lines else []
        stage_end = len(stage)
        follower_end = stage_end + len(follower)
        banner_end = follower_end + len(banner)
        notice_end = banner_end + len(first_clear)
        difficulty, chapter, number = _stage(detected[:stage_end])
        used, capacity = _follower(detected[stage_end:follower_end])
        sign_reads = detected[follower_end:banner_end]
        receipt = _result(sign_reads, difficulty, (chapter, number))
        sign_level = receipt["level"] if receipt else None
        if sign_level is None and difficulty and sign_reads:
            # A single numeric line can confirm a previously visible sign's
            # identity without claiming its partially hidden outcome again.
            if prior := _STAGE.fullmatch(_text(sign_reads[0])):
                sign_level = f"{difficulty} {prior[1]}-{prior[2]}"
        notice = _first_clear(detected[banner_end:notice_end], receipt)
        level = f"{difficulty} {chapter}-{number}" if difficulty and chapter else None
        failed = defeat is not None and _text(detected[notice_end]) == "战斗失败"
        if failed and level:
            # This overlay has no elapsed time or battle gold. The playfield's
            # coin pickups belong to a different source than the result.
            receipt = {"kind": "战败", "level": level, "detail": "战斗失败"}
            sign_level = level
            notice = None
        if level is None and (partial or (used is None and origin is None)):
            return None
        return BattleReading(level=level, difficulty=difficulty, chapter=chapter, stage=number,
                             follower=used, follower_capacity=capacity, banner=receipt, first_clear=notice,
                             banner_level=sign_level, banner_visible=origin is not None or bool(failed and level),
                             partial=partial)
