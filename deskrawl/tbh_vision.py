"""Localized recognition for the Chinese TBH window. Coordinates are relative to panel artwork."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
import unicodedata

import cv2
import numpy as np

ASSETS = Path(__file__).resolve().parents[1] / 'assets' / 'tbh'


@lru_cache(maxsize=100)
def template(name):
    file = ASSETS / (name + '.png')
    if not file.is_file():
        # Earlier local samples of the same Chinese game UI are available
        # from the reference projects included with this installation.
        names={'portal-title':'general/anchor_map','torment-selected':'difficulty/anchor_difficulty_torment',
               'torment-option':'difficulty/tab_difficulty_torment','chapter-three-selected':'chapters/chapter_3_selected',
               'chapter-three':'chapters/chapter_3','route-39':'levels/level_3_9',
               'route-dot':'general/level_dot_white','route-dot-active':'general/level_dot_green'}
        root=ASSETS.parents[1]/'references'/'TBH'
        if name in names:
            file=root/'MAA-Task-Bar-Hero'/'templates'/(names[name]+'.png')
        elif name in ('cube-title','cube-corrosion-option'):
            file=root/'TaskbarHero-Harvest'/'harvest'/'assets'/(
                  'panel-cube.bmp' if name=='cube-title' else 'cube-menu-corrode.bmp')
    if file.is_file():
        return cv2.imdecode(np.fromfile(file, dtype=np.uint8), cv2.IMREAD_COLOR)
    if name=='cube-corrosion-option':
        # The native recipe and its menu entry use the same two glyphs.
        mode=template('cube-corrosion-mode')
        if mode is not None and mode.shape[:2]==(30,125):
            return mode[4:25,66:104].copy()
    return None


def bank_toolbar_glyph(im,point):
    crop=template('bankbutton')
    h,w=crop.shape[:2];x,y=point
    roi=im[y-h//2+h//2:y-h//2+h,x-w//2:x-w//2+w]
    ref=crop[h//2:]
    return roi.shape==ref.shape and cv2.matchTemplate(roi,ref,cv2.TM_CCOEFF_NORMED)[0,0]>=.94



def battle(frame):
    h,w=frame.shape[:2]
    return (locate(frame,'panels-expand',(0,h-230,w,h),.97) is not None
            or locate(frame,'panels-collapse',(0,h-230,w,h),.97) is not None
            or locate(frame,'hudplus',(0,h-230,w,h)) is not None
            or locate(frame,'hudbutton',(0,h-190,w,h)) is not None)


def locate(frame, name, region=None, minimum=.93):
    ref = template(name)
    if ref is None:
        return None
    height, width = frame.shape[:2]
    l, t, r, b = region or (0, 0, width, height)
    l,t,r,b = max(l,0),max(t,0),min(r,width),min(b,height)
    h,w = ref.shape[:2]
    area = frame[t:b,l:r,:3]
    scales=(1.,) if (ASSETS/(name+'.png')).is_file() else (1.,1.25,1.5,.8)
    best=None
    for scale in scales:
        rw,rh=round(w*scale),round(h*scale)
        if rw>r-l or rh>b-t or rw<2 or rh<2:continue
        sample=ref if scale==1. else cv2.resize(ref,(rw,rh),interpolation=cv2.INTER_NEAREST)
        scores=cv2.matchTemplate(area,sample,cv2.TM_CCOEFF_NORMED)
        _,score,_,(x,y)=cv2.minMaxLoc(scores)
        if score>=minimum and (best is None or score>best[0]):
            best=(score,l+x+rw//2,t+y+rh//2)
    if best:return best[1:]
    alternate={'cube':('cube-hover',3,-9),'portal-button':('portal-button-hover',3,-8),
               'cube-auto-fill':('cube-auto-fill-hover',0,0),'cube-convert':('cube-convert-hover',0,0),
               'plague-tab':('plague-tab-idle',0,0),'plague-level-label':('plague-level-idle',0,0)}.get(name)
    if alternate:
        hover,dx,dy=alternate
        found=locate(frame,hover,(l-5,t-12,r+5,b+12),minimum)
        return offset(found,(dx,dy)) if found else None
    return None


def near(frame,name,point,tolerance=4,minimum=.93):
    ref=template(name)
    if ref is None:
        return False
    h,w=ref.shape[:2]
    x,y=point
    pad=1 if (ASSETS/(name+'.png')).is_file() else 1.55
    bx,by=round(w*pad/2),round(h*pad/2)
    candidate=locate(frame,name,(x-bx-tolerance,y-by-tolerance,
                                x+bx+tolerance+1,y+by+tolerance+1),minimum)
    return candidate is not None and max(abs(candidate[0]-x),abs(candidate[1]-y))<=tolerance


def offset(p,xy):
    return p[0]+xy[0],p[1]+xy[1]


def origin(frame, name, base):
    p=locate(frame,name)
    return None if p is None else (p[0]-base[0],p[1]-base[1])


def hero(frame):
    o=origin(frame,'hero',(606,331))
    return o if o is not None and near(frame,'bagtab',offset(o,(486,741))) else None


def bank(frame):
    o=origin(frame,'bank',(202,331))
    if o is None:return None
    point=offset(o,(256,812))
    if near(frame,'deposit',point) or near(frame,'deposit-right-hover',point):return o
    return None


def grid(frame,x,y,rows,cols=7):
    cells=[]
    for row in range(rows):
        for col in range(cols):
            left,top=x+50*col,y+50*row
            roi=frame[top+9:top+34,left+9:left+35,:3]
            if roi.shape!=(25,26,3):
                return None
            value=roi.max(2)
            # Real empty tiles have dark embossed patterns below 49. A partly
            # occluded cell whose contents cannot be read invalidates the scan.
            if (value<57).mean()>.993:
                cells.append(False)
            elif np.count_nonzero(value>=68)>23:
                cells.append(True)
            else:
                return None
    return tuple(cells)


def bank_cells(frame,o):
    return grid(frame,*offset(o,(31,425)),7)


def clean_text(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC',s)).replace('·','')


@dataclass(frozen=True)
class Word:
    text: str
    x: int
    y: int
    score: float
    left: int = 0
    right: int = 0
    height: int = 0


class PanelText:
    def __init__(self):
        self.engine=None

    def words(self,frame,region=None):
        if self.engine is None:
            from rapidocr_onnxruntime import RapidOCR
            self.engine=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1)
        h,w=frame.shape[:2]
        x,y,r,b=region or (0,0,w,h)
        crop=frame[max(0,y):min(h,b),max(0,x):min(w,r)]
        if not crop.size:return []
        lines,_=self.engine(crop,use_cls=False)
        return [Word(clean_text(s),x+round(np.mean(np.array(p)[:,0])),
                     y+round(np.mean(np.array(p)[:,1])),float(c),
                     x+round(min(q[0] for q in p)),x+round(max(q[0] for q in p)),
                     round(max(q[1] for q in p)-min(q[1] for q in p))) for p,s,c in lines or [] if float(c)>=.84]

    @staticmethod
    def exactly(words,*labels):
        matches=[w for w in words if w.text in labels]
        return matches[0] if len(matches)==1 else None


def resource(words):
    """Only accept a labelled numerical pollution balance, separate from cost."""
    for w in words:
        m=re.fullmatch(r'(?:当前|持有|剩余)?污染度[:：]?([0-9,]+)(?:/[0-9,]+)?',w.text)
        if m:return int(m[1].replace(',',''))
    return None
