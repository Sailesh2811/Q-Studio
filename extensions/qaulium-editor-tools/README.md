# Editor Tools

First-party extension `qaulium.editor-tools` (Qaulium AI). Standard library only, no network, no permissions.

## Snippets

21 snippets in CodeMirror template syntax (`${1:name}`, `${}`): Python (Qiskit skeleton and Bell pair, Grover oracle and
diffuser, PennyLane QNode, parameter sweep, MENOS and Aer runs, counts handling, VQE loop), OpenQASM 3 (header, Bell pair,
QFT gate, gate definition, for loop, measure, conditional) and Markdown (title and summary, results table, equation,
observations). Type the prefix (`qk-bell`, `qasm-header`, `md-results` ...) and accept the completion.

## Formatters

Each is a service command called with `{"text", "language"}` and answering `{"text"}`. All are idempotent.

- **Python** changes only whitespace outside string literals: line endings, trailing whitespace, tab indentation (only
  when the whole file indents with tabs), runs of more than two blank lines, one final newline. The result is accepted
  only if its `ast.dump` equals the input's; otherwise the input comes back unchanged. Text that does not parse is
  returned with only its line endings normalised.
- **OpenQASM** indents by block depth, puts one statement per line, writes `a, b` for commas, joins `} else {`, keeps
  comments (a trailing comment stays on its line).
- **Markdown** strips trailing whitespace (two-space hard breaks kept), puts a blank line around headings and before
  lists, collapses blank runs, leaves fenced code and front matter alone, ends with one newline.

## Linters

Called the same way; they answer `{"diagnostics": [{line, column, endLine?, endColumn?, severity, message}]}` and never raise.
Input over 2,000,000 characters is cut at a line and an info diagnostic says so; at most 500 (Python) or 300 (OpenQASM)
findings are returned.

- **Python**: syntax errors with Python's own line and column, mixed tabs and spaces, trailing whitespace (info),
  unused plain imports (skipped for `__future__`, `*`, `as` re-exports, imports in `try`, `__all__`, `noqa`, and names
  that appear in strings).
- **OpenQASM 2 and 3**: missing `OPENQASM` header (warning), missing semicolons, undeclared qubit or bit registers,
  literal indexes out of range, a bit used as a qubit, unknown gates (standard gate sets plus `gate` and `def` in the file; skipped when a
  non-standard `include` is present), unbalanced braces. Gate and subroutine bodies are not checked for registers.
  The checks are line based heuristics, not a full parser.
