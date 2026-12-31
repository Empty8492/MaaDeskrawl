"""Exercise the real threads/commands without opening any application or recording real input."""
import tempfile
from contextlib import ExitStack
from pathlib import Path
import time
import threading
import unittest
from unittest.mock import patch, Mock
import numpy as np

from deskrawl import automation, focus, scheduler


class Supervisor(unittest.TestCase):
    def test_two_picks_pauses_restore_and_lock(self):
        # Simulate concurrent captures and verify that input leases cannot overlap.
        history=[]
        state={"fg":45,"ticks":1,"working":0,"overlap":False}
        user=Mock()
        user.FindWindowExW.return_value=0
        user.GetForegroundWindow.side_effect=lambda:state['fg']
        user.GetAsyncKeyState.return_value=0
        user.IsWindow.return_value=user.IsWindowVisible.return_value=True
        user.IsIconic.return_value=False
        user.SetForegroundWindow.side_effect=lambda h:state.update(fg=h)
        class Dev:
            def __init__(self, game, guard, **kw):
                self.guard=guard
                self.hwnd=self.pid={"Deskrawl":11,"TaskBarHero":22}[game]
            def front(self):
                return state["fg"]==self.hwnd
            def frame(self):
                return np.zeros((6,6,3),dtype=np.uint8)
        class Worker:
            def __init__(self,g,dev,emit):
                self.dev=dev
                self.g=g
                self.state={}
            def observe(self,frame,mode):
                self.state["mode"]=mode
            def priority(self):return 0
            def act(self,due):
                self.dev.guard.check(self.dev)
                state['working']+=1
                if state['working']>1:state['overlap']=True
                history.append((self.g,state["fg"],due))
                state["ticks"]+=1
                self.dev.guard.sent()
                time.sleep(.03)
                state['working']-=1
                return True

        with ExitStack() as stack:
            folder=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            for module,key,value in [(scheduler,'ROOT',folder),(scheduler,'USER',user),
                            (scheduler,'Device',Dev),(scheduler,'worker_for',Worker),
                            (scheduler,'idle_seconds',lambda:60),
                            (focus,'USER',user),(focus,'idle_seconds',lambda:60),
                            (focus,'pointer',lambda:(0,0)),(focus,'process_id',lambda h:h),
                            (focus,'input_stamp',lambda:state['ticks'])]:
                stack.enter_context(patch.object(module,key,value))
            settings=automation.config(folder)
            automation.change(settings,'start-both')
            automation.atomic(folder/'config.json',settings)
            run=scheduler.Scheduler()
            thread=threading.Thread(target=run.loop,daemon=True)
            thread.start()
            def wait(condition,timeout=6):
                until=time.monotonic()+timeout
                while time.monotonic()<until and not condition():time.sleep(.02)
                self.assertTrue(condition(),history)
            try:
                wait(lambda:len(history)>=2 and state['fg']==45)
                self.assertCountEqual(history,[("deskrawl",11,True),("tbh",22,True)])
                self.assertFalse(state["overlap"])
                automation.change(settings,"pause-deskrawl")
                automation.atomic(folder/'config.json',settings)
                wait(lambda:automation.read(folder/"status.json")["deskrawl"].get("next_at")==None)
                self.assertIsNotNone(automation.read(folder/"status.json")["tbh"]["next_at"])
                self.assertEqual(len(history),2)
            finally:
                automation.change(settings,"stop-both")
                automation.atomic(folder/'config.json',settings)
                thread.join(6)
            self.assertFalse(thread.is_alive())
            self.assertIsNone(automation.read(folder/"status.json")["pid"])
