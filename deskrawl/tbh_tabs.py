"""Read the numbers of the visible unlocked warehouse pages, including scrolled tabs."""
import cv2
import numpy as np
from . import tbh_vision as V
from .device import Blocked


def tabs(frame,o,reader=None):
    result=[]
    for k in range(8):
        x,y=V.offset(o,(45+45*k,366))
        # Hover highlights an inactive tab starting at y+7. Only the selected
        # tab is raised (y+2) and extends below the separator at y+34.
        border=frame[y:y+38,x-20:x+20]
        if border.shape!=(38,40,3):continue
        b,g,r=cv2.split(border)
        gold=(r>176)&(g>85)&(g<200)&(b<87)
        active=np.count_nonzero(gold[:6])>=35 and np.count_nonzero(gold[34:38])>=35
        tile=frame[y+10:y+29,x-18:x+19]
        if tile.shape!=(19,37,3):continue
        b,g,r=cv2.split(tile.astype(np.int16))
        if np.count_nonzero((r>40)&(r>g*1.28)&(g>b+4))<140:continue
        t=y+(11 if active else 17)
        glyph=frame[t:t+17,x-13:x+15,0]
        bits=(glyph>max(55,int(glyph.max()*.5))).astype(np.uint8)*255
        ys,xs=np.where(bits)
        if len(ys)<8:continue
        digit=bits[min(ys):max(ys)+1,min(xs):max(xs)+1]
        matches=[]
        for n in range(1,8):
            ref=V.template('bank-num-'+str(n))[:,:,0]
            if abs(digit.shape[1]-ref.shape[1])>1:continue
            normal=cv2.resize(digit,(ref.shape[1],ref.shape[0]),interpolation=cv2.INTER_NEAREST)
            matches.append((np.mean(normal!=ref),n))
        matches.sort()
        if matches and matches[0][0]<.18 and (len(matches)==1 or matches[1][0]>matches[0][0]+.035):
            number=matches[0][1]
        elif reader:
            padded=cv2.copyMakeBorder(digit,3,3,3,3,cv2.BORDER_CONSTANT,value=0)
            reads=reader._ocr([cv2.resize(padded,None,fx=j,fy=j) for j in (2,3)])
            value=reads[0][0]
            if not(value.isdecimal() and reads[1][0]==value and min(q[1] for q in reads)>.92):
                raise Blocked('仓库可见页码未识别')
            number=int(value)
        else:continue
        if 1<=number<=128:result.append((number,(x,y+24),bool(active)))
    if len({n for n,_,_ in result})!=len(result):raise Blocked('仓页号码重叠，等待列表稳定')
    return result


def material_tab_selected(frame,o):
    """The green tab sits above the specialist categories, outside numbered storage."""
    x,y=V.offset(o,(45,366))
    if x<20 or y<0:
        return False
    for dy,minimum in ((0,120),(34,175)):
        stripe=frame[y+dy:y+dy+6,x-20:x+20]
        if stripe.shape!=(6,40,3):
            return False
        b,g,r=cv2.split(stripe.astype(np.int16))
        if np.count_nonzero((g>100)&(g>=r+20)&(g>=b+3))<minimum:
            return False
    return True


def page_id(f,o,reader=None):
    selected=[n for n,_,active in tabs(f,o,reader) if active]
    return selected[0] if len(selected)==1 else None
