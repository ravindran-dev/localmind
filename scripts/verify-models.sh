#!/usr/bin/env bash
set -uo pipefail
url="${LOCALMIND_OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
case "$url" in http://127.0.0.1:*|http://localhost:*|http://\[::1\]:*) ;; *) echo 'Only loopback Ollama is allowed.' >&2; exit 2;; esac
command -v jq >/dev/null && command -v curl >/dev/null || { echo 'Install jq and curl first.' >&2; exit 2; }
tags=$(curl --noproxy '*' -fsS "$url/api/tags") || exit 1
for tag in qwen3.5:4b qwen2.5-coder:3b qwen3-embedding:0.6b; do
  jq -e --arg tag "$tag" '.models[]? | select(.name == $tag)' <<<"$tags" >/dev/null || { echo "Missing $tag"; exit 1; }
  echo "Installed: $tag"
done
curl --noproxy '*' --max-time 300 -fsS "$url/api/chat" -H 'Content-Type: application/json' \
  -d '{"model":"qwen3.5:4b","messages":[{"role":"user","content":"Reply with exactly LOCALMIND_OK"}],"stream":false,"think":false,"options":{"num_ctx":4096,"num_predict":16}}' \
  | jq -e '.done == true and (.message.content | length > 0)' >/dev/null || exit 1
curl --noproxy '*' --max-time 300 -fsS "$url/api/chat" -H 'Content-Type: application/json' \
  -d '{"model":"qwen2.5-coder:3b","messages":[{"role":"user","content":"Write a Python add(a,b) function. Code only."}],"stream":false,"options":{"num_ctx":4096,"num_predict":64}}' \
  | jq -e '.done == true and (.message.content | length > 0)' >/dev/null || exit 1
curl --noproxy '*' --max-time 300 -fsS "$url/api/embed" -H 'Content-Type: application/json' \
  -d '{"model":"qwen3-embedding:0.6b","input":["local retrieval smoke test"]}' \
  | jq -e '.embeddings[0] | length > 0' >/dev/null || exit 1
echo 'PASS: chat, coding and embedding smoke tests.'
