#!/usr/bin/env bash
# Studio for development: the API on :8000 and the web app on :3000, both reloading on change.
#
#   scripts/dev.sh                      # the sign-in screen: local accounts (no password), or
#                                       #   "Continue as the local user" for the projects made with sign-in off
#   QSTUDIO_AUTH=off scripts/dev.sh     # no sign-in (the one local user)
#   API_PORT=8100 WEB_PORT=3100 scripts/dev.sh
#
# The API restarts when a file under backend/, config/ or templates/ changes (so the dataset
# catalog and the run policy are always the checkout's), and Vite hot-reloads the web app.
# Ctrl+C stops both. Your data stays in QSTUDIO_DB (default ~/.qstudio/runs.db); give each
# checkout or branch its own (QSTUDIO_DB=~/.qstudio/<branch>.db) so their migrations never meet.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"
export QSTUDIO_AUTH="${QSTUDIO_AUTH:-dev}"

busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
for port in "$API_PORT" "$WEB_PORT"; do
  if busy "$port"; then
    echo "Port $port is in use. Stop what is running there, or pick another: API_PORT=… WEB_PORT=… $0" >&2
    exit 1
  fi
done

pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done; wait 2>/dev/null || true; }
trap cleanup EXIT INT TERM

echo "API  http://localhost:$API_PORT  (sign-in: $QSTUDIO_AUTH, database: ${QSTUDIO_DB:-~/.qstudio/runs.db})"
(cd "$ROOT/backend" && exec uv run uvicorn qstudio_api.main:app --port "$API_PORT" \
  --reload --reload-dir "$ROOT/backend" --reload-dir "$ROOT/config" --reload-dir "$ROOT/templates" \
  --reload-include '*.yaml' --reload-include '*.json' --reload-include '*.csv') &
pids+=($!)

echo "Web  http://localhost:$WEB_PORT"
(cd "$ROOT/frontend" && QSTUDIO_API_URL="http://localhost:$API_PORT" exec npx vite --port "$WEB_PORT" --strictPort) &
pids+=($!)

wait -n
