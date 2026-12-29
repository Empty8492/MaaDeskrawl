@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
".venv\Scripts\python.exe" -B -X utf8 -m deskrawl.automation resume-both
if errorlevel 1 pause
