"""Recognize the TBH offline rewards panel without clicking any other popup."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from . import tbh_vision


_TITLE = ("离线奖励", "離線獎勵")
_CLOSE = ("关闭", "關閉")
_LAST_LOGIN = ("上次登录", "上次登入", "上次登錄")
_OFFLINE_TIME = ("离线时间", "離線時間")
_TITLE_WIDTH = 202


@dataclass(frozen=True)
class _Reward:
    point: tuple[int, int]
    title: tuple[int, int, int, int]


def _region(frame, bounds):
    height, width = frame.shape[:2]
    left, top, right, bottom = (round(edge) for edge in bounds)
    return max(0, left), max(0, top), min(width, right), min(height, bottom)


def _components(frame, bounds, low, high):
    left, top, right, bottom = _region(frame, bounds)
    if left >= right or top >= bottom:
        return
    mask = cv2.inRange(frame[top:bottom, left:right], low, high)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    for x, y, width, height, area in stats[1:]:
        yield int(left + x), int(top + y), int(width), int(height), int(area)


def _button(frame, center_x, center_y, scale):
    area = (center_x - .38 * scale, center_y + 1.45 * scale,
            center_x + .38 * scale, center_y + 1.88 * scale)
    candidates = []
    for x, y, width, height, pixels in _components(frame, area, (0, 7, 38), (42, 67, 166)):
        if (0.46 * scale <= width <= 0.66 * scale and 0.105 * scale <= height <= 0.21 * scale
                and pixels >= .62 * width * height
                and abs(x + width / 2 - center_x) <= .055 * scale
                and 1.54 * scale <= y + height / 2 - center_y <= 1.75 * scale):
            candidates.append((x, y, width, height))
    return candidates[0] if len(candidates) == 1 else None


def _labels(frame, reader, title, button):
    x, y, width, height = title
    center_x, center_y = x + width / 2, y + height / 2
    title_area = _region(frame, (x, y - .05 * width, x + width, y + height + .045 * width))
    name = tbh_vision.PanelText.exactly(reader.words(frame, title_area), *_TITLE)
    if name is None or name.score < .92 or abs(name.x - center_x) > .12 * width:
        return False

    # Crop to the labels so the timestamp and the reward amount are unnecessary.
    details = _region(frame, (center_x - .74 * width, center_y + .20 * width,
                              center_x - .25 * width, center_y + .50 * width))
    words = reader.words(frame, details)
    login = [word for word in words if word.score >= .90 and word.text.startswith(_LAST_LOGIN)]
    elapsed = [word for word in words if word.score >= .90 and word.text.startswith(_OFFLINE_TIME)]
    if len(login) != 1 or len(elapsed) != 1 or not .075 * width <= elapsed[0].y - login[0].y <= .18 * width:
        return False

    bx, by, bw, bh = button
    close_area = _region(frame, (bx + .21 * bw, by - .12 * bh, bx + .79 * bw, by + 1.12 * bh))
    close = tbh_vision.PanelText.exactly(reader.words(frame, close_area), *_CLOSE)
    return bool(close is not None and close.score >= .92
                and abs(close.x - (bx + bw / 2)) <= .15 * bw
                and abs(close.y - (by + bh / 2)) <= .32 * bh)


def _match(frame, reader) -> _Reward | None:
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
        return None
    height, width = frame.shape[:2]
    if width < 240 or height < 240:
        return None
    area = (.22 * width, .02 * height, .78 * width, .80 * height)
    matches = []
    for x, y, w, h, pixels in _components(frame, area, (12, 10, 87), (50, 49, 154)):
        if (not 75 <= w <= 510 or not .12 * w <= h <= .28 * w
                or pixels < .45 * w * h or abs(x + w / 2 - width / 2) > .11 * width):
            continue
        title = x, y, w, h
        button = _button(frame, x + w / 2, y + h / 2, w)
        if button is not None and (reader is None or _labels(frame, reader, title, button)):
            bx, by, bw, bh = button
            matches.append(_Reward((bx + bw // 2, by + bh // 2), title))
    return matches[0] if len(matches) == 1 else None


def unobscured(frame):
    """A restored RECORDS panel is expected after dismissing offline rewards."""
    from .tbh_log import records_panel, transparent_records_panel
    if _match(frame, None) is not None:
        return False
    h, w = frame.shape[:2]
    center = frame[int(.36*h):int(.67*h), int(.42*w):int(.58*w)]
    return bool(center.size and ((center.max(axis=2) > 55).mean() < .14
                or records_panel(frame) or transparent_records_panel(frame)))


def reward_close_point(frame, reader=None) -> tuple[int, int] | None:
    """Return client coordinates only when the complete offline panel is identified."""
    reward = _match(frame, reader if reader is not None else tbh_vision.PanelText())
    return reward.point if reward is not None else None


def _cleared(frame, reward, shape):
    if frame.shape != shape:
        return False
    x, y, title_width, title_height = reward.title
    center = x + title_width / 2
    left, top, right, bottom = _region(frame, (center - .71 * title_width, y, center + .71 * title_width,
                                              y + title_height / 2 + 1.77 * title_width))
    area = frame[top:bottom, left:right]
    if not area.size or ((area.max(axis=2) > 42).mean() > .10 and not unobscured(frame)):
        return False
    if tbh_vision.battle(frame):
        return True
    scale = _TITLE_WIDTH / title_width
    if abs(scale - 1) <= .08:
        return False
    height, width = frame.shape[:2]
    # The HUD templates use the same UI scale as the modal's title plate.
    size = (round(width * scale), round(height * scale))
    return tbh_vision.battle(cv2.resize(frame, size, interpolation=cv2.INTER_NEAREST_EXACT))


def close_offline_reward(device, *, reader=None, on_send=None) -> bool:
    """Click once under the caller's TBH lease and verify the return to battle.

    An unrecognized panel returns False without input. Blocked signals either an
    input guard rejection or an uncertain result. The caller must not replay a
    close once its on_send callback has been invoked.
    """
    from .device import Blocked

    if (device.game != "TaskBarHero" or device.control is not True
            or getattr(device.guard, "owner", None) is not device):
        raise Blocked("未取得 TBH 奖励弹窗的独占输入权")
    reader = reader if reader is not None else tbh_vision.PanelText()
    device.check()
    frame = device.frame()
    geometry = device.origin, device.size
    reward = _match(frame, reader)
    if reward is None:
        return False

    def same_panel(current):
        if current.shape != frame.shape or (device.origin, device.size) != geometry:
            return False
        visible = _match(current, reader)
        # Hover can light a few pixels on the button's outline. The original
        # click point must still be inside the verified button's center.
        return visible is not None and max(abs(a - b) for a, b in zip(visible.point, reward.point)) <= 3

    device.click(reward.point, same_panel, on_send=on_send)
    device.check()
    current = device.frame()
    if (device.origin, device.size) != geometry or not _cleared(current, reward, frame.shape):
        raise Blocked("已提交一次关闭，TBH 弹窗消失情况待核实")
    return True
