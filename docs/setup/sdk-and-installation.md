# LocalMind Agent SDK and installation

For an opt-in Nizho OS bootc image, see the [Fedora 44 RPM build and guest checks](nizho-package.md).

## Install on a development workstation

Prerequisites are Git, `uv`, and the stable Rust toolchain. From any terminal,
clone the release checkout and install its pinned Python environment and native
user launcher:

```bash
app_dir="${XDG_DATA_HOME:-$HOME/.local/share}/localmind/app"
git clone --depth 1 https://github.com/ravindran-dev/localmind.git "$app_dir"
LOCALMIND_INSTALL_DIR="$app_dir" bash "$app_dir/install.sh"
```

The installer builds the small native `localmind` launcher and links `@jarvis`
to it in `~/.local/bin`; the Rust launcher starts the locked Python CLI from the
installed source checkout without invoking a shell. It adds `~/.local/bin` to
the active shell's startup file when necessary. The installer does not use
sudo, install a system service, or enable public network access. Start a new
terminal and run `@jarvis` (or `localmind`).

For a source checkout that is already present, run:

```bash
uv sync --locked && bash scripts/install-jarvis.sh
```

To build just the native terminal launcher from this checkout, use:

```bash
LOCALMIND_INSTALL_DIR="$PWD" cargo build --release --manifest-path native-launcher/Cargo.toml
```

Set `LOCALMIND_INSTALL_DIR` to install into a different path. Existing checkout
changes are preserved: the installer refuses to update a dirty checkout and
asks you to choose another install directory. `LOCALMIND_REF` selects a Git
branch or tag. The background API listens on loopback `127.0.0.1:8420`; Ollama
stays on loopback `127.0.0.1:11434`. The private SQLite database lives next to
the app directory in `${XDG_DATA_HOME:-$HOME/.local/share}/localmind`.

## SDK

`localmind_sdk.LocalMindClient` is the supported Python interface for local
health, models, agents, workflows, and streaming chat. It rejects non-loopback
base URLs, sends no cloud requests, and yields structured `AgentEvent` values
for `meta`, `agent`, `token`, `done`, and `error` events.

```python
from localmind_sdk import LocalMindClient

with LocalMindClient() as mind:
    print(mind.models())
    for event in mind.stream_chat("Explain this compiler error", context="..."):
        if event.event == "agent":
            print("agent:", event.data)
        elif event.event == "token":
            print(event.data["text"], end="", flush=True)
        elif event.event == "error":
            raise RuntimeError(event.data["error"])
```

The SDK source is included in this repository and builds as a wheel with
`uv build --wheel`. It can also be imported directly from a checkout after
`uv sync --locked`.

Agent events include the actual selected role/model. Context metadata tells the
caller whether an answer used recent session messages, caller-provided context,
a live local system snapshot, or the local workspace index. Deterministic system
inventory such as process listings is marked `system-observer (no LLM)` rather
than attributing observations to a model.

The shared typed tool registry is available through `mind.tools()` and
`mind.invoke_tool(...)`. Permission-gated tools return a
`permission_required` response with a reviewable request; invoke again with the
returned plan hash and explicit `approved=True` only after the user approves.
Agent/tool ownership and argument schemas are included in the catalog.

## Rust JARVIS repository

The Rust project in `~/Jarvis` remains the native host monitor. `jarvis monitor`
opens that dashboard; `jarvis` and `jarvis assistant ...` forward to the shared
LocalMind assistant. `LOCALMIND_JARVIS_BIN` can select another installed
launcher. The Rust client does not create a second model runtime or bypass the
LocalMind loopback gateway.

## Run and troubleshoot

```bash
@jarvis status
@jarvis models
@jarvis agents
@jarvis workflow
@jarvis system processes
```

Streaming failures include their stage and selected model. Check `@jarvis
status`, `systemctl status ollama`, and the backend log at
`$XDG_STATE_HOME/localmind/backend.log` (default `~/.local/state/localmind/backend.log`).
An unavailable model remains a visible error; the router does not switch to a
remote provider.
