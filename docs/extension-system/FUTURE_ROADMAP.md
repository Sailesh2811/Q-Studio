# Future roadmap

Ordered by how much each item unlocks, with what blocks it today. Nothing here is built; the first column says what the
brief asked for that is still open.

## 1. Make the heavy reference extensions work inside the sandbox (highest value)
* **Per-extension, user-granted read paths** (an `fs.read:<folder>` permission shown in the consent dialog) and a
  workspace-ancestor policy, so ESLint's config lookup and the .NET Install Tool's directory walks can succeed **without**
  granting blanket read access. Needs a UI for choosing folders and a backend field in the install request.
* Then re-run `test_eslint_*` and `test_dotnet_*`: they are written to flip from "refused" to "works".
* Run one host **per extension** (or per trust group) instead of one shared host, so a misbehaving extension cannot affect
  the rest and each can get its own permission set. The protocol already carries an extension id on every request.

## 2. Debugging and terminals (the brief's debugger / Firefox / Edge items)
* A **Debug Adapter Protocol client** in the backend (spawn the adapter an extension contributes, speak DAP over stdio) and a
  debug UI (breakpoints, call stack, variables, console). This is the prerequisite for *Debugger for Firefox* and *Edge Tools*.
* A **terminal** (pty plus an xterm view) and a task runner, which also unlocks `vscode.tasks.executeTask` and the .NET tool's
  terminal integration.
* Edge Tools additionally needs a host API version newer than 1.100 (it asks for ^1.136): raise the reported version only
  together with the APIs that justify it.

## 3. Editor depth
* An **LSP client in Studio** so language servers can drive more than the three editor languages, plus more CodeMirror
  language modes (C/C++, JavaScript/TypeScript, JSON, SQL...). Then the Qaulium C/C++ equivalent can offer clangd-backed
  semantics (spawn clangd, `publishDiagnostics`, definition/references) instead of lexical navigation.
* **TextMate / Tree-sitter grammars** for syntax highlighting contributed by extensions (needs a grammar engine in the
  front end).
* Display for the contributions that are parsed but not shown today: views and view containers (tree views), language
  status, menus on the canvas, icon themes.
* Vim and Emacs key maps (needs an editor-mode contribution point).

## 4. Distribution and trust
* **Cryptographic verification** of Open VSX signatures (currently presence only) and a publisher-trust list, so "unsigned
  third-party" can become "signed by X".
* A **review/ratings** surface and install statistics beyond what Open VSX returns.
* A curated **Qaulium registry** for first-party and quantum extensions (QASM tooling, circuit visualisation, qubit state
  views, QML) served through the same REST and runtime; the extension host already treats them as ordinary extensions.
* Package the new first-party extensions into the installer (they are in the build list but no installer was built).

## 5. Developer experience (brief section 8, partly done)
Done: manifest validation, VSIX import and export, extension logs, dev-mode reload for the older `.qext` system.
Open: a scaffold command that creates a VS Code extension project, an extension-development workspace that loads a folder
with live reload into the Node host (the `.qext` host has this; the Node host does not), a debug-an-extension flow, and
generated API documentation for extension authors from `API_COMPATIBILITY.md`.

## 6. Quality
* Linux and macOS runs (permission-model and path behaviour differ).
* Large-workspace and long-running language-server performance tests (see PERFORMANCE_REPORT section 4).
* A CI job that runs `tests/extension-system` (the real-extension tests skip cleanly when offline).
* Fix the wider repository's own issues recorded elsewhere (native MENOS crash, incomplete working copy).
