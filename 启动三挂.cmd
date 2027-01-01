@echo off
setlocal
cd /d "%~dp0" || exit /b 1
chcp 65001 >nul
".venv\Scripts\python.exe" -B -X utf8 -m deskrawl.automation start-all
set "THREE_GAME_EXIT_CODE=%ERRORLEVEL%"
if not "%THREE_GAME_EXIT_CODE%"=="0" pause
exit /b %THREE_GAME_EXIT_CODE%
