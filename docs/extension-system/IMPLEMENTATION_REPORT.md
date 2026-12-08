# Implementation report: VS Code-compatible extension system

Date: 2026-11-29. Nothing is committed (the repository workflow was left to the owner). See `ARCHITECTURE_AUDIT.md` for the
starting point, `CONTRACTS.md` for the interfaces, `KNOWN_LIMITATIONS.md` for what does not work, and `BUG_TRACKER.md` for
every defect (33 recorded, all resolved with tests).

## 1. What was built

| Component | Where | Size / tests |
|---|---|---|
| **Node extension host** (separate OS process, NDJSON protocol, Node permission model, watchdog, resource limits) | `vscode-host/` | 129 tests + 7 performance tests, standard library only |
| **`vscode` API** (315 tabled members: 192 full, 43 partial, 80 unsupported with reasons; unsupported ones throw and notify, never no-op) | `vscode-host/lib/vscode/*` | generated reference: `API_COMPATIBILITY.md` |
| **VSIX reader/exporter, Open VSX client, dependency resolver, store, compatibility scanner, supervisor** | `backend/qstudio_ext/qstudio_ext/vsx/` | 840 Python tests in `tests/extension-system/` |
| **REST API** (`/v1/vsx`: search, details, install, VSIX import/export, enable/disable/uninstall/update/pin/downgrade, auto-update, settings, logs, contributions, language features, host control) | `backend/qstudio_api/qstudio_api/vsx_api.py`, mounted in `main.py` behind the principal | contract snapshot updated (additive) |
| **Marketplace UI** (search, 20 categories, sort, Browse/Recommended/Popular/Recent/Installed/Disabled/Built-in, details with README/changelog/dependencies/versions/compatibility/settings/logs/runtime, consent dialog, dependents dialog, VSIX import/export) | `frontend/src/components/extensions/vsx/`, `frontend/src/lib/api/vsx.ts` | 647 frontend tests overall; Playwright specs pass |
| **Editor/theme/snippet bridges** | `frontend/src/lib/vsx-bridge.ts`, `vsx-language.ts`, `hooks/use-vsx-bridge.ts` | unit tested |
| **Qaulium C/C++ Tools, Pack, SDK Manager (.NET)** (native equivalents on the existing Python host) | `extensions/qaulium-cpp-*`, `qaulium-sdk-manager` | 542 tests, real gcc |
| **First-party extensions from earlier in this session**: themes (7), editor tools (21 snippets, formatters, linters), Git export | `extensions/qaulium-themes`, `-editor-tools`, `-git` | 99 + 57 + 10 tests |
| **Reports and generators** | `docs/extension-system/*`, `scripts/regen_vsx_support_table.py`, `scripts/gen_vsx_api_compat.py` | `--check` modes |

About 6,800 lines of new backend and host code and 3,400 lines of new frontend code, plus tests.

## 2. Verified by running the real thing
* **Real UI against the real backend and real Open VSX:** search "markdownlint" → details → consent → (re-consent after the
  scan found one more permission) → install with the SHA-256 matched against the registry → Installed tab → disable → enable →
  uninstall. This run found INT-004 (every install was refused) that no component test had caught.
* **Real extensions executing:** markdownlint produced 9 genuine diagnostics inside the sandboxed host; the real ESLint
  extension started its real language server and reported 6 real lint errors (outside the sandbox); the .NET Install Tool,
  npm IntelliSense, Firefox Debug and C/C++ Themes loaded.
* **Failure isolation:** killing the host does not affect the API; the next command restarts it and succeeds.

## 3. Results of the final run

| Suite | Result |
|---|---|
| `tests/extension-system` (Python: functional 733, compatibility 28, security 61, performance 1, regression 18) | **840 passed, 1 skipped** (a symlink test; no symlink right on this account) |
| `vscode-host` (`npm test`, `npm run test:perf`) | **129 / 129** and **7 / 7** |
| Frontend (`vitest`) | **647 / 647** passed; `tsc` clean; lint clean |
| Playwright (chromium): marketplace, view-switch, create-project specs | **10 / 10** |
| Repository gates: route security, manifests, naming, mock markers, banned names, admin separation, API contract | all pass |

## 4. Acceptance criteria from the brief

| Criterion | Status |
|---|---|
| Marketplace functional | **Met** (live Open VSX; no hard-coded data in `src`). The "Built-in" tab exists but the VS Code store has no built-in VS Code extensions, so it is empty; Qaulium's own are in the existing "Included" tab |
| Extensions can be downloaded and installed | **Met** (verified download, integrity, atomic install, dependency resolution) |
| Installed extensions actually execute | **Met** for markdownlint, npm IntelliSense, C/C++ Themes, Firefox Debug (loads); ESLint and the .NET tool **only outside the sandbox** |
| Extensions interact with the IDE | **Partly.** Diagnostics, completions, formatting, snippets, themes and status flow through the host protocol and the bridges for Python, OpenQASM and Markdown. **Not verified in the browser editor with a real extension** (the bridge is unit tested; the real-extension proof is at the API level) |
| APIs implemented or documented as unsupported | **Met** (315 members, reasons generated from the code) |
| Reference extensions work or have documented limitations | **Partly.** Real: markdownlint, ESLint (unsandboxed), npm IntelliSense (activation only), C/C++ Themes. Limited: Firefox Debug, Edge Tools, .NET Install Tool (see KNOWN_LIMITATIONS A). **Not available:** Microsoft C/C++, DevTools, Extension Pack (proprietary; Qaulium equivalents built) |
| Management (install, uninstall, enable, disable, update, other version, auto-update, details, release notes, configure, report errors) | **Met** (auto-update has a manual pass and a 6-hourly background pass; never widens permissions) |
| Dependencies resolved, dependency-aware removal | **Met** against synthetic packs and dependency chains; **no real Open VSX extension pack was installed** |
| Extension failures do not crash the IDE | **Met** (tested: throwing activation/command, heap exhaustion, infinite loop, host kill) |
| Security controls enforced | **Met with documented limits** (SECURITY_REPORT section 3) |
| Automated tests pass | **Met** (table above) |
| Existing functionality intact | **Met** (regression suite and the existing frontend and repository suites) |
| All reports generated | **Met** |

### Brief items not done
Debugging (DAP), terminal/tasks, TextMate grammars, an LSP client in Studio, tree-view/webview display, Vim/Emacs modes,
cryptographic signature verification, a per-extension development workspace with live reload for the Node host, and a
reference image (none was attached to any message; the extension list in the brief was used). See FUTURE_ROADMAP.

## 5. Files touched outside the new directories
`backend/qstudio_api/qstudio_api/main.py` (router mount behind the principal), `scripts/build_studio.py` (bundle list),
`scripts/check_naming.py`, `scripts/mock_allowlist.txt`, `scripts/publish.py` (index entries carry `contributes`),
`contracts/openapi-control.json` and `docs/reference/api.md` (additive), `tests/unit/test_security.py` (probe body and public
routes), `frontend` additions to `extensions-page.tsx`, `extension-host.ts`, `studio-shell.tsx`, `code-editor.tsx`,
`e2e/fake-api.ts` (additive). `frontend/vite.config.alt.ts` is a **temporary** file for running a second dev server and can
be deleted.

## 6. Decisions made without asking (as authorised)
Node host instead of a rewrite; Open VSX only; Qaulium-named equivalents instead of downloading proprietary Microsoft
packages; the OS sandbox was not weakened for ESLint or the .NET tool; support-table reasons generated from code;
auto-update never silently widens permissions; `SNIPPET_LANGUAGES` left unchanged because the editor has no C/C++ mode.
