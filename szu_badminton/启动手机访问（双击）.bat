@echo off
setlocal
title SZU Badminton Booking - Trusted LAN Mode
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Please run the FIRST SETUP batch file before starting.
  pause
  exit /b 1
)
set "SZU_UI_PORT=8102"
echo Trusted LAN access enabled. Do not forward this port to the Internet.
echo Open the local console and click the phone connection button for QR and pairing code.
echo Pairing codes are not printed in this window. Share only with your own devices.
echo Keep this window open and keep Windows awake.
".venv\Scripts\python.exe" -m utils.launch_mode
if not errorlevel 1 exit /b 0
echo Application stopped because of an error.
pause
