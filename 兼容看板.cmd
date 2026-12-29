@echo off
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -B -X utf8 -m deskrawl.dashboard --legacy
