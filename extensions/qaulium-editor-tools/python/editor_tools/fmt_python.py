"""Conservative Python formatter. Only whitespace outside string literals changes, and the result is
accepted only when its AST equals the input's AST (otherwise the input is returned as it came, with
its line endings normalised)."""

from __future__ import annotations

import ast
import io
import tokenize
import warnings

MAX_CHARS = 2_000_000


def _parse_dump(text: str) -> str | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.dump(ast.parse(text))
    except Exception:  # SyntaxError, ValueError (null bytes, lone surrogates), RecursionError, MemoryError
        return None


def _string_lines(text: str) -> tuple[set[int], set[int], set[int]] | None:
    """(lines whose start lies inside a multi-line string, lines holding any string token, lines whose end lies inside one), 1-based; None if the tokenizer fails."""
    inside: set[int] = set()
    eol: set[int] = set()
    holds: set[int] = set()
    fstack: list[int] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            name = tokenize.tok_name.get(tok.type, "")
            if name == "STRING":
                holds.update(range(tok.start[0], tok.end[0] + 1))
                inside.update(range(tok.start[0] + 1, tok.end[0] + 1))
                eol.update(range(tok.start[0], tok.end[0]))
            elif name == "FSTRING_START":
                fstack.append(tok.start[0])
                holds.add(tok.start[0])
            elif name == "FSTRING_END" and fstack:
                start = fstack.pop()
                holds.update(range(start, tok.end[0] + 1))
                inside.update(range(start + 1, tok.end[0] + 1))
                eol.update(range(start, tok.end[0]))
    except Exception:
        return None
    return inside, holds, eol


def _normalise(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def format_text(text: str) -> str:
    text = _normalise(text)
    if len(text) > MAX_CHARS or not text.strip():
        return "" if not text.strip() else text
    before = _parse_dump(text)
    if before is None:
        return text  # not valid Python: only the line endings are touched
    spans = _string_lines(text)
    if spans is None:
        return text
    inside, holds, eol = spans
    lines = text.split("\n")
    # Tab indentation is converted only when every indented line outside strings is indented with tabs alone.
    tab_only = True
    for n, line in enumerate(lines, 1):
        if n in inside or not line.strip():
            continue
        lead = line[: len(line) - len(line.lstrip(" \t"))]
        if " " in lead:
            tab_only = False
            break
    out: list[str] = []
    for n, line in enumerate(lines, 1):
        if n in inside:
            out.append(line)
            continue
        if n not in eol:
            line = line.rstrip()
        if line and tab_only and line.startswith("\t"):
            body = line.lstrip("\t")
            line = "    " * (len(line) - len(body)) + body
        if "\t" in line and n not in holds:
            body = line.lstrip(" \t")
            line = line[: len(line) - len(body)] + body.replace("\t", " ")
        out.append(line)
    # Collapse runs of more than two blank lines (never inside a string), drop trailing blank lines.
    res: list[str] = []
    blanks = 0
    for n, line in enumerate(out, 1):
        if line == "" and n not in inside:
            blanks += 1
            if blanks > 2:
                continue
        else:
            blanks = 0
        res.append(line)
    while res and res[-1] == "":
        res.pop()
    result = "\n".join(res) + "\n"
    after = _parse_dump(result)
    if after != before:
        return text
    return result
