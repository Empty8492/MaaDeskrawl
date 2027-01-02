"""Native bulk corrosion, scoped to the user's existing inventory-only filter."""
import hashlib
import time

import cv2

from . import automation, tbh_vision as V
from .device import Blocked


_SWITCH = 'cube_continuous_switch'
_SWITCH_REVIEW = '连续模式切换结果待核，未再次点击'


def _corrosion_click(w, click, *args, **kwargs):
    """Serialize each cube input with preference saves, never a whole batch."""
    with automation.locked(w.path.parent):
        if not w.auto_corrode:
            return False
        click(*args, **kwargs)
        return True


def _empty_corrosion(w, frame, title, scope):
    if w.s.get('stage') != 'corrode' or any(w.s.get(field) for field in (
            'pending', 'fill_sent', 'result_next_stage', 'review_cards', 'native_log_rows', 'harvest_outbox')):
        return False
    return (w.s.get('fill_before') is None and V.locate(frame, 'cube-title') == title
            and V.locate(frame, 'cube-result-title') is None and V.locate(frame, 'bank') is None
            and scope == V.offset(title, (-81, 380))
            and V.near(frame, 'cube-warehouse-neutral', scope)
            and V.near(frame, 'cube-corrosion-mode', V.offset(title, (-91, 55)))
            and V.near(frame, 'cube-empty', V.offset(title, (0, 212)))
            and synthesis_slots_empty(frame, title))


def _filter_signature(frame, title):
    x, y = title
    # The fill button can turn gray in continuous mode. Compare only the
    # filter glyphs on its left, which keep their color across both styles.
    chip = frame[y + 322:y + 344, x - 142:x - 109]
    if chip.shape != (22, 33, 3):
        return None
    glyphs = cv2.cvtColor(chip, cv2.COLOR_BGR2GRAY) > 145
    return hashlib.sha256(glyphs.tobytes()).hexdigest() if glyphs.sum() >= 12 else None


def _single_switch(w, frame, title):
    x, y = title
    label = w.text.exactly(w.text.words(frame, (x + 80, y + 363, x + 132, y + 397)), '单次')
    if (label is None or label.score < .94 or abs(label.x - x - 102) > 5
            or abs(label.y - y - 380) > 4):
        return None

    left, top = x + 32, y + 365
    knob = frame[top:top + 30, left:left + 34]
    if knob.shape != (30, 34, 3):
        return None
    mask = cv2.inRange(knob, (120, 138, 151), (255, 255, 255))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    points = []
    for sx, sy, width, height, pixels in stats[1:]:
        px, py = int(left + sx + width // 2), int(top + sy + height // 2)
        if (12 <= width <= 26 and 13 <= height <= 26 and pixels >= 0.62 * width * height
                and abs(px - x - 47) <= 5 and abs(py - y - 380) <= 4):
            points.append((px, py))
    return points[0] if len(points) == 1 else None


def _complete_switch(w, frame, title, scope):
    saved = w.s.get(_SWITCH)
    if (not saved or not _empty_corrosion(w, frame, title, scope)
            or not V.near(frame, 'cube-auto-on', V.offset(title, (84, 380)), 5)
            or _filter_signature(frame, title) != saved):
        return w.hold_at(_SWITCH_REVIEW, frame)
    w.persist(**{_SWITCH: None})
    return False


def _enable_continuous(w, frame, title, scope):
    original_filter = _filter_signature(frame, title)
    if original_filter is None or not _empty_corrosion(w, frame, title, scope):
        return w.hold_at('切换连续模式前未核实空槽、仓库范围或待核操作', frame)
    point = _single_switch(w, frame, title)
    if point is None:
        return w.hold_at('未确认魔方处于可切换的「单次」腐蚀', frame)

    def same_switch(im):
        if (not _empty_corrosion(w, im, title, scope) or _filter_signature(im, title) != original_filter
                or V.near(im, 'cube-auto-on', V.offset(title, (84, 380)), 5)):
            return False
        current = _single_switch(w, im, title)
        return current is not None and max(abs(a - b) for a, b in zip(current, point)) <= 2

    def switch_once():
        # Persist before the click so a restart or interrupted input does not
        # toggle the control again while the first result is uncertain.
        w.persist(**{_SWITCH: original_filter})
        w.dev.click(point, same_switch)

    try:
        if not _corrosion_click(w, switch_once):
            return False
        w.dev.hover(title)
        after = w.dev.frame()
    except Blocked:
        return w.hold_at(_SWITCH_REVIEW, frame)
    return _complete_switch(w, after, title, scope)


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
    if w.s.get(_SWITCH):
        return _complete_switch(w, now, title, scope)
    if not V.locate(now,'cube-auto-on'):
        return _enable_continuous(w, now, title, scope)
    if V.locate(now,'cube-empty'):
        if w.s.get('fill_sent'):
            # In continuous mode the grey fill control can leave the slots
            # empty. Only the green corrosion button starts a native batch.
            # Never infer "no eligible items" merely from nine empty slots.
            def continuous(im):
                return (guard(im) and V.locate(im,'cube-auto-on') is not None
                        and V.locate(im,'cube-empty') is not None)
            _corrosion_click(w,w.click_tpl,'cube-convert',now,continuous,
                        lambda:w.intent('腐蚀',now,pollution=cube_balance(w,now),
                                        bag=w.s.get('fill_before')))
            return False
        _corrosion_click(w,w.click_tpl,'cube-auto-fill',now,guard,
                         lambda:w.persist(fill_sent=True,fill_before=w.state.get('bag_used')))
        return False
    if not w.s.get('fill_sent'):
        return w.hold_at('进入魔方时已有投料，等待核对原有物品',now)
    def loaded(im):
        return guard(im) and V.locate(im,'cube-auto-on') is not None and V.locate(im,'cube-empty') is None
    _corrosion_click(w,w.click_tpl,'cube-convert',now,loaded,lambda:w.intent('腐蚀',now,pollution=cube_balance(w,now),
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
        if not _corrosion_click(w,w.click_word,confirm,lambda im: V.locate(im,'cube-corrosion-mode') is not None,
                                lambda:w.persist(pending={**pending,'confirmed':True}),source=f):
            return w.hold_at('自动腐蚀已关闭，未确认原有腐蚀请求，请核对弹窗',f)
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
              transition={'stage':'close_result' if official else 'deposit',
                          'result_next_stage':'deposit' if official else None,'visited':[],'tab_edges':[],
                          'fill_sent':False,'fill_before':None},
              count=count,gain=added,before=pending.get('pollution'),after=amount)
    if official:
        return close_result(w,w.dev.frame())
    if panel(w.dev.frame()):
        w.click_tpl('cube-close',w.dev.frame(),panel)
    return False


def synthesis_slots_empty(frame, title, *, menu_open=False):
    """Match each visible slot's artwork, separately from the translucent seams."""
    import cv2

    ref = V.template('cube-empty')
    x, y = V.offset(title, (-72, 138))
    grid = frame[y:y + 149, x:x + 145, :3]
    if ref is None or ref.shape != (149, 145, 3) or grid.shape != ref.shape:
        return False

    # The dropdown covers the first two columns. The right column stays visible.
    for row in range(3):
        for col in range(2 if menu_open else 0, 3):
            left, top = col * 48 + 8, row * 48 + 8
            cell = (slice(top, top + 32), slice(left, left + 32))
            if cv2.norm(grid[cell], ref[cell], cv2.NORM_INF) > 4:
                return False
    return True


def switch_recipe(w, frame, title):
    x, y = title
    header = (x - 100, y + 36, x - 31, y + 74)
    menu = (x - 150, y + 36, x + 15, y + 202)

    def label_at(words, text, dx, dy):
        return sum(label.text == text and label.score >= .94
                   and abs(label.x - x - dx) <= 7 and abs(label.y - y - dy) <= 4
                   for label in words) == 1

    def same_cube(im):
        return (not (w.s.get('pending') or w.s.get('fill_sent') or w.s.get('result_next_stage'))
                and V.locate(im, 'cube-title') == title and result_box(im) is None
                and V.locate(im, 'bank') is None
                and not V.near(im, 'cube-corrosion-mode', V.offset(title, (-91, 55))))

    def legacy_grid_visible(im):
        return (same_cube(im) and V.near(im, 'cube-empty', V.offset(title, (0, 212)))
                and synthesis_slots_empty(im, title))

    if legacy_grid_visible(frame):
        controls = (x - 178, y + 33, x + 35, y + 216)
        for name in ('cube-corrosion-option', 'cube-recipe-menu'):
            point = V.locate(frame, name, controls)
            if point is not None:
                def verified(im):
                    return legacy_grid_visible(im) and V.near(im, name, point)

                _corrosion_click(w, w.dev.click, point, verified)
                return False

    def same_synthesis(im):
        return same_cube(im) and label_at(w.text.words(im, header), '合成', -68, 55)

    if not same_synthesis(frame):
        raise Blocked('未核实当前魔方配方为合成，未切换配方')
    if not synthesis_slots_empty(frame, title):
        return w.hold_at('切换魔方配方前未确认九格为空', frame)

    # Verify all nine before opening the dropdown, and keep this proof in the same input turn.
    def can_open(im):
        return same_synthesis(im) and synthesis_slots_empty(im, title)

    if not _corrosion_click(w, w.dev.click, V.offset(title, (5, 55)), can_open):
        return False

    def can_select(im):
        if (not same_cube(im) or not synthesis_slots_empty(im, title, menu_open=True)
                or synthesis_slots_empty(im, title)):
            return False
        words = w.text.words(im, menu)
        return (label_at(words, '合成', -68, 55)
                and all(label_at(words, text, -51, dy) for text, dy in
                        (('合成', 88), ('炼金术', 121), ('腐蚀', 153), ('制作', 185))))

    deadline = time.monotonic() + 1.2
    while not can_select(w.dev.frame()):
        if time.monotonic() >= deadline:
            raise Blocked('未核实合成下拉菜单中的腐蚀项，未切换配方')
        time.sleep(.12)
    _corrosion_click(w, w.dev.click, V.offset(title, (-51, 153)), can_select)
    return False


def run(w,f):
    w.phase('背包整理','核实原生腐蚀配方及仓库排除设置')
    if w.s.get(_SWITCH) and not (panel(f) and V.locate(f, 'cube-corrosion-mode')):
        return w.hold_at(_SWITCH_REVIEW, f)
    if result_box(f):
        return recover_result(w,f)
    if V.locate(f,'cube-corrosion-mode') and panel(f):
        return current_cube(w,f)
    if native_batch(w,f):return False
    title = V.locate(f, 'cube-title')
    if title is None:
        if V.hero(f) is None:
            # The post-pickup log can fold the hero. Recheck the toolbar on the next turn.
            height, width = f.shape[:2]
            strip = (0, max(0, height - 230), width, height)
            expand = V.locate(f, 'panels-expand', strip, .97)

            def still_folded(im):
                return (not (w.s.get('pending') or w.s.get('fill_sent') or w.s.get('result_next_stage'))
                        and V.near(im, 'panels-expand', expand, 4, .97)
                        and not V.locate(im, 'panels-collapse', strip, .97)
                        and V.hero(im) is None and not V.locate(im, 'bank')
                        and not panel(im) and result_box(im) is None)

            if not expand or not still_folded(f):
                raise Blocked('未核实英雄面板收起状态，未打开魔方')
            _corrosion_click(w, w.dev.click, expand, still_folded)
            return False
        _corrosion_click(w,w.click_tpl,'cube',f,lambda im:V.hero(im) is not None)
        return False
    if not V.locate(f,'cube-corrosion-mode'):
        return switch_recipe(w, f, title)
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
        _corrosion_click(w,w.click_word,batch,guard,lambda:w.intent('腐蚀',f,pollution=w.state.get('pollution')),source=f)
        return True
    none=next((q for q in words if q.text in ('没有可处理的物品','没有符合条件的物品','无可腐蚀物品')),None)
    if none:
        w.emit('腐蚀','原生筛选没有可处理物品',count=0)
        w.persist(stage='deposit',visited=[],tab_edges=[],fill_sent=False,fill_before=None)
        return True
    return False



def recover_result(w,frame):
    """An unattributed result can be dismissed, but cannot settle a transaction."""
    if w.s.get(_SWITCH):
        return w.hold_at(_SWITCH_REVIEW, frame)
    if w.s.get('pending') or w.s.get('fill_sent'):
        return w.hold_at('结果窗与未完成的操作并存，保留现场待核',frame)
    if not result_box(frame):
        raise Blocked('未确认批量腐蚀结果窗口')
    w.persist(stage='close_result',result_next_stage='scan',previous_harvest=None,
              review_cards=[],visited=[],tab_edges=[],fill_before=None)
    return close_result(w,frame)


def close_result(w,frame):
    # A close_result checkpoint predating result_next_stage was written with
    # the corrosion receipt. An unattributed result always saves 'scan' first.
    next_stage=w.s.get('result_next_stage')
    if next_stage is None:
        receipt=w.s.get('last_receipt') or {}
        next_stage='deposit' if w.s.get('stage')=='close_result' and receipt.get('operation')=='腐蚀' else 'scan'
    if w.s.get('pending') or next_stage not in ('scan','deposit'):
        return w.hold_at('结果窗关闭后的操作待核',frame)
    p=result_box(frame)
    if p is not None:
        point=V.offset(p,(70,321))
        def confirmed(im):
            return (result_box(im)==p and V.near(im,'cube-title',V.offset(p,(0,-48)))
                    and V.near(im,'cube-result-confirm',point,5,.87))
        if not confirmed(frame):
            raise Blocked('结果页右侧确认按钮待核')
        w.dev.click(point,confirmed)
        frame=w.dev.frame()
    # The dimmed cube title, bag, bank and battle HUD are visible even while
    # the modal is open. Require exposed controls belonging to the recipe.
    cube=V.locate(frame,'cube-title')
    if (not cube or V.locate(frame,'cube-result-title')
            or not V.near(frame,'cube-corrosion-mode',V.offset(cube,(-91,55)))
            or not V.near(frame,'cube-convert',V.offset(cube,(91,332)))):
        raise Blocked('等待确认结果已关闭并返回腐蚀配方')
    w.persist(stage=next_stage,result_next_stage=None)
    return False
