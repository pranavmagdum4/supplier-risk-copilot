#!/usr/bin/env bash
# Start the API on :8000 and the Angular dashboard on :4200 together. Ctrl-C stops both.
# Usage: scripts/dev.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ ! -x .venv/bin/uvicorn ]; then
  echo "Missing .venv/bin/uvicorn. Create the venv and run: .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi
if [ ! -d dashboard/node_modules ]; then
  (cd dashboard && npm install)
fi

.venv/bin/uvicorn api.main:app --port 8000 --reload \
  --reload-dir api --reload-dir engine --reload-dir supplier_risk_copilot &
API_PID=$!
trap 'kill "$API_PID" 2>/dev/null || true' EXIT INT TERM

echo "API:       http://localhost:8000/api/runs"
echo "Dashboard: http://localhost:4200 (proxies /api to :8000)"
cd dashboard
npm start
