@echo off
REM NEXUS V3 - STOP
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (set PY=.venv\Scripts\python.exe) else (set PY=python)
%PY% -m nexus.cli stop %*
if "%~1"=="" if /I not "stop"=="start" pause
