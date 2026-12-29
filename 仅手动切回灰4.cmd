@echo off
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" -B -X utf8 -m deskrawl.control manual-focus
timeout /T 4 >nul
