# Qaulium C/C++ Tools

Qaulium's own C and C++ tools for Qaulium Studio. **This is not the Microsoft C/C++ extension, C/C++
DevTools or the C/C++ Extension Pack.** Those are Microsoft's proprietary products and are not
redistributable here; this extension is an independent, Qaulium-written equivalent for the most common
tasks, built only on Qaulium's extension host and the Python standard library.

## What it does

| Command | What really happens |
|---|---|
| Detect C/C++ toolchain | Finds gcc, g++, clang, clang++, cl (MSVC, through `vswhere`), make, mingw32-make, cmake, gdb, lldb, clangd, clang-format and ctags: path, version, target triple and the compiler's default include search paths (`gcc -E -x c++ -v -`). A missing tool comes back with the exact fix. |
| Check C/C++ text (linter, languages `c` and `cpp`) | Runs the real compiler with `-fsyntax-only` over the editor text (written to a temporary file, never through a shell) and converts its output to editor diagnostics. GCC 9+ is asked for `-fdiagnostics-format=json` (with ranges); clang and older GCC are parsed from text; `cl` output is parsed too. A missing compiler is one *info* diagnostic with the fix. |
| Index workspace, Find Symbols | A lexical declaration indexer over the workspace: functions, methods, classes, structs, unions, enums, enumerators, typedefs and aliases, namespaces, variables, members and macros. Comments, strings, raw strings, character literals and preprocessor lines are recognised. Incremental by file modification time (and saved under the extension's data folder). |
| Go to Definition | Looks the identifier under the cursor up in the index; ranks a definition over a declaration, a matching `Qualifier::` and the same file. On an `#include` line it goes to the header. |
| Find References | Token-aware: every code occurrence of the identifier, never inside a comment or string, and `foobar` is not a reference to `foo`. |
| Go to Header | Resolves `#include "x.h"` / `<x.h>` against the including file's folder, the configured include paths, the compiler's own search list and the workspace. |
| Complete (lexical) | Index symbols, keywords and names in the current file; after `.` / `->` it guesses the object's type from a declaration in the same file. |
| Hover information | The declaration line and the comment block above it. |
| Format with clang-format | Only when `clang-format` is on PATH; otherwise a clear error says how to get it. There is no built-in formatter. |
| Build file / Build and run file | Compiles one source file with the detected toolchain into the extension's data folder and (for Run) runs it with arguments, optional stdin and a timeout. Output is capped. |
| Prepare debugger command | Builds the exact `gdb` / `lldb` command line (breakpoints, program, arguments). It starts nothing. |
| List C/C++ snippets | 38 snippets for C and C++ (see below). |

It also contributes settings (compiler path, C and C++ standard, include paths, defines, warnings,
clang-format style, check timeout), formatters and linters for `c` and `cpp`, and three C/C++ colour themes
(Slate, Paper, Ember; every text colour has a contrast of at least 4.5 against its background).

## Honest limits

- **This is not IntelliSense-grade analysis.** Navigation and completion are *lexical and name based*:
  no preprocessing or macro expansion, no overload, template, `using`, inheritance or type resolution.
  Every navigation result says `"semantic": false`. Two functions with the same name in different classes
  are both candidates; the ranking is only a hint. Conditional compilation branches are all indexed.
- A constructor initialiser list is recognised by the shape `: a(1), b{2} {`; unusual macro use can fool
  the declaration reader, which then misses or misplaces a symbol rather than failing.
- Diagnostics are the compiler's own, so they are as exact as the compiler, but a file is checked alone: the
  settings must give the include paths and defines the build needs. Errors inside included headers are
  reported under `otherFiles`, not as editor diagnostics.
- **clang and cl were not available when this was tested.** Their paths are covered by parser tests on
  sample output only; gcc is tested live.
- **No language-server mode.** An optional clangd (JSON-RPC over stdio) mode is *future work*. It was not
  built, because it could not be tested here (clangd is not installed), and an untested stub would be worse
  than nothing.
- **Debugging**: only the command line is prepared. The Debug Adapter Protocol is not implemented.
- Snippets are served by a command (`List C/C++ snippets`) and are not yet in the editor's completion list,
  because the manifest `snippets` kind accepts only `python`, `qasm` and `markdown` in this Studio version.
- Run executes your own program with your rights; Build only accepts a safe list of extra flags
  (`-O*`, `-g*`, `-W*`, `-f*` except plugins/wrappers, `-D`, `-l`, `-std=`, `-m*`, `-pthread`).

## Security

No shell is ever used: every tool is started with an argument list, so spaces, quotes and `;`, `&`, `|`,
`$()` in file names or settings are just characters. Batch files (`.bat`, `.cmd`) are refused as the
compiler because Windows would run them through `cmd.exe`. Every run has a timeout and capped output.
The extension asks for no permissions and makes no network connection.

## Settings

`qaulium.cpp-tools.compiler`, `.cStandard`, `.cppStandard`, `.includePaths`, `.defines`, `.warnings`,
`.clangFormatStyle`, `.lintTimeoutSeconds`.
