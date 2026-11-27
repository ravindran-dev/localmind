# LocalMind on Arch Linux

## Detected machine

See [arch-hardware-audit.md](arch-hardware-audit.md). This host is an Arch Linux x86_64 laptop with an Intel i5-13420H (12 threads), 15 GiB RAM, Intel UHD graphics, and an RTX 4050 Laptop GPU with 6141 MiB VRAM. NVIDIA 580.196.07 and the active kernel module work. Ollama confirmed CUDA execution. The root filesystem had 3.7 GiB free at the audit; `/home` had 227 GiB free. The machine is currently running kernel 7.2.11, while the system update installed 7.3.4 and DKMS has built the NVIDIA module for it. Reboot manually when convenient to activate the new kernel; setup did not reboot the workstation.

## Installed environment

- Arch official packages: `ollama`, `ollama-cuda`, `cuda` (required by the Arch CUDA backend package), `pnpm`, `fd`, `fzf`, `tree`, and `rustup`.
- Existing packages include Python, Node/npm, `uv`, Git, base-devel, SQLite, clang, CMake, OpenSSL, GTK3, WebKitGTK, librsvg, and libappindicator.
- Rust stable 1.100.0, Cargo, rustfmt, and Clippy are installed.
- Python backend dependencies are in the repository `pyproject.toml` and `uv.lock`; `uv sync --all-groups` creates `.venv` without global pip installs.
- Frontend dependencies use the existing npm lockfile; `npm ci` installed them.
- The project now includes the official Tauri v2 CLI as a development dependency, with `tauri` and `tauri:dev` scripts.
- Tauri v2 native dependency compilation passed with `cargo check --manifest-path src-tauri/Cargo.toml`.

## Ollama

The package-managed `ollama.service` is enabled and active. A reversible systemd drop-in at `/etc/systemd/system/ollama.service.d/override.conf` sets loopback binding, one loaded model, one parallel request, context 4096, five minute keep-alive, and `OLLAMA_NO_CLOUD=1`. It preserves Ollama's `ProtectHome=tmpfs` and bind-mounts only the dedicated model directory into the service namespace. The service remains at `127.0.0.1:11434`.

Commands:

```sh
systemctl status ollama
ollama list
ollama ps
curl --noproxy '*' http://127.0.0.1:11434/api/tags
nvidia-smi
```

Models and roles, tags, sizes, and actual smoke-test results are in [model-registry.md](model-registry.md). Ollama verified local chat, JSON, tool-call schema response, streaming, coding and embeddings. The actual LocalMind FastAPI gateway also returned a response from `general` and a 1024-dimensional embedding. GPU execution was observed through both `ollama ps` and `nvidia-smi`; it is not inferred only from CUDA package installation.

## Start the development environment

For the browser app and backend, launch both loopback services together:

```sh
cd /home/ravi/localmind
scripts/dev-localmind.sh
```

Vite prints its local address (normally `http://127.0.0.1:5173`). The script binds the API and frontend to loopback and stops both child processes when it exits.

For the Tauri desktop shell, start the backend in one terminal and Tauri in another:

```sh
cd /home/ravi/localmind
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8420
```

```sh
cd /home/ravi/localmind
npm run tauri:dev
```

The Tauri CLI runs the configured Vite `beforeDevCommand`; Ollama is system-managed and starts at boot.

Quick local requests:

```sh
curl -fsS http://127.0.0.1:8420/api/models | jq
curl -fsS -X POST http://127.0.0.1:8420/api/models/general/chat \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Explain this error log","maxTokens":256}'
curl -fsS -X POST http://127.0.0.1:8420/api/models/embeddings/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"input":["A short local document to embed"]}'
```

The Model Workshop synchronizes installed models from Ollama. Coding tasks route to the `coding` profile, general tasks to `general`, and retrieval routing to `embeddings`. The Quick Task surface can use the `fast` profile. ReproLens executes a real LangGraph state graph, calls the local general model, collects evidence excerpts, and pauses for approval before exporting a report.

## Development verification

```sh
uv sync --all-groups
uv run python -m pytest -q
npm ci
npm run build
npm run lint
npm run test:ui
cargo check --manifest-path src-tauri/Cargo.toml
scripts/check-host.sh
scripts/check-ollama.sh
scripts/verify-models.sh
scripts/verify-localmind-env.sh
```

`npm run lint` passes with warning-level findings in existing UI components. The production TypeScript/Vite build passes. `uv run ruff check backend` passes.

`npm audit` reports five high severity advisories in the existing Vite / picomatch dependency chain. The current Vite 8.3.4 dependency tree pins picomatch 4.0.7, and the registry has no newer picomatch patch available at the time of setup; npm's offered remediation downgrades Vite to 6.2.7 across a major version. The lockfile was not force-downgraded; recheck the audit when upstream publishes a compatible fix.

## Local execution and security boundaries

Ollama and the backend bind loopback; there is no configured remote inference provider or cloud fallback. The Ollama service runs as its dedicated account, has cloud disabled, and receives a narrow bind mount for model storage. The application has a local inference gateway and an approval pause in ReproLens.

JARVIS terminal, system collection, session persistence, a private Markdown memory file, SQLite LangGraph checkpoints, opt-in repository indexing, approval-gated patch application, Archon/Polkit package installation, and individually approved direct commands were added after the initial workstation setup. See [jarvis-terminal-agent.md](jarvis-terminal-agent.md) for implemented behavior and limits. System collectors remain read-only; model-issued shell actions, automatic recovery, full specialist-agent fan-out, and managed PTY execution are not enabled.

## Troubleshooting

- If Ollama is unavailable: `systemctl status ollama` and `journalctl -u ollama -b`; verify `curl --noproxy '*' http://127.0.0.1:11434/api/version`.
- If the GPU is missing: check `nvidia-smi`, `lsmod | rg '^nvidia'`, and `journalctl -u ollama -b | rg -i 'cuda|gpu|offload'`. Do not change drivers based on an application status alone.
- During inference: `ollama ps` shows loaded model processor placement; `nvidia-smi` shows live VRAM and utilization. CPU/GPU means some layers are in system RAM.
- If downloads/builds fail for disk space, inspect `df -h / /home`. The root partition was 92% used during the audit; the model store is on `/home`.
- Restarting Ollama after drop-in edits: `sudo systemctl daemon-reload && sudo systemctl restart ollama`. This setup already has the drop-in applied; no reboot was required.
