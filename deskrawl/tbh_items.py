"""Verify newly occupied TBH slots from their own hover cards."""
import cv2
import numpy as np
from . import tbh_vision as V


def _corner(frame,name,region):
    x,y,r,b=region
    x,y,r,b=max(0,x),max(0,y),min(frame.shape[1],r),min(frame.shape[0],b)
    tpl=V.template(name)
    h,w=tpl.shape[:2]
    if r-x<w or b-y<h:return None
    mask=(tpl.max(2)>18).astype(np.uint8)
    match=cv2.matchTemplate(frame[y:b,x:r],tpl,cv2.TM_SQDIFF,mask=cv2.merge([mask]*3))
    value,_,(u,v),_=cv2.minMaxLoc(match)
    if value/(3*mask.sum())<95:return (x+u+w//2,y+v+h//2)
    # Subpixel-shifted rails preserve shape, even when the squared
    # colour error to the integer-phase corner is high.
    return V.locate(frame,name,(x,y,r,b),minimum=.92)


def _icon_score(target,icon):
    values=[]
    for k in range(31,37):
        ref=cv2.resize(icon,(k,k))
        # The red corrosion mark masks the bottom-right quarter in the bag
        # and is absent from the hover card. Compare the unaffected artwork.
        mask=np.full((k,k,3),255,np.uint8)
        mask[k//2:,k//2:]=0
        mask[:k//3,k*2//3:]=0
        result=cv2.matchTemplate(target,ref,cv2.TM_SQDIFF,mask=mask)
        cost,_,_,_=cv2.minMaxLoc(result)
        values.append(cost/np.count_nonzero(mask))
    return min(values)


def _matches_overlay_art(target,icon):
    # Match the actual pixel art under the slot flags. The inventory and
    # the tooltip rasterize at slightly different phases for some columns.
    area=np.ones(icon.shape[:2],bool)
    area[16:,14:]=False
    area[:6,27:]=False
    area[:2]=area[-2:]=area[:,:2]=area[:,-2:]=False
    mask=np.repeat(area[:,:,None],3,axis=2).astype(np.uint8)
    match=cv2.matchTemplate(target,icon,cv2.TM_SQDIFF,mask=mask)
    _,_,(x,y),_=cv2.minMaxLoc(match)
    delta=cv2.absdiff(target[y:y+33,x:x+33],icon).max(2)
    if float((delta[area]<=10).mean())>=.70:return True
    # Socket indicators obscure the lower left of high-grade items.
    # Cross-check the upper/right artwork at its own subpixel alignment.
    area=np.ones((33,33),bool)
    area[12:,:15]=False
    area[:2]=area[-2:]=area[:,:2]=area[:,-2:]=False
    mask=np.repeat(area[:,:,None],3,axis=2).astype(np.uint8)
    ref=cv2.GaussianBlur(icon,(5,5),1.25)
    blurred=cv2.GaussianBlur(target,(5,5),1.25)
    mse,_,(x,y),_=cv2.minMaxLoc(cv2.matchTemplate(blurred,ref,cv2.TM_SQDIFF,mask=mask))
    if mse/mask.sum()>900:return False
    a=ref[area].astype(float)
    b=blurred[y:y+33,x:x+33][area].astype(float)
    a-=a.mean(0);b-=b.mean(0)
    norm=np.sqrt((a*a).sum()*(b*b).sum())
    exact=cv2.absdiff(icon,target[y:y+33,x:x+33]).max(2)
    return bool(norm>0 and (a*b).sum()/norm>.86 and (exact[area]<=10).mean()>.70)


def card_bounds(frame,xy,icon):
    x,y=xy
    h,w=frame.shape[:2]
    for side in ('left','right'):
        # The same rails surround black and illuminated title strips.
        if side=='left':
            right=_corner(frame,'tip-right',(x-82,0,x+20,h))
            if not right:continue
            left=_corner(frame,'tip-left',(right[0]-360,right[1]-20,right[0]-140,right[1]+21))
        else:
            left=_corner(frame,'tip-left',(x-20,0,x+82,h))
            if not left:continue
            right=_corner(frame,'tip-right',(left[0]+140,left[1]-20,left[0]+360,left[1]+21))
        if not left or not right or abs(left[1]-right[1])>2:continue
        ly=left[1]
        target=frame[ly+29:ly+91,left[0]-6:left[0]+52]
        if target.shape[:2]!=(62,58) or icon.std()<12:continue
        scores=[cv2.minMaxLoc(cv2.matchTemplate(target,cv2.resize(icon,(k,k)),cv2.TM_CCOEFF_NORMED))[1]
                for k in (31,32,33,34,35,36)]
        if max(scores)<.69 and _icon_score(target,icon)>560 and not _matches_overlay_art(target,icon):continue
        return left[0],right[0],ly
    return None


def tooltip_name(frame,xy,icon,reader):
    from .tbh_harvest import read_card
    result=read_card(frame,xy,icon,reader)
    return result[0]['name'] if result else None
