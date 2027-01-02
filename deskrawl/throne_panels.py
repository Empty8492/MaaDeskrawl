"""Calibrated, read-only extraction of AFK Throne secondary panels.

Coordinates refer to a *registered client*, not the desktop. Unknown layouts and
occluded controls intentionally produce no targets.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata

import cv2
import numpy as np

from .automation import THRONE_SKILLS
from .lootreader import LootReader

SIZES = {"items": (509, 751), "bank": (494, 586), "butler": (605, 695),
         "pets": (790, 660), "heroes": (795, 753), "map": (917, 544)}
CLOSE = {"items": (487, 21), "bank": (472, 21), "butler": (576, 29),
         "pets": (767, 22), "heroes": (774, 21), "map": (875, 40)}


def norm(text):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", text))


def integer(s):
    return int(s.replace(",", "")) if re.fullmatch(r"\d{1,8}|\d{1,3}(?:,\d{3})+", s) else None


def capacity(text):
    m = re.fullmatch(r"(\d{1,3})/(\d{1,3})", text)
    if not m:
        return None
    a, b = map(int, m.groups())
    return (a, b) if b and a <= b else None


def _yellow(a):
    b, g, r = cv2.split(a)
    return float(((r > 210) & (g > 155) & (b < 145)).mean())


def _pet_name_box(a):
    # Tight white name line between the quality chips and chapter line.
    # The former wide box included chapter ascenders and hallucinated names.
    ink = np.min(a[102:126,350:568],axis=2) > 206
    columns = np.flatnonzero(ink.sum(axis=0) >= 2)
    if not len(columns) or columns[0] > 14:
        return None
    x = columns[0]
    end = columns[-1]
    gaps = np.flatnonzero(np.diff(columns)>8)
    if len(gaps):
        end = columns[gaps[0]]
    if not 29 <= end-x <= 202:
        return None
    return (int(350+x-5),99,int(350+end+9),129)


def _pet_name(a, reader):
    """Require matching complete glyphs, never pick the best of conflicting names."""
    box = _pet_name_box(a)
    if box is None:
        return ""
    left, top, right, bottom = box
    line = a[top:bottom,left:right]
    gray = cv2.cvtColor(line, cv2.COLOR_BGR2GRAY)
    # The glow on epic names can make the original crop fall just below
    # threshold. Keep the full characters and never include the chapter line.
    padded = cv2.cvtColor(a[top:bottom+1,max(350,left-4):right], cv2.COLOR_BGR2GRAY)
    ink = np.where(line.min(axis=2)>185,0,255).astype(np.uint8)
    readings = [(norm(t),score) for t,score in reader._ocr([gray,padded,ink])]
    name, score = readings[0]
    if score < .88 or not re.fullmatch(r"[\u4e00-\u9fff]{2,10}",name):
        return ""
    # The font occupies about 20 px per character at the registered scale.
    # A confident reading missing an entire character must not win a vote.
    if abs((right-left-13) - 20*len(name)) > 10:
        return ""
    if any(t != name and confidence >= .90 for t,confidence in readings[1:]):
        return ""
    if score >= .94:
        return name
    return name if all(t == name and confidence >= .94 for t,confidence in readings[1:]) else ""


def _active_rows(a):
    # The first icon has a gold index, the other three have cream indices
    # with dark digits. Bench heroes and unlock prompts have no such badges.
    badges = [a[54+i*79:73+i*79,22:41] for i in range(4)]
    return (_yellow(badges[0]) > .13 and
            all(float((np.max(b,axis=2)<80).mean())>.20 for b in badges) and
            all(float((np.min(b,axis=2)>185).mean())>.12 for b in badges[1:]))


def _active_numbers(a, reader):
    digits = []
    for i in range(4):
        y = i * 79
        gray = cv2.cvtColor(a[y+59:y+69,26:35], cv2.COLOR_BGR2GRAY)
        _, glyph = cv2.threshold(gray, 142, 255, cv2.THRESH_BINARY)
        padded = cv2.copyMakeBorder(glyph, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=255)
        digits.append(cv2.resize(padded, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
    return [norm(text) if score >= .90 else "" for text, score in reader._ocr(digits)] == ["1", "2", "3", "4"]


def pet_icon(frame):
    """Sea-green pet head above a pale chin, between the two toolbar buttons."""
    from .throne_vision import _normalize_frame, _has_toolbar
    image = _normalize_frame(frame)
    if image is None or not _has_toolbar(image):
        return None
    head = cv2.inRange(image[31:43,610:631], (85,96,46), (160,180,112))
    chin = cv2.inRange(image[43:48,614:627], (164,210,230), (224,255,255))
    if cv2.countNonZero(head)<55 or cv2.countNonZero(chin)<16:
        return None
    return (round(620*frame.shape[1]/765), round(39*frame.shape[0]/213))


def _switch(a):
    """Require a track and a clearly positioned white thumb."""
    white = np.min(a[5:-5], axis=2) > 207
    left, right = white[:, 5:17].mean(), white[:, -17:-5].mean()
    green = (a[:, :, 1].astype(int) - a[:, :, 2] > 45).mean()
    if left < .15 and right > .40 and green > .25:
        return True
    if right < .15 and left > .40 and green < .05:
        return False
    return None


def _close_mark(a, xy, radius=7):
    x, y = xy
    crop = a[y-radius:y+radius+1, x-radius:x+radius+1]
    size = 2 * radius + 1
    if crop.shape != (size, size, 3):
        return False
    low, high = crop.min(axis=2), crop.max(axis=2)
    yy, xx = np.indices(low.shape) - radius
    distance = abs(abs(xx) - abs(yy))
    diagonal = distance <= 2
    arms = [diagonal & (xx * dx >= 3) & (yy * dy >= 3)
            for dx, dy in ((-1, -1), (-1, 1), (1, -1), (1, 1))]
    # The normal and hovered strokes have the same shape. Check their color
    # masks independently so a colored background cannot spoil a white X.
    for mask in (low > 180, (high >= 205) & (high - low >= 50)):
        if mask[diagonal].mean() <= .28 or mask[distance >= 5].mean() >= .36:
            continue
        _, components = cv2.connectedComponents(mask.astype(np.uint8))
        center = components[radius-1:radius+2, radius-1:radius+2]
        if any(label and np.count_nonzero(center == label) >= 3
               and all(np.count_nonzero(components[arm] == label) >= 2 for arm in arms)
               for label in np.unique(center)):
            return True
    return False


@dataclass
class Panel:
    kind: str
    page: str
    scale: float
    data: dict = field(default_factory=dict)
    buttons: dict = field(default_factory=dict)

    def point(self, key):
        x, y = self.buttons[key]
        return round(x*self.scale), round(y*self.scale)


class Panels:
    def __init__(self, reader=None):
        self.reader = reader or LootReader()

    def read(self, a, rects, threshold=.82):
        parts = [cv2.cvtColor(a[y:v, x:u], cv2.COLOR_BGR2GRAY) for x, y, u, v in rects]
        return [norm(t) if s >= threshold else "" for t, s in self.reader._ocr(parts)]

    def one(self, a, rect, threshold=.82):
        return self.read(a, [rect], threshold)[0]

    def identify(self, frame):
        if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3:
            return None
        h, w = frame.shape[:2]
        if min(h, w) < 100:
            return None
        for kind, (cw, ch) in SIZES.items():
            scale = w / cw
            if not .65 <= scale <= 1.75 or abs(h - ch*scale) > max(3, ch*.009):
                continue
            a = frame if (w,h) == (cw,ch) else cv2.resize(frame,(cw,ch))
            if not _close_mark(a, CLOSE[kind], 13 if kind == "map" else 7):
                continue
            p = Panel(kind, kind, scale, buttons={"close": CLOSE[kind]})
            if getattr(self, "_"+kind)(a, p):
                return p
        return None

    def _items(self, a, p):
        name, line = self.read(a, [(217,7,291,37),(48,47,126,80)])
        if (name, line) != ("物品", "编队"):
            return False
        tags = [_yellow(a[363:369, x:x+29]) for x in (26, 73, 121, 168)]
        tab = int(np.argmax(tags))
        if tags[tab] < .12 or sum(v > .12 for v in tags) != 1:
            p.page = "unknown"
            return True
        p.page = ("equipment","materials","cards","other")[tab]
        qty, gold, manage, collect = self.read(a, [(174,640,237,666),(65,640,164,666),
                                                    (395,636,461,668),(409,593,479,620)], .86)
        if (pair := capacity(qty)) and tab in (0, 1):
            used, cap = pair
            if tab == 0 and cap >= 40 and cap % 10 == 0:
                p.data.update(bag_used=used, capacity=cap)
            if tab == 1:
                p.data.update(material_used=used, material_capacity=cap)
        if integer(gold) is not None:
            p.data["gold"] = integer(gold)
        if manage == "星辉管家" and tab == 0:
            p.buttons["butler"] = (434,651)
        if collect == "全部收取" and tab == 0:
            carried = self.one(a, (59,592,177,619))
            if m := re.fullmatch(r"跟班携带(\d+)件装备", carried):
                p.data["carried"] = int(m[1])
                p.buttons["collect"] = (446,606)
        if tab in (0,1):
            p.buttons["equipment"] = (40,339)
            p.buttons["materials"] = (88,339)
        return True

    def _bank(self, a, p):
        title, count, direction, page = self.read(a, [(217,7,276,40),(426,47,480,75),
                                                       (363,526,473,558),(19,50,54,76)])
        if title != "仓库" or direction != "一键取出":
            return False
        if pair := capacity(count):
            p.data.update(bank_used=pair[0],bank_capacity=pair[1])
        if page.isdigit():
            p.data["bank_page"] = int(page)
        return True

    def _butler(self, a, p):
        title, selected, header = self.read(a, [(14,16,105,47),(48,139,123,169),(199,62,299,96)])
        if title != "星辉管家":
            return False
        p.page = "other"
        if selected != "收取保护" or header != "收取保护":
            if selected == "收取保护":
                p.buttons["protect"] = (82,151)
            return True
        p.buttons.update(settings=(465,78),history=(521,78))
        tradable, auto, trigger = self.read(a, [(211,289,361,317),(211,378,359,408),(477,415,555,441)])
        if tradable == "保护可交易装备" and auto == "自动收取战利品":
            p.page = "settings"
            for key, y in (("protect_trade",311), ("auto_collect",394), ("auto_salvage",474),
                           ("auto_store",555)):
                val = _switch(a[y-11:y+12,522:567])
                if val is not None:
                    p.data[key] = val
            if trigger == "每关结束":
                p.data["each_stage"] = bool(float(a[419:438,473:479,2].mean()) < 155)
            return True
        label, count, protections = self.read(a, [(192,135,283,156),(199,112,278,139),(255,163,344,189)])
        if label == "自动收取":
            p.page = "history"
            if integer(count) is None:
                # Short counts surrounded by wide blank margins can grow
                # spurious suffixes in OCR. Never truncate a wider number.
                ink = cv2.cvtColor(a[116:137,195:282],cv2.COLOR_BGR2GRAY) < 125
                if ink[:, :29].any() or ink[:, 57:].any():
                    return True
                count = self.read(a,[(224,116,252,136)],.94)[0]
                if not re.fullmatch(r"\d{1,2}",count):
                    return True
            p.data["collected_total"] = integer(count)
            if m := re.search(r"暂缓\(?(\d+)\)?",protections):
                p.data["protected_count"] = int(m[1])
            lines = self.read(a,[(176,200+35*i,353,223+35*i) for i in range(6)],.75)
            p.data["collection_rows"] = [v for v in lines if "收取" in v and "件装备" in v]
        return True

    def _pets(self, a, p):
        title = self.one(a,(337,5,451,40))
        if title not in ("育蛋棚","宠物","图鉴"):
            return False
        p.page = title
        if self.one(a,(15,4,85,30)) == "育蛋棚":
            p.buttons["nursery"] = (52,17)
        if title != "育蛋棚":
            return True
        store = self.one(a,(571,571,728,605),.94)
        if store == "收入图鉴":
            pet = _pet_name(a,self.reader)
            quality, fresh = self.read(a,[(358,64,404,94),(404,65,498,94)],.75)
            p.page = "result"
            if (re.fullmatch(r"[\u4e00-\u9fff]{2,10}",pet) and
                    quality in ("普通","优秀","稀有","史诗","传奇","神话")):
                p.data.update(pet=pet, quality=quality)
                if "新" in fresh:
                    p.data["new"] = True
                p.buttons["register"] = (650,591)
            return True
        wait, refill = self.read(a,[(23,453,113,480),(563,454,663,479)])
        m = re.fullmatch(r"待孵化(\d{1,3})",wait)
        if not m:
            p.page = "transition"
            return True
        p.page = "nursery"
        p.data["waiting"] = int(m[1])
        nests, timers = [], []
        for i in range(3):
            x = i*256
            desc, timer, kind = self.read(a,[(x+69,399,x+206,432),(x+198,396,x+257,424),
                                               (x+23,395,x+110,425)],.80)
            if desc == "点击破壳" and _yellow(a[402:426,x+32:x+70]) > .70:
                nests.append("可破壳")
                p.buttons["hatch"+str(i)] = (x+142,416)
            elif desc == "空窝":
                nests.append("空窝")
            elif re.fullmatch(r"\d{1,2}:[0-5]\d", timer):
                minutes, seconds = map(int, timer.split(":"))
                timers.append(minutes*60+seconds)
                nests.append((kind if kind.endswith("蛋") else "孵化中")+timer)
            else:
                nests.append("待核")
        p.data.update(nests=nests, timers=timers, eggs=" · ".join(nests))
        if refill == "一键补窝" and "空窝" in nests and p.data["waiting"] and "待核" not in nests:
            p.buttons["refill"] = (610,466)
        return True

    def _heroes(self, a, p):
        title, tab, hero, level, gold = self.read(a,[(348,6,441,40),(281,51,440,83),
                                                     (262,96,381,130),(233,353,320,377),
                                                     (258,698,329,722)],.79)
        if title != "英雄":
            return False
        p.page = "other"
        names = {s.split("/")[0] for s in THRONE_SKILLS}
        if hero not in names:
            # The info glyph moves with the name. Exclude it without
            # clipping the last character of a four-character name.
            four, short = self.read(a,[(263,98,354,129),(261,100,332,126)],.91)
            hero = four if len(four)==4 and four in names else short
        lv = re.fullmatch(r"Lv\.?(\d+)/\d+",level,re.I)
        if "技能" not in tab or hero not in names or not lv:
            return True
        p.page = "skills"
        rows = []
        strip = a[59:77,38:195]
        # A newly unlocked skill changes the roster notice from gold to red.
        red = cv2.inRange(strip, (25,25,200), (90,90,255))
        if _yellow(strip) > .60 or cv2.countNonZero(red) > red.size*.60:
            # The first visible hero name can overlap the lower edge of this
            # banner. The upper strokes above that overlap still read the
            # complete prompt without admitting the name or the arrow.
            hint = cv2.cvtColor(a[60:72,96:148], cv2.COLOR_BGR2GRAY)
            (text, score), = self.reader._ocr([
                cv2.resize(hint, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            ])
            if score >= .86 and (above := re.fullmatch(r"上方([1-4])位", norm(text))):
                p.data["roster_above"] = int(above[1])
        elif _active_rows(a) and _active_numbers(a, self.reader):
            visible = self.read(a, [(91,62+i*79,194,93+i*79) for i in range(4)])
            if len(set(visible))==4 and set(visible)<=names:
                rows = visible
        p.data.update(hero=hero, hero_level=int(lv[1]), roster=rows)
        if integer(gold) is not None:
            p.data["gold"] = integer(gold)
        for i, value in enumerate(rows):
            if value in names and rows.count(value)==1:
                p.buttons["hero/"+value] = (109,84+i*79)
        single = _yellow(a[700:717,390:401]) > .5
        skills = {}
        for i in range(2):
            x = i*183
            name, rank, cost = self.read(a,[(x+257,499,x+382,526),(x+260,517,x+375,549),
                                             (x+317,641,x+358,667)],.84)
            key = hero+"/"+name
            rank = re.fullmatch(r"Lv\.?(\d+)(?:[·.・]?\d+阶)?", rank,re.I)
            if not rank:
                short = self.one(a,(x+289,522,x+350,546),.87)
                rank = re.fullmatch(r"Lv\.?(\d+)",short,re.I)
            if key not in THRONE_SKILLS or not rank:
                continue
            price = integer(cost)
            skills[key] = {"level":int(rank[1]),"price":price}
            if (single and price and hero in rows and int(rank[1]) < int(lv[1])
                    and _yellow(a[640:667,x+241:x+391]) < .45):
                p.buttons["skill/"+key] = (x+315,654)
        p.data["skills"] = skills
        p.data["heroes"] = [f"{hero} Lv.{lv[1]} · " + "、".join(
            f"{k.split('/')[1]} Lv.{s['level']}" for k,s in skills.items())]
        return True

    def _map(self, a, p):
        title, keys = self.read(a,[(287,22,526,59),(799,23,833,56)],.75)
        if not re.search(r"第\d+章",title):
            return False
        if integer(keys) is not None:
            p.data["keys"] = integer(keys)
        p.data["chapter_title"] = title
        return True
