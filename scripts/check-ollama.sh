#!/usr/bin/env bash
set -uo pipefail
failures=0
command -v ollama >/dev/null 2>&1 || { echo 'ERROR: ollama is not installed'; exit 1; }
ollama --version || failures=$((failures+1))
pacman -Qo "$(command -v ollama)" || failures=$((failures+1))
systemctl is-active ollama || failures=$((failures+1))
service_env=$(systemctl show ollama -p Environment --value 2>/dev/null || true)
if [[ "$service_env" != *'OLLAMA_HOST=127.0.0.1:11434'* ]]; then echo 'ERROR: service is not explicitly bound to loopback'; failures=$((failures+1)); fi
if [[ "$service_env" != *'OLLAMA_NO_CLOUD=1'* ]]; then echo 'ERROR: Ollama cloud-disable setting is missing'; failures=$((failures+1)); fi
url="${LOCALMIND_OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
case "$url" in http://127.0.0.1:*|http://localhost:*|http://\[::1\]:*) ;; *) echo "ERROR: refusing non-loopback endpoint $url"; exit 2;; esac
curl --noproxy '*' -fsS "$url/api/version" || { echo 'ERROR: Ollama API unavailable'; exit 1; }
echo
curl --noproxy '*' -fsS "$url/api/tags" | jq -r '.models[]? | [.name, ((.size // 0)|tostring)] | @tsv' || failures=$((failures+1))
ollama ps || failures=$((failures+1))
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null || true
exit "$failures"
