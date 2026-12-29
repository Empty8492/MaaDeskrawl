"""Project Interface v2 entry. The controller is shared with the standalone user workflow."""
from pathlib import Path
import subprocess
import sys

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deskrawl.control import active, start, resume, RUNTIME

@AgentServer.custom_action("GrayController")
class GrayController(CustomAction):
    def run(self,context,argv):
        RUNTIME.mkdir(exist_ok=True)
        task=argv.node_name
        if task=="StartGray":
            print(start(),flush=True)
            return active()
        if task=="OpenBoard":
            subprocess.Popen([str(ROOT/'.venv/Scripts/pythonw.exe'),'-m','deskrawl.dashboard'],cwd=ROOT)
        elif task=="SuspendGray":
            (RUNTIME/'PAUSE').touch()
        elif task=="ResumeGray":
            print(resume(),flush=True)
            return active() and not (RUNTIME/'PAUSE').exists()
        elif task=="StopGray":
            (RUNTIME/'STOP').touch()
        else:
            return False
        return True

if __name__=='__main__':
    if len(sys.argv)<2:raise SystemExit("请由 MFAAvalonia 启动")
    AgentServer.start_up(sys.argv[-1])
    AgentServer.join()
    AgentServer.shut_down()
