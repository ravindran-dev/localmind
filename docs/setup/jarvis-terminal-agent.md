# JARVIS terminal agent

LocalMind serves JARVIS through the same loopback FastAPI and Ollama gateway used by the desktop app. The CLI is installed at `~/.local/bin/@jarvis`; the user's PATH already contains that directory. The CLI starts the backend on demand, and `@jarvis stop` stops only a backend process that JARVIS started and recorded.

## Commands

| Command | Behavior |
| --- | --- |
| `@jarvis` | Open the responsive full-screen TUI in a clean session; previous conversations remain persisted but are not replayed into the new screen. The home screen centers the composer; active sessions use a session tab, conversation pane, pinned composer, and a context sidebar on terminals at least 120 columns wide. `/sidebar` toggles that pane. The sidebar shows the workspace, branch, selected mode, live agent/model, evidence state, context sources, and available tools. In coding modes, the local model can list and read text in the selected project. Calls and results appear in the transcript. Enter sends. Shift+Enter inserts a line break in terminals that distinguish it, such as Kitty. Ctrl+J remains available in legacy terminals. Long and multiline pastes are collapsed in the composer. `/new` starts a session; `/exit` closes the client. |
| `@jarvis <request>` | Send a natural-language request through LangGraph routing and the local model gateway. |
| `@jarvis status` / `models` / `history` | Read runtime status, Ollama inventory, or persisted conversation list. |
| `@jarvis agents` | List implemented agent roles and live model alias availability. |
| `@jarvis tools` | List the shared typed tool registry, input schemas, owning agents, and approval policy. |
| TUI `/mode ask|plan|build|review` | Select the JARVIS interaction mode. `/agents` and `/tools` show live LocalMind registry details in the conversation. |
| `@jarvis workflow` / `@jarvis workflows` / `@jarvis graph` | Show implemented LangGraph nodes and edges. |
| `@jarvis history delete <uuid>` | Delete one local conversation and its graph checkpoint. |
| `@jarvis system health` | Collect CPU, memory, disk, NVIDIA, failed-service, port, kernel-log, and sensor data. |
| `@jarvis system drivers|network|storage|services|logs` | Run bounded, fixed read-only diagnostics and print their observed output. |
| `@jarvis install <package> [using archon]` | A single explicit package name routes directly to Archon by default, shows its resolved plan, then waits for approval before OS authentication. The plan is checked again before execution. |
| `@jarvis install <dependency request>` | The Dependency Analysis Agent inspects the active project manifests, host toolchains, and installed Arch package inventory with the local coding model. It proposes evidenced missing OS packages, then asks Archon to resolve the batch and waits for one approval. |
| `@jarvis updates check` | Run `checkupdates`; it does not apply updates. |
| `@jarvis packages diagnose` | Run read-only `pacman -Dk` and orphan listing. |
| `@jarvis ports inspect` | Inspect listening sockets with `ss`. |
| `@jarvis plan <request>` | Ask the coding profile for a plan using bounded repository metadata, manifest, named files, and tracked diffs. |
| `@jarvis review` | Review bounded repository context and tracked changes. |
| `@jarvis code <request>` | Generate a proposed Git patch. Requires a clean Git worktree, creates a detached worktree under the user's LocalMind state directory, validates paths and `git apply --check`, then asks before applying. Rejection removes only the temporary worktree. |
| `@jarvis test [python|rust|frontend]` | Show the exact repository test command and ask for interactive approval before running it as the user. No shell is used and no `sudo` is available. |
| `@jarvis <system action>` | Direct requests such as restart, start, stop, enable, disable, mount, update, and install route to the command agent or package tool. Model-proposed commands require confirmation before `sudo`; `sudo` asks for a password only when system policy requires it. |
| `@jarvis run COMMAND [ARG ...]` | Run the explicitly requested command as root through `sudo`, without a shell. JARVIS shows the exact command and working directory first; `sudo` asks for a password only when system policy requires it. |
| `@jarvis command <task>` | Ask the JARVIS Command Agent to propose one direct command and run it as root through `sudo`. Review and confirm the exact command. JARVIS rejects multi-line and shell-evaluation proposals. |
| `@jarvis memory` / `@jarvis remember <note>` | View the private local `MEMORY.md` or save a durable user note. Recent chat turns and the active workspace are also stored as redacted context and supplied to later chat requests. |
| `@jarvis git status` | Run fixed, read-only Git status in the current directory. |
| `@jarvis index` / `index delete` | Explicitly index the current directory, or delete its index. Ingestion uses Git ignore rules (or `rg` outside Git), a source-file allowlist, secret redaction, file and chunk limits, and Qwen embeddings. |
| `@jarvis watch [--interval seconds]` | Start the optional user service `localmindd.service`. It polls deterministic thresholds; it does not invoke an LLM on each poll. |
| `@jarvis watch status` / `watch stop` | Inspect or stop that user service. |
| `@jarvis stop` | Stop the backend started by JARVIS. |

Piped input is capped at 64 KiB and redacted before model use. Ordinary shell history contributes only command text/exit metadata when an integration explicitly supplies it; it never claims to know prior stdout. This installation does not add shell hooks or completions.

In the full-screen interface, press **F1** for help, **F2** to cycle modes,
or **Esc** to stop displaying a streamed reply. `/copy code` copies the
last fenced block. `/open PATH` previews a Qt 6 launch, and `/approve`
starts the exact command as your user. A pasted `qml6 PATH` opens the
same preview.

In the full-screen chat, `/command TASK` proposes an administrator command
and `/run COMMAND` previews the command you supply. The transcript shows
the request and the command. Use `/approve` to run it or **Esc** to cancel.
The exit status and redacted output appear in the transcript.

Copy an image, then press **F3** or submit `/image` to attach it from the
clipboard. Clipboard access uses `wl-paste` on Wayland or `xclip` on X11.
Use `/image PATH` or paste an image file path to attach a saved image.
JARVIS accepts up to two PNG, JPEG, or WebP files of 5 MiB each. The local
vision stage reads the images and passes text observations to the answering
model. Edit `execution.vision_model` in the model configuration to use
another installed Ollama vision model. `/images clear` removes attachments.

Run `@jarvis calculator install` to add **LocalMind Calculator** to your
desktop app menu. In JARVIS, `/calculator` previews opening the installed app.

Workspace reads are bounded and secret-redacted. Run JARVIS from the project directory. For repository edits, use the build flow to validate and review a patch in a detached Git worktree. New applications and scripts are created in fresh paths. JARVIS checks generated shell scripts with `bash -n` and saves them for review. On Nizho, JARVIS distinguishes the Fedora bootc and Plasma target from the observed host. User-space projects and systemd user timers fit the immutable image update model.

JARVIS memory lives at `${XDG_STATE_HOME:-~/.local/state}/localmind/MEMORY.md` with user-only file permissions. The backend keeps it shared across terminal, desktop, and SDK sessions. It stores explicit notes, the most recent redacted conversation excerpts, and the last active workspace; it is injected as untrusted context and does not train or modify model weights. The existing SQLite session history remains available separately.

See [JARVIS permissions and authentication](jarvis-permissions.md) for the approval UI, Linux authentication boundary, and safe manual checks.

## Models and observed capabilities

Model aliases are resolved against the running Ollama inventory. Current Ollama metadata lists `qwen3.5:4b` and `qwen2.5-coder:3b` with tool capability labels, but JARVIS does not enable model-issued tool calls. All execution described here is through fixed application code; the models cannot issue shell commands.

| Alias | Tag | Observed result |
| --- | --- | --- |
| `general` | `qwen3.5:4b` | Generated `JARVIS_READY`; Ollama reported `100% GPU`, 4096 context. Cold startup in this session took about 90 seconds; the four generated tokens measured about 30.6 tokens/s. |
| `coding` | `qwen2.5-coder:3b` | Generated a valid patch for a temporary Git repository. Ollama reported `100% GPU`; user approval was rejected in the smoke test and the source repo stayed clean. |
| `embeddings` | `qwen3-embedding:0.6b` | Returned a 1024-dimensional vector and retrieved the matching local README chunk with cosine similarity 0.883. |
| `fast` | `qwen3.5:2b` | Installed and dynamically discovered; deterministic routing sends short summarize/classify/extract/convert/format requests here. No benchmark performed. |

Ollama listens on `127.0.0.1:11434`; LocalMind listens on `127.0.0.1:8420`. Runtime routing uses one in-process generation slot. No remote fallback is enabled.

## Local storage and privacy

Runtime data now defaults to `${XDG_DATA_HOME:-~/.local/share}/localmind/localmind.db`, with user-only directory and database permissions. On first startup, the previous `backend/localmind.db` is backed up into this private location. JARVIS conversations, retrieval text, JARVIS checkpoints, and coding approval paths are removed from the tracked legacy database after the copy succeeds. Set `LOCALMIND_DB_PATH` to select another database path.

Conversation and graph state are persisted locally. Indexing is opt-in and scoped to the current directory. Index metadata stores relative paths; it does not store the absolute workspace path. `@jarvis history delete <uuid>` and `@jarvis index delete` remove those records.

JARVIS uses the local Ollama endpoint and disallows cloud fallback. Host diagnostics and workspace context are sent only to the local LocalMind backend and the configured local Ollama server. No cloud inference or remote telemetry route is configured. System evidence is collected by fixed, read-only local tools; privileged actions remain explicit and audited.

### Disk usage snapshot (2026-11-18)

The root filesystem was 45 GiB total, 40 GiB used, and 3.7 GiB available (92%). The largest root-level directories observed were `/var` (16 GiB), `/usr` (14 GiB), and `/opt` (8.7 GiB). `/var/cache/pacman/pkg` accounted for 12 GiB, `/var/tmp/buildah-cache-1000` for 3.4 GiB, and `/opt/cuda` for 5.4 GiB.

The separate `/home` filesystem was 412 GiB total, 165 GiB used, and 226 GiB available (43%). `/home/ravi/.cache` accounted for 81 GiB. Its largest observed children were `.cache/nizho-build-tools` (33 GiB), `.cache/archon` (18 GiB), `.cache/ythub-build-tools` (12 GiB), and `.cache/uv` (7.8 GiB). These are observations only; no files were removed. Some protected overlay and Ollama model-store directories were unreadable to the non-root diagnostic process, so affected totals can be undercounts.

## Monitoring

`@jarvis watch` writes a user unit at `~/.config/systemd/user/localmindd.service`, runs it without root, and starts it without enabling it at boot. It checks memory, root filesystem pressure, and failed systemd units at the selected interval. Inspect logs with:

```sh
journalctl --user -u localmindd.service
```

Stop it with `@jarvis watch stop`. No automated repair action is enabled.

## Host findings during implementation

The detected host is an x86_64 Arch Linux system with a 12-thread CPU, 16 GiB RAM, an RTX 4050 Laptop GPU (6141 MiB reported), NVIDIA driver 580.196.07, and kernel `7.2.11-arch1-1`. The root filesystem had about 3.7 GiB free (92% used) at the last check. `journalctl -k` showed recent Intel `iwlwifi` device-reset/flush errors. These were observed and not changed. No driver replacement, package upgrade, or reboot was performed.

## Known implementation boundaries

- The current LangGraph assistant graph classifies requests, selects a bounded system collector for drivers, network, storage, services, logs, ports, updates, packages, processes, or general health, gathers that evidence, and checkpoints state. ReproLens remains the existing specialized multi-step workflow. The full set of independent specialist agents, parallel investigator aggregation, and general-purpose human-interrupt/resume workflows requested for JARVIS are not yet implemented.
- The Agents & Graphs view and `/api/jarvis/agents` endpoint display the currently implemented request router and ReproLens nodes and edges, with installed model aliases reported from the live Ollama registry. This catalog does not imply that the larger proposed specialist roster has been implemented.
- System collectors are read-only. Archon package installs use a reviewed plan and OS Polkit authorization. Explicit system action requests can route to the command agent and run a single displayed argv command through `sudo`; the JARVIS backend and model remain under the normal user account.
- The model cannot directly execute tools or receive a password. `sudo` owns authentication and decides when its cached authorization has expired; LocalMind never reads or stores credentials.
- Coding Build is a generated-patch workflow in an isolated Git worktree, not an autonomous edit/test loop. It refuses dirty repositories. It does not run tests or build commands.
- Repository retrieval is an opt-in SQLite cosine index; there is no incremental watcher or index UI picker. Desktop chat and terminal share persisted session IDs, but the desktop app does not yet expose the CLI's repository index or coding approval flow.
- There is no managed PTY, Bash/Zsh metadata hook, shell completion, incident history UI, or dedicated audit viewer.
- Model tool-calling and structured-output claims are not capability-tested and are disabled in JARVIS. All claimed GPU use above is based on Ollama's live process report.

## Launch

```sh
@jarvis
```

For the existing desktop/frontend development workflow, run the repository's `scripts/dev-localmind.sh` from the LocalMind checkout. The desktop JARVIS view uses the same loopback API and persisted conversations.
