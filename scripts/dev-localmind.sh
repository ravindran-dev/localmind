#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
if [[ ! -x "$root/.venv/bin/uvicorn" && ! -f "$root/pyproject.toml" ]]; then
  echo 'LocalMind Python backend manifest is missing.' >&2
  exit 2
fi
if [[ ! -d "$root/node_modules" ]]; then
  echo 'Frontend packages are missing. Run npm ci first.' >&2
  exit 2
fi
command -v curl >/dev/null || { echo 'curl is required for backend readiness checks.' >&2; exit 2; }
LOCALMIND_HOST=127.0.0.1 LOCALMIND_PORT=8420 uv run uvicorn backend.main:app --host 127.0.0.1 --port 8420 --no-proxy-headers &
backend_pid=$!
frontend_pid=""
cleanup() {
  kill "$backend_pid" 2>/dev/null || true
  [[ -z "$frontend_pid" ]] || kill "$frontend_pid" 2>/dev/null || true
  wait "$backend_pid" 2>/dev/null || true
  [[ -z "$frontend_pid" ]] || wait "$frontend_pid" 2>/dev/null || true
}
trap cleanup EXIT INT TERM
ready=false
for _ in {1..30}; do
  if curl --noproxy '*' --max-time 1 -fsS http://127.0.0.1:8420/api/health >/dev/null 2>&1; then
    ready=true
    break
  fi
  kill -0 "$backend_pid" 2>/dev/null || { echo 'LocalMind backend exited during startup.' >&2; exit 1; }
  sleep 1
done
if [[ "$ready" != true ]]; then echo 'LocalMind backend did not become ready within 30 seconds.' >&2; exit 1; fi
npm run dev -- --host 127.0.0.1 &
frontend_pid=$!
wait -n "$backend_pid" "$frontend_pid"
