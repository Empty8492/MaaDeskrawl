@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" -X utf8 -B -m deskrawl.control after-space
timeout /T 6 >nul
