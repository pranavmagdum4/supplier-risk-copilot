#!/usr/bin/env bash
# Seed the database, then start the API on :8000 and the Angular dashboard on :4200 together. Ctrl-C stops both.
# Usage: scripts/dev.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ ! -x .venv/bin/uvicorn ] || ! .venv/bin/python -c "import supplier_risk" 2>/dev/null; then
  echo "Missing the app in .venv. Create the venv and run: .venv/bin/pip install -e '.[dev]'" >&2
  exit 1
fi
if [ ! -d dashboard/node_modules ]; then
  (cd dashboard && npm install)
fi

# Create the local database (var/supplier_risk.db, or DATABASE_URL) and load the suppliers and the
# frozen sample run. Idempotent: on later starts it changes nothing.
.venv/bin/supplier-risk db seed

.venv/bin/uvicorn supplier_risk.interfaces.http.app:app --port 8000 --reload --reload-dir src &
API_PID=$!
trap 'kill "$API_PID" 2>/dev/null || true' EXIT INT TERM

echo "API:       http://localhost:8000/api/runs"
echo "Dashboard: http://localhost:4200 (proxies /api to :8000)"
cd dashboard
npm start
