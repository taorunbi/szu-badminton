@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Please run the FIRST SETUP batch file first.
  pause
  exit /b 1
)
".venv\Scripts\pythonw.exe" -m utils.startup
