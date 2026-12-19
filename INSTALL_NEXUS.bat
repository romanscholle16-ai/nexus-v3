@echo off
REM ====================================================================================
REM  NEXUS V3 installer for Windows - research and PAPER trading only (live trading is
REM  disabled in code). No administrator rights are needed. Safe to run again: it never
REM  deletes the database, research history or backups.
REM ====================================================================================
setlocal EnableDelayedExpansion
cd /d "%~dp0"
if not exist var\logs mkdir var\logs
echo [1/8] Finding Python 3.11-3.13 ...
set PYEXE=
for %%V in (3.13 3.12 3.11) do (
  if not defined PYEXE (
    py -%%V -c "import sys" >nul 2>nul && set PYEXE=py -%%V
  )
)
if not defined PYEXE (
  python -c "import sys; sys.exit(0 if (3,11)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>nul && set PYEXE=python
)
if not defined PYEXE (
  echo Python 3.11, 3.12 or 3.13 was not found.
  echo Install Python 3.12:  winget install Python.Python.3.12
  echo   or from https://www.python.org/downloads/windows/  ^(tick "Add python.exe to PATH"^)
  echo Then run INSTALL_NEXUS.bat again.
  pause & exit /b 1
)
echo       using: %PYEXE%
echo [2/8] Creating virtual environment .venv ...
if not exist .venv\Scripts\python.exe %PYEXE% -m venv .venv || (echo venv creation failed & pause & exit /b 1)
echo [3/8] Installing dependencies ...
.venv\Scripts\python.exe -m pip install --upgrade pip >nul
.venv\Scripts\python.exe -m pip install -r requirements.txt || (echo dependency install failed - check your internet connection & pause & exit /b 1)
echo [4/8] Stopping any running NEXUS (keeps all data) ...
.venv\Scripts\python.exe -m nexus.cli stop >nul 2>nul
echo [5/8] Database setup, schema migration and research-archive import ...
.venv\Scripts\python.exe -m nexus.cli init || (echo DATABASE / ARCHIVE CHECK FAILED - do not continue; see message above & pause & exit /b 1)
echo [6/8] Running the test suite ...
.venv\Scripts\python.exe -m pytest -q tests --ignore=tests/test_paper_live.py -p no:cacheprovider
if errorlevel 1 (echo WARNING: some tests failed - see output above. Send the output for diagnosis.) else (echo       all tests passed)
echo [7/8] Downloading market data (first run about 1 GB, 10-20 minutes) ...
.venv\Scripts\python.exe -m nexus.cli download > var\logs\initial_download.log 2>&1
if errorlevel 1 (echo WARNING: data download reported an error - see var\logs\initial_download.log. The worker retries every 30 minutes.) else (echo       data download finished - log: var\logs\initial_download.log)
echo [8/8] Autostart and launch ...
set AUTO=Y
set /p AUTO=Start NEXUS automatically when you log in to Windows? [Y/n] 
if /I not "!AUTO!"=="n" .venv\Scripts\python.exe -m nexus.cli install-autostart
.venv\Scripts\python.exe -m nexus.cli start
.venv\Scripts\python.exe -m nexus.cli backup
.venv\Scripts\python.exe -m nexus.cli check
echo.
echo Dashboard: http://127.0.0.1:8765/   (only reachable from this PC)
echo Commands : START_NEXUS  STOP_NEXUS  RESTART_NEXUS  CHECK_NEXUS  BACKUP_NEXUS  RESTORE_NEXUS  VERIFY_NEXUS
start "" http://127.0.0.1:8765/
pause
