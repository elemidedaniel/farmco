#!/usr/bin/env bash
# FarmCo: run ./start.sh on macOS or Linux.
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --quiet -r requirements.txt >/dev/null 2>&1 || true
echo "FarmCo is running at http://localhost:8000 (press Ctrl+C to stop)"
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
