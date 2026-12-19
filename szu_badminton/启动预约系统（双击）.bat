@echo off
setlocal
title SZU Badminton Booking - Close This Window to Exit
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto :start
echo First setup has not been completed.
echo Please double-click the FIRST SETUP batch file in this folder first.
echo After setup completes, double-click this launcher again.
pause
exit /b 1

:start
set "SZU_UI_PORT=8102"
echo Starting the booking system...
echo The browser will open automatically. If port 8102 is busy, another port will be selected.
echo Keep this window open. Close it to exit the application.
echo.
".venv\Scripts\python.exe" app.py

if not errorlevel 1 exit /b 0

echo.
echo The application stopped because of an error.
pause
