@echo off
REM NEXUS V3 - RESTORE
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (set PY=.venv\Scripts\python.exe) else (set PY=python)
%PY% -m nexus.cli restore %*
if "%~1"=="" if /I not "restore"=="start" pause
