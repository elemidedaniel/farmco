#!/usr/bin/env bash
# FarmCo DEMO: a realistic practice farm. Your real data is never touched.
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --quiet -r requirements.txt >/dev/null 2>&1 || true
[ -f data/demo.db ] || { echo "Building the demo farm (about a minute)..."; .venv/bin/python -m app.demo; }
export DATABASE_URL=sqlite:///data/demo.db FARMCO_BACKUP_DIR=backups-demo
echo "FarmCo DEMO on http://localhost:8001   Sign in: owner / Maize-Boss-2026"
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
