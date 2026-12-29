@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -B -m deskrawl.dashboard
    exit /b
)

where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe -B -m deskrawl.dashboard
    exit /b
)

where pyw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pyw.exe -3 -B -m deskrawl.dashboard
    exit /b
)

echo 未找到 Python 图形解释器。
pause
exit /b 1
