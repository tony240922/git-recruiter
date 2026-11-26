@echo off
setlocal
cd /d "%~dp0"
title DevSource
if not exist ".venv\Scripts\python.exe" (
  echo DevSource is not installed yet - running setup.bat first.
  call setup.bat
  if not exist ".venv\Scripts\python.exe" exit /b 1
)
".venv\Scripts\python.exe" scripts\manage.py start
if errorlevel 1 (
  echo.
  pause
  exit /b 1
)
timeout /t 2 /nobreak >nul
exit /b 0
