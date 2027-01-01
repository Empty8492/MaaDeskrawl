@echo off
setlocal
cd /d "%~dp0" || exit /b 1
start "" ".venv\Scripts\pythonw.exe" -B -X utf8 -m deskrawl.observer board
