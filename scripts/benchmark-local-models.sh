#!/usr/bin/env bash
set -euo pipefail
url="${LOCALMIND_OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
case "$url" in http://127.0.0.1:*|http://localhost:*|http://\[::1\]:*) ;; *) echo 'Only loopback Ollama is allowed.' >&2; exit 2;; esac
out="${1:-docs/setup/model-benchmark.jsonl}"
mkdir -p "$(dirname "$out")"
for model in qwen3.5:4b qwen2.5-coder:3b qwen3.5:2b; do
  started=$(date +%s%N)
  response=$(curl --noproxy '*' --max-time 300 -fsS "$url/api/generate" -H 'Content-Type: application/json' \
    -d "{\"model\":\"$model\",\"prompt\":\"Explain local inference in one short sentence.\",\"stream\":false,\"options\":{\"num_ctx\":4096,\"num_predict\":64}}") || continue
  ended=$(date +%s%N)
  placement=$(ollama ps | awk -v model="$model" 'NR>1 && $1==model {print $4; exit}')
  gpu=$(nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null | head -n1 || true)
  jq -c --arg model "$model" --arg placement "$placement" --arg gpu "$gpu" \
    --argjson elapsed "$(((ended-started)/1000000))" \
    '{model:$model,prompt_chars:("Explain local inference in one short sentence."|length),output_chars:(.response|length),duration_ms:$elapsed,first_token_latency_ms:null,prompt_tokens:(.prompt_eval_count // null),completion_tokens:(.eval_count // null),tokens_per_second:(if (.eval_duration // 0)>0 then (.eval_count*1000000000/.eval_duration) else null end),processor:$placement,gpu_snapshot:$gpu,success:(.done == true),recorded_at:(now|todate)}' <<<"$response" | tee -a "$out"
done
nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null || true
ollama ps
