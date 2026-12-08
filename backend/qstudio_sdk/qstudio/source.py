"""A node as one line of SDK code, and back: ``Grover(n=3, marked=["101"])``.

The Studio's Code view shows each node as the call that would create it with
this SDK, and turns an edited call back into params. Reading never runs the
text: it must be exactly one call to the node's class, with keyword arguments
whose values are Python literals (``ast.literal_eval``).
"""

from __future__ import annotations

import ast
import json
from dataclasses import dataclass, field
from typing import Any

from .nodes import class_name

#: Wrap a call onto one argument per line past this width.
LINE = 79


def to_source(node_type: str, params: dict[str, Any]) -> str:
    """The SDK call for a node with these params (keys in the given order).

    A call longer than a line puts one argument per line; an argument too long for its line
    (a scenario's block map, a long op list) is spread over lines too, one item per line, so
    each map row is its own line in the Code view."""
    name = class_name(node_type)
    args = [f"{k}={_literal(v)}" for k, v in params.items()]
    one_line = f"{name}({', '.join(args)})"
    if len(one_line) <= LINE and "\n" not in one_line:
        return one_line
    return f"{name}(\n" + "".join(f"    {k}={_literal(v, 4, 4 + len(k) + 1)},\n" for k, v in params.items()) + ")"


def _literal(value: Any, indent: int | None = None, col: int | None = None) -> str:
    """A Python literal for a JSON value: JSON text with True/False/None.

    With ``indent`` (the indentation of the line the literal is on) and ``col`` (the column it
    starts at), a list or dict that would not fit within ``LINE`` is written one item per line,
    indented four more than its line."""
    if value is None:
        return "None"
    if value is True:
        return "True"
    if value is False:
        return "False"
    if isinstance(value, (int, float, str)):
        return json.dumps(value)
    if not isinstance(value, (list, tuple, dict)):
        raise TypeError(f"not a JSON value: {type(value).__name__}")
    if isinstance(value, dict):
        compact = "{" + ", ".join(f"{json.dumps(str(k))}: {_literal(v)}" for k, v in value.items()) + "}"
    else:
        compact = "[" + ", ".join(_literal(v) for v in value) + "]"
    start = indent if col is None else col
    if indent is None or start is None or start + len(compact) <= LINE or not value:
        return compact
    inner, pad = indent + 4, " " * indent
    if isinstance(value, dict):
        items = []
        for k, v in value.items():
            key = f"{json.dumps(str(k))}: "
            items.append(f"{' ' * inner}{key}{_literal(v, inner, inner + len(key))},\n")
        return "{\n" + "".join(items) + pad + "}"
    return "[\n" + "".join(f"{' ' * inner}{_literal(v, inner, inner)},\n" for v in value) + pad + "]"


@dataclass
class SourceError:
    message: str
    line: int = 1
    col: int = 1

    def to_json(self) -> dict[str, Any]:
        return {"message": self.message, "line": self.line, "col": self.col}


@dataclass
class Parsed:
    params: dict[str, Any] = field(default_factory=dict)
    errors: list[SourceError] = field(default_factory=list)


def from_source(node_type: str, source: str) -> Parsed:
    """Params from an SDK call for ``node_type``; errors carry 1-based line/col."""
    name = class_name(node_type)
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        return Parsed(errors=[SourceError(f"Syntax error: {exc.msg}", exc.lineno or 1, exc.offset or 1)])
    body = tree.body
    if len(body) != 1 or not isinstance(body[0], ast.Expr) or not isinstance(body[0].value, ast.Call):
        at = body[1] if len(body) > 1 else (body[0] if body else None)
        return Parsed(errors=[_at(at, f"A cell holds exactly one call, {name}(…). Connections are made in Flow, not in code.")])
    call = body[0].value
    if not isinstance(call.func, ast.Name) or call.func.id != name:
        return Parsed(errors=[_at(call.func, f"This cell is a {name} node: write {name}(…). To use another node, add a new cell.")])
    errors: list[SourceError] = []
    for arg in call.args:
        errors.append(_at(arg, f"Name each argument: {name}(n=3, …)."))
    params: dict[str, Any] = {}
    for kw in call.keywords:
        if kw.arg is None:
            errors.append(_at(kw.value, "** unpacking is not supported: write each argument out."))
            continue
        try:
            params[kw.arg] = _jsonable(ast.literal_eval(kw.value))
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            errors.append(_at(kw.value, f"{kw.arg}: only literal values (numbers, strings, lists, dicts, True/False/None)."))
    return Parsed(params=params, errors=errors)


def _jsonable(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset, bytes, complex)):
        raise ValueError(f"{type(value).__name__} is not a graph value")
    return value


def _at(node: ast.AST | None, message: str) -> SourceError:
    if node is None:
        return SourceError(message)
    return SourceError(message, getattr(node, "lineno", 1), getattr(node, "col_offset", 0) + 1)
