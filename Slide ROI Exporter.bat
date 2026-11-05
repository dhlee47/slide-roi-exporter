@echo off
rem Starts Slide ROI Exporter from source. The first run creates a private Python environment (.venv)
rem next to this file and installs what the app needs (internet needed once, a few minutes).
rem Any folder given on the command line (or dropped onto this file) opens as the scan folder.
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" goto :run

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
    echo Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/
    echo ^(tick "Add python.exe to PATH"^), then run this file again.
    pause
    exit /b 1
)

echo First run: setting up the environment. This takes a few minutes...
%PY% -m venv .venv || goto :fail
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install numpy opencv-python scipy PySide6 tifffile pandas || goto :fail

:run
start "" ".venv\Scripts\pythonw.exe" run_app.py %*
exit /b 0

:fail
echo.
echo Setup failed. Delete the .venv folder and try again, or ask for help with the message above.
rmdir /s /q ".venv" 2>nul
pause
exit /b 1
