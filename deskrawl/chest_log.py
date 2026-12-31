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
    # A cropped observation or translated panel retains the native title scale.
    if frame.shape[0]<233 or frame.shape[1]<304:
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
    return a.shape==b.shape and bool(np.max(cv2.absdiff(a,b))<=3)


def _overlap(old,new):
    return next((n for n in range(min(len(old),len(new)),0,-1)
                 if all(_same(a,b) for a,b in zip(old[-n:],new[:n]))),0)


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
    # Two rows in order protect a screenful of old entries from being
    # mistaken for a new page. Ambiguous backward motion is left pending.
    if forward<2 or _overlap(new,old)>=forward:
        return None
    return list(new[forward:])


def _read_appended(rows, reader, result, audit, index):
    lines=[]
    for ordinal,row in enumerate(rows):
        line=logitems._item_line(row)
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
