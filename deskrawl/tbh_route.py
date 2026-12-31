"""Portal navigation based on named targets and independent map verification."""
import re
import time



def selected39(f,point):
    """Detect the selected green ring and its red flag at the verified 3-9 node."""
    import cv2,numpy as np
    x,y=point
    a=f[y-38:y-3,x-8:x+35].astype(np.int16)
    b=f[y-18:y+18,x-18:x+18].astype(np.int16)
    if a.shape[:2]!=(35,43) or b.shape[:2]!=(36,36):return False
    return (np.count_nonzero((a[:,:,2]>155)&(a[:,:,1]<95)&(a[:,:,2]>a[:,:,0]+75))>=75
            and np.count_nonzero((b[:,:,1]>140)&(b[:,:,1]>b[:,:,2]+35)&(b[:,:,1]>b[:,:,0]+35))>=90)



def flagged(f,label):
    import cv2,numpy as np
    x,y=label
    flag=f[y-78:y-41,x-11:x+35]
    node=f[y-56:y-9,x-30:x+24]
    if flag.shape[:2]!=(37,46) or node.shape[:2]!=(47,54):return False
    B,G,R=cv2.split(flag.astype(np.int16))
    red=(R>150)&(G<95)&(R>B+75)
    B,G,R=cv2.split(node.astype(np.int16))
    green=(G>140)&(G>R+45)&(G>B+45)
    return np.count_nonzero(red)>125 and np.count_nonzero(green)>140

from . import tbh_vision as V
from .device import Blocked


def portal(frame):
    return V.locate(frame,'portal-title') is not None


def _resource_cost(words):
    for word in words:
        m=re.fullmatch(r'(?:进入|入场|所需|需要|消耗|每次进入)(?:消耗)?污染度[:：]?([0-9,]+)',word.text)
        if m:return int(m[1].replace(',',''))
    return None


def select_route(w,f):
    target=w.s['target']
    if V.locate(f,'39-tip') or V.locate(f,'plague-tooltip-name'):
        close=V.locate(f,'portal-close',(f.shape[1]//2,0,f.shape[1],f.shape[0]))
        if close:
            w.dev.hover(V.offset(close,(-161,0)))
            f=w.dev.frame()
    if not portal(f):
        if V.hero(f) is None:
            from .tbh_inventory import open_hero
            open_hero(w.dev)
            return
        w.click_tpl('portal-button',f,lambda im:V.hero(im) is not None)
        w.phase('选择关卡','等待传送门画面')
        return
    words=w.text.words(f)
    text=' '.join(q.text for q in words)
    native=native_plague(w,f)
    balance=native[0] if native else V.resource(words)
    if balance is not None:
        w.state.update(pollution=balance,pollution_at=time.time())
        if w.s.get('pollution')!=balance:w.persist(pollution=balance,pollution_at=w.state['pollution_at'])
    if target=='plague20' and ('污染度不足' in text or balance==0):
        w.fallback('入口显示污染度不足')
        return
    if not (V.locate(f,'torment-selected') or V.locate(f,'torment-glyph')):
        if V.locate(f,'torment-option'):
            w.click_tpl('torment-option',f,portal)
        else:
            cap=V.locate(f,'portal-title')
            entries=[q for q in words if q.text=='折磨' and abs(q.x-cap[0])<125 and cap[1]+65<q.y<cap[1]+260]
            current=[q for q in words if q.text in ('普通','噩梦','地狱','困难') and abs(q.x-cap[0])<100
                     and abs(q.y-cap[1]-55)<12]
            if len(entries)==1:w.click_word(entries[0],portal,source=f)
            elif len(current)==1:w.click_word(current[0],portal,source=f)
            elif V.locate(f,'difficulty-menu'):w.click_tpl('difficulty-menu',f,portal)
            else:raise Blocked('未识别传送门难度选择')
        return
    if target=='torment39':
        if not V.locate(f,'chapter-three-selected'):
            w.click_tpl('chapter-three',f,portal)
            return
        anchor=V.locate(f,'route-39') or V.locate(f,'route-39-selected')
        if anchor is None:
            cap=V.locate(f,'chapter-3-title')
            if cap is None:raise Blocked('第三章关卡列表待核')
            if getattr(w,'map_scans',0)>=3:raise Blocked('已滚动第三章，未识别关卡 [3-9]')
            w.dev.scroll((cap[0]+84,cap[1]+134),15)
            w.map_scans=getattr(w,'map_scans',0)+1
            return
        w.map_scans=0
        guard=lambda im:portal(im) and V.locate(im,'torment-selected') and V.locate(im,'chapter-three-selected')
        a=V.template('route-39')
        h,ww=a.shape[:2]
        left=anchor[0]-ww//2
        region=(left-int(ww*1.8),anchor[1]-2*h,left-1,anchor[1]+2*h)
        selected=V.locate(f,'route-dot-active',region)
        point=V.locate(f,'route-dot',region)
        from .tbh_vision import offset
        expected=offset(anchor,(-40,-1))
        if (selected and not point) or selected39(f,expected):
            w.persist(torment_verified=True)
            w.set_actual('torment39','折磨 3-9')
            close_portal(w,f)
            return
        point=point or V.locate(f,'route-dot-hover',region)
        if point and not selected and max(abs(point[0]-expected[0]),abs(point[1]-expected[1]))<=5:
            w.dev.hover(point)
            time.sleep(.65)
            def right_node(im):
                return (V.near(im,'route-39',anchor,4) and V.near(im,'route-dot-hover',point,5,.89)
                        and V.locate(im,'39-tip') and V.locate(im,'39-enter'))
            if not right_node(w.dev.frame()):raise Blocked('3-9 入场标签与实际悬停目标待核')
            w.dev.click(point,right_node,lambda:w.persist(torment_verified=True))
            return
        raise Blocked('3-9 关卡点待核')
    if not V.locate(f,'plague-selected'):
        cap=V.locate(f,'portal-title')
        point=V.offset(cap,(82,102))
        def plague_tab(im):
            if not V.near(im,'portal-title',cap,4) or not V.near(im,'torment-glyph',V.offset(cap,(-23,54)),5):
                return False
            return (V.near(im,'plague-tab',point,8,.89)
                    or V.near(im,'plague-cross',V.offset(point,(0,2)),10,.88)
                    or V.near(im,'plague-tab-hover',point,10,.88))
        if not plague_tab(f):raise Blocked('未确认折磨传送门内的瘟疫标签')
        w.dev.click(point,plague_tab)
        return
    if not V.locate(f,'plague20-selected'):
        strength=plague_strength(w,f)
        if strength is None:raise Blocked('瘟疫强度未确认，等待强度读数')
        w.click_tpl('plague-right' if strength<20 else 'plague-left',f,
                    lambda im:portal(im) and V.locate(im,'torment-selected') and V.locate(im,'plague-selected'))
        return
    cost=_resource_cost(words)
    if balance is not None and cost is not None and balance<cost:
        w.fallback('当前可用污染度低于入场要求')
        return
    if any(token in text for token in ('污染度不够','污染度耗尽','没有足够的污染度')):
        w.fallback('入口明确显示污染度不够')
        return
    guard=lambda im:portal(im) and V.locate(im,'torment-selected') and V.locate(im,'plague20-selected')
    label=V.locate(f,'plague-level-label')
    if not label or native is None or native[0]<=0:raise Blocked('瘟疫入口与污染度待核')
    if flagged(f,label):
        w.set_actual('plague20','折磨瘟疫之地 20')
        close_portal(w,f)
        return
    p=(label[0]-3,label[1]-36)
    if not V.near(f,'plague-inactive',p,5,.9):
        raise Blocked('20层入口未显示已核实的可选节点')
    w.dev.hover(p)
    time.sleep(.6)
    hover=w.dev.frame()
    if not V.locate(hover,'plague-tooltip-name') or not V.locate(hover,'plague-tooltip-strength'):
        raise Blocked('传送门节点未同时显示「折磨瘟疫之地」与「瘟疫强度20」')
    if V.locate(hover,'plague-tooltip-enter'):
        w.set_actual('plague20','折磨瘟疫之地 20')
        w.dev.hover((p[0]+130,p[1]-254))
        close_portal(w,w.dev.frame())
        return
    direction=[q for q in w.text.words(hover) if q.text in ('进入','前往','点击进入','移动','选择关卡')]
    if not direction and not V.locate(hover,'plague-enter-tip'):raise Blocked('瘟疫20目标已识别，等待可进入的提示')
    w.dev.click(p,lambda im:V.locate(im,'plague20-selected') and V.locate(im,'plague-tooltip-name')
                and V.locate(im,'plague-tooltip-strength') and not V.locate(im,'plague-tooltip-enter'),
                lambda:w.intent('进场',f,target=target))
    w.dev.hover(V.offset(label,(132,-292)))
    w.phase('等待瘟疫 20 开战')


def close_portal(w,frame):
    cap=V.locate(frame,'portal-title')
    if cap is None:return
    point=V.offset(cap,(162,0))
    if V.near(frame,'portal-close',point,5):
        w.dev.click(point,lambda im:V.near(im,'portal-title',cap,4) and V.near(im,'portal-close',point,5,.87))


def native_plague(w,frame):
    """Read the displayed pollution fraction. Only its numerator is a balance."""
    import cv2
    p=V.locate(frame,'pollution-label')
    if not p or not V.locate(frame,'plague-selected'):return None
    x,y=p
    strip=frame[y+18:y+42,x-83:x+84]
    if strip.shape[:2]!=(24,167):return None
    gray=cv2.cvtColor(strip,cv2.COLOR_BGR2GRAY)
    def fraction(text):
        match=re.fullmatch(r'(\d+(?:,\d{3})*)\s*/\s*(\d+(?:,\d{3})*)',text.strip())
        if match:return tuple(int(v.replace(',','')) for v in match.groups())
    readings=[]
    for scale in (2,3):
        s,score=w.log._reader._ocr([cv2.resize(gray,None,fx=scale,fy=scale)])[0]
        readings.append((fraction(s),score))
    (first,a),(second,b)=readings
    if not first or first!=second or not first[1]:return None
    if min(a,b)>=.90:return first
    # Only recheck a positive balance read identically at both scales.
    # A zero can trigger a route switch and still requires two strong reads.
    if not first[0] or min(a,b)<.85 or max(a,b)<.90:return None
    binary=cv2.threshold(gray,155,255,cv2.THRESH_BINARY)[1]
    votes=w.log._reader._ocr([cv2.resize(im,None,fx=3,fy=3) for im in (binary,strip[:,:,1])])
    if (len(votes)==2 and all(fraction(s)==first and score>=.90 for s,score in votes)
            and max(score for _,score in votes)>=.97):
        return first
    return None


def plague_strength(w,frame):
    import cv2
    p=V.locate(frame,'plague-selected')
    if not p:return None
    x,y=p
    gray=cv2.cvtColor(frame[y+39:y+69,x-13:x+20],cv2.COLOR_BGR2GRAY)
    s,score=w.log._reader._ocr([cv2.resize(gray,None,fx=3,fy=3)])[0]
    return int(s) if score>=.93 and s.isdecimal() and 1<=int(s)<=100 else None
