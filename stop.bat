@echo off
setlocal
cd /d "%~dp0"
title DevSource - stopping
if not exist ".venv\Scripts\python.exe" (
  echo DevSource is not installed.
  exit /b 0
)
".venv\Scripts\python.exe" scripts\manage.py stop
timeout /t 3 /nobreak >nul
