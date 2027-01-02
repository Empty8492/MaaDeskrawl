"""One visually verified Deskrawl title-screen action for a new Steam process."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np
import psutil

from . import focus, rift_vision
from .device import Blocked, Device


_WIDTH, _HEIGHT = 979, 545
_ONLINE = (832, 409, 864, 427)
_START = (857, 526, 900, 543)
_ROWS = (429, 451, 474, 497)
_WAITING, _SENT, _REVIEW = "waiting", "sent", "review"


@dataclass(frozen=True)
class TitleScreen:
    button: tuple[int, int]
    slot: int
    ink: np.ndarray = field(repr=False, compare=False)


def _crop(frame, box):
    left, top, right, bottom = box
    return frame[top:bottom, left:right]


def _canonical(frame):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.ndim != 3 or frame.shape[2] != 3):
        return None
    height, width = frame.shape[:2]
    if height < 500 or abs(width / height - _WIDTH / _HEIGHT) > .014:
        return None
    if (width, height) == (_WIDTH, _HEIGHT):
        return frame
    method = cv2.INTER_AREA if width > _WIDTH else cv2.INTER_LINEAR
    return cv2.resize(frame, (_WIDTH, _HEIGHT), interpolation=method)


def _channels(tile):
    return cv2.split(tile.astype(np.int16))


def _red(tile):
    blue, green, red = _channels(tile)
    return (red > 33) & (red > green + 15) & (red > blue + 12)


def _white(tile):
    return (tile.min(axis=2) > 90) & (np.ptp(tile, axis=2) < 70)


def _gold(tile):
    blue, green, red = _channels(tile)
    return (green > 45) & (red > green + 10) & (green > blue + 13)


def _label_reader(reader, tile, *, equalize=False):
    scale = 2 if equalize else 3
    image = cv2.resize(tile, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if equalize:
        gray = cv2.equalizeHist(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
        image = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    words, _ = reader(cv2.copyMakeBorder(image, 5, 5, 5, 5, cv2.BORDER_REPLICATE))
    return [("".join(text.split()), score) for _, text, score in words or ()]


def _candidate(frame) -> tuple[TitleScreen, np.ndarray] | None:
    image = _canonical(frame)
    if image is None:
        return None
    # The online tab and Start button both have the red title-screen skin.
    # Check the two ends of the button independently of the OCR text.
    if any(_red(_crop(image, box)).mean() < .8 for box in (
        (826, 413, 833, 424), (844, 530, 859, 539), (897, 530, 914, 539)
    )):
        return None

    rows = []
    for slot, top in enumerate(_ROWS):
        mark = _gold(_crop(image, (906, top + 7, 925, top + 18)))
        info = _white(_crop(image, (837, top + 1, 904, top + 8)))
        name = _gold(_crop(image, (837, top + 10, 873, top + 20)))
        if mark.sum() >= 26 and info.sum() >= 36 and name.sum() >= 21:
            rows.append((slot, name))
    if len(rows) != 1:
        return None
    slot, ink = rows[0]
    height, width = frame.shape[:2]
    point = (round(877 * width / _WIDTH), round(535 * height / _HEIGHT))
    return TitleScreen(point, slot, ink), image


def inspect_deskrawl_title(frame, *, reader=None) -> TitleScreen | None:
    """Identify one existing selected character and an online Start button."""
    candidate = _candidate(frame)
    if candidate is None:
        return None
    screen, image = candidate
    reader = reader if reader is not None else rift_vision._detector()
    # Read the original glyphs. Downsampling the small, animated online
    # label to the geometry grid loses enough detail to misread the tab.
    height, width = frame.shape[:2]
    def label(box):
        left, top, right, bottom = box
        return frame[round(top * height / _HEIGHT):round(bottom * height / _HEIGHT),
                     round(left * width / _WIDTH):round(right * width / _WIDTH)]
    online = _label_reader(reader, label(_ONLINE), equalize=height < 800)
    start = _label_reader(reader, label(_START))
    if len(online) != 1 or online[0][0] not in ("在线", "在线模式") or online[0][1] < .83:
        return None
    if len(start) != 1 or start[0][0] not in ("开始", "开始游戏") or start[0][1] < .94:
        return None
    return screen


def reward_visible(frame):
    # The town HUD can already be visible underneath the rewards modal.
    if frame.shape[:2] != (1068, 1920):
        return False
    button = frame[1006:1023, 901:931]
    title = frame[823:852, 909:1009]
    return bool(_red(button).mean() > .64 and _white(title).sum() >= 100)


def inspect_reward(frame, *, reader=None):
    if not reward_visible(frame):
        return None
    reader = reader if reader is not None else rift_vision._detector()
    for box, expected in (((909, 823, 1009, 852), "离线奖励"), ((922, 1002, 999, 1029), "继续")):
        words = _label_reader(reader, _crop(frame, box))
        if len(words) != 1 or words[0][0] != expected or words[0][1] < .94:
            return None
    return (960, 1015)


def _same_character(first: TitleScreen, second: TitleScreen) -> bool:
    if first.button != second.button or first.slot != second.slot:
        return False
    return (first.ink & second.ink).sum() >= .94 * (first.ink | second.ink).sum()


class DeskrawlTitleEntry:
    """Keep one attempt per newly launched Deskrawl process in the Steam startup command."""

    def __init__(self, pid: int, hwnd: int):
        self.pid = pid
        self.hwnd = hwnd
        self.result = _WAITING

    def try_enter(
        self, settings: dict, *, permitted: Callable[[], bool], game_handles: tuple[int, ...] = (),
        lease: focus.Lease | None = None, reward=False,
    ) -> str:
        """Caller holds the scheduler permission fence and supplies a released lease when sharing it."""
        if self.result != _WAITING:
            return self.result
        required_idle = max(50, settings["idle_seconds"])
        if lease is None:
            lease = focus.Lease(lambda dev: permitted(), release_allowed=permitted)
        if lease.owner is not None or lease.start_hwnd is not None:
            return _WAITING
        acquired = False
        try:
            if not permitted() or lease.idle_for() < required_idle:
                return _WAITING
            device = Device(game="Deskrawl", control=True, guard=lease)
            if (device.pid, device.hwnd) != (self.pid, self.hwnd):
                return _WAITING
            first = inspect_reward(device.frame()) if reward else inspect_deskrawl_title(device.frame())
            if first is None:
                return _WAITING
            point = first if reward else first.button
            geometry = device.origin, device.size
            if not permitted():
                return _WAITING
            lease.begin((*game_handles, self.hwnd), {**settings, "idle_seconds": required_idle})
            acquired = True
            lease.take(device, title_point=point)

            def verify(frame):
                if device.geometry() != geometry or not permitted():
                    return False
                if reward:
                    return inspect_reward(frame) == point
                current = inspect_deskrawl_title(frame)
                return current is not None and _same_character(first, current)

            def record_intent():
                if not permitted():
                    raise Blocked("启动权限已变化")
                # Maa may report a failure after dispatch. Keep this process
                # fenced after the send boundary until the HUD is confirmed.
                self.result = _REVIEW

            device.click(point, verify, on_send=record_intent)
            if self.result == _REVIEW:
                self.result = _SENT
        except (OSError, RuntimeError, ValueError, psutil.Error, KeyboardInterrupt):
            pass
        finally:
            if acquired:
                try:
                    lease.finish()
                except (OSError, RuntimeError, ValueError, psutil.Error, KeyboardInterrupt):
                    pass
        return self.result
