"""The Qaulium IR (``qstudio-ir/v0.4``): build it from a workflow, parse, emit, hash and diff it."""

from __future__ import annotations

import json
from typing import Any

SCHEMA_ID = "qstudio-ir/v0.4"


class IRError(ValueError):
    """The workflow does not build, or a text is not an IR document; the message says why."""


def build(graph: dict[str, Any]) -> dict[str, Any]:
    """The IR of a workflow graph (the Build Factory's own result). Refuses a graph that does not build."""
    from qstudio_build import get_build_factory

    factory = get_build_factory()
    check = getattr(factory, "check", None)
    if check is not None:
        doc, errors, _ = check(graph)
        if doc is None:
            raise IRError("the workflow does not build: " + "; ".join(str(getattr(e, "message", e)) for e in errors[:5]))
        return dict(doc.data)
    return dict(factory.build(graph).data)


def parse(text: str) -> dict[str, Any]:
    """An IR document from its JSON text (older IR versions are upgraded, as Studio does)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise IRError(f"not JSON: {exc}") from exc
    if not isinstance(data, dict) or "schema" not in data:
        raise IRError("not an IR document (no 'schema')")
    from qstudio_build.migrate import upgrade_ir

    data = upgrade_ir(data)
    if data.get("schema") != SCHEMA_ID:
        raise IRError(f"IR schema {data.get('schema')!r} is not {SCHEMA_ID!r}")
    return data


def emit(doc: dict[str, Any]) -> str:
    """Canonical JSON text (sorted keys, compact), the form the content hash is taken over."""
    from qstudio_build.canonical import canonical_json

    return str(canonical_json(doc))


def content_hash(doc: dict[str, Any]) -> str:
    return str(doc.get("content_hash") or "")


def diff(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """What changed from ``a`` to ``b``: nodes added, removed and changed (type, params, widths), and stages."""
    na, nb = a.get("nodes") or {}, b.get("nodes") or {}
    changed = {}
    for path in sorted(set(na) & set(nb)):
        x, y = na[path], nb[path]
        fields = {k: {"from": x.get(k), "to": y.get(k)} for k in ("type", "version", "params", "widths", "operands") if x.get(k) != y.get(k)}
        if fields:
            changed[path] = fields
    sa = {s["id"]: s for s in a.get("stages") or []}
    sb = {s["id"]: s for s in b.get("stages") or []}
    return {
        "same": a.get("content_hash") == b.get("content_hash") and bool(a.get("content_hash")),
        "nodes_added": sorted(set(nb) - set(na)),
        "nodes_removed": sorted(set(na) - set(nb)),
        "nodes_changed": changed,
        "stages_added": sorted(set(sb) - set(sa)),
        "stages_removed": sorted(set(sa) - set(sb)),
        "stages_changed": sorted(s for s in set(sa) & set(sb) if sa[s] != sb[s]),
    }
