"""Service entry points: each takes {"text": str, "language": str}; a formatter returns {"text"}, a linter {"diagnostics"}."""

from __future__ import annotations

from typing import Any

from . import fmt_markdown, fmt_python, fmt_qasm, lint_python, lint_qasm


def _text(payload: Any) -> str:
    t = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(t, str):
        raise ValueError('expected {"text": <string>, "language": <string>}')
    return t


def format_python(ctx: Any, payload: Any) -> dict[str, Any]:
    return {"text": fmt_python.format_text(_text(payload))}


def format_qasm(ctx: Any, payload: Any) -> dict[str, Any]:
    return {"text": fmt_qasm.format_text(_text(payload))}


def format_markdown(ctx: Any, payload: Any) -> dict[str, Any]:
    return {"text": fmt_markdown.format_text(_text(payload))}


def _lint(fn: Any, payload: Any) -> dict[str, Any]:
    t = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(t, str):
        return {"diagnostics": [{"line": 1, "column": 1, "severity": "error", "message": 'expected {"text": <string>, "language": <string>}'}]}
    return {"diagnostics": fn(t)}


def lint_python_text(ctx: Any, payload: Any) -> dict[str, Any]:
    return _lint(lint_python.lint_text, payload)


def lint_qasm_text(ctx: Any, payload: Any) -> dict[str, Any]:
    return _lint(lint_qasm.lint_text, payload)
