"""Local, read-only view of the game workers."""
import argparse
from datetime import datetime
import time

from . import automation


NAMES = {"deskrawl": "桌破", "tbh": "TBH", "throne": "挂机王座"}


def describe(game, cfg, state, live, now, idle):
    wanted = cfg[game]
    current = state.get(game, {})
    if not wanted["enabled"]:
        return "未启动"
    if not live:
        return "异常 · 调度器不在线，检查执行记录"
    if wanted["paused"]:
        return "用户已暂停"
    try:
        age = now - datetime.fromisoformat(state["updated_at"]).timestamp()
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        return "异常 · 无有效状态时间"
    if age > 15:
        return "异常 · 调度器状态超过 15 秒没有更新"
    detail = current.get("detail") or ""
    if current.get("hold"):
        return "需核对 · " + (detail or "请查看执行记录")
    if current.get("passive"):
        return "仅原生战斗 · " + (detail or "已停收")
    fields = [current.get("level"), current.get("phase")]
    if game=="throne" and automation.throne_frame_stale(current, now):
        fields.append("画面待重新核验")
    if current.get("bag_used") is not None:
        fields.append(f"背包 {current['bag_used']}/{current.get('capacity') or '?'}")
    due = current.get("next_at")
    owner = state.get("owner")
    if owner == game:
        fields.append("正在前台处理")
    elif due and due <= now:
        if owner:
            fields.append("等待另一款游戏完成")
        elif idle < cfg["settings"]["idle_seconds"]:
            fields.append(f"已到期，等待空闲 {cfg['settings']['idle_seconds']} 秒")
        elif now - due >= 180:
            fields.append("已逾期 3 分钟以上，检查前台权限和执行记录")
        else:
            fields.append("已到期，等待调度")
    elif due:
        label=(current.get("next_kind") or "检查") if game=="throne" else "收取"
        fields.append("下次" + label + " " + time.strftime("%H:%M:%S", time.localtime(due)))
    if detail and not (due and due <= now and "等待空闲" in detail):
        fields.append(detail)
    return " · ".join(filter(None, fields)) or "正在读取状态"


def report(folder=automation.ROOT):
    from .device import idle_seconds
    cfg = automation.config(folder)
    state = automation.read(folder / "status.json")
    live, now, idle = automation.running(folder), time.time(), idle_seconds()
    return tuple(f"{name}  {describe(game, cfg, state, live, now, idle)}"
                 for game, name in NAMES.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="显示当前状态后退出")
    args = parser.parse_args()
    previous, printed = None, 0
    if not args.once:
        print("本机只读监控 · 状态变化时显示，每分钟复报。Ctrl+C 退出监控，不停止助手。")
    while True:
        try:
            lines = report()
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            lines = ("无法读取本机状态，请检查配置和执行记录",)
        if lines != previous or time.monotonic() - printed >= 60:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), *lines, sep="\n", flush=True)
            previous, printed = lines, time.monotonic()
        if args.once:
            return
        time.sleep(3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
