# JARVIS terminal agent

LocalMind serves JARVIS through the same loopback FastAPI and Ollama gateway used by the desktop app. The CLI is installed at `~/.local/bin/@jarvis`; the user's PATH already contains that directory. The CLI starts the backend on demand, and `@jarvis stop` stops only a backend process that JARVIS started and recorded.

## Commands

| Command | Behavior |
| --- | --- |
| `@jarvis` | Open the full-screen TUI and restore the last saved conversation. `@jarvis --new` opens a fresh chat. The home screen centers the composer; active sessions use a session tab, conversation pane, pinned composer, and a context sidebar on terminals at least 120 columns wide. `/sidebar` toggles that pane. The sidebar shows the workspace, branch, selected mode, live agent/model, evidence state, context sources, and available tools. In coding modes, the local model can list and read text in the selected project. Calls and results appear in the transcript. Enter sends. Shift+Enter inserts a line break in terminals that distinguish it, such as Kitty. Ctrl+J remains available in legacy terminals. Long and multiline pastes are collapsed in the composer. `/new` starts a session; `/exit` closes the client. |
| `@jarvis <request>` | Send a natural-language request through LangGraph routing and the local model gateway. |
| `@jarvis status` / `models` / `history` | Read runtime status, Ollama inventory, or persisted conversation list. |
| `@jarvis doctor [--json]` | Check the running LocalMind API, Ollama, and installed chat models. Read the same results as plain text or JSON. An unavailable check returns a nonzero exit status. |
| `@jarvis --voice` | Open the terminal with local microphone dictation and spoken replies enabled. |
| `@jarvis voice setup` / `voice status` | Install the optional voice packages and models in user space or check whether the audio tools and model files are available. |
| `@jarvis ask --json "question"` | Return a one-shot reply, model, session ID, and measured token counts as JSON. Use `--session ID` to continue a saved conversation. |
| `@jarvis skills list` / `skills add PATH` | List local skills or import a selected `SKILL.md` as reusable chat guidance. |
| `@jarvis schedule` | Manage scheduled read-only checks and summaries using a systemd user timer. |
| `@jarvis agents` | List implemented agent roles and live model alias availability. |
| `@jarvis tools` | List the shared typed tool registry, input schemas, owning agents, and approval policy. |
| TUI `/mode ask|plan|build|review` | Select the JARVIS interaction mode. `/agents` and `/tools` show live LocalMind registry details in the conversation. |
| `@jarvis workflow` / `@jarvis workflows` / `@jarvis graph` | Show implemented LangGraph nodes and edges. |
| `@jarvis history delete <uuid>` | Delete one local conversation and its graph checkpoint. |
| `@jarvis system health` | Collect CPU, memory, disk, NVIDIA, failed-service, port, kernel-log, and sensor data. |
| `@jarvis system privacy [--json]` | Read live DNS-over-TLS, privacy score, and privacy settings from the running Nizho daemon. |
| `@jarvis system pulse [--json]` | Read the Nizho Pulse health verdict, findings, and available telemetry. |
| `@jarvis system drivers|network|storage|services|logs` | Run bounded, fixed read-only diagnostics and print their observed output. |
| `@jarvis archon status\|search QUERY\|plan PACKAGE` | Check the detected backend and approval method, search the catalogue, or preview an install. Add `--json` for machine-readable output. |
| `@jarvis install <package> [using archon]` | Review an Arch package or one Nizho system Flatpak app and approve installation through the host’s Archon flow. |
| `@jarvis install <dependency request>` | On Arch, analyze the active conversation’s selected checkout or current workspace. JARVIS checks proposed package names against pacman’s installed inventory before asking Archon to resolve the missing packages. |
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

### The prompt box

| Keys | What they do |
| --- | --- |
| **↑ / ↓** | Move through the draft, then through earlier prompts from every session. Your unfinished draft comes back at the end. **Ctrl+P / Ctrl+N** skip straight to earlier prompts. |
| **Ctrl+R** | Search earlier prompts. **Enter** puts one in the composer, **Ctrl+R** goes to an older match, **Esc** returns to the draft. |
| **@** | Pick a project file. JARVIS reads up to four attached files with the message. Outside a project, `@` lists the Git checkouts in your home directory. |
| **!COMMAND** | Preview a command as your user, like `/run-user`. |
| **Enter** during a reply | Queue the message. It is sent when the reply ends. **↑** in an empty composer brings it back, and **Esc** stops the reply and returns everything queued. |
| **Ctrl+← / →**, **Alt+B / F** | Move by word. |
| **Ctrl+Backspace**, **Ctrl+W**, **Ctrl+Delete** | Delete a word. **Ctrl+Y** puts back what the first two deleted. |
| **Ctrl+Z**, **Ctrl+Shift+Z** | Undo and redo. |
| **Shift+arrows** or a mouse drag | Select part of the draft. Typing replaces it and **Ctrl+C** copies it. |
| **Ctrl+V** | Paste an image or text from the clipboard. |
| **Ctrl+G** | Open the draft in `$VISUAL` or `$EDITOR`. |
| **Ctrl+C** | Copy a selection, clear a draft, stop a reply, or press twice to exit. |

Pastes over five lines or 400 characters become a label such as
`[paste 1 · 40 lines]`, which moves and deletes as one character and is sent in full.
In the transcript, drag, double-click a word, or triple-click a line to copy it.
Copied code leaves out the frame drawn around it.

Earlier prompts are kept in `~/.local/state/localmind/prompt-history.jsonl`, readable
only by you, with recognized secrets redacted. Delete the file to forget them.

### How JARVIS looks things up

Name a checkout in your home directory in a question, such as “tell me about dmon”,
and JARVIS reads it first. In a project, it searches the files for the names in your
question, prefers definitions, and gives the model the matching passages. This uses
`rg` and no model call. Ignored, private and credential files are left out.

In the full-screen interface, press **F1** for help, **F2** to cycle modes,
or **Esc** to stop displaying a streamed reply. Use **F5** or `/history` to
browse saved conversations. `/history QUERY` filters by title or ID.
Open a result with `/resume NUMBER` or `/resume ID`.
Long drafts wrap at word boundaries as you type. **Shift+Enter** adds an
actual line break, and **Enter** sends the draft.
Type **/** to open the command picker and keep typing to filter by command
or description. Use **↑/↓**, **Page Up/Down**, or the mouse to navigate.
**Enter** picks an option, **Tab** inserts it into the composer, and **Esc**
closes the picker without clearing the draft. Commands that need an argument
leave the cursor in the composer. Approval prompts still apply to actions.

`/history`, `/model`, `/mode`, `/effort`, `/runtime`, `/voice`,
`/skill`, and `/schedule` open their own option lists. Type part of a saved
conversation title or ID to find and reopen it, or part of a local model name
to select it. **F5** opens history and **F6** opens models from an empty composer.

Press **F6** or enter `/model` to list installed local chat models.
Use `/model NUMBER` or `/model NAME` to select the model for chat replies in
the current terminal. Use `/model auto` to return to automatic routing.
Set `/effort off|low|medium|high` for those replies or use `/effort auto`
for the router's default. `/usage` shows recorded input and output tokens by
model since opening the current conversation, including image analysis where
the runtime reported token counts. `/doctor` shows the read-only runtime checks.
Use `/runtime context 4096` or `/runtime gpu 0` to tune Ollama for the current
terminal. The latter selects CPU inference. Use `/runtime reset` to restore
defaults. Changing the context window can reload the active model. One-shot
chat accepts `--num-ctx`, `--num-gpu`, `--model`, and `--effort`.

### Voice

The Dmon desktop overlay uses `@jarvis voice listen [--wake]` to receive microphone events as JSON lines and `@jarvis voice say` to play text from standard input. Dmon detects “Jarvis” with PocketSphinx and speaks with Piper’s Ryan voice. Use `@jarvis ask --stream-json --speak --shared -- "Your question"` to stream a reply in the current JARVIS conversation and play it as it arrives.

Voice uses PipeWire, a local multilingual Whisper Base model for transcription,
and Piper’s English Lessac voice for playback. Run `@jarvis voice setup` once
to download the speech models and dependencies.

- Press **F7** or use `/listen` to start recording. Recording stops after a
  pause in speech or after 30 seconds. Press **F7** or **Enter** to stop early,
  or **Esc** to cancel.
- Review or edit the dictated text in the composer, then press **Enter** to
  submit it as chat. Use typed input for command approvals.
- Use `/voice on` or launch `@jarvis --voice` for spoken replies and
  microphone capture from an empty **Enter**. `/voice off` turns that off.
- Spoken replies begin as sentences arrive. Use `/speak` to hear the latest
  reply and **Esc** to stop. Playback skips fenced code blocks and reads up
  to 1,800 characters.

Transcription and playback run on-device. The audio is temporary. The normal
conversation history receives the text you submit from the composer.

### Local skills and schedules

Import a selected `SKILL.md` with `@jarvis skills add PATH`. The document
needs a `name` and `description` in YAML front matter and a Markdown body.
Use `/skills` to see installed entries and `/skill NAME TASK` to apply one.
`@jarvis ask --json --skill NAME "task"` uses the same catalog from scripts.
Skill documents provide context to an explicitly selected request.

```sh
@jarvis schedule add disk-report --every 1h --check storage --summary "Summarize disk usage in three lines."
@jarvis schedule enable
@jarvis schedule show disk-report
```

JARVIS asks before saving a schedule and before starting the systemd user
timer. The timer runs while your systemd user manager is active, including
when the terminal is closed. Use `schedule run NAME` for an immediate check,
`schedule pause NAME` to pause automatic runs, or `schedule disable` to stop
the shared timer. Checks are read-only. Optional model summaries use the
running LocalMind API and the latest evidence. Results stay in private local
state and can also be read with `/schedule NAME`.

`/copy code` copies the last fenced block. `/open PATH` previews a Qt 6 launch,
and a pasted `qml6 PATH` opens the same preview.

Use the mouse wheel or **PgUp** and **PgDn** to scroll the transcript. Drag
over the text you want to copy it. Press **F4** to copy the selection again
or copy the latest reply when there is no selection. Use
`/mouse` to switch between JARVIS mouse handling and terminal-native selection.

In the full-screen chat, `/command TASK` proposes an administrator command
and `/run COMMAND` previews the command you supply. The transcript shows
the request and the command. Reply **Yes** to run it or **No** to cancel.
`/run-user COMMAND` previews an ordinary user command. Say **run that command**
to review one fenced command from the latest reply. The exit status and
redacted output are saved in the conversation.

Copy an image, then press **F3** or submit `/image` to attach it from the
clipboard. Clipboard access uses `wl-paste` on Wayland or `xclip` on X11.
Use `/image PATH` or paste an image file path to attach a saved image.
JARVIS accepts up to two PNG, JPEG, or WebP files of 5 MiB each. The local
image analysis passes observations to the answering model. For text-heavy
screenshots, JARVIS can use an installed Tesseract with English language data.
It checks the standard Tesseract data location and also supports
`${XDG_DATA_HOME:-$HOME/.local/share}/localmind/tessdata/eng.traineddata`.
Other images and uncertain text captures use the vision model.
Edit `execution.vision_model` in the model configuration to use
another installed Ollama vision model. `/images clear` removes attachments.

Run `@jarvis calculator install` to add **LocalMind Calculator** to your
desktop app menu. Run `@jarvis calculator update` to refresh the original
bundled calculator while preserving any locally edited installation.
In JARVIS, `/calculator` or “run the calculator” shows a **Yes / No** preview
before opening the installed Qt Quick app as your user.
You can also ask about the calculator or ask to open the redesign in typed
chat or dictation. JARVIS checks the local QML file and follows the
calculator version referenced by the saved conversation. Type **Yes** to
approve a launch.

Use `/calculator redesign Make it a warm amber instrument panel with square keys`
to let the local model choose a palette, spacing, corner shape, and result size.
JARVIS saves a separate QML preview. Use `/open` and answer **Yes** to open it.
The shell equivalent is `@jarvis calculator redesign "your design brief"`.

Workspace reads are bounded and secret-redacted. Run JARVIS from the project directory. For repository edits, use the build flow to validate and review a patch in a detached Git worktree. New applications and scripts are created in fresh paths. JARVIS checks generated shell scripts with `bash -n` and saves them for review. On Nizho, JARVIS distinguishes the Fedora bootc and Plasma target from the observed host. User-space projects and systemd user timers fit the immutable image update model.

For a read-only inspection, you can also ask from your home directory. Say
“Inspect the Keynix repo” to select an exact local checkout name, or give its
path, such as “Inspect the repo at `~/keynix`.” JARVIS shows the repository
in the sidebar, reads a bounded set of files, and remembers the checkout for
related questions in that conversation. An explicit path resolves duplicate
checkout names. You can also give a parent directory and checkout name or
paste the checkout path on its own to carry on with the previous repo request.
A failed lookup leaves the last successfully selected checkout available.

JARVIS starts with up to 12 recent saved messages and can pull short excerpts from
up to two older turns that match the current topic. For best results, name the
file, app, error, or feature you want to revisit. Recall searches only the active
conversation and uses the saved text without a separate model or embedding call.

JARVIS memory lives at `${XDG_STATE_HOME:-~/.local/state}/localmind/MEMORY.md` with user-only file permissions. The backend keeps it shared across terminal, desktop, and SDK sessions. It stores explicit notes, the most recent redacted conversation excerpts, and the last active workspace; it is injected as untrusted context and does not train or modify model weights. SQLite keeps the saved conversation. Redacted image observations and recorded command results remain available to later turns in that same session.

See [JARVIS permissions and authentication](jarvis-permissions.md) for the approval UI, Linux authentication boundary, and safe manual checks.

### Nizho OS

Install and run LocalMind as your normal desktop user. The launcher and
conversation state use the user’s home and XDG directories. Native checks
read the same system D-Bus services used by the Nizho Dashboard.

Use `/archon status` to check whether Nizho’s system Flatpak service is available.
`/archon search Firefox` lists application references. `/archon plan org.mozilla.firefox`
previews the resolved operations, and `/install org.mozilla.firefox` opens
Archon’s terminal review and the service’s PolicyKit authorization. If an app
ID is ambiguous, copy the full `app/ID/ARCH/BRANCH` from search. These commands
manage system Flatpak apps. OS build dependencies and RPMs belong in the bootc
image workflow.

Ask “Is DNS-over-TLS enabled?” or “Show my Nizho Pulse health” in chat, or use
`/nizho privacy` and `/nizho pulse`. These replies come directly from the OS
observations and use zero model tokens. An unavailable or stale service is
reported explicitly. The `--json` commands return structured data and exit
with status 1 when observations are unavailable. Use `@jarvis updates check`
for the current bootc deployment snapshot.

Use `/nizho audit` or `@jarvis system audit --json` to verify the Nizho agent’s
audit log for the desktop user running LocalMind. Install a current build of
`nizho-agent` in an administrator-controlled directory such as `/usr/local/bin`.
The result shows an empty log, the number of verified entries, the first
invalid line, or an unavailable check. Verification detects broken links and
modified entries. A fully rewritten chain can still verify. Audit entries stay
in the agent’s log, and the check uses zero model tokens.

The existing user scheduler also accepts `--check privacy` and `--check pulse`.
Leave the optional summary unset to record scheduled observations without a model.

### Conversation forks and local model stats

Run `/fork [TITLE]` inside a saved conversation to continue in a separate copy.
The copy keeps saved messages, repository selection, and text observations from
past images. It starts with a fresh approval state. Use `/history` to reopen the
original.

Use `/stats` or `@jarvis stats --json` for saved model turn counts, input and
output tokens, and mean model response time across conversations. Response time
includes model loading when Ollama starts cold. LocalMind records completed
text-model turns from this version onward. Forked messages count only once, and
deleting the original session removes its measurements.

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
- System collectors are read-only. Archon package installs use a reviewed plan and the host’s authentication flow. Explicit system action requests can route to the command agent and run a single displayed argv command through `sudo`. The JARVIS backend and model run under the normal user account.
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
