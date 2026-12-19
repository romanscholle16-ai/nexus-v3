@echo off
REM NEXUS V3 - local verification: health, backup integrity, research-history persistence and a
REM stability (soak) test. Usage: VERIFY_NEXUS.bat [minutes]   (default 60)
setlocal
cd /d "%~dp0"
set PY=.venv\Scripts\python.exe
if not exist %PY% (echo Run INSTALL_NEXUS.bat first & pause & exit /b 1)
set MIN=%~1
if "%MIN%"=="" set MIN=60
echo === 1. health check ===
%PY% -m nexus.cli check
echo === 2. latest backup integrity ===
%PY% -m nexus.cli verify-backup latest
echo === 3. stability test (%MIN% minutes; keep this window open) ===
%PY% scripts\soak_test.py --minutes %MIN% --interval 30
echo === 4. health check after the stability test ===
%PY% -m nexus.cli check
echo.
echo To verify restart safety: restart Windows, log in, wait 2 minutes, run CHECK_NEXUS.bat.
echo "research history" must be OK (the counts never go down) and STATUS must be HEALTHY.
pause
