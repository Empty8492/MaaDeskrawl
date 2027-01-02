"""Current-user Windows launchers for the outbound web synchronization process."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time
import winreg


_PROJECT = Path(__file__).resolve().parents[1]
if not __package__:
    # Windows runs the registered script with an unrelated working directory.
    sys.path.insert(0, str(_PROJECT))

from deskrawl import automation, web_agent, web_auth


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "MaaDeskrawlWebSync"
_DRAIN_SECONDS = 120


def _launch_args() -> list[str]:
    return [str(_PROJECT / ".venv" / "Scripts" / "pythonw.exe"), "-B", "-X", "utf8",
            str(Path(__file__).resolve()), "on-login"]


def _run_command() -> str:
    python, *flags, script, command = _launch_args()
    return f'"{python}" {" ".join(flags)} "{script}" {command}'


def _registration() -> tuple[str, int] | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            return winreg.QueryValueEx(key, _RUN_VALUE)
    except FileNotFoundError:
        return None


def _set_registration(value: tuple[str, int] | None) -> None:
    if value is None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, _RUN_VALUE)
        except FileNotFoundError:
            pass
    else:
        command, kind = value
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _RUN_VALUE, 0, kind, command)


def _announce(message: str, *, error=False) -> None:
    stream = sys.stderr if error else sys.stdout
    if stream is not None:
        print(message, file=stream)


def _start() -> int:
    folder = web_agent._CONSOLE
    with automation.locked(folder):
        web_agent._device(folder)
        web_auth.generation(folder)
        args = _launch_args()
        if not Path(args[0]).is_file():
            raise web_agent.BridgeError("请先运行安装依赖.cmd")
        command = _run_command()
        if len(command) > 260:
            raise web_agent.BridgeError("项目目录路径过长，请移到较短的目录后设置自启")
        previous = _registration()
        registration = (command, winreg.REG_SZ)
        _set_registration(registration)
        try:
            subprocess.Popen(
                args, cwd=_PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError:
            _set_registration(previous)
            raise
    _announce("已请求启动网页同步，并启用当前 Windows 用户登录后自启。")
    return 0


def _connect() -> int:
    folder = web_agent._CONSOLE
    device = web_agent._device(folder, optional=True)
    if device == "company":
        raise web_agent.BridgeError("本机已绑定为公司设备，请使用启动网页同步.cmd")
    if device is None:
        result = web_agent.main(["pair"])
        if result:
            return result
        if web_agent._device(folder, optional=True) != "home":
            raise web_agent.BridgeError("家里电脑尚未配对成功")
    return _start()


def _stop() -> int:
    folder = web_agent._CONSOLE
    # Use a separate lock from the game scheduler and keep the stop request graceful.
    with automation.locked(folder):
        try:
            if _registration() == (_run_command(), winreg.REG_SZ):
                _set_registration(None)
        finally:
            result = web_agent.main(["stop"])
    if result == 0:
        _announce("已取消此目录的网页同步登录自启。")
    return result


def _on_login() -> int:
    registration = (_run_command(), winreg.REG_SZ)
    stop = web_agent._CONSOLE / web_agent._STOP_FILE
    limit = time.monotonic() + _DRAIN_SECONDS
    while _registration() == registration and stop.exists():
        try:
            with web_agent._exclusive():
                break
        except web_agent.BridgeError:
            if time.monotonic() >= limit:
                raise
            time.sleep(.25)
    if _registration() != registration:
        return 0
    os.chdir(_PROJECT)
    return web_agent.main(["run"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MaaDeskrawl 网页同步快捷入口")
    parser.add_argument("command", choices=("show", "connect", "start", "stop", "on-login"))
    args = parser.parse_args(argv)
    try:
        if args.command == "show":
            if sys.stdout is None or not sys.stdout.isatty():
                raise web_agent.BridgeError("请在本机终端查看网页配对码")
            if web_agent._device(web_agent._CONSOLE) != "company":
                raise web_agent.BridgeError("请在已绑定的公司电脑查看网页配对码")
            _announce("这是网页首次登录用的本机配对码，请勿截图、转发或泄露。")
            return web_agent.main(["show"])
        if args.command == "connect":
            return _connect()
        if args.command == "start":
            return _start()
        if args.command == "stop":
            return _stop()
        return _on_login()
    except (web_agent.BridgeError, web_auth.CredentialError) as error:
        _announce(str(error), error=True)
        return 1
    except OSError:
        _announce("无法完成网页同步的启动设置，请检查本机项目目录和当前 Windows 用户权限。", error=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
