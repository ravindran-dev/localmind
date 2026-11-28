# React + TypeScript + Vite

This template provides a minimal setup to get React working in Vite with HMR and some Oxlint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

## React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

## Expanding the Oxlint configuration

If you are developing a production application, we recommend enabling type-aware lint rules by installing `oxlint-tsgolint` and editing `.oxlintrc.json`:

```json
{
  "$schema": "./node_modules/oxlint/configuration_schema.json",
  "plugins": ["react", "typescript", "oxc"],
  "options": {
    "typeAware": true
  },
  "rules": {
    "react/rules-of-hooks": "error",
    "react/only-export-components": ["warn", { "allowConstantExport": true }]
  }
}
```

See the [Oxlint rules documentation](https://oxc.rs/docs/guide/usage/linter/rules) for the full list of rules and categories.
# LocalMind JARVIS

JARVIS is LocalMind's terminal assistant and agent runtime. Install the
loopback-only terminal stack with Git, `uv`, stable Rust, and a local Ollama service available:

```bash
app_dir="${XDG_DATA_HOME:-$HOME/.local/share}/localmind/app"
git clone --depth 1 https://github.com/ravindran-dev/localmind.git "$app_dir"
LOCALMIND_INSTALL_DIR="$app_dir" bash "$app_dir/install.sh"
```

Open a new terminal and run `@jarvis`. The installer builds a native `localmind`
launcher and links `@jarvis` to it. For terminal animation and color details,
agent events, the SDK, and update instructions, see
[`docs/setup/sdk-and-installation.md`](docs/setup/sdk-and-installation.md).

On Nizho, run LocalMind as your user and keep its app checkout, database, and
generated projects in writable user directories. JARVIS uses the published
Nizho bootc status for update questions and distinguishes the observed host
from a Nizho target named in a request. For example:

```bash
@jarvis "Create a GUI calculator for Nizho OS with keyboard input and divide-by-zero handling"
```

A direct app build creates a fresh project directory. The standard calculator
uses a tested Qt Quick template with keyboard input, decimals, and
divide-by-zero handling. Use a project's directory for read-only workspace
questions and review generated repository patches before applying them to a
detached worktree.

The Rust system-monitor project in `~/Jarvis` forwards `jarvis` and
`jarvis assistant ...` into this same session/runtime; `jarvis monitor` keeps
its native host dashboard.
