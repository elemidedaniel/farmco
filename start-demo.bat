@echo off
REM FarmCo DEMO: a realistic practice farm (4 months of activity, every department and cost). Your real data is never touched.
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
if not exist data\demo.db (
  echo Building the demo farm. This takes about a minute...
  call .venv\Scripts\python -m app.demo
)
set DATABASE_URL=sqlite:///data/demo.db
set FARMCO_BACKUP_DIR=backups-demo
echo.
echo FarmCo DEMO is starting on port 8001. Sign in as  owner / Maize-Boss-2026
echo To rebuild the demo from scratch, delete data\demo.db and run this again.
start "" http://localhost:8001
call .venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
pause
