from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from deskrawl.monitor import describe, report


class MonitorTests(TestCase):
    def setUp(self):
        self.config = {"settings": {"idle_seconds": 50}, "deskrawl": {"enabled": True, "paused": False}}
        self.now = datetime.now().timestamp()
        self.worker = {"level": "T50", "bag_used": 0, "capacity": 60, "next_at": self.now - 300}
        self.state = {"updated_at": datetime.fromtimestamp(self.now).isoformat(), "deskrawl": self.worker}

    def view(self, live=True, idle=80):
        return describe("deskrawl", self.config, self.state, live, self.now, idle)

    def test_wait_is_distinct_from_failure(self):
        self.assertIn("等待空闲", self.view(idle=12))
        self.assertIn("已逾期", self.view())
        self.state["owner"] = "tbh"
        self.assertIn("等待另一款游戏", self.view())
        self.state["owner"] = "deskrawl"
        self.assertIn("正在前台处理", self.view())
        self.assertIn("背包 0/60", self.view())
        self.worker.update(hold=True, detail="入库差额待核")
        self.assertIn("需核对 · 入库差额待核", self.view())

    def test_offline_and_stale(self):
        self.assertIn("不在线", self.view(live=False))
        self.state["updated_at"] = datetime.fromtimestamp(self.now - 30).isoformat()
        self.assertIn("没有更新", self.view())
        self.config["deskrawl"]["paused"] = True
        self.assertIn("用户已暂停", self.view())

    def test_fresh_clone_does_not_create_runtime(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "empty"
            self.assertEqual(report(root), ("桌破  未启动", "TBH  未启动", "挂机王座  未启动"))
            self.assertFalse(root.exists())
