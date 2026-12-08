# Extension system: architecture audit (Milestone 1)

Date: 2026-11-29. Scope: `Studio_local_repo` (Qaulium Studio 0.9.0b1). Every statement below was checked in the
repository or on the build machine; anything not checked is marked **unverified**.

## 1. What the product is

A quantum-workflow studio, not a general-purpose code editor. The editor surface is CodeMirror 6 inside notebook
"Code" cells (Python, OpenQASM, Markdown); there is no file-tree text editor with arbitrary languages, no integrated
terminal, no Debug Adapter Protocol client and no Language Server Protocol client.

| Layer | Technology (verified) |
|---|---|
| Backend | Python 3.12 uv workspace (`backend/*`), FastAPI (`qstudio_api`), SQLite/Postgres store |
| Frontend | React 19 + Vite 7, `@xyflow/react` canvas, Tailwind, **CodeMirror 6** (`@codemirror/*`), vitest, Playwright, Biome |
| Desktop | Electron 44 (`desktop/main.js`, `preload.js`) wrapping the web app and the local API |
| Existing extension host | Python `.qext` packages, one Python subprocess per extension (`backend/qstudio_ext`, ~2.2k lines) |
| Node on the build machine | v22.18 (has the experimental permission model); Electron bundles its own Node |

## 2. How the IDE manages each area today

| Area | Current state |
|---|---|
| Commands | `qstudio_ext` commands (`contributes.commands`, `run.kind` = `openView` or `service`); command palette in `studio/command-palette.tsx`; shell contribution slots in `lib/contributions.ts` |
| Keyboard shortcuts | `contributes.keybindings` (chords like `Mod+Shift+K`), conflict detection in `extensions_api.py` |
| Menus | Fixed places: commandPalette, view, sendTo, statusBar, viewTitle, canvasNode, canvasEdge, canvasBackground, tabContext |
| Terminal | **None.** No pty, no xterm |
| Debugging | Studio's own "Debug checks" in the run pipeline and the quantum-debugger extension. **No DAP** |
| Language support | CodeMirror language packs: Python, Markdown, a small OpenQASM mode. **No LSP**, no TextMate/Tree-sitter grammar loading |
| Themes | `styles/index.css` HSL/RGB token layer; extension `themes` contribution (added this session) overrides allow-listed tokens; **no TextMate token themes** |
| Settings | `settings.toml` per user (`qstudio_config`), `app_settings` registry; extensions contribute `settings` |
| File associations | none beyond the workspace file model |
| Background processes | extension subprocesses supervised by `qstudio_ext.service` (crash counting, restart limits) |
| Package signing | Ed25519 signed `.qext` packages (`trust.py`); install shows requested permissions and requires grant |

## 3. Existing extension system (verified)

`.qext` zip, `extension.json` manifest (own schema, `schemas/qaulium-extension-v1.json`, immutable), Python entry
points, contribution kinds `commands, menus, views, panels, settings, keybindings, statusBar, targets, walkthroughs,
themes, snippets, formatters, linters` (used) and several "declared" kinds. Permissions: `workflow.read|write`,
`project.files.write` (**declared but not enforced anywhere**, found in audit), `engine.run`, `compiler.*`,
`runs.read`, `network`. Registry index with signed entries (`updates.py`, `registry.py`), safe mode, bisect, crash
recovery, developer mode (load from folder with live reload).

## 4. Gap analysis against "VS Code-compatible"

| Requirement | Gap |
|---|---|
| Run VS Code extensions (JavaScript, `main`/`browser`) | **No JS runtime integration.** The host is Python only. Needs a Node extension host and a `vscode` API implementation |
| VSIX packages | None. Need VSIX reader (zip, `extension/package.json`, `[Content_Types].xml`, `extension.vsixmanifest`), secure extraction, integrity |
| Marketplace | Registry tab lists the signed Studio registry only. Need Open VSX search/details/download |
| LSP / DAP | Absent. LSP clients live inside extensions (they spawn servers), so the host must allow child processes under policy |
| TextMate grammars | CodeMirror cannot load them. Needs a grammar engine or a documented limitation |
| Terminal | Absent. Needed by .NET Install Tool, debuggers, task providers |
| Webviews / tree views / view containers | Host has `views` (iframe pages) only. Needs tree-data providers and a webview bridge |
| Permission enforcement | `project.files.write` unenforced; new host needs real enforcement |

## 5. Licensing and distribution limits (verified against Open VSX on 2026-11-29)

* Open VSX (`open-vsx.org`) is reachable and serves real VSIX files with `download` URLs and metadata.
* Present on Open VSX: `DavidAnson.vscode-markdownlint` (MIT), `dbaeumer.vscode-eslint` (MIT),
  `christian-kohler.npm-intellisense` (MIT), `ms-dotnettools.vscode-dotnet-runtime` (".NET Install Tool", MIT),
  `firefox-devtools.vscode-firefox-debug` (MIT), `ms-vscode.cpptools-themes` (Microsoft licence text),
  `ms-edgedevtools.vscode-edge-devtools` (licence text, to be read before redistribution).
* **Not on Open VSX:** `ms-vscode.cpptools` (C/C++), C/C++ DevTools, C/C++ Extension Pack. They are Microsoft
  proprietary, licensed for Microsoft products only. The Visual Studio Marketplace terms also restrict use to
  Microsoft products. **This project will not download them from the Visual Studio Marketplace.** Qaulium native
  equivalents are built instead and are named as such.

## 6. Decisions

1. **Second host, not a rewrite.** A new Node.js extension-host process (`vscode-host/`) runs VS Code extensions.
   The Python `.qext` host stays as is and keeps hosting Qaulium-native extensions. Both are managed through one
   REST surface and one UI.
2. **Isolation.** The Node host is a separate OS process (never in the API process), started with the Node
   permission model (`--permission`, explicit `--allow-fs-read/--allow-fs-write` paths, network and child
   processes denied unless the user grants them), heap limit, request timeouts, crash recovery with a restart budget.
3. **Storage.** `<config>/vsx/extensions/<publisher.name-version>/`, state in `<config>/vsx/state.json`
   (installed, disabled, per-extension granted permissions, pinned versions, auto-update), logs in `vsx/logs/`.
4. **Integrity.** SHA-256 recorded at download time and checked at every load; ZIP extraction rejects traversal,
   absolute paths, symlinks, drive letters, device names, zip bombs (ratio and size caps).
5. **Compatibility is measured, not claimed.** Each extension gets a computed status from a table of supported
   `vscode.*` members (`API_COMPATIBILITY.md`); unsupported members throw `UnsupportedApiError` naming the member.
6. **Native equivalents** (Qaulium C/C++ Tools, Pack, SDK Manager) run on the existing Python host.

## 7. Roadmap (milestones) and status

See `docs/AUTONOMOUS_DEVELOPMENT_STATUS.md`. Contracts between components: `docs/extension-system/CONTRACTS.md`.
