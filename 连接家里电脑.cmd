@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" goto ready
call "安装依赖.cmd" --no-pause
if errorlevel 1 goto failed

:ready
if not exist ".venv\Scripts\python.exe" goto failed
".venv\Scripts\python.exe" -B -X utf8 -m deskrawl.web_startup connect
set "SYNC_EXIT=%errorlevel%"
pause
exit /b %SYNC_EXIT%

:failed
echo 安装未完成，请处理上方报错后再连接家里电脑。
pause
exit /b 1
