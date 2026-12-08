# Contracts between the extension-system components

These are binding for the parallel work. Change one only by editing this file and every consumer.

## A. Layout and ownership

| Path | Owner | Content |
|---|---|---|
| `vscode-host/` | Node host | `host.js` entry, `lib/*.js`, `lib/vscode/*.js` (the `vscode` module), `test/*.test.js` (`node --test`) |
| `backend/qstudio_ext/qstudio_ext/vsx/` | Backend | `manifest.py`, `vsix.py`, `openvsx.py`, `store.py`, `deps.py`, `compat.py`, `supervisor.py`, `__init__.py` |
| `backend/qstudio_api/qstudio_api/vsx_api.py` | Backend | FastAPI router `make_router(...)`, mounted at `/v1/vsx` |
| `frontend/src/lib/api/vsx.ts`, `frontend/src/components/extensions/vsx/` | Frontend | client and UI |
| `extensions/qaulium-cpp-tools/`, `extensions/qaulium-cpp-pack/`, `extensions/qaulium-sdk-manager/` | Native equivalents | `.qext` source folders (existing Python host) |
| `tests/extension-system/{functional,compatibility,security,performance,regression}/` | all | pytest (Python) and node:test (JS) suites |

## B. Node host protocol (backend supervisor <-> `vscode-host/host.js`)

Transport: the host is spawned as `node --permission ... vscode-host/host.js` with stdio pipes. Messages are
newline-delimited JSON (one object per line, UTF-8). stdout is reserved for the protocol; extension `console.*`
goes to log messages. Requests: `{"id": <int>, "method": <str>, "params": {...}}`; responses:
`{"id": <int>, "result": ...}` or `{"id": <int>, "error": {"code": <str>, "message": <str>}}`; notifications
(no id) either direction.

Backend -> host requests:

| method | params | result |
|---|---|---|
| `init` | `{workspaceRoot, storagePath, vscodeVersion, locale}` | `{hostVersion, apiVersion}` |
| `loadExtension` | `{id, path, manifest, granted:[perm]}` | `{id, activationEvents}` (no code runs yet) |
| `activate` | `{id, reason}` | `{id, activated:true, ms}` |
| `deactivate` | `{id}` | `{ok}` |
| `unload` | `{id}` | `{ok}` (removes every contribution it registered) |
| `executeCommand` | `{command, args:[...]}` | `{value}` |
| `document` | `{op:"open"|"change"|"close", uri, languageId, version, text}` | `{ok}` |
| `provideDiagnostics` | `{uri}` | `{diagnostics:[Diagnostic]}` (what extensions published via `DiagnosticCollection`, plus lint providers) |
| `provideCompletions` | `{uri, line, character, trigger}` | `{items:[{label, kind, insertText, detail, documentation}]}` |
| `provideFormatting` | `{uri, options}` | `{edits:[{range, newText}]}` |
| `provideCodeActions` | `{uri, range, diagnostics}` | `{actions:[{title, kind, edits, command}]}` |
| `getContributions` | `{}` | all registered runtime contributions (commands, statusBar items, tree views, output channels) |
| `shutdown` | `{}` | `{ok}` |

Host -> backend notifications: `log {extension, level, text}`, `diagnostics {uri, diagnostics}`,
`statusBar {id, text, tooltip, command, alignment}`, `notification {extension, level, message}`,
`output {extension, channel, text}`, `treeView {id, nodes}`, `unsupported {extension, member}`.

`Diagnostic`: `{range:{start:{line,character}, end:{...}}, message, severity:"error"|"warning"|"info"|"hint", source, code}`
(0-based lines/characters, as in VS Code).

Host -> backend requests (rare): `fs.readFile`/`fs.writeFile` etc. are NOT proxied; file access is native under the
permission model and limited to the workspace root, the extension's own folder (read-only) and its storage path.

Errors: `code` is one of `UNSUPPORTED_API`, `PERMISSION_DENIED`, `TIMEOUT`, `ACTIVATION_FAILED`, `NOT_LOADED`,
`BAD_REQUEST`, `INTERNAL`. An unsupported `vscode.*` member throws `UnsupportedApiError` (message names the member)
AND is reported via the `unsupported` notification.

## C. REST contract (`/v1/vsx`, JSON)

Ids are lower-case `publisher.name` (compare case-insensitively).

* `GET /search?q=&category=&language=&sort=relevance|downloads|rating|updated&offset=0&size=20` ->
  `{total, offset, items:[ExtSummary]}` (live from Open VSX; never a hard-coded list)
* `GET /extensions/{id}?version=` -> `ExtDetails` (summary + `readme`, `changelog`, `versions:[{version, timestamp, engines}]`,
  `dependencies`, `extensionPack`, `repository`, `license`, `activationEvents`, `contributes` kinds, `compat`)
* `POST /install` `{id, version?, granted:[perm], allowUnsigned?:bool}` -> `{installed:[{id,version}], steps:[{step,ok,detail}]}`
  (download, sha256, validate, resolve dependencies incl. `extensionDependencies` and `extensionPack`, extract, register,
  load in host; fails atomically: nothing half-installed)
* `POST /install-vsix` multipart `file` + `granted` -> same result (VSIX import)
* `POST /extensions/{id}/enable|disable|uninstall|update` (dependency-aware; `409 {code:"dependents", dependents:[...]}`
  unless `force`)
* `POST /extensions/{id}/install-version` `{version}` (downgrade / pin), `PUT /extensions/{id}/auto-update` `{enabled}`
* `GET /installed` -> `{extensions:[ExtSummary + {enabled, installedVersion, builtin, state, problems}]}`
* `GET /extensions/{id}/logs?tail=`, `GET|PUT /extensions/{id}/settings`
* `POST /extensions/{id}/export` -> VSIX bytes (package of the installed folder)
* `POST /commands/{command}/run` `{args}` -> `{value}`
* `GET /contributions` -> `{commands, menus, keybindings, languages, grammars, themes, iconThemes, snippets, configuration, views, viewContainers, statusBar, debuggers, taskDefinitions, problemMatchers}` merged from enabled extensions
* `POST /language/diagnostics|completions|format|code-actions` `{uri, languageId, text, ...}` -> as host results
* `GET /categories` -> the 20 Studio categories with counts (mapping from VS Code categories + tags, see `compat.py`)
* `GET /host` -> `{state:"stopped"|"running"|"crashed", pid, restarts, memoryMb, loaded:[ids]}`

`ExtSummary`: `{id, namespace, name, displayName, description, version, publisher, categories, studioCategories, tags,
downloads, rating, reviewCount, timestamp, iconUrl, license, engines, installed, installedVersion, enabled, builtin,
compat:{status:"supported"|"partial"|"unsupported"|"unknown", reasons:[str], unsupportedApis:[str]}}`.

Errors: HTTP status + `{"detail": {"code": str, "message": str}}`.

## D. State file (`<config>/vsx/state.json`)

`{"version":1, "extensions": {"<id>": {"version","enabled","installedAt","sha256","source":"openvsx|vsix","granted":[...],"autoUpdate":bool,"pinned":bool,"dependents":[...] (derived)}}}`.
Written atomically (temp file + replace) under a lock.

## E. Compatibility table

`backend/qstudio_ext/qstudio_ext/vsx/compat.py` holds `SUPPORTED_API` (member -> `full|partial|unsupported`).
`vscode-host/lib/vscode/support.js` exports the same table; a test asserts both are identical.
