# UI bug audit — 13 October 2026

This follow-up addresses the dropdown screenshot and related frontend usability defects. It does not certify the backend's simulated inference as real model execution.

| Bug found | Correction | Verification |
|---|---|---|
| Windows-native dropdowns opened light menus with low-contrast text | Shared dark Select replaces every native select in the app | Source menu and settings menu opened in browser |
| Menus could be clipped by scroll containers or extend beyond the viewport | Menu portal with viewport-aware placement, height limits and wrapping labels | Desktop and phone menu inspection |
| Dropdown behavior depended on mouse input | Arrow keys, Home/End, Enter, Escape, Tab and initial-letter selection; disabled options skipped | Keyboard source switch and disabled inference option checked |
| Modal keyboard focus could escape into the app | Shared Dialog makes the background inert and traps Tab; restores the trigger focus | Create dialog Tab wrap and model dialog Escape checked |
| Register/create modals had fixed widths and weak error handling | Responsive dialogs, actual labels, busy states, inline validation errors | Invalid model extension, empty create form and workflow creation checked |
| Repeated model operations could overlap | Model-operation locks, pending button labels and disabled controls | Code review; operation state is driven by awaited adapter calls |
| Live settings silently returned demo defaults when offline | Failed reads and writes now reject rather than claim success | Unit regressions; disconnected settings page checked |
| Empty/out-of-range numeric settings could be saved | Validation of ports, concurrency, timeouts, memory thresholds and retention | Unit regressions and 70000-port browser check |
| Startup generated several overlapping offline error toasts | Cancellable batch loading and one connection banner with Retry | Live/offline mode transitions checked |
| Old requests could overwrite a newly selected data source | Adapter identity guards on bootstrap, refresh and provider mutations | Code review; source-switch browser checks |
| Missing request timeouts could leave loading indicators stuck | Read requests bounded to 10 seconds, mutations to 120 seconds | Adapter regression verifies AbortSignal is supplied |
| Deleting an active workflow could leave a stale selection | Refresh checks that the selected workflow remains in the library | Code review |
| Navigation discarded unsaved graph, API and settings edits | Studio draft cache plus retained visited views; data-source switches reset page state | Unsaved node rename survived navigation; settings value survived browser Back |
| Browser Back and reload did not resolve the active page | Hash-based view navigation and hashchange handling | Browser Back restored Runtime & Settings |
| Resize/panel changes left the graph at a stale zoom or clipped | Canvas ResizeObserver fits visible canvases; avoids fitting hidden views | Phone/tablet/desktop navigation and graph inspection |
| Phone panels consumed the entire canvas or hid the inspector | Palette/inspector overlays; mutually exclusive at compact widths | Adding a node opened the inspector and closed the palette |
| Node IDs could collide and invalid connections were accepted | UUID node IDs; self and duplicate connections rejected; locked-canvas keyboard deletion blocked | Code review; add/edit/undo/redo exercised in the previous pass |
| Model test results could appear under another selected model | Results tied to the tested model ID | Code review |
| Empty searches displayed unrelated model/run details | Selection is restricted to filtered results | Search and Failed run filter checked |
| Header/body validation silently fell back to a different API request | Invalid headers, malformed JSON bodies and invalid endpoint paths produce errors | Header browser check and unit regressions |
| cURL ignored edited headers and escaped apostrophes incorrectly | Snippet uses the actual request, headers and shell-safe single quoting | Unit regressions |
| Playground swallowed non-JSON server responses | Text bodies are preserved | Unit regression with HTTP 503 text response |
| Network failures pretended to be HTTP 500 responses | Transport failures show Network Error without an invented HTTP status | Unit regression |
| Response headers had no inspection view | Body and response-header tabs; copying follows the active response view | Real backend HTTP 200 and headers checked |
| Choosing another API preset left an unrelated response visible | Preset change clears response/error state | Code review |
| The API address used unapplied settings rather than the running API | Address follows runtime status; settings explain backend restart requirements | Live request targeted 127.0.0.1:8420 |
| Imported graphs could contain null/duplicate/unsupported nodes or dangling edges | Import parser validates required fields and normalizes imported metadata | Import regression suite |
| Re-importing the same file did not trigger a change | File input resets after selection; size limit and error reasons added | Code review |
| Model memory meter assumed a fixed 16 GB capacity | Removed unsupported capacity meter | Model page inspection |
| Run export controls clipped at phone width | Header actions wrap within their panel | Detected by responsive matrix; affected view rechecked |
| Trace rows squeezed node labels and messages into narrow columns | Compact trace rows use a two-row layout | Phone run trace screenshot inspection |
| Long request URLs and form controls crowded compact layouts | Dedicated responsive URL bar, stacked API panels, wrapping controls and table scroll | Phone API inspection |
| Clipboard controls reported success before copying completed | Await clipboard completion and report failures | Code review |
| Icon-only compact navigation and notifications lacked explicit accessible names | Navigation labels, notification roles/live announcements, named dismiss controls | Browser accessibility snapshots |
| Toasts and long IDs could overflow smaller screens | Bounded notification width and wrapping long identifiers | Responsive checks |
| Palette searches could leave an unexplained blank panel | Explicit no-match state | Code review |
| The frontend shipped all six views in one large initial bundle | Lazy view imports; visited views remain mounted to preserve edits | Production build has no chunk-size warning |

## Results

- `npm run test:ui`: **16 passed, 0 failed**. Exercises production validation and API adapter code bundled with the installed Rolldown toolchain; fetch is mocked for deterministic failure cases.
- `npm run build`: passed TypeScript and Vite; no bundle-size warning.
- `npm run lint`: exits successfully; remaining warnings concern React effect/state and Fast Refresh organization, plus the existing demo adapter's unused input parameter. Rules were not disabled.
- Browser matrix: all six pages at **390, 768 and 1440 px**. Initially found one clipped export button at 390 px; corrected and rechecked that view. Model table horizontal scrolling is intentional.
- Browser checks: source-menu mouse/keyboard selection, disabled options, offline settings, invalid settings, modal focus/Escape, create workflow, node draft preservation, API header validation, real API response/header inspection, Back navigation and retained form values.
- Backend started with `python -m uvicorn backend.main:app --host 127.0.0.1 --port 8420`. Live GET `/api/runtime/resources` returned HTTP 200 through the frontend. No real-model inference was established.

## Remaining limits

- Backend model inference remains simulated; API connectivity is not proof that a model is genuinely loaded.
- Demo data is temporary. Draft/page state survives in-app navigation but not a full browser reload or a data-source change; save/export data you need to keep.
- Full LangGraph execution, cancellation, checkpoints, real model lifecycle and complete ReproLens correctness are not certified by these frontend checks.
- This inventory records discovered defects and tested fixes, not a claim that every possible bug has been eliminated.

A further live-data check found an existing saved workflow with zero nodes. The studio now shows an explicit empty-graph state with a Browse components action instead of an unexplained blank canvas.

Final verification repeated all 18 page/width combinations against the connected backend after the retained-view changes. No page-level horizontal overflow or clipped non-table buttons was found. Empty workflows also disable Run workflow until a node is added.
