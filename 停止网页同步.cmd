@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto missing
".venv\Scripts\python.exe" -B -X utf8 -m deskrawl.web_startup stop
set "SYNC_EXIT=%errorlevel%"
pause
exit /b %SYNC_EXIT%

:missing
echo 找不到项目虚拟环境，请还原项目目录或运行安装依赖.cmd 后再停止网页同步。
pause
exit /b 1
