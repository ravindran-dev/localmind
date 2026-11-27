# OpenCode terminal UI reference for JARVIS

## Evidence and version

REA inspected the installed `/home/ravi/.opencode/bin/opencode` executable without running it. It identified the artifact as a Bun standalone executable, with the embedded CLI identifying itself as OpenCode 2.3.0. The REA inventory reported 698 embedded modules and complete container-entry coverage. REA extracted the application files to `/tmp/opencode-extracted-rea`; the complete inventory and extraction report are in `/tmp/opencode-binary-evidence.json` and `/tmp/opencode-extract-result.json`.

REA's static JavaScript analysis then parsed two selected embedded chunks containing the agent/model selector UI markers. It reported 1,711 findings and no parse failures. This was a focused selection: 649 inventoried files were left outside analysis, graph coverage was incomplete, and the semantic alias-selection budget was reached. Those results help identify UI-bearing modules; they do not prove runtime behavior or cover the entire binary. The selected-chunk report is `/tmp/opencode-tui-analysis-summary.json`.

The public OpenCode source checked out at commit `1862f2ce5c4ac5ec9b47b4aea85a5412f8e23a19` on 2026-11-18 declares `@opencode/tui` version 2.3.0, matching the installed binary's CLI version. Source references below are from that checkout.

### Follow-up source analysis (2026-11-19)

REA 6.9.0 analyzed selected files from the user's OpenCode 2.3.0 checkout at commit `56dc95bff5f002321a12de5bbbe2783cd0c87e2a` under `packages/tui` and `packages/core`. The TUI selection covered `routes/home.tsx`, `component/session-frame.tsx`, `routes/session/sidebar.tsx`, `routes/session/index.tsx`, `component/prompt/index.tsx`, and `ui/layout.ts`. The core selection covered `session/runner/llm.ts`, `session/execution.ts`, `tool/runtime.ts`, the `read` and `write` tools, and `permission.ts`. All 12 selected files parsed without failures. These are source-level findings with partial graph coverage; REA's limitations and unselected files remain unknown, and this analysis does not claim runtime behavior.

The selected source confirms a home-first route, session-scoped transcript and prompt, responsive right pane/sidebar, and a backend session runner that executes validated tools with permission handling. JARVIS adopts the home-first session behavior and context pane, with a local filesystem tool loop for listing, reading, and writing paths. Protected file operations use OS authentication. Its repository build mode keeps the reviewable isolated-worktree patch flow.

REA's report establishes the shipped artifact format, module inventory, and extracted files. The layout details below come from the matching OpenCode source; static artifact inspection alone does not establish runtime appearance or behavior.

## OpenCode layout

### Home

OpenCode's home route keeps the screen quiet: a centered wordmark, a centered prompt box with a 75-column maximum, and a small footer. The rest of the terminal stays open. The home prompt supports seed suggestions and respects the selected agent and model. See `packages/tui/src/routes/home.tsx`.

```text
┌──────────────────────────────────────────────────────────────┐
│                                                              │
│                       OpenCode                               │
│                                                              │
│                  ┌──────────────────────┐                    │
│                  │ Ask or build…        │                    │
│                  └──────────────────────┘                    │
│                                                              │
│            workspace / location          keyboard help       │
└──────────────────────────────────────────────────────────────┘
```

### Active session

The session uses a vertical session-tab rail when the terminal is wide enough, a primary conversation pane, and an optional right pane. The conversation owns the transcript and prompt composer. The right pane can show session context, an embedded terminal, or a plugin panel. The session sidebar is 42 columns and appears automatically when the terminal has more than 120 columns; narrower layouts can overlay it. See `packages/tui/src/component/session-frame.tsx`, `packages/tui/src/routes/session/sidebar.tsx`, and `packages/tui/src/ui/layout.ts`.

```text
┌──────┬─────────────────────────────────────┬──────────────────┐
│ tabs │ session title / conversation        │ context sidebar  │
│      │                                      │                  │
│  1   │ user request                         │ workspace facts  │
│  2   │ JARVIS/OpenCode response             │ tools / todos    │
│      │ tool activity and results            │ session context  │
│      │                                      │                  │
│      │ prompt composer                      │ session footer   │
│      │ mode · agent · model · location      │                  │
└──────┴─────────────────────────────────────┴──────────────────┘
```

At narrow widths, OpenCode prioritizes the conversation and turns auxiliary content into a toggleable overlay. Pane widths preserve minimum space for the transcript instead of squeezing every panel onto the screen.

### Transcript scrolling and response formatting

The OpenCode session route uses a sticky scroll box and explicit page, line, and half-page movement commands. The session frame forwards wheel events to that scroll box. JARVIS follows the same interaction model with Page Up/Down, Ctrl+Up/Down, and mouse-wheel bindings while leaving focus in the composer. Its transcript tracks distance from the bottom so new responses remain visible when the reader has not scrolled away. The terminal renderer also cleans common Markdown headings, emphasis, bullets, and table separators before wrapping text to the conversation width.

### Agent, model, and approval surfaces

- Agent selection is a searchable dialog showing each agent's description and the current selection (`packages/tui/src/component/dialog-agent.tsx`).
- Model selection is a separate searchable dialog; model choice is visible in the prompt metadata row (`packages/tui/src/component/dialog-model.tsx`, `packages/tui/src/component/prompt/index.tsx`).
- The prompt footer changes to a spinner and interrupt state while work is running. Otherwise it shows the working location and attached-file context.
- The running spinner is an explicit component, not a fabricated progress percentage (`packages/tui/src/component/spinner.tsx`).
- Permission requests replace the prompt with a focused decision surface. For file edits, the surface can show a diff; for other actions it shows the presented resources and explicit once/reject choices (`packages/tui/src/routes/session/permission.tsx`).

This keeps the active task in the transcript and puts changing context, tools, and controls in nearby, bounded surfaces.

OpenCode's system theme uses cyan for primary/accent, magenta for secondary, green for success, yellow for warnings, and red for errors (`packages/tui/src/theme/system.ts`). JARVIS uses those semantic colors in the terminal and disables ANSI color for redirected output or `NO_COLOR`; `JARVIS_COLOR=always|never` can override detection.

## JARVIS layout adaptation

JARVIS should use the same hierarchy, with local-first status and evidence made explicit:

```text
┌──────┬─────────────────────────────────────┬──────────────────┐
│ sess │ JARVIS · Ask/Plan/Build/Review       │ active context   │
│ tabs │ workspace · branch · session         │ selected agent   │
│      │                                      │ model alias      │
│      │ conversation                         │ system evidence  │
│      │ task/tool progress and real results  │ graph trace      │
│      │ reviewable patch or diagnostic       │ pending approvals│
│      │ composer                             │                  │
│      │ mode · agent · model · local status  │                  │
└──────┴─────────────────────────────────────┴──────────────────┘
```

Terminal commands should retain the same readable hierarchy without forcing a full-screen session: `@jarvis agents` lists live roles and model availability; `@jarvis workflow` shows the LangGraph nodes and transitions. The CLI now renders both in bounded terminal panels.

JARVIS should reuse one conversation/task stream for terminal and desktop sessions. Keep routine system readings deterministic; show collected facts and source paths as evidence; show generated files as artifacts with syntax status and a clear approval prompt before running them. Never report a suggested command as an observed result.

## LocalMind runtime mapping

The internal integration follows the same separations used by OpenCode's agent and tool layers, while keeping LocalMind's Python/FastAPI runtime:

| Runtime concept | LocalMind/JARVIS implementation |
| --- | --- |
| Agent | `/api/jarvis/agents` publishes each implemented role and its allowed `tool_ids`. |
| Tool | `backend/jarvis/tools.py` registers stable tool IDs, JSON input schemas, descriptions, permitted agents, and approval policy. |
| Tool invocation | `POST /api/jarvis/tools/{tool_id}/invoke` validates arguments and returns a standard `completed`, `failed`, or `permission_required` result. |
| Permission request | Mutating Archon installation returns a reviewed command and plan hash first. The caller must submit a separate approved invocation; Archon rechecks its plan and Polkit handles authentication. |
| Session and messages | Existing SQLite JARVIS sessions remain shared by desktop, CLI, and SDK. LangGraph checkpointing keeps the request route state. |
| Tool trace | Tool IDs, agent identity, session ID, and result status are written to the local audit log. Streaming chat can emit a `tool_request` event. |
| Client surfaces | The CLI, desktop JARVIS view, Agents & Graphs view, and Python SDK all consume the same registry. |

The current built-in registry includes `system.inspect`, `filesystem.list`, `filesystem.read`, `filesystem.write`, `workspace.search`, `image.generate`, and `package.install`. The language model does not receive arbitrary shell execution. The graph routes recognized package-install intents to the package tool directly, avoiding a general-model turn; the tool itself only prepares a plan until the user approves it.

## Source references

- [OpenCode repository at the inspected commit](https://github.com/anomalyco/opencode/tree/1862f2ce5c4ac5ec9b47b4aea85a5412f8e23a19/packages/tui)
- `packages/tui/src/routes/home.tsx` — centered home prompt.
- `packages/tui/src/component/session-frame.tsx` — transcript and right-pane composition.
- `packages/tui/src/routes/session/sidebar.tsx` — contextual sidebar structure.
- `packages/tui/src/ui/layout.ts` — sidebar and pane width constraints.
- `packages/tui/src/component/dialog-agent.tsx` and `dialog-model.tsx` — agent/model selection.
- `packages/tui/src/component/prompt/index.tsx` — composer metadata and running status.
- `packages/tui/src/component/spinner.tsx` — animated active-state indicator.
- `packages/tui/src/routes/session/permission.tsx` — approval display and choices.
