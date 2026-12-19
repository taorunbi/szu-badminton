@echo off
setlocal
title SZU Badminton Booking - First Setup
cd /d "%~dp0"

echo [1/4] Checking Python...
where py >nul 2>nul
if errorlevel 1 goto :no_python

if exist ".venv\Scripts\python.exe" goto :venv_ready
echo [2/4] Creating the local Python environment...
py -m venv .venv
if errorlevel 1 goto :failed
goto :install

:venv_ready
echo [2/4] The local Python environment already exists.

:install
echo [3/4] Installing dependencies. Existing Edge/Chrome will be reused.
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m utils.setup_browser
if errorlevel 1 goto :failed

if not exist ".env" copy /y ".env.example" ".env" >nul

echo [4/4] Setup completed successfully.
echo.
echo You can now double-click the START batch file.
echo Installation complete. Start the booking system from the launcher.
echo.
pause
exit /b 0

:no_python
echo.
echo Python was not found.
echo Install Python 3.11 or 3.12 from https://www.python.org/downloads/
echo Select "Add Python to PATH" during installation, then run this file again.
echo.
pause
exit /b 1

:failed
echo.
echo Setup did not complete. Check the error above and your network connection.
echo.
pause
exit /b 1
