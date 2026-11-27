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
loopback-only terminal stack with Git, `uv`, and stable Rust already available:

```bash
git clone --depth 1 https://github.com/ravindran-dev/localmind.git "$HOME/.local/share/localmind" && bash "$HOME/.local/share/localmind/install.sh"
```

Open a new terminal and run `@jarvis`. The installer builds a native `localmind`
launcher and links `@jarvis` to it. For terminal animation and color details,
agent events, the SDK, and update instructions, see
[`docs/setup/sdk-and-installation.md`](docs/setup/sdk-and-installation.md).

The Rust system-monitor project in `~/Jarvis` forwards `jarvis` and
`jarvis assistant ...` into this same session/runtime; `jarvis monitor` keeps
its native host dashboard.
