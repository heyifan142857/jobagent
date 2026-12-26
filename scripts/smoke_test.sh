#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AGENT_DIR="$ROOT_DIR/agent-service"
TMP_DIR="$(mktemp -d)"
PYTHON_BIN="${PYTHON_BIN:-python3.12}"
SMOKE_PORT="${SMOKE_PORT:-18000}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

cleanup() {
  if [[ -n "${AGENT_PID:-}" ]]; then
    kill "$AGENT_PID" >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP_DIR"
}

wait_for_http() {
  local url="$1"
  local retries="${2:-60}"
  for ((i = 1; i <= retries; i++)); do
    if curl -fsS "$url" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  echo "Timed out waiting for $url" >&2
  return 1
}

trap cleanup EXIT

cd "$AGENT_DIR"
if [ ! -x .venv/bin/python ]; then
  "$PYTHON_BIN" -m venv .venv
  source .venv/bin/activate
  python -m pip install --upgrade pip >/dev/null
  python -m pip install -r requirements.txt >/dev/null
else
  source .venv/bin/activate
fi

export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://jobagent_app:jobagent_app_pw@127.0.0.1:15432/jobagent}"
export DATABASE_ADMIN_URL="${DATABASE_ADMIN_URL:-postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent}"
python -m alembic -c alembic.ini upgrade head >/dev/null

python -m uvicorn app.main:app --host 127.0.0.1 --port "$SMOKE_PORT" >"$TMP_DIR/agent.log" 2>&1 &
AGENT_PID=$!

wait_for_http "http://127.0.0.1:$SMOKE_PORT/health" 60

SMOKE_USER="smoke_$(date +%s)_$RANDOM"
curl -fsS -c "$TMP_DIR/cookies.txt" -X POST "http://127.0.0.1:$SMOKE_PORT/api/auth/register" \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"$SMOKE_USER\",\"password\":\"SmokePass123!\"}" >/dev/null
curl -fsS -b "$TMP_DIR/cookies.txt" "http://127.0.0.1:$SMOKE_PORT/api/workflows/overview" >/dev/null
curl -fsS -b "$TMP_DIR/cookies.txt" "http://127.0.0.1:$SMOKE_PORT/api/jobs/search?q=python" >/dev/null

echo
echo "Smoke test passed."
