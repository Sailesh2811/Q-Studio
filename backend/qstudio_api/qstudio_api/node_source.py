"""A node's SDK call for the Code view, and the params an edited call sets.

Rendering and reading live in the SDK (``qstudio.source``) so a cell and a
script never disagree. Reading never runs the text; the params it yields are
then checked against the node's manifest exactly as the Build Factory would.
"""

from __future__ import annotations

import ast
from typing import Any

from qstudio.source import SourceError, from_source, to_source
from qstudio_build.dag import params_validator
from qstudio_nodes import default_registry
from qstudio_nodes.registry import UnknownNodeType


def node_sources(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``{type, params}`` per node -> ``{source}`` or ``{error}``, in order."""
    out: list[dict[str, Any]] = []
    for node in nodes:
        node_type = str(node.get("type", ""))
        try:
            default_registry().get(node_type)
            out.append({"source": to_source(node_type, dict(node.get("params") or {}))})
        except UnknownNodeType:
            out.append({"error": f"Unknown node type {node_type!r}."})
        except TypeError as exc:
            out.append({"error": str(exc)})
    return out


def parse_node_source(node_type: str, source: str) -> dict[str, Any]:
    """``{params}`` when the call is valid for this node type, else ``{errors}``."""
    try:
        impl = default_registry().get(node_type)
    except UnknownNodeType:
        return {"errors": [SourceError(f"Unknown node type {node_type!r}.").to_json()]}
    parsed = from_source(node_type, source)
    if parsed.errors:
        return {"errors": [e.to_json() for e in parsed.errors]}
    problems = _manifest_problems(impl, parsed.params)
    if problems:
        line_of = _arg_lines(source)
        return {"errors": [SourceError(msg, line_of.get(key, 1)).to_json() for key, msg in problems]}
    return {"params": parsed.params}


def _manifest_problems(impl: Any, params: dict[str, Any]) -> list[tuple[str, str]]:
    """Schema and node checks, as (param, message). A width the build infers
    from an upstream connection (a port's arity param) may be left out."""
    manifest = impl.manifest
    inferred = {p.arity for p in (*manifest.inputs, *manifest.outputs) if isinstance(p.arity, str)}
    merged = {**manifest.defaults(), **params}
    out: list[tuple[str, str]] = []
    for error in params_validator(manifest).iter_errors(merged):
        if error.validator == "required":
            missing = [k for k in error.validator_value if k not in merged and k not in inferred]
            out.extend((k, f"{k} is required.") for k in missing)
            continue
        key = str(error.absolute_path[0]) if error.absolute_path else ""
        where = ".".join(str(x) for x in error.absolute_path) or "params"
        out.append((key, f"{where}: {error.message}"))
    if not out:
        try:
            out.extend(("", msg) for msg in impl.validate_params(merged))
        except (KeyError, TypeError, ValueError) as exc:  # a check that needs an inferred width
            if not inferred:
                out.append(("", str(exc)))
    return out


def _arg_lines(source: str) -> dict[str, int]:
    """Line of each keyword argument, for placing a manifest error."""
    try:
        call = ast.parse(source).body[0].value  # type: ignore[attr-defined]
    except (SyntaxError, IndexError, AttributeError):
        return {}
    return {kw.arg: kw.value.lineno for kw in getattr(call, "keywords", []) if kw.arg}

