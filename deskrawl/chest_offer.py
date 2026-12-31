"""Additional item-card reads for verified warehouse chest drops in the generic bag or shop."""
from __future__ import annotations

import re
from collections import Counter

import cv2
import numpy as np

from . import itemcheck
from .desk_harvest import known_type
from .lootreader import _tooltip_heading
from .stash_policy import _compact, _footers, _header_rows
from .vision import SHAPE, template


def _read(reader, images):
    scaled=[cv2.resize(im.max(2) if im.ndim==3 else im,None,fx=2,fy=2,
                       interpolation=cv2.INTER_CUBIC) for im in images]
    return [(_compact(text),score) for text,score in reader._ocr(scaled)]


def _agree(votes, minimum, needed=2):
    matching=Counter(text for text,score in votes if score>=minimum and text)
    return next(iter(matching)) if len(matching)==1 and max(matching.values())>=needed else None


def _bright_text(image):
    ink=(image.max(2)>135)&((np.ptp(image.astype(np.int16),axis=2)>70)|(image.min(2)>140))
    yy,xx=np.nonzero(ink)
    return image[min(yy):max(yy)+1,min(xx):max(xx)+1].max(2) if len(yy) else None


def _isolated_grade(frame,l,t,r,reader):
    # Read every stroke on the full-width grade line. A short crop of the
    # suffix alone could miss an ancient/companion prefix.
    ink=_bright_text(frame[t+59:t+82,l+81:r-16])
    if ink is None or not 9<=ink.shape[0]<=22:
        return None
    padded=cv2.copyMakeBorder(ink,7,7,22,22,cv2.BORDER_CONSTANT,value=0)
    near=cv2.copyMakeBorder(ink,2,2,5,5,cv2.BORDER_CONSTANT,value=0)
    binary=(padded>154).astype(np.uint8)*255
    images=[cv2.resize(binary,None,fx=1.6,fy=2,interpolation=cv2.INTER_CUBIC),
            255-cv2.resize(near,None,fx=2,fy=2.5,interpolation=cv2.INTER_CUBIC),
            cv2.resize(padded,None,fx=1.6,fy=2,interpolation=cv2.INTER_CUBIC)]
    return _agree([(_compact(text),confidence) for text,confidence in reader._ocr(images)],.95)


def _title(frame,l,t,r,reader):
    middle=(l+r)//2
    header=frame[t+10:t+49,l+6:r-7].astype(np.int16)
    ink=(header.max(2)>145)&((np.ptp(header,axis=2)>50)|(header.min(2)>150))
    columns=np.flatnonzero(np.count_nonzero(ink,axis=0)>3)
    if not len(columns) or columns[0]+6<58 or columns[-1]+6>=305:
        return None
    wide=frame[t+4:t+48,l+58:l+305].max(2)
    interior=frame[t+4:t+48,middle-97:middle+102].max(2)
    alternate=frame[t+8:t+49,l+58:r-55].max(2)
    separated=cv2.erode(frame[t+8:t+49,l+58:l+307].max(2),np.ones((2,2),np.uint8))
    votes=_read(reader,[255-wide,wide,(interior>105).astype(np.uint8)*255,255-alternate,
                        frame[t+10:t+47,l+42:r-42],255-interior,separated])
    early=_agree(votes,.92)
    if not early or not any(text==early and confidence>=.92 for text,confidence in votes[:1]+votes[2:4]+votes[5:]):
        # Separating strokes at native resolution gives a second reading
        # of small glyphs such as 肩. Keep the complete original spelling.
        native=frame[t+6:t+49,l+58:l+305].max(2)
        kernel=np.ones((2,2),np.uint8)
        alt=cv2.erode(cv2.resize(native,None,fx=1.75,fy=2,interpolation=cv2.INTER_CUBIC),kernel)
        ink=_bright_text(frame[t+13:t+48,l+68:r-52])
        images=[255-cv2.erode(native,kernel),alt]
        if ink is not None:
            padded=cv2.copyMakeBorder(ink,7,7,22,22,cv2.BORDER_CONSTANT,value=0)
            images.append(255-cv2.resize(padded,None,fx=2,fy=2.5,interpolation=cv2.INTER_CUBIC))
        votes.extend((_compact(text),confidence) for text,confidence in reader._ocr(images))
    # Tiny shoulder glyphs can resemble other characters. Require two exact
    # readings of the same known equipment name, including an alternate encoding.
    plausible=[(text,score) for text,score in votes if score>=.90
               and re.fullmatch(r'[\u3400-\u9fff·]{2,18}',text) and known_type(text)=="装备"]
    options={text for text,_ in plausible}
    if len(options)!=1 or len(plausible)<2:
        return None
    name=options.pop()
    if any(text!=name and score>=.90 and ("+" in text or
           any(mark in text for mark in itemcheck.PROTECTED)) for text,score in votes):
        return None
    return name if any(text==name and score>=.92 for text,score in votes[:1]+votes[2:4]+votes[5:]) else None


def _ordinary_prefix(frame,l,t,grade):
    prefix=frame[t+62:t+78,l+91:l+122].astype(np.int16)
    blue,green,red=cv2.split(prefix)
    colours={
        '普通':(blue>132)&(green>132)&(red>132)&(abs(blue-red)<30),
        '优秀':(blue>130)&(blue>green+42)&(blue>red+70),
        '稀有':(green>150)&(red>150)&(blue<90)&(abs(red-green)<25),
        '传奇':(red>144)&(green>55)&(red>green+58)&(blue<75),
    }
    colours["传说"]=colours["传奇"]
    ancient=(red>130)&(green>97)&(red-green>15)&(red-green<72)&(blue<70)
    special=(blue>138)&(blue>green+18)&(red>green+18)
    return np.count_nonzero(colours[grade])>42 and np.count_nonzero(ancient|special)<=32


def _price(frame,l,b,reader):
    coin=template("freezero")[:,:13]
    zone=frame[b-84:b-51,l+2:l+35]
    score=cv2.minMaxLoc(cv2.matchTemplate(zone,coin,cv2.TM_CCOEFF_NORMED))[1]
    if score<.77:
        return None
    band=frame[b-79:b-52,l+22:l+171].astype(np.int16)
    white=(band.min(2)>117)&(np.ptp(band,axis=2)<45)
    yy,xx=np.nonzero(white)
    if not len(yy) or not 3<=min(xx)<=17 or max(xx)>65 or not 8<=max(yy)-min(yy)<=15:
        return None
    exact=frame[b-79+min(yy)-3:b-79+max(yy)+4,l+22+min(xx)-4:l+22+max(xx)+5]
    votes=_read(reader,[exact,frame[b-78:b-55,l+24:l+100],frame[b-78:b-53,l+21:l+145],
                         frame[b-78:b-55,l+24:l+max(73,28+max(xx))]])
    digits=[(name,conf) for name,conf in votes if re.fullmatch(r"[1-9][0-9]{0,6}",name)]
    if not digits or digits[0]!=votes[0] or digits[0][1]<.94:
        return None
    return _agree(digits,.90)


def _equipment(frame,l,t,r,reader):
    votes=_read(reader,[frame[t+57:t+83,l+90:r-80],frame[t+54:t+86,l+86:r-15],
                        frame[t+56:t+81,l+86:r-38],frame[t+57:t+82,l+84:l+184],
                        frame[t+55:t+82,l+86:l+188]])
    # Some crops catch the horizontal divider after a short grade line.
    # Require two complete, exact readings before ignoring a trailing rail.
    clean=[(text,score) for text,score in votes if not text.endswith("—")]
    kind=_agree(clean,.91)
    whole=any(text==kind and score>=.91 for text,score in votes[:3])
    if not whole:
        isolated=_isolated_grade(frame,l,t,r,reader)
        exact={text for text,confidence in votes if confidence>=.91 and text==isolated}
        conflicting=any(text!=isolated and confidence>=.91 and text[:2] in itemcheck.GRADE
                        and text[2:] in itemcheck.PARTS for text,confidence in votes)
        if not isolated or not exact or conflicting:
            return None
        kind,whole=isolated,True
    if any(text.endswith("—") and text.rstrip("—")!=kind for text,score in votes if score>=.91):
        return None
    if (not kind or kind[:2] not in itemcheck.GRADE or kind[2:] not in itemcheck.PARTS
            or not whole
            or any(any(mark in text for mark in itemcheck.PROTECTED) for text,_ in votes)):
        return None
    if not _ordinary_prefix(frame,l,t,kind[:2]):
        return None
    name=_title(frame,l,t,r,reader)
    return (name,kind) if name else None


def inspect(frame,slot,reader):
    """Return a saleable ordinary character item only when the complete card agrees."""
    if (not isinstance(frame,np.ndarray) or frame.shape!=(*SHAPE,3) or type(slot) is not int
            or not 0<=slot<60):
        return None
    x,y=itemcheck.point(slot)
    bounds=_tooltip_heading(frame,(x,y),1,bounds_only=True)
    if not bounds:
        return None
    l,t,r,b=bounds
    if not (325<=r-l<=373 and abs((l+r)//2-x)<=5 and 26<=y-b<=40
            and any(abs(a-l)<=3 and abs(c-r)<=3 and abs(d-b)<=1 for a,c,d in _footers(frame,x,y))):
        return None
    # The shop panel can contribute a trim line just ABOVE the tooltip. Use
    # the closest true card rail with the complete item name and grade.
    starts={t,*(int(h) for h in _header_rows(frame,l,r,b) if 0<=h-t<=24)}
    candidates={header for start in starts if (header:=_equipment(frame,l,start,r,reader))}
    if len(candidates)!=1:
        return None
    name,kind=candidates.pop()
    votes=_read(reader,[frame[b-52:b-26,l+28:l+129],frame[b-51:b-27,l+31:l+106],
                        frame[b-50:b-27,l+30:l+115],
                        frame[b-27:b-3,l+29:l+153],frame[b-27:b-4,l+29:l+152]])
    action=_agree(votes[:3],.92)
    lock=_agree(votes[3:],.94)
    price=_price(frame,l,b,reader)
    if action not in ("装备","出售") or lock!="标记为锁定" or not price:
        return None
    result=itemcheck.decide(name,kind,action,lock,price,warehouse_drop=True)
    return result if result.decision=="可出售" else None
