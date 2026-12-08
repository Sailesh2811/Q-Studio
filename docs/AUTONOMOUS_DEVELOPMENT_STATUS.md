# Autonomous development status

Recovery file: read this first after an interruption. Last updated 2026-11-29 after Milestone 10. Nothing is committed.

## Current milestone
**M10 done** (full testing, bug fixing, documentation). Remaining work is the roadmap (`docs/extension-system/FUTURE_ROADMAP.md`).

## Completed
| Milestone | Outcome |
|---|---|
| M1 audit | `docs/extension-system/ARCHITECTURE_AUDIT.md`, `CONTRACTS.md` |
| M2 marketplace + discovery | live Open VSX search/details/categories; UI with 7 tabs, filters, sort, details (8 tabs) |
| M3 install/management | VSIX + Open VSX install, integrity, atomic, dependency-aware, enable/disable/update/downgrade/pin/auto-update, import/export |
| M4 host | `vscode-host/` Node process, OS permission model, watchdog, limits, crash recovery |
| M5 API layer | 315 tabled `vscode` members (192 full / 43 partial / 80 unsupported), generated reference |
| M6 contributions | commands, keybindings, themes, snippets, status, settings reach the UI; others counted and disclosed |
| M7 reference extensions | real: markdownlint, ESLint (unsandboxed), npm IntelliSense (activation), C/C++ Themes; limited: .NET tool, Firefox Debug, Edge Tools; Qaulium C/C++ Tools/Pack/SDK Manager replace the proprietary Microsoft ones |
| M8 dev tools + quantum | VSIX import/export, logs, manifest validation; quantum extensions run on the same host (OpenQASM etc. on the `.qext` host; the Node host accepts any VS Code-compatible package) |
| M9 security/performance | `SECURITY_REPORT.md`, `PERFORMANCE_REPORT.md` |
| M10 tests/docs | 840 Python + 129 host + 7 perf + 647 frontend + 10 Playwright pass; 27 bugs resolved; all reports written |

## Under development
Nothing in progress.

## Pending (see FUTURE_ROADMAP.md)
Sandbox read-path grants (unlock ESLint/.NET inside the sandbox), DAP client, terminal, LSP client in Studio,
TextMate grammars, signature verification, one host per extension, Node-host dev workspace.

## External blockers and decisions
* Microsoft C/C++, C/C++ DevTools, C/C++ Extension Pack: not on Open VSX, proprietary: **not downloaded**; Qaulium equivalents built.
* The "reference image" in the brief was never attached; the list in the brief was used.
* Waiting on the owner: the dataset-checksum `git checkout`, deleting the leftover `[examples.hello]` section of the real
  `AppData\Roaming\Qaulium Studio\settings.toml` (test pollution from earlier, blocked by the environment), real GitHub login test,
  and committing.

## Bugs
`tests/extension-system/BUG_TRACKER.md`: 33 recorded, 33 resolved (each with a failing-before/passing-after test).

## Tests executed / results (final run)
* `tests/extension-system`: 840 passed, 1 skipped (symlink right).
* `vscode-host`: 129 passed; performance 7 passed.
* Frontend: 647 passed, `tsc` and Biome lint clean; Playwright chromium: 10 passed.
* Repository gates (route security 247, manifests, naming, mocks, banned names, admin separation, contracts): pass.
* Real end-to-end through the UI: search, details, consent, re-consent, install, installed, disable, enable, uninstall.

## Next execution task
None required. A second dev server may still be running (`qstudio serve --port 8101`, `vite --config vite.config.alt.ts` on 3101);
stop both and delete `frontend/vite.config.alt.ts` when finished.
