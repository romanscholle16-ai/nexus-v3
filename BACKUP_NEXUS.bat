@echo off
REM NEXUS V3 - BACKUP
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (set PY=.venv\Scripts\python.exe) else (set PY=python)
%PY% -m nexus.cli backup %*
if "%~1"=="" if /I not "backup"=="start" pause
