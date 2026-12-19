@echo off
REM NEXUS V3 one-time installer (Windows). Requires Python 3.11+ on PATH.
cd /d "%~dp0"
if not exist .venv python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m nexus.cli install-autostart
echo Installed. Run START_NEXUS.bat, then open http://127.0.0.1:8765/
pause
