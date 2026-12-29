"""Native bulk corrosion, scoped to the user's existing inventory-only filter."""
import time
from . import tbh_vision as V
from .device import Blocked



def current_cube(w,f):
    """Verify the 1.4 inventory-only setting through the scope tooltip."""
    scope=V.locate(f,'cube-warehouse-neutral')
    if scope is None:return w.hold_at('仓库来源开关与已核实的排除状态不符',f)
    w.dev.hover(scope)
    time.sleep(.7)
    now=w.dev.frame()
    if not V.locate(now,'cube-not-warehouse-tip') or not V.near(now,'cube-warehouse-neutral',scope,4,.84):
        return w.hold_at('未读到「不包含仓库物品」',now)
    title=V.locate(now,'cube-title')
    if not title:raise Blocked('魔方面板已变化')
    w.dev.hover(title)
    now=w.dev.frame()
    guard=lambda im:panel(im) and V.locate(im,'cube-corrosion-mode') and V.near(im,'cube-warehouse-neutral',scope)
    if not V.locate(now,'cube-auto-on'):return w.hold_at('未确认已启用的「连续」腐蚀',now)
    if V.locate(now,'cube-empty'):
        if w.s.get('fill_sent'):
            # In continuous mode the grey fill control can leave the slots
            # empty. Only the green corrosion button starts a native batch.
            # Never infer "no eligible items" merely from nine empty slots.
            def continuous(im):
                return (guard(im) and V.locate(im,'cube-auto-on') is not None
                        and V.locate(im,'cube-empty') is not None)
            w.click_tpl('cube-convert',now,continuous,
                        lambda:w.intent('腐蚀',now,pollution=cube_balance(w,now),
                                        bag=w.s.get('fill_before')))
            return False
        w.click_tpl('cube-auto-fill',now,guard,lambda:w.persist(fill_sent=True,fill_before=w.state.get('bag_used')) )
        return False
    if not w.s.get('fill_sent'):
        return w.hold_at('进入魔方时已有投料，等待核对原有物品',now)
    def loaded(im):
        return guard(im) and V.locate(im,'cube-auto-on') is not None and V.locate(im,'cube-empty') is None
    w.click_tpl('cube-convert',now,loaded,lambda:w.intent('腐蚀',now,pollution=cube_balance(w,now),
                                                       bag=w.s.get('fill_before')))
    return False


def cube_balance(w,f):
    import cv2,re
    anchor=V.locate(f,'cube-pollution-icon')
    if not anchor:return None
    x,y=anchor
    g=cv2.cvtColor(f[y-7:y+9,x+50:x+97],cv2.COLOR_BGR2GRAY)
    reads=w.log._reader._ocr([cv2.resize(g,None,fx=k,fy=k) for k in (2,3)])
    if reads[0][0]==reads[1][0] and min(v[1] for v in reads)>=.91 and re.fullmatch(r'[\d,]+',reads[0][0]):
        return int(reads[0][0].replace(',',''))
    return None


def panel(f):
    return V.locate(f,'cube-title') is not None


def result_box(f):
    p=V.locate(f,'cube-result-title')
    if p and V.near(f,'cube-result-label',V.offset(p,(0,125)),5):
        return p
    return None


def batch_totals(w,f):
    p=result_box(f)
    if p is None:return None,None
    x,y=p
    words=w.text.words(f,(x-156,y-30,x+155,y+356))
    text=' '.join(q.text for q in words).replace(' ','')
    import re
    count=re.search(r'腐蚀(\d+)个',text)
    gain=re.search(r'污染度[+＋](\d+)',text)
    return int(count[1]) if count else None,int(gain[1]) if gain else None


def settle(w,f,pending):
    words=w.text.words(f)
    text=' '.join(q.text for q in words)
    confirmation=('腐蚀' in text and any(token in text for token in ('是否开始批量处理','确定要腐蚀','确定进行批量腐蚀')))
    confirm=w.text.exactly(words,'确定','确认')
    if confirmation and confirm and not pending.get('confirmed'):
        if any(token in text for token in ('购买','付费','钻石','合成','炼金术')):
            return w.hold_at('批量确认窗口含有其他交易或配方',f)
        w.click_word(confirm,lambda im: V.locate(im,'cube-corrosion-mode') is not None,
                     lambda:w.persist(pending={**pending,'confirmed':True}),source=f)
        return False
    official=bool(result_box(f)) or (any(s in text for s in ('处理结果','腐蚀结果')) and ('处理次数' in text or '腐蚀' in text))
    native=False
    if not official and pending.get('pollution') is not None and pending.get('bag') is not None and panel(f):
        coins=cube_balance(w,f)
        if coins is not None and coins>pending['pollution'] and V.locate(f,'cube-empty'):
            native=w.bag().count(True)<pending['bag']
    if not (official or native):
        if time.time()-pending['when']<40:
            w.phase('等待批量腐蚀回执')
            return False
        return w.hold_at('批量腐蚀已经发送，等待核对结果窗口',f)
    amount=V.resource(words)
    if amount is None and panel(f):amount=cube_balance(w,f)
    if amount is not None:
        w.state.update(pollution=amount,pollution_at=time.time())
        w.persist(pollution=amount,pollution_at=w.state['pollution_at'])
    import re
    match=re.search(r'(?:处理次数|腐蚀次数)[:：]?(\d+)',text)
    message='游戏显示批量处理结果' if official else '魔方已清空，污染度增加且背包占用减少'
    count,added=batch_totals(w,f) if official else (None,None)
    if count is None and match:count=int(match[1])
    details=('处理 '+str(count)+' 个' if count is not None else '处理数量待核')
    if added is not None:details+=' · 污染度 +'+str(added)
    w.receipt('腐蚀',message+' · '+details,f,
              transition={'stage':'close_result' if official else 'deposit','visited':[],'fill_sent':False},
              count=count,gain=added,before=pending.get('pollution'),after=amount)
    if official:
        return close_result(w,w.dev.frame())
    if panel(w.dev.frame()):
        w.click_tpl('cube-close',w.dev.frame(),panel)
    return False


def run(w,f):
    w.phase('背包整理','核实原生腐蚀配方及仓库排除设置')
    if V.locate(f,'cube-corrosion-mode') and panel(f):
        return current_cube(w,f)
    if native_batch(w,f):return False
    if not panel(f):
        w.click_tpl('cube',f,lambda im:V.hero(im) is not None)
        return False
    if not V.locate(f,'cube-corrosion-mode'):
        if not V.locate(f,'cube-empty'):
            return w.hold_at('切换魔方配方前未确认九格为空',f)
        if V.locate(f,'cube-corrosion-option'):
            w.click_tpl('cube-corrosion-option',f,panel)
        elif V.locate(f,'cube-recipe-menu'):
            w.click_tpl('cube-recipe-menu',f,panel)
        else:raise Blocked('未识别魔方腐蚀配方')
        return False
    raise Blocked('未确认 TBH 原生腐蚀界面')


def checkbox_state(f,word):
    """Require both the bevel around the scope checkbox and its complete interior."""
    import numpy as np,cv2
    tpl=V.template('warehouse-check-frame')
    if not word.left or tpl is None:return None
    l,t=max(0,word.left-66),max(0,word.y-25)
    s=f[t:word.y+25,l:word.left]
    candidates=[]
    for scale in (1,1.25,.8,1.5):
        size=round(24*scale)
        if min(s.shape[:2])<size:continue
        ref=cv2.resize(tpl,(size,size),interpolation=cv2.INTER_NEAREST)
        mask=np.full(ref.shape[:2],255,np.uint8)
        pad=round(4*scale)
        mask[pad:-pad,pad:-pad]=0
        err=cv2.matchTemplate(s,ref,cv2.TM_SQDIFF,mask=mask)/float(np.count_nonzero(mask)*3)
        val,_,(x,y),_=cv2.minMaxLoc(err)
        if val>115 or abs(y+t+size//2-word.y)>4:continue
        inside=s[y+pad:y+size-pad,x+pad:x+size-pad]
        b,g,r=cv2.split(inside.astype(np.int16))
        on=np.count_nonzero((g>85)&(g>r+35)&(g>b+10))
        off=inside.max()<62
        candidates.append((val,False if off else True if on>=7 else None))
    return min(candidates,key=lambda z:z[0])[1] if candidates else None


def word_guard(frame,labels,scope):
    """Snapshot only the recipe title and the source checkbox, away from the action button."""
    import numpy as np,cv2
    rectangles=[]
    for word in labels+[scope]:
        x1=max(0,word.left-(62 if word==scope else 0))
        x2=word.right+2
        y1=max(0,word.y-max(17,word.height//2+3))
        y2=word.y+max(17,word.height//2+3)+1
        rectangles.append((x1,y1,x2,y2,frame[y1:y2,x1:x2].copy()))
    def valid(im):
        return all(im[y:b,x:r].shape==ref.shape and
                   np.mean(cv2.absdiff(im[y:b,x:r],ref))<3 for x,y,r,b,ref in rectangles) and checkbox_state(im,scope) is False
    return valid


def native_batch(w,f):
    """Read the current native Chinese text, including the user's actual source scope."""
    words=w.text.words(f)
    title=w.text.exactly(words,'魔方','方块')
    mode=w.text.exactly(words,'腐蚀')
    scope=w.text.exactly(words,'包含仓库物品','包括仓库物品')
    if not title or not mode or not scope:return False
    if not (mode.y>title.y and scope.y>mode.y and max(abs(title.x-scope.x),abs(title.x-mode.x))<270):
        return False
    if checkbox_state(f,scope) is not False:
        w.hold_at('腐蚀包含仓库物品，或仓库范围复选框无法辨认',f)
        return True
    guard=word_guard(f,[title,mode],scope)
    batch=w.text.exactly(words,'批量处理','批量腐蚀')
    if batch and batch.y>mode.y and abs(batch.x-title.x)<260:
        w.click_word(batch,guard,lambda:w.intent('腐蚀',f,pollution=w.state.get('pollution')),source=f)
        return True
    none=next((q for q in words if q.text in ('没有可处理的物品','没有符合条件的物品','无可腐蚀物品')),None)
    if none:
        w.emit('腐蚀','原生筛选没有可处理物品',count=0)
        w.persist(stage='deposit',visited=[],fill_sent=False)
        return True
    return False



def close_result(w,frame):
    p=result_box(frame)
    if p is not None:
        # The other button is "再来一次". Only the right-hand 确认 can be used.
        point=V.offset(p,(70,321))
        def confirmed(im):
            return result_box(im)==p and V.near(im,'cube-result-confirm',point,5,.87)
        if not confirmed(frame):
            raise Blocked('结果页右侧确认按钮待核')
        w.dev.click(point,confirmed)
        if result_box(w.dev.frame()):raise Blocked('等待结果关闭')
        w.persist(stage='deposit')
        return False
    words=w.text.words(frame)
    title=next((q for q in words if q.text in ('处理结果','腐蚀结果','批量处理结果')),None)
    if title is None:
        if panel(frame):
            w.click_tpl('cube-close',frame,panel)
            w.persist(stage='deposit')
            return False
        return w.hold_at('批量结果已记账，未确认已返回原生物品界面',frame)
    visible=lambda im: any(abs(q.x-title.x)<12 and abs(q.y-title.y)<12 and q.text==title.text for q in
                            w.text.words(im,(title.x-115,title.y-30,title.x+115,title.y+30)))
    choice=w.text.exactly(words,'关闭','确定','返回')
    if choice and choice.y>title.y:
        w.click_word(choice,visible,source=frame)
    else:
        region=(title.x+60,title.y-22,min(frame.shape[1],title.x+250),title.y+23)
        p=V.locate(frame,'cube-close',region,.89)
        if p is None:return w.hold_at('腐蚀结果已记录，结果窗口的关闭入口待核',frame)
        w.dev.click(p,lambda im:visible(im) and V.near(im,'cube-close',p,4,.86))
    now=w.dev.frame()
    if visible(now):raise Blocked('等待腐蚀结果窗口关闭')
    if panel(now):w.click_tpl('cube-close',now,panel)
    w.persist(stage='deposit')
    return False
