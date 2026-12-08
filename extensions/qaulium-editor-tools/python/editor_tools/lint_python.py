"""Python linter: exact syntax errors, mixed indentation, trailing whitespace, unused plain imports."""

from __future__ import annotations

import ast
import re
import warnings
from typing import Any

from .fmt_python import _string_lines

MAX_CHARS = 2_000_000
MAX_DIAGNOSTICS = 500


def _diag(line: int, col: int, severity: str, message: str, end_line: int | None = None, end_col: int | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"line": max(1, int(line)), "column": max(1, int(col)), "severity": severity, "message": message}
    if end_line is not None and end_col is not None:
        d["endLine"], d["endColumn"] = max(1, int(end_line)), max(1, int(end_col))
    return d


def _char_col(line: str, byte_off: int) -> int:
    return len(line.encode("utf-8", "replace")[:byte_off].decode("utf-8", "ignore"))


def lint_text(text: str) -> list[dict[str, Any]]:
    try:
        return _lint(text)
    except Exception as exc:  # never raise on any input
        return [_diag(1, 1, "error", f"the Python linter could not read this text ({type(exc).__name__})")]


def _lint(text: str) -> list[dict[str, Any]]:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if not isinstance(text, str):
        return [_diag(1, 1, "error", "the text to lint must be a string")]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[dict[str, Any]] = []
    truncated = len(text) > MAX_CHARS
    if truncated:
        cut = text.rfind("\n", 0, MAX_CHARS)
        text = text[: cut if cut > 0 else MAX_CHARS]
        out.append(_diag(1, 1, "info", f"the text is longer than {MAX_CHARS} characters: only the first part was checked, and the syntax and import checks were skipped"))
    if not text.strip():
        return out
    lines = text.split("\n")
    tree = None
    if not truncated:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(text)
        except SyntaxError as exc:
            ln = exc.lineno or 1
            col = exc.offset or 1
            end_ln = getattr(exc, "end_lineno", None) or ln
            end_col = getattr(exc, "end_offset", None) or col + 1
            out.append(_diag(ln, col, "error", f"{exc.msg}" if exc.msg else "invalid syntax", end_ln, end_col))
        except Exception as exc:  # null bytes, lone surrogates, recursion limits ...
            out.append(_diag(1, 1, "error", f"cannot parse this text: {str(exc)[:120] or type(exc).__name__}"))
    spans = _string_lines(text) if tree is not None else None
    inside = spans[0] if spans else set()
    eol = spans[2] if spans else set()
    # Indentation and trailing whitespace.
    first_style: str | None = None
    for n, line in enumerate(lines, 1):
        if len(out) >= MAX_DIAGNOSTICS:
            break
        if n in inside or not line.strip():
            if n not in inside and n not in eol and line:
                out.append(_diag(n, 1, "info", "trailing whitespace", n, len(line) + 1))
            continue
        lead = line[: len(line) - len(line.lstrip(" \t"))]
        if lead:
            style = "tab" if lead[0] == "\t" else "space"
            if " " in lead and "\t" in lead:
                out.append(_diag(n, 1, "warning", "mixed tabs and spaces in indentation", n, len(lead) + 1))
            elif first_style is None:
                first_style = style
            elif style != first_style:
                out.append(_diag(n, 1, "warning", f"indented with {style}s but the file indents with {first_style}s", n, len(lead) + 1))
        stripped = line.rstrip(" \t")
        if len(stripped) != len(line) and n not in eol:
            out.append(_diag(n, len(stripped) + 1, "info", "trailing whitespace", n, len(line) + 1))
    if tree is not None:
        out.extend(_unused_imports(tree, lines))
    if len(out) > MAX_DIAGNOSTICS:
        out = out[:MAX_DIAGNOSTICS]
        out.append(_diag(1, 1, "info", f"more than {MAX_DIAGNOSTICS} findings: the rest are not shown"))
    return out


def _unused_imports(tree: ast.AST, lines: list[str]) -> list[dict[str, Any]]:
    used: set[str] = set()
    in_try: set[int] = set()
    exported = False
    strings: list[str] = []
    imports: list[tuple[ast.stmt, ast.alias, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
            if node.id == "__all__":
                exported = True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 2000:
            strings.append(node.value)
        elif isinstance(node, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            for sub in ast.walk(node):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    in_try.add(id(sub))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and (node.module == "__future__" or node.level == 0 and node.module is None):
                continue
            for a in node.names:
                if a.name == "*":
                    continue
                bound = a.asname or a.name.split(".")[0]
                if a.asname and a.asname == a.name:
                    continue  # explicit re-export form
                imports.append((node, a, bound))
    if exported:
        return []
    words = set(re.findall(r"[A-Za-z_]\w*", " ".join(strings))) if strings else set()
    out = []
    for node, a, bound in imports:
        if bound in used or bound in words or id(node) in in_try:
            continue
        ln = getattr(a, "lineno", node.lineno)
        src = lines[ln - 1] if 0 < ln <= len(lines) else ""
        if "noqa" in src or "type:" in src:
            continue
        col = _char_col(src, getattr(a, "col_offset", node.col_offset)) + 1
        end_ln = getattr(a, "end_lineno", None)
        end_col = _char_col(lines[end_ln - 1], a.end_col_offset) + 1 if end_ln and end_ln <= len(lines) and getattr(a, "end_col_offset", None) is not None else None
        out.append(_diag(ln, col, "warning", f"'{bound}' is imported but never used", end_ln, end_col))
    return out
