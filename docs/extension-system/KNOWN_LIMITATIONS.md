# Known limitations

Every item here was observed, not assumed. "Pinned by a test" means a test fails if the behaviour changes, so the
limitation cannot silently disappear or get worse. Nothing below is hidden in the UI: an extension's compatibility tab
lists what it contributes that Studio cannot display.

## A. Reference extensions: what really runs

Tested by `tests/extension-system/functional/test_real_reference_extensions.py` against the real Open VSX packages and the
real Node host (`12` tests).

| Extension (as in the brief) | Source | Result today |
|---|---|---|
| **markdownlint** | Open VSX `DavidAnson.vscode-markdownlint` 0.63.1 | **Works**, including inside the OS sandbox: real rule violations (MD004, MD009, MD012, MD022, MD032, MD040, MD042) as diagnostics. Clean documents produce none. |
| **ESLint** | Open VSX `dbaeumer.vscode-eslint` 3.0.34 | **Works outside the OS sandbox**: the real language server starts and reports real lint errors from the real `eslint` package. **Inside the sandbox it cannot lint** (see B1). |
| **npm IntelliSense** | Open VSX `christian-kohler.npm-intellisense` 1.4.5 | Installs and **activates in the sandbox with no errors**. Its completions were **not** verified end to end (only activation is tested). |
| **.NET Install Tool** | Open VSX `ms-dotnettools.vscode-dotnet-runtime`; the host picks 2.3.6 because 3.2.0 needs VS Code ^1.101 | **Activates outside the sandbox; refused inside it** (B1). No real SDK installation was performed or tested. |
| **Debugger for Firefox** | Open VSX `firefox-devtools.vscode-firefox-debug` 2.15.0 | Installs, activates, contributions are listed. **It cannot debug**: Studio has no Debug Adapter Protocol client (B3). Classified *partial*. |
| **Microsoft Edge Tools** | Open VSX `ms-edgedevtools.vscode-edge-devtools` 2.1.14 | Installs; classified **unsupported** (needs VS Code ^1.136, newer than the API the host reports); activation is refused by the sandbox. Not usable. |
| **C/C++ Themes** | Open VSX `ms-vscode.cpptools-themes` 2.0.0 | Installs and loads (a contributes-only package); its themes are reported in `/contributions`. |
| **C/C++**, **C/C++ DevTools**, **C/C++ Extension Pack** | **Not on Open VSX; Microsoft proprietary, licensed for Microsoft products** | **Not downloaded** (the Visual Studio Marketplace terms also forbid it). Replaced by **Qaulium C/C++ Tools**, **Qaulium C/C++ Pack** and **Qaulium SDK Manager (.NET)**, named as Qaulium equivalents everywhere. |

### What the Qaulium equivalents are, honestly
Tested against real gcc 10.3 (`tests/extension-system/functional/native/`, 542 tests): toolchain detection, real compiler
diagnostics, a **lexical** symbol index (go to definition, find references, header resolution, completion, hover). It is
**not** semantic IntelliSense: templates, overloads and macros are not resolved. clang and cl.exe were absent, so their
output parsers are tested on sample text only. An optional clangd mode was **not built** (it could not be tested here).
The SDK manager's `dotnet` detection is tested against a fake `dotnet` executable; **no real install was run**.

## B. Platform limits

**B1. The OS sandbox forbids what ESLint and the .NET tool do.** Both walk up the directory tree (config lookup) and the
Node permission model forbids reading outside the granted folders. Granting recursive read of the parent tree would let
every extension read everything above the workspace, so it was **not done** (rule 16: never weaken protections to make an
extension work). Pinned by `test_eslint_cannot_lint_under_the_os_sandbox_and_says_why` and
`test_dotnet_install_tool_activates_unsandboxed_and_is_refused_by_the_sandbox`. A per-extension, user-granted extra read
path is the proper future fix (FUTURE_ROADMAP).

**B2. No terminal, no task runner.** `vscode.tasks.executeTask`, terminals and shell integration are unsupported
(throw `UnsupportedApiError`); task *descriptions* are accepted as metadata.

**B3. No Debug Adapter Protocol client.** Debug configurations and adapter factories are recorded as metadata; no session
can start (`vscode.debug.startDebugging` throws, pinned by `test_unsupported_vscode_apis_are_refused_loudly_not_silently`).

**B4. No LSP client in Studio itself.** An extension's own language client works (ESLint proves it); Studio does not speak
LSP directly, and the editor only shows results for the languages it has: **Python, OpenQASM, Markdown**. Diagnostics,
completions and formatting for other languages are produced by the host but not displayed.

**B5. Contributions Studio cannot show.** Languages, TextMate grammars, icon themes, menus, views, view containers,
debuggers, task definitions and problem matchers are parsed and **counted**, and listed on the extension's Compatibility
tab as "Contributed but not displayed by this Studio version". Colour themes and snippets are displayed (a VS Code theme is
mapped onto Studio's 24 colour tokens, so it cannot restyle syntax highlighting per TextMate scope).

**B6. No webviews, notebooks, authentication, SCM, chat or test controllers** (unsupported, listed in `API_COMPATIBILITY.md`).

**B7. ESM-only extensions are rejected** with a message telling the author to ship a CommonJS build.

## C. Security boundaries (details in SECURITY_REPORT.md)

* **Extensions share one host process.** One extension that leaks memory or blocks the loop affects the others until the
  host is restarted; the host recovers automatically (tested), other extensions reload.
* **`network` permission is enforced inside the process only.** Node 22 has no OS-level network permission flag; a
  hostile extension that escapes the in-process wrapper is not stopped by the OS.
* **`require()` of files outside the extension's folder is not blocked in-process**; only the OS permission model limits
  reads and writes.
* **A synchronous infinite loop cannot be interrupted.** A watchdog thread detects it and the host is killed and
  restarted; this needs `--allow-worker` (the supervisor passes it).
* **Package authenticity is not cryptographically verified.** Open VSX signatures are checked for *presence* only.
  Integrity is verified: the download's SHA-256 is compared with the registry's, and every file's hash is recorded at
  install and re-checked at load (tamper-evident), but this does not prove *who* published it. Every package is shown as
  "unsigned third-party" and needs an explicit acknowledgement.
* **The Visual Studio Marketplace is not used** (its terms restrict use to Microsoft products). Open VSX is the only
  registry; a VSIX from any source can be imported by the user.
* **`project.files.write`** in the older Qaulium `.qext` system is declared but not enforced (found in the audit; not
  part of the VS Code system, which uses the OS permission model instead).

## D. Behaviour to know

* Installing does not start the host; it starts on first use and loads every enabled extension then.
* **Auto Update** is real: a per-extension flag, a manual pass (`POST /v1/vsx/auto-update/run`) and a background pass every
  6 hours; pinned extensions are skipped, and an update that needs more permissions than were granted is **not** installed.
  It is off for every extension until the person turns it on.
* Everything was developed and tested on **Windows 11 / Node 22.18** only. Linux and macOS are untested; the symlink export
  test is skipped on this account (no symlink right).
* Environment issues unrelated to this work remain in the wider repository (a native MENOS crash on this machine, an
  incomplete working copy, a few Windows-only test failures); see the project's own notes.
