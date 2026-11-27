#!/usr/bin/env bash
set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
report="${1:-$root/docs/setup/environment-verification.txt}"
mkdir -p "$(dirname "$report")"
failures=0
exec > >(tee "$report") 2>&1
  echo "LocalMind environment verification — $(date -Is)"
  echo "Repository: $root"
  for tool in git python uv node npm pnpm rustc cargo curl jq; do
    if command -v "$tool" >/dev/null 2>&1; then printf 'PASS %-8s %s\n' "$tool" "$("$tool" --version 2>&1 | head -n1)"; else echo "FAIL $tool missing"; failures=$((failures+1)); fi
  done
if (cd "$root" && scripts/check-host.sh); then echo 'PASS host checks'; else failures=$((failures+1)); fi
if (cd "$root" && uv run python -c 'import fastapi, langgraph, langchain_ollama'); then echo 'PASS Python backend imports'; else failures=$((failures+1)); fi
if (cd "$root" && uv run ruff check backend); then echo 'PASS Ruff'; else failures=$((failures+1)); fi
if (cd "$root" && npm run build); then echo 'PASS frontend build'; else failures=$((failures+1)); fi
if (cd "$root" && npm run lint); then echo 'PASS frontend lint'; else failures=$((failures+1)); fi
if (cd "$root" && npm run test:ui); then echo 'PASS frontend tests'; else failures=$((failures+1)); fi
if (cd "$root" && LOCALMIND_DB_PATH="${TMPDIR:-/tmp}/localmind-verify-$$.db" uv run python -m pytest -q); then echo 'PASS backend tests'; else failures=$((failures+1)); fi
if (cd "$root" && cargo check --manifest-path src-tauri/Cargo.toml); then echo 'PASS Tauri Rust build'; else failures=$((failures+1)); fi
if (cd "$root" && scripts/check-ollama.sh); then echo 'PASS Ollama service'; else failures=$((failures+1)); fi
if (cd "$root" && scripts/verify-models.sh); then echo 'PASS model smoke tests'; else failures=$((failures+1)); fi
  echo "Failures: $failures"
exit "$failures"
