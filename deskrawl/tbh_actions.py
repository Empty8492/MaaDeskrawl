"""TBH route, native cube and bank transactions."""
import re
import time
import cv2
import numpy as np
from . import tbh_vision as V
from .device import Blocked
from .tbh_tabs import tabs,page_id


def navigate(w,frame):
    from .tbh_route import select_route
    select_route(w,frame)


def corrode(w,frame):
    from .tbh_cube import run
    return run(w,frame)


def deposit_direction(frame,o):
    if V.bank(frame)!=o:return False
    return V.near(frame,'deposit-mark',V.offset(o,(258,814)),3,.90) and V.near(
        frame,'withdraw-mark',V.offset(o,(97,814)),3,.90)


def bank_hash(im,o):
    x,y=V.offset(o,(31,425))
    return im[y:y+345,x:x+345].copy()


def stack_increase(w,before,after):
    """Confirm a destination stack by two numerical readings and unchanged item artwork."""
    def quantity(tile):
        roi=tile[24:46,11:46].astype(np.int16)
        mask=((roi.max(2)>160)&((roi.max(2)-roi.min(2))<39)).astype(np.uint8)*255
        yy,xx=np.where(mask)
        if len(xx)<7:return None
        patch=mask[min(yy):max(yy)+1,min(xx):max(xx)+1]
        patch=cv2.copyMakeBorder(patch,3,3,3,3,cv2.BORDER_CONSTANT,value=0)
        readings=w.log._reader._ocr([cv2.resize(patch,None,fx=s,fy=s) for s in (2,3)])
        if readings[0][0]==readings[1][0] and readings[0][0].isdecimal() and min(v[1] for v in readings)>.91:
            return int(readings[0][0])
        return None
    for row in range(7):
        for col in range(7):
            x,y=50*col,50*row
            a,b=before[y:y+45,x:x+45],after[y:y+45,x:x+45]
            if np.mean(cv2.absdiff(a[5:24,5:40],b[5:24,5:40]))>5:continue
            if np.count_nonzero(cv2.absdiff(a[24:,11:],b[24:,11:]).max(2)>80)<8:continue
            n,m=quantity(a),quantity(b)
            if n is not None and m is not None and m>n:return True
    return False


def finish(w):
    target=w.s.get('configured','plague20')
    w.persist(stage='idle',target=target,route_needed=True,pending=None,visited=[],tab_edges=[])
    w.phase('整理完成','检查污染度与关卡')


def deposit(w,frame):
    from .tbh_cube import result_box,close_result
    if result_box(frame):return close_result(w,frame)
    o=V.bank(frame)
    if o is None:
        w.click_tpl('bankbutton',frame,lambda f:V.hero(f) is not None)
        return False
    cells=w.bag()
    if not any(cells):
        finish(w)
        return False
    f=w.dev.frame()
    o=V.bank(f)
    if o is None:raise Blocked('仓库面板已变化')
    pg=page_id(f,o,w.log._reader)
    if pg is None:raise Blocked('仓库页签待核')
    visited=w.s.get('visited',[])
    if pg in visited:
        for n,p,active in tabs(f,o,w.log._reader):
            if n in visited or active:continue
            w.dev.click(p,lambda im:V.bank(im)==o and any(
                num==n and pt==p for num,pt,_ in tabs(im,o,w.log._reader)))
            w.dev.hover(V.offset(o,(202,331)))
            if page_id(w.dev.frame(),o,w.log._reader)!=n:raise Blocked('仓页切换待核')
            return False
        scanned=w.s.get('tab_edges',[])
        direction=next((key for key in ('left','right') if key not in scanned),None)
        if direction:
            prior=[n for n,_,_ in tabs(f,o,w.log._reader)]
            w.dev.scroll(V.offset(o,(312,391)),1 if direction=='left' else -1)
            w.dev.hover(V.offset(o,(202,331)))
            updated=w.dev.frame()
            if V.bank(updated)!=o:raise Blocked('翻页后仓库尚未稳定')
            current=[n for n,_,_ in tabs(updated,o,w.log._reader)]
            if not current:raise Blocked('滚动后的已解锁仓页尚未读出')
            if prior==current:w.persist(tab_edges=scanned+[direction])
            return False
        reason='当前可核验的已解锁仓页均无法继续接收；停止收包，保留原生战斗'
        w.persist(stage='full',reason=reason)
        w.emit('仓储停收',reason)
        return False
    amount=cells.count(True)
    if not deposit_direction(f,o):raise Blocked('未能分别确认仓库与背包的两个转移方向')
    p=V.offset(o,(258,814))
    w.dev.click(p,lambda im:deposit_direction(im,o) and page_id(im,o,w.log._reader)==pg,
                lambda:w.intent('存仓',f,page=pg,bag=amount))
    return recover(w,w.s['pending'],w.dev.frame())


def recover(w,pending,frame):
    op=pending['operation']
    if op=='腐蚀':
        from .tbh_cube import settle
        return settle(w,frame,pending)
    if op=='开箱':
        from .tbh_harvest import inventory_changes,load_snapshot
        path=pending.get('bag_snapshot')
        pre=load_snapshot(w.path,path) if path else None
        if pre:
            post_path,post=w.scan_items()
            if inventory_changes(pre,post,w.log._reader):
                w.reconcile_loot(pre,post,path,post_path)
                return True
            return w.hold_at('已发送空格，前后整包尚无可核实的新增物品',frame)
        after=w.bag().count(True)
        if after>pending['bag']:
            w.receipt('开箱','恢复时已核实背包新增占格，名称待核',frame,before=pending['bag'],after=after)
            return True
        # Recover an interrupted pickup only with a matching, timestamped pair.
        # A dropped wheel event may have inflated the earlier capacity.
        names=pickup_receipt(w,pending)
        if names:
            stage='corrode' if w.state['capacity']-after<=w.free_limit else 'idle'
            w.receipt('开箱','原始画面复核 · '+'、'.join(names)+' · 净增格数待核',
                      frame,transition={'stage':stage},items=names,after=after,count=None)
            return True
        return w.hold_at('已发送的开箱操作回执待核',frame)
    if op=='存仓':
        o=V.bank(frame)
        if o is None or page_id(frame,o,w.log._reader)!=pending['page']:
            return w.hold_at('原仓库页面已变化，保留待核存仓',frame)
        src=w.path/pending['evidence']
        before=cv2.imdecode(np.fromfile(src,dtype=np.uint8),cv2.IMREAD_COLOR) if src.is_file() else None
        if before is None:return w.hold_at('缺少存入前的仓页画面',frame)
        a=bank_hash(before,o)
        after=w.bag()
        frame=w.dev.frame()
        if V.bank(frame)!=o or page_id(frame,o,w.log._reader)!=pending['page']:return w.hold_at('核验期间仓页已变化',frame)
        b=bank_hash(frame,o)
        n=after.count(True)
        g0,g1=V.bank_cells(before,o),V.bank_cells(frame,o)
        if g0 is None or g1 is None:return w.hold_at('仓页格位被遮挡，保留入库回执',frame)
        added=sum(not old and new for old,new in zip(g0,g1))
        lost=sum(old and not new for old,new in zip(g0,g1))
        if lost:return w.hold_at('原有仓库格出现未知变化',frame)
        changed=bool(added) or stack_increase(w,a,b)
        note='仓库第 '+str(pending['page'])+' 页'
        moved={'visited':list(set(w.s.get('visited',[])+[pending['page']]))}
        if n<pending['bag'] and changed:
            w.receipt('入库',note+'接收，背包减少 '+str(pending['bag']-n)+' 格',frame,transition=moved,before=pending['bag'],after=n)
        elif n==pending['bag'] and not changed:
            w.receipt('仓页未收到',note+'未接收物品',frame,transition=moved,before=n,after=n)
        else:return w.hold_at('核验仓库变化与背包件数时未能对应',frame)

        if not any(after):finish(w)
        return False
    if op=='进场':
        if pending.get('target')=='plague20':
            from .tbh_route import flagged
            label=V.locate(frame,'plague-level-label')
            if label and V.locate(frame,'torment-selected') and V.locate(frame,'plague20-selected') and flagged(frame,label):
                w.set_actual('plague20','折磨瘟疫之地 20')
        if w.s.get('actual')==pending.get('target') and not w.s.get('route_needed'):
            w.receipt('进场回执','新战斗已确认',frame,mode=pending['target'])
            return False
        if time.time()-pending.get('when',0)>150:return w.hold_at('已发送进场，未核实目标关卡',frame)
        w.phase('等待目标关卡确认')
        return False
    return w.hold_at('存在未核实的 TBH 操作',frame)

def pickup_receipt(w,pending):
    from .tbh_log import visible_chests,TBHLog
    sources=(pending.get('evidence',''),w.s.get('evidence',''))
    if not sources[0] or not sources[1]:return []
    images=[]
    proof=(w.path/'evidence').resolve()
    for name in sources:
        src=(w.path/name).resolve()
        if src.parent!=proof or not src.is_file():return []
        images.append(cv2.imdecode(np.fromfile(src,dtype=np.uint8),cv2.IMREAD_COLOR))
    try:
        before,after=[int((w.path/n).name.split('-')[0])/1e9 for n in sources]
    except ValueError:
        return []
    if not (abs(before-pending['when'])<1 and 0<after-before<45):return []
    if any(im is None for im in images):return []
    if not visible_chests(images[0]) or visible_chests(images[1]):return []
    r=TBHLog()
    r.update(images[0])
    return [e['loot'] for e in r.update(images[1]) if e.get('loot') and '宝箱' not in e['loot']]
