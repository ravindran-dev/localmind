<p align="center">
  <img src="public/logo.svg" alt="LocalMind logo" width="72" height="72">
</p>

<h1 align="center">LocalMind × JARVIS</h1>

<p align="center">
  A local AI workspace for Linux. Chat with your models, work on projects, and inspect your system using the same local runtime.
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#using-jarvis">Using JARVIS</a> ·
  <a href="#models">Models</a> ·
  <a href="#local-api-and-sdk">API and SDK</a> ·
  <a href="#development">Development</a>
</p>

**LocalMind** connects Ollama models, Linux diagnostics, and LangGraph workflows behind a local API. **JARVIS** is its full-screen terminal assistant. LocalMind Studio provides a graphical interface for chat, model management, workflows, and run inspection.

## Quick start

On Linux, have Git, Bash, [uv](https://docs.astral.sh/uv/), a stable Rust toolchain, and Ollama installed. If Ollama is inactive, start it with `ollama serve` in a separate terminal. Then pull the primary model and install the launcher.

```bash
ollama pull qwen3.5:4b

app_dir="${XDG_DATA_HOME:-$HOME/.local/share}/localmind/app"
mkdir -p "$(dirname "$app_dir")"
git clone --depth 1 https://github.com/ravindran-dev/localmind.git "$app_dir"
LOCALMIND_INSTALL_DIR="$app_dir" bash "$app_dir/install.sh"
```

Launch JARVIS in a fresh terminal.

```bash
@jarvis
```

The launcher starts LocalMind on demand at `http://127.0.0.1:8420`. Ollama runs separately at `http://127.0.0.1:11434` by default. Check both with `@jarvis status`, or see the [installation guide](docs/setup/sdk-and-installation.md) for an existing checkout.

## Using JARVIS

| Task | Example |
| --- | --- |
| Ask a question | `@jarvis "Explain what a systemd user timer does"` |
| Plan a change | Run `@jarvis plan "Add structured logging to the worker"` from your project directory. |
| Review a change | Run `@jarvis review` to review tracked changes in the current repository. |
| Prepare a repository patch | Run `@jarvis code "Add a timeout to the worker"` from a clean Git checkout. |
| Write a shell script | `@jarvis script "Summarize disk usage and report the largest directories"` |
| Inspect the host | `@jarvis system health` or `@jarvis system processes` |
| Inspect Nizho OS | `@jarvis system privacy` or `@jarvis system pulse` |
| Inspect package support | `/archon status`, `/archon search QUERY`, or `/archon plan PACKAGE` |
| Install with Archon | `/install ripgrep` on Arch or `/install org.mozilla.firefox` on Nizho |
| Verify the Nizho agent audit log | `/nizho audit` or `@jarvis system audit --json` |
| Fork a saved conversation | `/fork Optional title` |
| Compare local model usage | `/stats` or `@jarvis stats --json` |
| Index a project | Run `@jarvis index` from the project directory after pulling the embeddings model. |

### Terminal shortcuts

The full-screen `@jarvis` interface uses your active Dmon theme and motion preference. It defaults to Dmon Void when no Dmon theme is available. Reopen `@jarvis` after changing the desktop theme.

| Shortcut | Action |
| --- | --- |
| **Enter** / **Shift+Enter** | Send / insert a newline. **Ctrl+J** also inserts a newline in legacy terminals. |
| **F1** / **F2** | Open help / cycle through Ask, Plan, Build, and Review. |
| **F3** or `/image` | Attach a copied image from the clipboard. Use `/image PATH` for a saved file. |
| **F5** or `/history` | List saved conversations. Use `/resume NUMBER` to reopen one. |
| **Esc** | Stop displaying a streamed reply or cancel a pending action. |
| Drag or **F4** | Drag to copy transcript text, or press **F4** to copy the selection or latest reply. |
| `/copy conversation` | Copy the visible chat’s user and assistant messages. |
| `/copy code` | Copy the last fenced code block from the latest reply. |
| `/command TASK` or `/run COMMAND` | Preview an administrator command. Reply **Yes** to run it or **No** to cancel. |
| `/run-user COMMAND` | Preview a command with normal user permissions before deciding. |

JARVIS reopens your saved conversation by default. Use `@jarvis --new` or `/new` for a fresh chat. Approved command results and redacted image observations are available to later turns in the same conversation.

Attach up to two PNG, JPEG, or WebP files of 5 MiB each. Clipboard attachment uses `wl-paste` on Wayland or `xclip` on X11. LocalMind can read text-heavy screenshots with Tesseract OCR when available. Visual questions use the local vision model. Both paths pass observations to the answering model.

Use `/draw DESCRIPTION` or ask “Create an image of the architecture of this project.” JARVIS
passes the image brief and relevant checkout facts to ComfyUI, then returns a link to the
generated PNG. The default is Z-Image-Turbo Q4_K_M. With the local ComfyUI runtime
already installed, run `python3 scripts/install-z-image.py` to install the pinned
GGUF loader and model weights in user space. The downloads total about 6.7 GB.

### Nizho and desktop apps

JARVIS distinguishes the Linux host it can inspect from a Nizho target named in your request. On Nizho, it reads the system’s published bootc deployment status and identifies stale snapshots.

The audit check uses an installed `nizho-agent` with support for `log verify --json`. It shows the hash-chain result and keeps audit entries private. See the [terminal guide](docs/setup/jarvis-terminal-agent.md#nizho-os) for the installation requirement and report details.

With Qt 6 and Qt Quick available, this request creates a calculator project in the current directory.

```bash
@jarvis "Create a GUI calculator for Nizho OS with keyboard input and divide-by-zero handling"
```

To register the bundled calculator in your desktop app menu, run `@jarvis calculator install`. Open **LocalMind Calculator** from the menu or preview the launch with `/calculator` in JARVIS.

## Models

LocalMind discovers installed models from Ollama and routes requests using the profiles in [`config/models.yaml`](config/models.yaml). Start with `general` and pull the other tags as your workflows need them.

| Profile | Default Ollama tag | Used for |
| --- | --- | --- |
| `general` | `qwen3.5:4b` | Conversation, workspace tool calls, structured app drafts, and the default vision pass |
| `coding` | `qwen2.5-coder:3b` | Code drafting, debugging, and review |
| `fast` | `qwen3.5:2b` | Short summaries and lightweight requests |
| `embeddings` | `qwen3-embedding:0.6b` | Opt-in workspace indexing and semantic search |

Set `LOCALMIND_MODEL_CONFIG` to use a different local YAML configuration. To select another installed vision model, set `execution.vision_model` to its configured alias or Ollama tag.

## Local data and approvals

- **Inference.** LocalMind and Ollama communicate over loopback. Cloud fallback is disabled.
- **Workspaces.** Model-driven file reads are scoped to the selected project. Repository patches are validated and applied only after approval in a detached worktree. New projects and scripts use fresh paths.
- **System actions.** Host diagnostics use fixed collectors. Model-proposed administrator commands show the executable and arguments before approval. Linux handles authentication.
- **Storage.** The default database is `${XDG_DATA_HOME:-$HOME/.local/share}/localmind/localmind.db`. JARVIS notes and backend logs live under `${XDG_STATE_HOME:-$HOME/.local/state}/localmind`. Workspace indexing is opt-in.

See [JARVIS permissions](docs/setup/jarvis-permissions.md) for the approval and authentication flow.

## Local API and SDK

The [Python SDK](localmind_sdk/) calls the same loopback API as the terminal and Studio. With LocalMind running, use the client from an installed checkout.

```python
from localmind_sdk import LocalMindClient

with LocalMindClient() as client:
    reply = client.chat("Explain what a systemd user timer does")
    print(reply["response"])
```

The API also exposes an OpenAI-compatible chat endpoint at `POST /v1/chat/completions` and model inventory at `GET /v1/models`. See the [SDK guide](docs/setup/sdk-and-installation.md#sdk) for streaming and workflow examples.

## Development

LocalMind uses a Rust launcher, a Python backend with FastAPI and LangGraph, and a React/TypeScript frontend with a Tauri desktop shell.

```mermaid
flowchart LR
    Terminal["JARVIS terminal"] --> API["LocalMind API"]
    Studio["LocalMind Studio"] --> API
    SDK["Python SDK"] --> API
    API --> Router["LangGraph routing and workflows"]
    Router --> Models["Ollama models"]
    Router --> Tools["Workspace tools and Linux diagnostics"]
    Router --> Data["Local SQLite state"]
```

Start Studio from a source checkout with `uv`, Node.js, npm, and Ollama available.

```bash
uv sync --locked
npm ci
bash scripts/dev-localmind.sh
```

Open the Vite URL printed by the script. When working against an existing LocalMind backend, use `npm run dev -- --host 127.0.0.1` to start only the frontend.

Run the tests with a separate database and state directory.

```bash
test_dir="$(mktemp -d)"
LOCALMIND_DB_PATH="$test_dir/test.db" XDG_STATE_HOME="$test_dir/state" uv run --locked pytest -q
npm run test:ui
npm run build
```

The separate [Rust JARVIS monitor](https://github.com/ravindran-dev/Jarvis) keeps its native dashboard under `jarvis monitor`. Its assistant commands can forward to the LocalMind launcher. See the [integration guide](docs/setup/sdk-and-installation.md#rust-jarvis-repository) for details.
