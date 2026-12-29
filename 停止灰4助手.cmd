@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" -X utf8 -B -m deskrawl.control stop
timeout /T 2 >nul
