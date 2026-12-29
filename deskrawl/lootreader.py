"""Read visible Deskrawl pickup banners and inventory tooltip titles."""

from collections import OrderedDict
from functools import cached_property
from pathlib import Path
import re
import json
import unicodedata

import cv2
import numpy as np


# Positions are relative to the UI as rendered in a 1068-pixel-high client.
_REFERENCE_HEIGHT = 1068
_PICKUP = re.compile(r"获得\s*\[([^\[\]]+)\]")
_QUANTITY = re.compile(r"(.+?)\s*[xX×]\s*([0-9]+)")
_HAN = re.compile(r"[\u3400-\u9fff]")
_BRACKETS = str.maketrans({"【": "[", "】": "]", "［": "[", "］": "]"})


def _parse_pickup(text: str) -> tuple[str, int] | None:
    normalized = unicodedata.normalize("NFKC", text).strip().translate(_BRACKETS)
    match = _PICKUP.fullmatch(normalized)
    if not match:
        return None
    name = match[1].strip()
    quantity = _QUANTITY.fullmatch(name)
    count = 1
    if quantity:
        name, count = quantity[1].rstrip(), int(quantity[2])
    # OCR may split adjacent Chinese glyphs. Preserve intentional Latin spaces.
    name = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", name)
    if count < 1 or not _HAN.search(name):
        return None
    return name, count


def _normalize_crop(crop: np.ndarray, scale: float) -> np.ndarray:
    if scale == 1:
        return crop
    height, width = crop.shape[:2]
    interpolation = cv2.INTER_AREA if scale > 1 else cv2.INTER_CUBIC
    return cv2.resize(crop, (round(width / scale), round(height / scale)), interpolation=interpolation)


def _runs(mask: np.ndarray) -> np.ndarray:
    return np.flatnonzero(np.diff(mask, prepend=False, append=False)).reshape(-1, 2)


def _pickup_bands(frame: np.ndarray, scale: float, *, positions=False):
    height, width = frame.shape[:2]
    y0 = max(0, height - round(550 * scale))
    y1 = height - round(145 * scale)
    x1 = min(width, round(181 * scale))
    strip = _normalize_crop(frame[y0:y1, :x1, :3], scale)
    blue, green, red = np.moveaxis(strip[:, 6:174].astype(np.int16), -1, 0)
    panel = (blue >= 14) & (blue <= 62) & (blue - green >= 3) & (blue - red >= 4)
    rail = (red >= 27) & (red <= 135) & (red - green >= 3) & (green - blue >= 2)
    # The trim runs across the banner, above a continuous band of slate background.
    candidates = np.flatnonzero(rail.mean(axis=1) > 0.12)
    last_top = -40
    for row in candidates:
        if row < last_top + 35 or row + 36 > len(strip):
            continue
        if panel[row + 3:row + 11].mean() < 0.76:
            continue
        last_top = row
        band = strip[row + 9:row + 35, 3:176]
        yield (band, y0 + round((row + 21) * scale)) if positions else band


def _text_bounds(signal: np.ndarray, *, threshold: int) -> tuple[slice, slice] | None:
    active = signal >= threshold
    columns = active.sum(axis=0) >= 2
    positions = np.flatnonzero(columns)
    if positions.size == 0:
        return None
    # Merge the short gaps between glyphs and choose the centered text.
    parts = np.split(positions, np.flatnonzero(np.diff(positions) > 10) + 1)
    middle = signal.shape[1] / 2
    group = min(parts, key=lambda part: abs((part[0] + part[-1]) / 2 - middle))
    if group[-1] - group[0] < 26:
        return None
    left = max(0, group[0] - 3)
    right = min(signal.shape[1], group[-1] + 4)
    rows = np.flatnonzero(active[:, left:right].sum(axis=1) >= 4)
    if rows.size == 0 or rows[-1] - rows[0] < 7:
        return None
    return slice(max(0, rows[0] - 3), rows[-1] + 4), slice(left, right)


def _visible_quality(crop: np.ndarray) -> str:
    hue, saturation, value = np.moveaxis(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV), -1, 0)
    text = value >= 75
    colored = text & (saturation >= 70)
    if not text.any():
        return "品质待核"
    if np.count_nonzero(colored) < np.count_nonzero(text) * 0.12:
        return "白色"
    # A title color can be observed even when the game's quality label is hidden.
    hue = hue[colored]
    palette = ((8, "红色"), (24, "橙色"), (39, "黄色"), (93, "绿色"),
               (128, "蓝色"), (170, "紫色"), (180, "红色"))
    buckets = np.searchsorted([edge for edge, _ in palette], hue, side="right")
    histogram = np.bincount(buckets, minlength=len(palette))
    peak = histogram.argmax()
    if histogram[peak] < hue.size * 0.55:
        return "品质待核"
    return palette[peak][1]


def _tooltip_heading(frame: np.ndarray, xy: tuple[int, int], scale: float, *, bounds_only=False):
    height, width = frame.shape[:2]
    x, y = xy
    if x < 0 or y < 0 or x >= width or y >= height:
        return None
    left = max(0, x - round(235 * scale))
    right = min(width, x + round(235 * scale))
    top = max(0, y - round(850 * scale))
    bottom = min(height, y + round(12 * scale))
    region = _normalize_crop(frame[top:bottom, left:right, :3], scale)
    anchor_x, anchor_y = (x - left) / scale, (y - top) / scale
    blue, _, red = np.moveaxis(region.astype(np.int16), -1, 0)
    warm = red - blue

    # The bottom rail ends just above the hovered inventory slot. Its center
    # associates the card with the cursor, including when a comparison is open.
    y0 = max(75, int(anchor_y) - 55)
    y1 = min(len(region) - 3, int(anchor_y) + 3)
    for row in range(y1 - 1, y0 - 1, -1):
        mask = ((blue[row] >= 33) & (red[row] >= 40) & (red[row] <= 110)
                & (warm[row] >= 4) & (warm[row] <= 50)
                & (red[row] - red[row - 2] >= 19) & (red[row] - red[row + 3] >= 19))
        closed = cv2.morphologyEx(mask[None, :].astype(np.uint8), cv2.MORPH_CLOSE,
                                  np.ones((1, 5), np.uint8))[0]
        for start, end in _runs(closed):
            card_width = end - start
            if not 235 <= card_width <= 405 or abs((start + end) / 2 - anchor_x) > 26:
                continue
            # Look along the card width for the upper metal rail. Lines in the
            # body are dimmer and rarely span the same distance.
            cols = slice(start + 24, end - 24)
            b = blue[:row - 65, cols]
            r = red[:row - 65, cols]
            edge = ((b >= 68) & (r >= 106) & (r <= 198) & (r - b >= 3) & (r - b <= 63))
            edge[2:] &= r[2:] - r[:-2] >= 40
            edge[:-3] &= r[:-3] - r[3:] >= 22
            peaks = np.flatnonzero(edge.mean(axis=1) >= 0.73)
            if peaks.size == 0:
                continue
            head = peaks[0]
            if bounds_only:
                return int(left+start),int(top+head),int(left+end),int(top+row)
            if card_width >= 325:
                crop = region[head + 13:head + 51, start + 8:end - 8]
            else:
                # Compact material cards place the item icon to the left of the title.
                crop = region[head + 8:head + 34, start + 67:end - 9]
            brightness = crop.max(axis=2).astype(np.int16)
            contrast = brightness - brightness.min(axis=0)
            bounds = _text_bounds(contrast, threshold=31)
            if bounds is not None:
                return np.clip(contrast[bounds] * 2, 0, 255).astype(np.uint8)
    return None


class LootReader:
    """OCR for BGR screenshots, with frame-local coordinates for hover positions."""

    def __init__(self) -> None:
        self._cache = OrderedDict()

    @cached_property
    def _plates(self):
        # Only HUD glyphs verified against this client's own acquisition banners.
        folder = Path(__file__).resolve().parents[1] / "assets" / "toasts"
        if not (folder / "cn.json").exists():
            return ()
        entries = json.loads((folder / "cn.json").read_text(encoding="utf-8"))
        return [(name, cv2.imdecode(np.fromfile(folder / file, np.uint8), 0))
                for file, name in entries]

    def validated_title(self, band):
        """An explicitly visible, single-quantity toast. A close tie always falls back to OCR."""
        if not self._plates or band.shape[:2]!=(26,173):return None
        gray=np.maximum(band.max(axis=2).astype('int16')-46,0).astype('uint8')
        padded=np.pad(gray[:,20:160],((2,2),(1,1)))
        scores={}
        for name,ref in self._plates:
            score=float(cv2.matchTemplate(padded,ref[4:22,20:160],cv2.TM_CCOEFF_NORMED).max())
            scores[name]=max(scores.get(name,0.),score)
        predicted,second=sorted(scores,key=scores.get,reverse=True)[:2]
        best=scores[predicted]
        return predicted if best>.982 and best-scores[second]>.015 else None

    @cached_property
    def _recognizer(self):
        import rapidocr_onnxruntime
        from rapidocr_onnxruntime.ch_ppocr_rec import TextRecognizer
        from rapidocr_onnxruntime.utils import read_yaml

        package = Path(rapidocr_onnxruntime.__file__).parent
        config = read_yaml(package / "config.yaml")["Rec"]
        config.update(
            model_path=str(package / config["model_path"]),
            intra_op_num_threads=1,
            inter_op_num_threads=1,
            rec_img_shape=[3, 48, 160],
            rec_batch_num=3,
        )
        return TextRecognizer(config)

    def _ocr(self, images: list[np.ndarray]) -> list[tuple[str, float]]:
        keys = [(img.shape, img.tobytes()) for img in images]
        missing = {key: img for key, img in zip(keys, images) if key not in self._cache}
        if missing:
            lines = [cv2.cvtColor(img, cv2.COLOR_GRAY2BGR) for img in missing.values()]
            results, _ = self._recognizer(lines)
            self._cache.update(zip(missing, results))
        recognized = []
        for key in keys:
            recognized.append(self._cache[key])
            self._cache.move_to_end(key)
        while len(self._cache) > 48:
            self._cache.popitem(last=False)
        return recognized

    def read(self, frame: np.ndarray, *, include_evidence=False, positions=False) -> list[dict]:
        """Return the visible pickup messages in top-to-bottom screen order."""
        if frame.shape[0] < 300 or frame.shape[1] < 200:
            return []
        scale = frame.shape[0] / _REFERENCE_HEIGHT
        lines, qualities, exact, centers, alternate = [], [], [], [], []
        for band, center in _pickup_bands(frame, scale, positions=True):
            plate=self.validated_title(band) if scale==1 else None
            brightness = band.max(axis=2).astype(np.int16)
            # The movable HUD's gold marker occasionally intrudes into the lower-left
            # corner of a toast. It is not part of the item name.
            brightness[20:,:24]=0
            bounds = _text_bounds(brightness, threshold=73)
            if bounds is None:
                continue
            lines.append(np.clip((brightness[bounds] - 38) * 2, 0, 255).astype(np.uint8))
            if positions:
                alternate.append(cv2.resize(band[bounds].max(2),None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC))
            qualities.append(_visible_quality(band[bounds]))
            exact.append(plate)
            centers.append(center)
        items = []
        min_score = 0.92 if scale < 0.72 else 0.80
        extra=self._ocr(alternate) if positions else [("",0)]*len(lines)
        for (text, score), quality, plate, center, (second, conf) in zip(
                self._ocr(lines), qualities, exact, centers, extra):
            pickup = _parse_pickup(text) if score >= min_score else None
            if plate is not None and (not pickup or pickup[1]==1):
                pickup=(plate,1)
            if pickup:
                name, count = pickup
                # Confirmed banner misreads only. Never use this name mapping
                # for item interaction, rarity checks or a shop decision.
                name = {"奥术之对护胫":"奥术之刃护胫",
                        "奥术箭雨符文 (宏伟":"奥术箭雨符文 (宏伟)"}.get(name,name)
                item={"name": name, "count": count, "quality": quality}
                if include_evidence and plate==name:
                    item['visual_confirmation']=True
                if positions:
                    item["banner_y"]=center
                    if score>=.90 and conf>=.90 and _parse_pickup(second)==pickup:
                        item["ocr_agreement"]=True
                items.append(item)
        return items

    def title(self, frame: np.ndarray, xy: tuple[int, int]) -> str | None:
        """Read the inventory detail title for the item under the cursor."""
        if frame.shape[0] < 300 or frame.shape[1] < 200:
            return None
        scale = frame.shape[0] / _REFERENCE_HEIGHT
        heading = _tooltip_heading(frame, xy, scale)
        if heading is None:
            return None
        (text, score), = self._ocr([heading])
        text = text.strip()
        min_score = 0.92 if scale < 0.72 else 0.80
        if score >= min_score and _HAN.search(text) and text != "已装备":
            return text
        return None
