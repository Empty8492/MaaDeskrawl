"""Grey 4 round trip. Never click a button without a fresh, independent visual check."""
from __future__ import annotations
import time
import uuid
import re
import cv2
import numpy as np

from . import vision as vis
from .device import Blocked, DATA, save
from .farm import pause, stamp, TARGET
from .mapnav import analyze

PARK=(1216,661)
DRAG=(1235,482,723,910)

def right_panel(frame):
    return (vis.near(frame,'banktitle',1184,642,4,.89) and
            vis.near(frame,'take',990,1021,4,.82) and vis.near(frame,'store',1087,1022,4,.77)
            and vis.near(frame,'bankfoot',1169,1019,4,.86))

def storage(frame):
    return vis.role(frame) and right_panel(frame)

def channel(frame):
    # Two continuous black rows and two bright parallel edges, unaffected by
    # the moving progress fill. The position is relative to the client frame.
    area=frame[1031:1049,898:1020]
    if area.shape[:2]!=(18,122):return False
    means=area.mean(axis=(1,2))
    return any(means[i:i+2].max()<12 and means[i+2]>90 and means[i+11]>90
               for i in range(5))

def animated_battle(first,second):
    if not vis.lava(first) or not vis.lava(second):return False
    # A black loading screen, map card, or static hero alone cannot count.
    region=cv2.absdiff(first[880:1020,984:1530],second[880:1020,984:1530])
    return bool((region.max(axis=2)>38).mean()>.095)

def _panned_grocer(frame,center):
    """Verify the post-shop camera using the roof, snow and vault together."""
    x,y=center
    point=(x-29,y+139)
    def smooth_match(name,cx,cy,minimum,*,right_edge=False):
        ref=vis.template(name)
        h,w=ref.shape[:2]
        left,top=cx-w//2,cy-h//2
        patch=frame[top:top+h,left:left+w]
        if patch.shape!=ref.shape:return False
        if right_edge:
            patch,ref=patch[:,-18:],ref[:,-18:]
            if cv2.absdiff(patch,ref).mean()>16:return False
        def blur(im):return cv2.GaussianBlur(im,(5,5),0)
        return cv2.matchTemplate(blur(patch),blur(ref),cv2.TM_CCOEFF_NORMED)[0,0]>=minimum
    snow=frame[y+181:y+213,x-132:x+99,0]
    if (snow.shape!=(32,231) or (snow>150).mean()<.65
            or not smooth_match('shop-roof',x,y,.85)):
        return None
    if (smooth_match('arrival-vault',x-26,y+143,.93) or chest_hover(frame,point)):
        return point
    # The hero can stand in front of the lid after storage. Require both
    # the exposed vault edge and the memorial across the snowy square.
    if smooth_match('arrival-vault',x-26,y+143,.93,right_edge=True):
        from .rift_vision import statue
        monument=statue(frame)
        if monument and monument[0]>x+300:
            return point
    return None


def market_vault(frame):
    """Non-winter town. Locate the pair of canopies, both tiled roofs and paving.

    The projected chest position is only a hover candidate. Opening storage
    still requires the storage tooltip at that point in two separate frames.
    """
    if frame.shape[:2] != (1068,1920):
        return None
    strip=cv2.cvtColor(frame[768:905],cv2.COLOR_BGR2HSV)
    violet=cv2.inRange(strip,(131,46,54),(164,168,199))
    if cv2.countNonZero(violet)<3500:
        return None
    blue=cv2.inRange(strip,(85,33,58),(112,180,201))
    kernel=np.ones((6,6),np.uint8)
    def canopies(mask):
        closed=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,kernel)
        return [int(x+w//2) for x,y,w,h,n in cv2.connectedComponentsWithStats(closed)[2][1:]
                if 90<=w<=167 and 66<=h<=113 and 14<=y<=46 and 4300<n<13000]
    left,right=canopies(violet),canopies(blue)
    pairs=[(x,y) for x in left for y in right if 141<=y-x<=179]
    if len(pairs)!=1:
        return None
    _,b=pairs[0]
    x=b+231
    if not 470<=x<=1680:
        return None
    def tile(l,t,r,bottom):
        blue,green,red=cv2.split(frame[t:bottom,x+l:x+r].astype(np.int16))
        return ((red>green+4)&(green>blue+5)&(blue>19)&(red<174)).mean()
    if (tile(-105,816,30,866)<.74 or tile(117,819,232,864)<.73
            or tile(-223,983,45,1012)<.43
            or (frame[715:758,x-210:x+29].max(axis=2)<30).mean()<.85):
        return None
    # Silver vertical straps on the lid, separate from the tiled roof.
    lid=frame[917:945,x-53:x+54]
    light=(lid.min(axis=2)>110).sum(axis=0)
    bands=np.flatnonzero(light>=6)
    if (len(bands)<5 or np.ptp(bands)<32) and not chest_hover(frame,(x,940)):
        return None
    return x,940


def roof(frame):
    point=market_vault(frame)
    if point is not None:
        return point
    strength, center=vis.locate(frame,'snowroof',(300,730,1170,911))
    if strength<.73 or center is None:
        # The camera pans after the hero walks to the grocer. The roof and
        # surrounding snow are independently checked before a chest hover.
        match,p=vis.locate(frame,'shop-roof',(850,733,1390,839))
        if match<.80 or p is None:
            if p is not None and match>=.74:
                confirmed=_panned_grocer(frame,p)
                if confirmed:return confirmed
            # On the route from the login spawn the vault is viewed head-on.
            # Require the matching chest as well as the roof at this angle.
            if (vis.near(frame,'arrival-roof',923,777,4,.91)
                    and vis.near(frame,'arrival-vault',942,902,4,.91)
                    and (frame[969:997,875:1094,0]>150).mean()>.65):
                return (975,927)
            return None
        x,y=p[0]-32,p[1]+114
        if match<.87:
            # The walking camera can change the roof's subpixel alignment.
            # Require the chest to be independently visible at its exact offset.
            h,w=vis.template('merchant-chest').shape[:2]
            l,t=x-w//2,y-h//2
            score,point=vis.locate(frame,'merchant-chest',(l-3,t-3,l+w+3,t+h+3))
            chest_ok=score>=.84 and point and max(abs(point[0]-x),abs(point[1]-y))<=3
            # Hover lights the lid and overlays part of the chest. Only its
            # anchored storage tooltip can substitute for the unlit artwork.
            if not chest_ok and not chest_hover(frame,(x+3,y+25)):
                # The player stands over the left side of the chest after
                # storage. Confirm the exposed right edge and roof together.
                ref=vis.template('merchant-chest')[:,2*w//3:]
                edge=frame[t:t+h,l+2*w//3:l+w]
                roof_ref=vis.template('shop-roof')
                rh,rw=roof_ref.shape[:2]
                rl,rt=p[0]-rw//2,p[1]-rh//2
                actual=frame[rt:rt+rh,rl:rl+rw]
                def similar(a,b,minimum):
                    if a.shape!=b.shape:return False
                    smooth=lambda im:cv2.GaussianBlur(im,(5,5),0)
                    return cv2.matchTemplate(smooth(a),smooth(b),cv2.TM_CCOEFF_NORMED)[0,0]>=minimum
                if not similar(actual,roof_ref,.91) or not similar(edge,ref,.925):
                    return None
        if (frame[y+67:y+99,x-100:x+131,0]>150).mean()<.45:return None
        return x+3,y+25
    x,y=center
    zone=frame[y+139:y+180,x-207:x+175]
    if not zone.size or (zone[:,:,0]>139).mean()<.33:return None
    return (x-70,y+117)

def chest_hover(frame,point):
    x,y=point
    score,center=vis.locate(frame,'chest_tip',(x-50,y-91,x+54,y-17))
    if score>.83:
        return True
    # A flame can light the area behind the storage label. Match the
    # white lettering independently at the same position, not the glow.
    if score<.74 or not center or abs(center[0]-x)>18 or not 42<=y-center[1]<=70:
        return False
    ref=vis.template('chest_tip')
    h,w=ref.shape[:2]
    l,t=center[0]-w//2,center[1]-h//2
    patch=frame[t:t+h,l:l+w]
    if patch.shape!=ref.shape:
        return False
    mask=lambda bgr:(bgr.min(axis=2)>140).astype(np.uint8)
    return bool(cv2.matchTemplate(mask(patch),mask(ref),cv2.TM_CCOEFF_NORMED)[0,0]>.83)


def uncover_difficulty(dev,frame,info):
    """Move off a map tooltip. This alone never confirms a node or difficulty."""
    if not info['map']:
        return False
    if info['inferno']:
        # A neighbouring pin can obscure both terrain anchors even when
        # the difficulty itself remains readable. Only move, then re-scan.
        if (info.get("node", False) is None and not info.get("pan")
                and not info.get("gray4") and not info.get("hover4")
                and vis.locate(frame,'nodehover',(530,355,1390,970))[0]>.82
                and dev.owns((959,390))):
            dev.hover((959,390))
            pause(.45)
            return True
        return False
    from .mapnav import _hovering_gray4
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    if (dev.owns((959,390)) and
            ((vis.locate(frame,'nodehover',(359,230,1030,537))[0]>.82
              and _hovering_gray4(frame,gray,(410,268,999,517))) or _map_tooltip(gray))):
        dev.hover((959,390))
        pause(.45)
        return True
    return False


def _map_tooltip(gray):
    from .mapnav import _template
    area=gray[316:590,380:1100]
    pts=[]
    for key in ("hover_materials","hover_drops"):
        ref=_template(key)
        if ref is None or area.shape[0]<ref.shape[0] or area.shape[1]<ref.shape[1]:
            return False
        _,score,_,point=cv2.minMaxLoc(cv2.matchTemplate(area,ref,cv2.TM_CCOEFF_NORMED))
        if score<.80:
            return False
        pts.append(point)
    return abs(pts[1][0]-pts[0][0]-151)<=2 and abs(pts[0][1]-pts[1][1])<=3


def corner_pin(info):
    node=info.get("node")
    return bool(node and info.get("inferno") and not info.get("gray4")
                and 530<=node[0]<=913 and 374<=node[1]<=588)

def page(frame):
    return highlighted_page(frame) if storage(frame) else None

def highlighted_page(frame):
    if not right_panel(frame):return None
    found=[]
    for idx in range(8):
        x=1001+39*idx
        patch=frame[968:1010,x-19:x+19].astype(np.int16)
        b,g,r=cv2.split(patch)
        if np.count_nonzero((r>140)&(g>125)&(b<78))>35:found.append(idx+1)
    return found[0] if len(found)==1 else None

def tab_visible(frame,num):
    return storage(frame) and 1<=num<=8 and vis.near(frame,f'tab{num}',994+39*(num-1),981,6,.87)

def page_count(frame,reader):
    crop=cv2.cvtColor(frame[978:1000,1406:1458],cv2.COLOR_BGR2GRAY)
    txt,score=reader._ocr([cv2.resize(crop,(156,66),interpolation=cv2.INTER_CUBIC)])[0]
    m=re.fullmatch(r'(\d{1,2})/50',txt.strip())
    return int(m[1]) if m and score>=.87 and int(m[1])<=50 else None

def read_storage(frame,reader):
    if not storage(frame):return None
    bag=vis.scan_grid(frame,499,767)
    cells=vis.scan_grid(frame,1009,733,5)
    tab=page(frame)
    if tab is None or bag.count is None or vis.counter(frame,reader)!=bag.count:return None
    count=page_count(frame,reader)
    if count is None:count=cells.count
    if count is None or (cells.count is not None and abs(count-cells.count)>2):return None
    return dict(bag=bag.count,occupied=count,page=tab)

def confirmed_full(pages):
    return len(pages)==8 and all(pages.get(str(i))==50 for i in range(1,9))

class Town:
    def __init__(self,app):
        self.app=app
        self.dev=app.dev
        self.last_attempt=0
        self.stuck_since=None

    @property
    def s(self):return self.app.session

    def advance(self,to,**updates):
        self.s.update(updates,stage=to,stage_at=time.time())
        self.app.persist()
        self.app.db.event("stage",dict(stage=to,trip=self.s['id'],**updates))
        self.stuck_since=None

    def wait_state(self,why):
        if self.stuck_since is None:self.stuck_since=time.monotonic()
        if time.monotonic()-self.stuck_since>60:
            self.hold(why)
            return
        raise Blocked(why)

    def hold(self,why):
        self.app.evidence_frame('paused-'+self.s['stage'],self.app.frame())
        self.app.db.note("停止输入，保留现场 · "+why)
        self.advance('hold',hold_reason=why,previous=self.s['stage'])

    def step(self):
        stage=self.s['stage']
        if stage=='hold':
            self.app.status('需核对现场',self.s['hold_reason'])
            pause(5)
            return
        if stage=='native':
            self.app.passive=True
            self.app.status('仓满 · 原生续战','已停止收存，不再发送游戏输入')
            pause(8)
            return
        self.app.status({'full':'核对满包','return':'返回维尔达克之城','town':'雪城收取',
                         'sell':'先卖后存 · 核对新进包装备',
                         'bank':'核对仓库','deposit':'复核入库','recheck':'复查马车卸货',
                         'map':'寻找灰烬之冠 4','enter':'核实重进目标','arrival':'等待灰 4 开战'}[stage],
                        self.s.get('reason','只核验本趟白名单物品，逐件存入'))
        frame=self.app.frame()
        getattr(self,'do_'+stage)(frame)

    def do_full(self,frame):
        if not self.app.battlefield(frame) or vis.overlay(frame):return self.wait_state("等待满包战斗画面")
        if not vis.role(frame):
            if frame[365:658,520:850].mean()>6:return self.wait_state('等待背包可用')
            self.dev.key('I');pause(.7);return
        grid=vis.bag(frame)
        expected=self.s.get('requested_size',60) if self.s.get('trial') else 60
        if not grid or grid.count!=expected or vis.counter(frame,self.app.reader)!=expected:
            return self.wait_state('满包复核尚未通过')
        if not self.app.trusted:
            self.app.check_map()
            return
        self.dev.key('I')
        pause(.65)
        f=self.app.frame()
        if vis.role(f) or vis.overlay(f):return self.wait_state('等待物品栏关闭')
        if vis.combat_log(f):
            self.dev.key('C');pause(.65)
        self.advance('return',returns=0,last_return=0)

    def do_return(self,frame):
        if roof(frame):
            self.app.evidence_frame('town',frame)
            self.advance('sell',returned=True)
            return
        if channel(frame) or time.time()-self.s['last_return']<12:return
        if not vis.lava(frame) or vis.overlay(frame) or vis.role(frame) or vis.combat_log(frame):
            return self.wait_state("回城读条或场景不明")
        if self.s['returns']>=3:return self.hold('回城连续被打断')
        if self.s['returns']:
            pause(.8)
            check=self.app.frame()
            if not animated_battle(frame,check) or channel(check) or vis.overlay(check):
                return self.wait_state("回城状态不明，不重发 R")
        self.s['returns']+=1
        self.s['last_return']=time.time()
        self.app.persist()
        self.dev.key('R')
        pause(5.6)

    def do_sell(self,frame):
        from .merchant import settle
        settle(self,frame)

    def do_town(self,frame):
        # With a full inventory the chest under the pointer becomes an occupied
        # bag slot as soon as the two panels open. Its tooltip masks the title.
        if right_panel(frame) and not storage(frame) and self.dev.owns(PARK):
            self.dev.hover(PARK)
            pause(.48)
            frame=self.app.frame()
        if storage(frame):self.s.pop("stash_pages",None);self.advance("bank");return
        point=roof(frame)
        if point is None:return self.wait_state('未识别雪城储物箱')
        anchor=point
        if market_vault(frame)==anchor:
            # The hero stands over the centre of the lid after a deposit.
            # Probe its right half, keeping the old tooltip and ownership checks.
            point=(anchor[0]+18,anchor[1]-9)
        self.dev.hover(point)
        pause(.28)
        f=self.app.frame()
        if not chest_hover(f,point):return self.wait_state("尚未出现储物箱悬停文字")
        def still_chest(view):
            now=roof(view)
            return (now is not None and max(abs(a-b) for a,b in zip(now,anchor))<=3
                    and chest_hover(view,point) and not vis.overlay(view))
        self.dev.click(point,still_chest)
        pause(.7)
        f=self.app.frame()
        if right_panel(f) and self.dev.owns(PARK):
            self.dev.hover(PARK)
            pause(.4)
            f=self.app.frame()
        if storage(f):
            self.s.pop('stash_pages',None)
            self.advance('bank')
        else:return self.wait_state("等待储物箱面板")

    def stable_bank(self):
        self.dev.hover(PARK)
        pause(.28)
        im=self.app.frame()
        before=read_storage(im,self.app.reader)
        pause(.46)
        image=self.app.frame()
        now=read_storage(image,self.app.reader)
        if before is None or now!=before:
            raise Blocked("仓库页码、背包网格或计数未稳定")
        return image,now

    def available_pages(self,initial,label):
        """Measure page utilization from visible counters. Never move an item to inspect it."""
        pages={str(initial['page']):initial['occupied']}
        first=self.app.frame()
        if page(first)!=initial['page']:raise Blocked('扫描前仓页已经变化')
        save(self.app.evidence/f'{label}-page{initial["page"]}.png',first[625:1068,965:1474])
        order=[p for p in range(1,9) if p!=initial['page']]
        for num in order:
            f=self.app.frame()
            if not storage(f):raise Blocked('仓库窗口已变化')
            if not tab_visible(f,num):continue
            xy=(1001+39*(num-1),989)
            self.dev.click(xy,lambda i:tab_visible(i,num))
            pause(.25)
            a=self.app.frame()
            if page(a)!=num:
                self.dev.hover(PARK)
                pause(.42)
                a=self.app.frame()
            if page(a)!=num:raise Blocked('未确认切到目标仓页')
            v1=page_count(a,self.app.reader)
            pause(.22)
            b=self.app.frame()
            if not storage(b) or page(b)!=num:raise Blocked('仓页未稳定')
            v2=page_count(b,self.app.reader)
            grid=vis.scan_grid(b,1009,733,5)
            if v1==v2 and v1 is not None and (grid.count is None or abs(v1-grid.count)<=2):
                pages[str(num)]=v2
            elif grid.count is not None and grid.count in (v1,v2):pages[str(num)]=grid.count
            vis_image=b[625:1068,965:1474]
            save(self.app.evidence/f'{label}-page{num}.png',vis_image)
        self.app.db.event('pages',dict(trip=self.s['id'],label=label,pages=pages))
        return pages

    def change_page(self,num):
        if page(self.app.frame())==num:return
        self.dev.click((1001+39*(num-1),989),lambda v:tab_visible(v,num))
        pause(.55)
        if page(self.app.frame())!=num:raise Blocked('仓库切页待核')

    def do_bank(self,frame):
        from .stash import run_bank
        return run_bank(self,frame)

    def do_deposit(self,frame):
        """Older versions persisted this stage before a bulk action. No replay."""
        current=read_storage(frame,self.app.reader) if storage(frame) else None
        latest=(f"可见第 {current['page']} 页 {current['occupied']}/50，背包 {current['bag']}/60"
                if current else "目前无法辨认仓库计数")
        self.hold('旧版存入进度仅作现场核对；'+latest+'。没有再次发送物品操作。')

    def close_bank(self,im,info):
        if not storage(im):return self.wait_state('等待关闭储物箱')
        self.s['after']=info['bag']
        self.dev.key('ESC')
        self.advance('recheck',empty_checks=0)
        pause(.8)

    def do_recheck(self,frame):
        if storage(frame):
            self.dev.key("ESC")
            pause(.8)
            return
        if self.s.get('no_space'):
            self.advance('map');return
        if roof(frame) and not vis.role(frame):
            self.s['confirmed_town']=True
            self.dev.key('I');pause(.66)
            frame=self.app.frame()
        g=vis.bag(frame)
        if g is None or g.count is None or not self.s.get('confirmed_town') or vis.lava(frame):
            return self.wait_state("补收前等待雪城背包")
        self.dev.key('SPACE')
        pause(.85)
        after=self.app.frame()
        post=vis.bag(after)
        if not post or post.count is None or post.count!=vis.counter(after,self.app.reader):
            return self.wait_state("等待马车和地面补收")
        from .desk_harvest import changes as inventory_changes
        if post.count>=self.s['after'] and inventory_changes(frame,after,self.app.reader):
            self.s["batch"]=self.s.get("batch",0)+1
            self.app.record_harvest(frame,after)
            self.dev.key('I');pause(.72)
            if self.s["batch"]>5:return self.hold("补收次数异常")
            self.advance('sell')
            return
        if post.count!=self.s['after']:return self.hold("补收时背包出现未知变化")
        self.s['empty_checks']+=1
        if self.s['empty_checks']<3:
            pause(1.1)
            return
        self.dev.key("I");pause(.65)
        self.advance("map")

    def do_map(self,frame):
        info=analyze(frame)
        if not info['map']:
            if not roof(frame):return self.wait_state('等待雪城或地图')
            self.dev.key('M');pause(.8)
            frame=self.app.frame()
            info=analyze(frame)
        if uncover_difficulty(self.dev,frame,info):
            frame=self.app.frame()
            info=analyze(frame)
        if not info['inferno']:return self.wait_state("不是炼狱世界地图")
        if info['gray4'] and info['go']:
            self.advance('enter');return
        centered=info.get('snowtown') or vis.near(frame,'townname',894,697,6,.89)
        if centered or info.get('pan'):
            if self.s.get('pans',0)>=4:return self.hold("多次平移后仍未定位目标")
            if centered:
                x,y,x2,y2=DRAG
            else:
                dx,dy=info['pan']
                x,y=959-165*dx,676-120*dy
                x2,y2=959+165*dx,676+120*dy
            self.dev.hover((x,y))
            if not self.dev.owns((x,y)) or not self.dev.owns((x2,y2)) or not analyze(self.app.frame())['inferno']:
                return self.wait_state("拖动区域不是游戏地图")
            self.dev.check()
            self.s['pans']=self.s.get('pans',0)+1
            self.app.persist()
            if not self.dev.ctrl.post_swipe(x,y,x2,y2,620).wait().succeeded:
                return self.wait_state("地图拖动未确认")
            self.dev.sent()
            pause(1.5)
            frame=self.app.frame()
            info=analyze(frame)
            # A long intervening lease for another game is not a map
            # timeout. A new verified direction is progress within the cap.
            if info['inferno'] and info.get('pan') and not info.get('node'):
                self.stuck_since=None
                self.app.status("寻找灰烬之冠 4","已核实下一段平移方向")
                return
        pos=info['node']
        if not info['inferno'] or not pos:return self.wait_state('地图中未定位灰 4')
        # A tooltip at the upper left can cover both difficulty anchors.
        # Recenter once, and locate the pin afresh before even hovering it.
        if corner_pin(info):
            if self.s.get('corner_adjusted'):
                return self.wait_state("灰 4 标记仍遮挡难度，未重复拖动")
            # Start to the right of the volcanic nodes. A handle over a
            # nearby pin would raise another tooltip above the difficulty.
            start,end=(1028,642),(1348,858)
            # In the east-coast route this handle can be on Gray Crown 2,
            # 212 px right and 198 px below the target on the native map.
            if abs(pos[0]+212-start[0])<40 and abs(pos[1]+198-start[1])<40:
                start,end=(1028,725),(1348,941)
            self.dev.hover(start)
            check=analyze(self.app.frame())
            if (not self.dev.owns(start) or not self.dev.owns(end)
                    or not corner_pin(check) or check['node']!=pos):
                return self.wait_state("灰 4 标记移动，等待重新核对")
            self.dev.check()
            self.s['corner_adjusted']=True
            self.app.persist()
            if not self.dev.ctrl.post_swipe(*start,*end,620).wait().succeeded:
                return self.wait_state("灰 4 标记平移未确认")
            self.dev.sent()
            pause(1.5)
            frame=self.app.frame()
            info=analyze(frame)
            pos=info['node']
            if not info['inferno'] or not pos or corner_pin(info):
                return self.wait_state("等待灰 4 标记离开难度栏")
        self.s.pop('corner_adjusted',None)
        self.app.evidence_frame('node',frame)
        self.dev.hover(pos)
        pause(.25)
        def intended(view):
            hovered=analyze(view)
            return hovered['inferno'] and hovered['hover4'] and vis.locate(
                view,'nodehover',(max(0,pos[0]-200),max(0,pos[1]-218),
                                  min(1386,pos[0]+200),min(966,pos[1]+205)))[0]>.82
        if not intended(self.app.frame()):return self.wait_state('灰 4 悬停标题未核实')
        self.dev.click(pos,intended)
        pause(.62)
        next_im=self.app.frame()
        if not analyze(next_im)['gray4']:return self.wait_state('点选后未见灰 4 详情')
        self.advance('enter')

    def travel_interrupted(self,frame):
        return False

    def do_enter(self,frame):
        info=analyze(frame)
        if not (info['inferno'] and info['gray4'] and info['go']):
            return self.wait_state('等待灰 4 前往按钮')
        self.app.evidence_frame('travel',frame)
        point=info['go']
        def same(view):
            state=analyze(view)
            return state['inferno'] and state['gray4'] and state['go']==point
        self.dev.click(point,same,lambda:self.advance('arrival'))
        for _ in range(8):
            f=self.app.frame()
            if self.travel_interrupted(f):
                return
            if vis.near(f,'enter-name',788,849,8,.8):
                self.app.evidence_frame('area-title',f)
                break
            pause(.31)
        pause(4.5)

    def do_arrival(self,frame):
        if not vis.lava(frame) or vis.overlay(frame):return self.wait_state('等待服务器确认进图，不重复点前往')
        pause(.82)
        if not animated_battle(frame,self.app.frame()):return self.wait_state('等待新战斗动画')
        self.app.check_map()
        f=self.app.frame()
        if not vis.lava(f):return self.wait_state('等待灰 4 战场')
        self.app.evidence_frame("reentry",f)
        self.finish_arrival(f)

    def finish_arrival(self,f):
        receipts=self.s.get('receipts',[])
        if self.s.get('no_space') and not (receipts and self.app.last_count<=self.s['initial']):
            self.app.passive=True
            self.advance('native')
            self.app.db.note("仓满，已回到灰 4。游戏继续使用原生重复关卡。")
            return
        observed=any(r['freed']>0 and (r['increase']>0 or (
            len(r.get('pages_before',{}))==len(r.get('pages_after',{}))==8 and
            r['pages_after']==r['pages_before'] and r['after']['bag']<=self.s.get('initial',5))) for r in receipts)
        single_receipts=bool(receipts) and all('destination' in r and r.get('freed')==1 for r in receipts)
        kept_with_space=(self.s.get('stash_reviewed') is True and
                         type(self.app.last_count) is int and self.app.last_count<60)
        if not self.s.get('returned') or not (observed or single_receipts or kept_with_space):
            return self.hold("未能核实本趟整理与背包余量")
        duration=round(time.time()-self.s['start'])
        units=sum(r['units'] for r in receipts) if all(type(r.get('units')) is int for r in receipts) else None
        summary=dict(map=self.s.get("map",TARGET),mode=self.s.get("mode"),stored_slots=sum(r['freed'] for r in receipts),stored_items=units,
                     stash_reviewed=self.s.get('stash_reviewed',False),stash_skipped=self.s.get('stash_skipped',[]),
                     sold=self.s.get('sold',[]),opened=self.s.get('opened',[]),trial=self.s.get('trial',False),
                     returned=True,reentered=True,evidence=str(self.app.evidence),duration=duration,
                     batches=[r for r in receipts if r['freed']],receipts=receipts,finished=stamp())
        self.app.db.finish_trip(summary,self.s['id'])
        if self.s.get('no_space'):
            self.app.passive=True
            self.advance('native')
            self.app.db.note("本趟收存已完成，仓库现已满，交回原生重复关卡。")
            return
        self.app.session=dict(id=uuid.uuid4().hex,start=time.time(),initial=self.app.last_count,stage='farm',
                              protected_baseline=self.s.get('protected_baseline'))
        self.app.evidence=DATA/'trips'/self.s['id']
        self.app.evidence.mkdir(exist_ok=True,parents=True)
        self.app.last_grid=None
        self.app.last_frame=None
        self.app.runreader.update(f)
        self.app.persist()
        self.stuck_since=None
