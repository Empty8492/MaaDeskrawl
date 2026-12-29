"""Interactive development checks. Only accepts reversible in-game navigation and pickup."""
import argparse
import time
import json
from .device import Device, DATA, save
import cv2
import numpy as np

def capture_game(dev):
    arr=dev.frame()
    if dev.method!="FramePool" or arr[-115:].std()<9 or np.mean(arr[:220, :255])>14:
        raise RuntimeError("游戏画面不完整或不是独立游戏帧")
    return arr

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('label')
    ap.add_argument('action',nargs='?',choices=['I','M','C','J','SPACE','ESC','hover','observe'],default='observe')
    ap.add_argument('xy',nargs='*',type=int)
    ap.add_argument('--wait',type=float,default=.7)
    args=ap.parse_args()
    dev=Device(control=args.action!='observe')
    time.sleep(.24)
    before=capture_game(dev)
    print("front",dev.front(),"center",dev.origin,"mean",round(before.mean(),1),flush=True)
    if args.action!='observe':
        save(DATA/'probe'/(args.label+'_before.png'),before)
    if args.action=='hover':
        dev.hover(args.xy)
    elif args.action!='observe':
        dev.key(args.action)
    time.sleep(args.wait)
    frame=capture_game(dev)
    if args.xy: print("point owned",dev.owns(args.xy))
    print("front",dev.front(),"shape",frame.shape,"mean",round(frame.mean(),1))
    save(DATA/'probe'/(args.label+'.png'),frame)
    save(DATA/'probe'/(args.label+'_small.png'),cv2.resize(frame,(960,534),interpolation=cv2.INTER_AREA))
if __name__=='__main__':
    main()
