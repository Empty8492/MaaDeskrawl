"""Read additions to a visible seven-row Deskrawl log in capture order."""
from __future__ import annotations

import re
import unicodedata

import cv2
import numpy as np

from . import logitems, runreader, vision


_BRACKETS = str.maketrans({"【":"[", "】":"]", "「":"[", "」":"]", "『":"[", "』":"]"})
_LINE = re.compile(r"获得\s*\[([^\[\]]+)\]\s*(?:[xX×]\s*([1-9]\d{0,6}))?")
_INSIDE = re.compile(r"(.+?)\s*[xX×]\s*([1-9]\d{0,6})")
_GRADES = {"白色":"普通", "蓝色":"优秀", "黄色":"稀有", "橙色":"传奇"}


def _parse(text):
    text = unicodedata.normalize("NFKC",text).translate(_BRACKETS).strip()
    match = _LINE.fullmatch(text)
    if match is None:
        return None
    name, trailing = match.groups()
    inside = _INSIDE.fullmatch(name)
    if inside:
        if trailing:
            return None
        name, trailing = inside.groups()
    if re.search(r"[xX×]\s*(?:[0-9?？]*)$",name) or not re.search(r"[\u3400-\u9fff]",name):
        return None
    if re.search(r"[?#<>|�]",name):
        return None
    name=re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])","",name.strip())
    return name, int(trailing or 1)


def _rows(frame):
    if not isinstance(frame,np.ndarray) or frame.dtype!=np.uint8 or frame.ndim!=3 or frame.shape[2]!=3:
        return None
    panel=runreader._log_panel(frame)
    if panel is not None:
        return runreader._log_rows(panel)
    # Only a larger observation can contain an offset panel. Native crops
    # must pass the two-rail and anchored-title checks above.
    if frame.shape[:2]==(233,304) or frame.shape[0]<233 or frame.shape[1]<304:
        return None
    score, center=vision.locate(frame,"logtitle")
    if score<.92 or center is None:
        return None
    left,top=center[0]-161,center[1]-24
    if min(left,top)<0:
        return None
    panel=frame[top:top+233,left:left+304]
    if panel.shape[:2]!=(233,304):
        return None
    if ((panel[225:232,12:277,0]>=108).mean(axis=1).max()<.82
            or (panel[16:39,25:100].max(2)<=65).mean()<.90):
        return None
    return runreader._log_rows(panel)


def visible(frame):
    return _rows(frame) is not None


def _same(a,b):
    if a.shape!=b.shape:
        return False
    delta=cv2.absdiff(a,b).max(axis=2)
    peak=delta.max()
    if peak<=3:
        return True
    if peak>28 or delta.mean()>2:
        return False
    # Scrolling can change antialiasing, with an isolated larger difference.
    # Keep clusters on the text foreground distinct, including stack digits.
    ink_a,ink_b=(np.abs(row.astype(np.int16)-runreader._ROW_BACKGROUND).max(axis=2)>=50 for row in (a,b))
    changed=((delta>20)&(ink_a|ink_b)).astype(np.uint8)
    local=cv2.boxFilter(changed,cv2.CV_16U,(5,5),normalize=False,borderType=cv2.BORDER_CONSTANT)
    return bool(local.max()<=1)


def _overlap(old,new):
    return next((n for n in range(min(len(old),len(new)),0,-1)
                 if all(_same(a,b) for a,b in zip(old[-n:],new[:n]))),0)


def _vertical_drift(a,b,*,mean_limit=2.6,check_icons=False):
    """Estimate the common subpixel scroll from the vertical text gradient."""
    if a.shape!=(18,297,3) or b.shape!=a.shape:
        return None
    source=a.astype(np.float32)
    delta=b.astype(np.float32)-source
    peaks=np.abs(delta).max(axis=2)
    if peaks.mean()>mean_limit:
        return None
    if peaks.max()>34:
        # Only a separately corroborated pickup may tolerate a single
        # antialiased edge. A stroke or a flat-region change is not drift.
        if not check_icons or peaks.max()>40 or np.count_nonzero(peaks>34)!=1:
            return None
        y,x=np.unravel_index(peaks.argmax(),peaks.shape)
        if not 0<y<a.shape[0]-1:
            return None
        gradient=source[y+1,x]-source[y-1,x]
        if np.abs(gradient).max()<80 or not np.all(gradient*delta[y,x]>0):
            return None
    # Antialiasing redistributes ink vertically. A changed stroke need not
    # be bright, but leaves a local difference even after vertical averaging.
    if np.abs(cv2.blur(delta,(1,5),borderType=cv2.BORDER_CONSTANT)).max()>10:
        return None
    gradient=source[2:]-source[:-2]
    energy=np.sum(gradient*gradient)
    if not energy:
        return None
    return float(np.sum(gradient*delta[1:-1])/energy)


def _scroll_overlap(old,new):
    if len(old)!=7 or len(new)!=7:
        return 0
    matches=[]
    for n in (3,4,5):
        offsets=[_vertical_drift(a,b) for a,b in zip(old[-n:],new[:n])]
        if any(v is None or not .02<=v<=.10 for v in offsets) or max(offsets)-min(offsets)>.012:
            continue
        distinct=[]
        for row in old[-n:]:
            if all(cv2.absdiff(row,other).max()>60 for other in distinct):
                distinct.append(row)
        if len(distinct)>=3:
            matches.append(n)
    return matches[0] if len(matches)==1 else 0


def _new_rows(old,new):
    if not old:
        return list(new)
    if not new:
        return None
    forward=_overlap(old,new)
    if forward==len(new):
        return []
    if len(old)<7 and forward==len(old) and len(new)>len(old):
        return list(new[forward:])
    if forward<2:
        forward=_scroll_overlap(old,new)
    # Two rows in order protect a screenful of old entries from being
    # mistaken for a new page. Ambiguous backward motion is left pending.
    if forward<2 or _overlap(new,old)>=forward:
        return None
    return list(new[forward:])


def _item_line(row,*,check_icons=False):
    line=logitems._item_line(row)
    if line is not None or row.shape!=(18,297,3):
        return line
    # This layout has a short coloured row between dark separators. Check
    # its unobstructed right edge and left prefix before masking the borders.
    delta=row.astype(np.int16)-runreader._ROW_BACKGROUND
    contrast=np.abs(delta).max(axis=2)
    background=contrast<=15
    # A single antialiased edge can be one level outside the fill tolerance.
    # Do not mask any glyphs or relax the right/bottom occlusion checks.
    prefix=contrast[1,9:71]
    if check_icons and np.count_nonzero(prefix==16)==1:
        background[1,9:71]=prefix<=16
    if not runreader._short_row_layout(delta,background):
        return None
    clean=np.empty_like(row)
    clean[:]=runreader._ROW_BACKGROUND
    clean[1:16]=row[1:16]
    return logitems._item_line(clean)


def _check_orange_name(row, image, reader, value):
    """Check a weak contrast-mask reading against the original colour planes."""
    from .market_catalog import catalog, EQUIPMENT
    name,count=value
    names=catalog("deskrawl").by_name
    if not names or name in names or len(name)<3 or row.shape!=(18,297,3):
        return value
    # Reuse the exact horizontal crop from _item_line, excluding its padding.
    planes=[row[:,:image.shape[1]-2,c] for c in (0,2)]
    votes=reader._ocr([np.pad(p,((4,4),(1,1)),constant_values=int(p[0,0])) for p in planes])
    if len(votes)!=2 or any(score<.95 for _,score in votes):
        return value
    a,b=(_parse(text) for text,_ in votes)
    if not a or a!=b or a[1]!=count:
        return value
    candidate=a[0]
    listings=names.get(candidate)
    if (listings and all(item.group in EQUIPMENT for item in listings)
            and len(name)==len(candidate) and sum(x!=y for x,y in zip(name,candidate))==1):
        return a
    return value


def _read_appended(rows, reader, result, audit, index, *, check_icons=False):
    lines=[]
    for ordinal,row in enumerate(rows):
        line=_item_line(row,check_icons=check_icons)
        if line is None:
            audit["unread_rows"]+=1
        else:
            lines.append((ordinal,*line))
    if not lines:
        return
    # Count a repeated item once per new row. Repeated observations of the
    # same window have already been removed before any OCR is performed.
    plain=reader._ocr([image for _,image,_ in lines])
    for (ordinal,image,color),(text,confidence) in zip(lines,plain):
        value=_parse(text) if confidence>=.86 else None
        if value and color=="橙色" and confidence<.90:
            value=_check_orange_name(rows[ordinal],image,reader,value)
        if value is None and not (confidence>=.86 and text.strip().startswith("出售")):
            extra=[cv2.resize(image,None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC),255-image]
            alternatives=reader._ocr(extra)
            readings=[_parse(word) for word,score in alternatives if score>=.90 and _parse(word)]
            if readings and len(set(readings))==1:
                value=readings[0]
            elif text.strip().startswith("获得") or any(word.strip().startswith("获得") for word,_ in alternatives) or confidence<.75:
                audit["unread_rows"]+=1
        if value:
            name,count=value
            result.append(dict(name=name,count=count,color=color,quality=_GRADES.get(color,"品质待核"),
                               quality_source="日志文字颜色",quality_verified=False,source="游戏日志",
                               frame=index,row=ordinal))


def pickup_tail(frames,reader):
    """Candidate five-line pickup only. Requires independent slot and toast proof."""
    if len(frames)<3:
        return []
    old,new=(_rows(f) for f in frames[:2])
    if not old or not new or len(old)!=7 or len(new)!=7 or _overlap(new,old)>=2:
        return []
    # Five simultaneous gains retain just two anchors. Only accept distinct,
    # long lines moving in the same direction, followed by a stable panel.
    if cv2.absdiff(old[-2],old[-1]).max()<=60:
        return []
    offsets=[]
    for a,b in zip(old[-2:],new[:2]):
        ink=np.abs(a[2:15].astype(np.int16)-runreader._ROW_BACKGROUND).max(axis=2)>=50
        v=_vertical_drift(a,b,mean_limit=3,check_icons=True)
        if ink.any(axis=0).sum()<150 or v is None or not .02<=v<=.10:
            return []
        offsets.append(v)
    if abs(offsets[0]-offsets[1])>.012:
        return []
    if any(_overlap(new,_rows(f) or ())!=7 for f in frames[2:]):
        return []
    items=[]
    _read_appended(new[2:],reader,items,dict(unread_rows=0),1,check_icons=True)
    return items if len(items)==5 else []


def read_batch(frames,reader,report=None):
    """Return one dict per newly visible gain. Supply an old baseline first.

    report is optional and exposes discontinuities and unreadable rows. When
    the baseline is unavailable or an entire screen was skipped, an old row is
    never silently assigned to this batch.
    """
    result=[]
    audit=dict(baseline=False,visible_frames=0,hidden_frames=0,gaps=0,unread_rows=0,
               ambiguous=0,appended_rows=0,complete=False)
    previous=None
    for index,frame in enumerate(frames):
        rows=_rows(frame)
        if rows is None:
            audit["hidden_frames"]+=1
            continue
        audit["visible_frames"]+=1
        if previous is None:
            previous=rows
            audit["baseline"]=index==0
            continue
        appended=_new_rows(previous,rows)
        if appended is None:
            audit["gaps"]+=1
            continue
        if not appended:
            # If seven identical lines fill the screen, identical later pixels
            # cannot prove how many more identical items arrived.
            if len(previous)==len(rows)==7 and all(_same(rows[0],r) for r in rows[1:]):
                audit["ambiguous"]+=1
            continue
        if appended:
            overlap=len(rows)-len(appended)
            if (len(previous)==len(rows)==7 and any(
                    all(_same(a,b) for a,b in zip(previous[-k:],rows[:k]))
                    for k in range(2,overlap))):
                audit["ambiguous"]+=1
            audit["appended_rows"]+=len(appended)
            _read_appended(appended,reader,result,audit,index)
        previous=rows
    audit["complete"]=bool(audit["baseline"] and audit["visible_frames"]>=2 and
                           not audit["gaps"] and not audit["unread_rows"] and not audit["ambiguous"])
    if report is not None: report.update(audit)
    return result
