# Qaulium C/C++ Pack

Qaulium's own C/C++ extension pack for Qaulium Studio. **It is not the Microsoft C/C++ Extension Pack**,
which is a proprietary Microsoft product that cannot be redistributed here. This pack groups Qaulium's own
extensions:

| Component | Purpose |
|---|---|
| `qaulium.cpp-tools` (Qaulium C/C++ Tools) | diagnostics, navigation, formatting, build and run, C/C++ themes |
| `qaulium.themes` | colour themes |
| `qaulium.editor-tools` | snippets, formatters and linters for Python, OpenQASM and Markdown |
| `qaulium.git` | Git |

## How the pack works

The pack is declared with `dependencies.extensions` in its manifest, which is the mechanism the Studio
host has for sets: installing the pack is refused, with the reason, until each component is installed and
enabled, and a component cannot be removed while the pack needs it.

Commands (all read only):

- **C/C++ Pack: check components and toolchain**: components (installed, enabled, version against the
  required range, crashed or healthy) and the compiler toolchain (a C++ and a C compiler, a build tool, a
  debugger, clang-format, clangd), each with the exact fix.
- **C/C++ Pack: list components**, **check compiler toolchain**, **show the steps to complete the set**.

## Limits, stated precisely

- A service extension has no API to list, install or enable other extensions. The pack therefore reads the
  host's `state.json` (found from its data folder, `<store>/data/<id>`) read only. That ties it to the
  store's documented on-disk layout; if the file is not found, the commands say the status is unknown rather
  than guess.
- The pack cannot install anything itself. It reports the steps; installing is done on the Extensions page
  (or the bundled-install REST route `POST /v1/extensions/bundled/<id>/install`).
- Toolchain detection here is deliberately light (PATH lookup and `--version`); the full detection,
  including MSVC through vswhere and include paths, is in Qaulium C/C++ Tools.
- Compilers and debuggers are not installed by Studio; the fixes are instructions.
