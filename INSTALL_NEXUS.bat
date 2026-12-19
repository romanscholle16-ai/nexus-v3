@echo off
REM NEXUS V3 one-time installer for Windows. No administrator rights required.
REM Needs Python 3.11+ (python.org installer or "winget install Python.Python.3.12").
setlocal
cd /d "%~dp0"
set PYEXE=
where py >nul 2>nul && (py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set PYEXE=py -3)
if not defined PYEXE (
  where python >nul 2>nul && (python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul && set PYEXE=python)
)
if not defined PYEXE (
  echo Python 3.11 or newer was not found.
  echo Install it from https://www.python.org/downloads/windows/ ^(tick "Add python.exe to PATH"^)
  echo or run:  winget install Python.Python.3.12
  pause & exit /b 1
)
echo Using %PYEXE%
if not exist .venv\Scripts\python.exe %PYEXE% -m venv .venv || (echo venv creation failed & pause & exit /b 1)
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt || (echo dependency install failed & pause & exit /b 1)
.venv\Scripts\python.exe -m nexus.cli init || (echo database init failed & pause & exit /b 1)
.venv\Scripts\python.exe -m pytest -q -x tests --ignore=tests/test_paper_live.py --ignore=tests/test_scripts.py
if errorlevel 1 (echo WARNING: some tests failed - see output above)
set /p AUTO=Start NEXUS automatically when you log in? [y/N] 
if /I "%AUTO%"=="y" .venv\Scripts\python.exe -m nexus.cli install-autostart
.venv\Scripts\python.exe -m nexus.cli start
echo.
echo Installed. Dashboard: http://127.0.0.1:8765/
echo Commands: START_NEXUS.bat  STOP_NEXUS.bat  RESTART_NEXUS.bat  CHECK_NEXUS.bat  BACKUP_NEXUS.bat  RESTORE_NEXUS.bat
start "" http://127.0.0.1:8765/
pause
