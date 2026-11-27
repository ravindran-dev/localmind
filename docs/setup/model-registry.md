# LocalMind Model Registry

The application reads `config/models.yaml` and validates installation against Ollama's live `/api/tags` registry. Configured entries alone do not mean a model is installed. Ollama was queried on 2026-11-18.

| Alias | Ollama tag | Kind / roles | Installed | Resolved tag size |
| --- | --- | --- | --- | ---: |
| `general` | `qwen3.5:4b` | Chat: reasoning, planning, quick tasks, tool use | Yes | 3,324,173,934 B (3.32 GB) |
| `coding` | `qwen2.5-coder:3b` | Chat: code generation, debugging, refactoring | Yes | 1,929,912,626 B (1.93 GB) |
| `embeddings` | `qwen3-embedding:0.6b` | Embedding: repository/document retrieval and semantic search | Yes | 639,150,858 B (639 MB) |
| `fast` | `qwen3.5:2b` | Chat: classification and lightweight tasks | Yes (optional profile enabled) | 2,683,396,812 B (2.68 GB) |

The four resolved model sizes total 8,576,634,230 bytes (about 7.99 GiB before filesystem effects). `ollama list` rounded this to 8.5 GB. This total is the sum of API tag sizes; it is not a privileged `du` measurement of unique blob storage, which may share layers. The model store is `/home/ravi/.local/share/ollama-models`, owned by the Ollama service account and not writable/readable as ordinary user data. The service sees it as `/var/lib/ollama/models` through a systemd bind mount. Models are not in the Git repository.

## Runtime limits and observed use

- Ollama listens on `127.0.0.1:11434`; cloud features are disabled.
- One loaded generative model and one parallel inference request.
- Initial context: 4096 tokens; keep-alive: 5 minutes.
- Qwen3.5 4B: chat, JSON response, mock tool call, and streaming smoke tests passed. Ollama reported all 33 layers offloaded and `ollama ps` showed 100% GPU; active generation reached roughly 3.7 GiB VRAM in the observed run.
- Qwen2.5 Coder 3B: code generation, Rust explanation, and syntax correction smoke tests passed. Ollama reported all 37 layers offloaded in the observed run.
- Qwen3 Embedding 0.6B: embedding API returned finite 1024-dimensional vectors; same-input similarity was 1.0 in the repeated-vector test and a local retrieval ranking smoke test passed.
- Qwen3.5 2B: quick summary smoke test passed and Ollama reported 100% GPU in its observed run.
- LocalMind Quick Task API routed `quick_task` to `fast` and returned a severity classification (69 tokens). A real ReproLens LangGraph API run consumed the supplied traceback, used `general`, reported 211 total inference tokens, and paused at its human approval gate.

There is no measured repeatable throughput benchmark recorded yet. Use `scripts/benchmark-local-models.sh` to append local timing/token measurements to `docs/setup/model-benchmark.jsonl`; GPU memory/utilization at the end of each run is a point-in-time sample. Ollama's runtime processor data is used by the application to distinguish GPU from CPU/GPU offload while a model is loaded.

The live API integration run generated a valid response for the general profile. Its interaction test allowed the API's 512-token default and took 184.1 seconds end-to-end including a cold model load; the test did not retain token counts, so this is not a throughput measurement. Interactive callers should request smaller outputs when appropriate; the application request timeout is five minutes.

No reranker is installed. A 7B or larger model is not part of this workstation profile.
