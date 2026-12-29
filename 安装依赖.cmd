@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto verify

py -3.12 -c "import sys" >nul 2>&1
if errorlevel 1 goto try_path
py -3.12 -m venv .venv
if errorlevel 1 goto failed
goto verify

:try_path
python -c "import sys,struct;sys.exit(sys.version_info[:2] != (3,12) or struct.calcsize('P') != 8)" >nul 2>&1
if errorlevel 1 goto missing
python -m venv .venv
if errorlevel 1 goto failed

:verify
"%PY%" -c "import sys,struct;sys.exit(sys.version_info[:2] != (3,12) or struct.calcsize('P') != 8)"
if errorlevel 1 goto missing
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto failed
"%PY%" -m pip check
if errorlevel 1 goto failed
"%PY%" -B -X utf8 -c "from deskrawl import scheduler,desktop_board; import webview, rapidocr_onnxruntime; assert desktop_board.UI.is_file(), 'Missing board-ui/dist/index.html'"
if errorlevel 1 goto failed
echo 安装完成。双击「双游戏看板.cmd」查看看板，首次使用请先检查游戏内筛选。
if /i not "%~1"=="--no-pause" pause
exit /b 0

:missing
echo 需要 64 位 Python 3.12。请检查 Python 和项目 .venv 的版本。
:failed
echo 安装未完成，请查看上方报错。此脚本不会启动游戏或挂机。
if /i not "%~1"=="--no-pause" pause
exit /b 1
