"""Classify the hovered item itself, never the neighbouring comparison card."""
from __future__ import annotations
from dataclasses import dataclass,asdict
import re

import cv2
import numpy as np

from . import vision as vis
from .lootreader import _tooltip_heading

CHESTS={'普通宝箱','银色宝箱','黄金宝箱','金色宝箱'}
GRADE={'普通','优秀','稀有','传奇','传说'}
PARTS={'武器','副手','头盔','头部','胸甲','护甲','衣服','护肩','肩甲','腰带','裤子',
       '护腿','腿甲','手套','护手','鞋子','靴子','战靴','靴','鞋','项链','戒指','护符',
       '主手','远程武器','弓','头饰','盾牌','法器','护腕','胸部','肩膀','足部','腿部'}
PROTECTED=('远古','黑雾','神圣','符文','套装','仆从','已装备','绑定','强化','镶嵌','觉醒')


@dataclass(frozen=True)
class Card:
    name: str='名称待核'
    quality: str='待核'
    decision: str='待核'
    reason: str='未读清物品详情'
    action: str=''
    price: int=0
    inside: int=0

    def row(self,slot):
        return dict(asdict(self),slot=slot+1,page='背包')


def point(slot):
    if type(slot)!=int or not 0<=slot<60:raise ValueError('背包序号越界')
    return round(499+46.5*(slot%10)),round(767+46.5*(slot//10))


def icon(frame,slot,crop=False):
    x,y=point(slot)
    if crop:x,y=x-462,y-736
    return frame[y-16:y+16,x-16:x+16]


def same_icon(first,second):
    if first.shape!=(32,32,3) or second.shape!=first.shape:return False
    return bool(cv2.absdiff(first,second).mean()<8 and
                cv2.matchTemplate(first,second,cv2.TM_CCOEFF_NORMED)[0,0]>.975)


def previous_intact(before,after,old_cells,new_cells,except_slot=None):
    """Reject rearrangements, including an old item moved into an apparently new cell."""
    if before is None or after is None or len(old_cells)!=60 or len(new_cells)!=60:return False
    if before.shape!=after.shape or before.shape[:2]!=vis.SHAPE:return False
    if -1 in old_cells or -1 in new_cells:return False
    for i,occupied in enumerate(old_cells):
        if not occupied or i==except_slot:continue
        if not new_cells[i]:return False
        # Count numbers and rising buff highlights affect the lower half only.
        a,b=icon(before,i)[:17],icon(after,i)[:17]
        if cv2.absdiff(a,b).mean()>3:return False
    return True


def origin(app,slot,frame,*,shop=False):
    """The source must be a recorded empty-to-full transition in this trip."""
    key=app.session.get('new_slots',{}).get(str(slot))
    if not key or not re.fullmatch(re.escape(app.session['id'])+r'-(?:\d+-\d+-\d+|opened-\d+)',key):
        return False
    path=app.evidence/(key+'-bag.png')
    if not path.is_file():return False
    before=cv2.imdecode(np.fromfile(path,np.uint8),cv2.IMREAD_COLOR)
    if before is None or before.shape[:2]!=(332,494):return False
    saved,now=icon(before,slot,True),icon(frame,slot)
    if same_icon(saved,now):return True
    if shop and app.session.get('stage')=='warehouse_chests':
        # The shop and normal bag use different subpixel alignment. Only
        # accept the alternate full-tile proof for this batch's own drops.
        from .merchant import _job_drop
        from .chest_withdraw import same_art
        from .stash import _tile
        if _job_drop(app,slot):
            x,y=point(slot)
            if same_art(_tile(before,(x-462,y-736)),_tile(frame,(x,y))):
                return True
    if not shop and key in app.session.get('right_sources',[]):
        # The saved tile was on the right and the warehouse bag is on
        # the left. Compare the same two phases in their original order.
        saved,now=now,saved
        shop=True
    if shop:
        # Shop placement changes the subpixel phase. Keep hue and texture,
        # using only the part above the animated glow and stack counter.
        def smooth(a,y,x=15.5):
            patch=cv2.getRectSubPix(a,(28,17),(x,y))
            return cv2.resize(cv2.GaussianBlur(patch,(5,5),1.15),(14,8),interpolation=cv2.INTER_AREA)
        a=smooth(saved,10)
        def matches(b,threshold):
            return (cv2.absdiff(a,b).mean()<6 and
                    cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)[0,0]>threshold)
        if a.std()<=10:return False
        if any(matches(smooth(now,y),.96) for y in (10.5,10)):return True
        # The shop grid can also shift half a pixel horizontally. Only
        # compare the exact same daily drop, with a stricter colour match.
        from .protected_bag import prefix
        job=app.session.get('chest_job') or {}
        return bool(prefix(app.session)==1 and job.get('drops',{}).get(str(slot))==key
                    and matches(smooth(now,10.5,16),.98))
    # The timed buff bar behind the transparent grid changes the lower glow
    # in either direction. Require an unchanged textured upper two thirds.
    delta=saved.astype(np.int16)-now.astype(np.int16)
    return bool(np.max(np.abs(delta[:20]))<=2 and now[:20].std()>18 and
                np.mean(np.abs(delta[20:]))<40)


def _read(reader,*crops):
    raw=reader._ocr([cv2.resize(c.max(2),None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC) for c in crops])
    return [re.sub(r'\s','',v) if conf>=.91 else '' for v,conf in raw]


def exact_chest_count(text):
    """A minimum, range or '+' is not a safe space budget for a batch."""
    match=re.fullmatch(r'内含([1-9])件物品',text)
    return int(match[1]) if match else None


def chest_card(frame,slot,reader):
    x,y=point(slot)
    # Match the isolated action and price strip. Never use a comparison heading
    # or just the colour of a chest icon to issue an action.
    left,top=x-179,y-293
    if not vis.near(frame,'usechest',left+10,top+215,5,.85):return None
    if not vis.near(frame,'freezero',left+12,top+186,5,.88):return None
    if not vis.near(frame,'unlockedchest',left+11,top+238,5,.9):return None
    if not vis.near(frame,'chestbody',left+86,top+97,5,.84):return None
    p=frame[top:top+262,left:left+357]
    # Read the entire line, including possible qualifiers added in 1.3.
    name,kind,count,act,lock=_read(reader,p[12:48,65:-65],p[54:84,77:-63],p[139:161,82:345],
                                  p[207:233,28:103],p[232:257,27:148])
    amount=exact_chest_count(count)
    if not (name in CHESTS and kind in {'普通宝箱','优秀宝箱','稀有宝箱'} and amount
            and act=='使用' and lock=='标记为锁定'):
        return Card(name or '宝箱待核',kind,'保留','类型、数量或锁定状态不明')
    return Card(name,kind,'保留','普通免费宝箱 · 仅允许使用一次',act,inside=amount)


def protected_equipment(name,kind,*,warehouse_drop=False):
    # A base gear name can include the noun "rune". This exception is
    # constrained to a catalogued name and an exact ordinary chest armour
    # grade, never to a rune, set or higher variant.
    if warehouse_drop and name=="符文守护法衣" and kind in ("传奇胸甲","传说胸甲"):
        from .desk_harvest import known_type
        if known_type(name)=="装备":
            return False
    return any(v in kind+name for v in PROTECTED) or '+' in name or '＋' in name


def decide(name,kind,action,lock,price,*,ordinary_prefix=True,warehouse_drop=False):
    if protected_equipment(name,kind,warehouse_drop=warehouse_drop):
        return Card(name or '特殊装备',kind,'保留','特殊变体或已强化')
    if lock!='标记为锁定':
        return Card(name or '名称待核',kind,'保留','锁定或锁定状态不明')
    quality=kind[:2]
    if not name or quality not in GRADE or kind[2:] not in PARTS or not ordinary_prefix:
        return Card(name or '名称待核',kind or '待核','保留','非普通装备或部位不明')
    if not re.fullmatch(r'[\u3400-\u9fff·]{2,18}',name):
        return Card(name,kind,'待核','名称含未确认字符')
    if action not in ('装备','出售') or not re.fullmatch(r'[1-9][0-9]{0,6}',price):
        return Card(name,kind,'待核','未见出售操作或有效价格')
    return Card(name,kind,'可出售','已核对品质和未锁定标记',action,int(price))


def inspect(frame,slot,reader,*,warehouse_drop=False):
    if frame.shape[:2]!=vis.SHAPE:return Card()
    chest=chest_card(frame,slot,reader)
    if chest is not None:return chest
    xy=point(slot)
    bounds=_tooltip_heading(frame,xy,1,bounds_only=True)
    if not bounds or not 325<=bounds[2]-bounds[0]<=373:
        return Card(reader.title(frame,xy) or '名称待核','其他','保留','非装备或未能定位详情')
    l,t,r,b=bounds
    if abs(l+180-xy[0])<=2 and r-l<355:r=l+361
    elif abs(r-181-xy[0])<=2 and r-l<355:l=r-361
    if abs((l+r)//2-xy[0])>5 or not 26<=xy[1]-b<=40:return Card()
    name,kind,action,lock,price=_read(reader,frame[t+13:t+50,l+52:r-52],
        frame[t+58:t+84,l+86:l+258],frame[b-51:b-27,l+31:l+106],
        frame[b-27:b-4,l+29:l+152],frame[b-78:b-56,l+25:l+91])
    heading=reader.title(frame,xy)
    if not name:
        name,=_read(reader,frame[t+13:t+51,l+64:l+299])
    if not kind:
        kind,=_read(reader,frame[t+58:t+84,l+86:l+209])
    if name!=heading or not heading:
        return Card(heading or name or '名称待核',kind,'待核','标题两次识别不一致')
    # The leftmost word on an ancient item is gold, even when the base grade
    # is orange. Validate the first word's colour independently of Chinese OCR.
    prefix=frame[t+62:t+78,l+91:l+122].astype(np.int16)
    B,G,R=cv2.split(prefix)
    masks={'普通':(B>132)&(G>132)&(R>132)&(abs(B-R)<30),
           '优秀':(B>130)&(B>G+42)&(B>R+70),
           '稀有':(G>150)&(R>150)&(B<90)&(abs(R-G)<25),
           '传奇':(R>144)&(G>55)&(R>G+58)&(B<75)}
    masks['传说']=masks['传奇']
    ok=kind[:2] in masks and np.count_nonzero(masks[kind[:2]])>42
    # A gold or violet prefix on the left identifies a special version,
    # independent of whether OCR retained its Chinese adjective.
    gold=(R>130)&(G>97)&(R-G>15)&(R-G<72)&(B<70)
    violet=(B>138)&(B>G+18)&(R>G+18)
    if np.count_nonzero(gold | violet)>32:ok=False
    return decide(name,kind,action,lock,price,ordinary_prefix=ok,warehouse_drop=warehouse_drop)
