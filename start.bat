@echo off
REM FarmCo: double-click this file to start the system on Windows.
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install Python 3.11 or newer from python.org, tick "Add python.exe to PATH", then run this again.
  pause
  exit /b 1
)
if not exist .venv (
  echo First start: installing FarmCo. This takes about a minute and needs internet once.
  python -m venv .venv
  call .venv\Scripts\python -m pip install --quiet --upgrade pip
  call .venv\Scripts\python -m pip install --quiet -r requirements.txt
)
call .venv\Scripts\python -m pip install --quiet -r requirements.txt >nul 2>nul
echo.
echo FarmCo is starting. Keep this window open while the shop is open.
echo Open http://localhost:8000 in your browser.
start "" http://localhost:8000
call .venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
