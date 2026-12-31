@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo 请先运行安装依赖.cmd
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 -m deskrawl.monitor
if errorlevel 1 pause
