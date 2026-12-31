"""Visual checks for the 1920x1068, native UI scale Chinese client."""
from functools import lru_cache
from pathlib import Path
import re
from dataclasses import dataclass
import cv2
import numpy as np

BASE=Path(__file__).resolve().parents[1]/'assets'/'ui'
SHAPE=(1068,1920)

@lru_cache(100)
def template(name):
    return cv2.imdecode(np.fromfile(BASE/(name+'.png'), np.uint8), cv2.IMREAD_COLOR)

def locate(frame, name, zone=None):
    ref=template(name)
    x,y,r,b=zone or (0,0,frame.shape[1],frame.shape[0])
    region=frame[max(0,y):b,max(0,x):r]
    if region.shape[0]<ref.shape[0] or region.shape[1]<ref.shape[1]:
        return -1,None
    _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(region,ref,cv2.TM_CCOEFF_NORMED))
    return score,(max(0,x)+u+ref.shape[1]//2,max(0,y)+v+ref.shape[0]//2)

def near(frame,name,x,y,tol=4,threshold=.88):
    h,w=template(name).shape[:2]
    return locate(frame,name,(x-tol,y-tol,x+w+tol,y+h+tol))[0]>=threshold

def valid(frame):
    if frame.shape[:2]!=SHAPE:
        return False
    if near(frame,'hud',1632,1012,5,.69):
        return True
    # 1.3 inserted a shield before the map. Require both the shield and
    # the remaining original controls at their new offset.
    # The lava can flash through transparent gaps between buttons.
    # Compare only the opaque interiors at opposite ends of the bar.
    shield=template('hud-shield')[4:27,4:-4]
    helm=template('hud')[5:43,8:34]
    return bool(cv2.matchTemplate(frame[1022:1050,1826:1856],shield,
                                  cv2.TM_CCOEFF_NORMED).max()>=.97 and
                cv2.matchTemplate(frame[1013:1057,1633:1670],helm,
                                  cv2.TM_CCOEFF_NORMED).max()>=.80)

def role(frame):
    return near(frame,'role',671,341,4,.87) and near(frame,'bagfoot',812,1028,5,.74)

def combat_log(frame):
    return near(frame,'logtitle',252,430,4,.90) and near(frame,'combat',254,660,5,.86)

def repeat(frame):
    if not combat_log(frame):
        return False
    if near(frame,'repeat',201,896,5,.88):
        return True
    # The dropdown border alone looks identical for every repeat mode.
    # At fractional menu scales verify its text and arrow independently.
    ref=template('repeat')
    crop=frame[896:918,201:320]
    if crop.shape!=ref.shape:
        return False
    a,b=(cv2.GaussianBlur(t,(5,5),.9) for t in (ref,crop))
    return all(cv2.matchTemplate(a[3:19,l:r],b[3:19,l:r],cv2.TM_CCOEFF_NORMED)[0,0]>=minimum
               for l,r,minimum in ((4,51,.95),(94,111,.93)))

def counter(frame,reader):
    region=cv2.cvtColor(frame[1035:1055,901:945],cv2.COLOR_BGR2GRAY)
    text,score=reader._ocr([cv2.resize(region,(132,60),interpolation=cv2.INTER_CUBIC)])[0]
    m=re.fullmatch(r"(\d{1,2})/60",text.replace(" ",""))
    return int(m[1]) if m and score>=.92 and int(m[1])<=60 else None

def lava(frame):
    if not valid(frame):
        return False
    # Several distinct sections of the terrain. Red and orange soil, not the HUD.
    b,g,r=cv2.split(frame[872:1008:4,979:1888:4])
    return bool(((r>47)&(r>g*1.55)&(g>=b*.72)).mean()>.265)

def overlay(frame):
    """Suppress actions on modal panels, including unrecognized ones."""
    return bool((frame[350:728:4,977:1320:4,2]>18).mean()>.13)

@dataclass
class Grid:
    cells: tuple
    left: int
    top: int
    cols: int
    step: float

    @property
    def count(self):
        return None if -1 in self.cells else sum(self.cells)

    @property
    def occupied(self):
        return [i for i,k in enumerate(self.cells) if k==1]

    def point(self,i):
        return (round(self.left+(i%self.cols)*self.step), round(self.top+(i//self.cols)*self.step))

def scan_grid(frame, left, top, rows=6, cols=10, step=46.5):
    cells=[]
    for i in range(rows*cols):
        x=round(left+(i%cols)*step)
        y=round(top+(i//cols)*step)
        roi=frame[y-16:y+16,x-16:x+16]
        spread=float(roi.std())
        # Hover highlights an empty slot uniformly. Transient damage floats only
        # affect a fraction of a cell. Verify again on a later frame before leaving.
        v=roi.max(axis=2)
        bg=float((v<33).mean())
        if bg>.58 or (spread<4 and v.mean()<61):
            cells.append(0)
        elif spread>9 and bg<.45 and np.count_nonzero(v>55)>180:
            cells.append(1)
        else:
            cells.append(-1)
    return Grid(tuple(cells),left,top,cols,step)

def bag(frame):
    if not role(frame) or overlay(frame): return None
    return scan_grid(frame,499,767)

def new_slots(before,after):
    if before is None or after is None or before.count is None or after.count is None:
        return []
    if after.count<=before.count: return []
    # Never interpret a reorder of existing items as a batch of new drops.
    added=[i for i in after.occupied if before.cells[i]==0]
    return added if len(added)==after.count-before.count else []
