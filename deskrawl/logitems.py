"""Read item gains confirmed by a forward scroll in the combat log."""

import numpy as np

from .lootreader import LootReader, _parse_pickup, _visible_quality
from .runreader import _log_panel, _log_rows, _overlap, _ROW_BACKGROUND


_OCR_BRACKETS = str.maketrans({"「": "[", "」": "]", "『": "[", "』": "]"})


def _item_line(row: np.ndarray) -> tuple[np.ndarray, str] | None:
    contrast = np.max(np.abs(row.astype(np.int16) - _ROW_BACKGROUND), axis=2)
    # The first pixels of each log row are clear of glyphs. Check the left end
    # separately because a pickup banner can temporarily cover the prefix.
    if np.mean(contrast[:2, 9:71] <= 15) < 0.80:
        return None
    columns = np.flatnonzero((contrast >= 33).sum(axis=0) >= 2)
    if columns.size == 0 or not 42 <= columns[-1] < contrast.shape[1] - 3:
        return None
    end = min(contrast.shape[1], columns[-1] + 6)
    text = np.clip((contrast[:, :end] - 7) * 2, 0, 255).astype(np.uint8)
    image = np.pad(text, ((4, 4), (1, 1)))

    # Exclude the warm row fill and its antialiasing before measuring title color.
    item_contrast = contrast[:, 33:end]
    title_ink = np.where(item_contrast[:, :, None] >= 55, row[:, 33:end], 0)
    return image, _visible_quality(title_ink)


def gains(before: np.ndarray, after: np.ndarray, reader: LootReader) -> list[dict]:
    """Compare two full BGR screenshots in time order using a shared OCR reader.

    Use the clean frames before and after the pickup. A pair without at least
    two matching log rows in forward scroll order does not establish new gains.
    """
    old_panel, new_panel = _log_panel(before), _log_panel(after)
    if old_panel is None or new_panel is None:
        return []
    old_rows, new_rows = _log_rows(old_panel), _log_rows(new_panel)
    if old_rows is None or new_rows is None:
        return []
    overlap = _overlap(old_rows, new_rows)
    if overlap < 2 or overlap == len(new_rows) or _overlap(new_rows, old_rows) >= overlap:
        return []

    lines = []
    for row in new_rows[overlap:]:
        line = _item_line(row)
        if line is None:
            return []
        lines.append(line)
    results = reader._ocr([image for image, _ in lines])
    items = []
    for (text, score), (_, quality) in zip(results, lines):
        pickup = _parse_pickup(text.translate(_OCR_BRACKETS)) if score >= 0.86 else None
        if pickup is not None:
            name, count = pickup
            items.append({"name": name, "count": count, "quality": quality})
    return items
