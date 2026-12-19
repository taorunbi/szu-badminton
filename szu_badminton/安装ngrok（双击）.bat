@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Please run the FIRST SETUP batch file first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m utils.install_ngrok
pause
