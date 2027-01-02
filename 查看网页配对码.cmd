@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto missing
".venv\Scripts\python.exe" -B -X utf8 -m deskrawl.web_startup show
set "SYNC_EXIT=%errorlevel%"
pause
exit /b %SYNC_EXIT%

:missing
echo 请先双击安装依赖.cmd，再查看网页配对码。
pause
exit /b 1
