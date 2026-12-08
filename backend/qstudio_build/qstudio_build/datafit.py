"""Build-time fit check for Tables: does the data fit the model it feeds?

Walks the graph in order, deriving each Table's feature schema from the
Dataset node's pinned column schema through every preprocessing step
(``NodeImpl.table_schema``). Where a Table reaches a node that takes a fixed
number of features (``NodeImpl.table_accepts``: a model's encoder width), the
counts must match exactly. A mismatch is an error naming both numbers and the
ways to fix it; nothing is ever truncated or padded silently.
"""

from __future__ import annotations

from typing import Any

from qstudio_nodes import Kind

from .dag import Dag
from .types import Diagnostic


def _width(schema: dict[str, Any]) -> tuple[int | None, list[str]]:
    unknown = [str(f["name"]) for f in schema["features"] if f.get("width") is None]
    if unknown:
        return None, unknown
    return sum(int(f["width"]) for f in schema["features"]), []


def check_tables(dag: Dag, diags: list[Diagnostic]) -> dict[str, dict[str, Any]]:
    """Each Table output's schema by ``node.port``; appends ``feature_width_mismatch`` errors."""
    schemas: dict[tuple[str, str], dict[str, Any]] = {}
    for path in dag.order:
        node = dag.nodes[path]
        incoming = [e for e in dag.incoming(path) if e.kind is Kind.TABLE]
        ins: dict[str, Any] = {e.dport: schemas.get((e.src, e.sport)) for e in incoming}
        try:
            out = node.impl.table_schema(node.params, ins)
        except (KeyError, TypeError, ValueError):
            out = None
        for port, schema in (out or {}).items():
            if schema is not None:
                schemas[(path, port)] = schema
        for e in incoming:
            schema = ins.get(e.dport)
            accepts = node.impl.table_accepts(node.params, e.dport)
            if schema is None or accepts is None:
                continue
            want, what = accepts
            have, unknown = _width(schema)
            src = dag.nodes[e.src].impl.manifest.label
            if have is None:
                diags.append(
                    Diagnostic(
                        "feature_width_mismatch",
                        f"{e.src} ({src}) passes column(s) {', '.join(unknown[:5])}{'…' if len(unknown) > 5 else ''} that are not numbers yet; {what}. One-hot encode them, or leave them out of the features.",
                        node=path,
                        edge=e.origin,
                        fix={"action": "fit_features", "have": None, "want": want, "unknown": unknown, "source": e.src, "options": ["one_hot", "select_features"]},
                    )
                )
            elif have != want:
                options = ["pca", "select_features"] if have > want else ["select_features"]
                if "n" in node.params:
                    options.append("set_n")
                diags.append(
                    Diagnostic(
                        "feature_width_mismatch",
                        f"{e.src} ({src}) gives {have} feature{'s' if have != 1 else ''}; {what}. "
                        + (f"Reduce them to {want} (PCA or Select features), or set n to {have}." if have > want else f"Select {want} features, or set n to {have}."),
                        node=path,
                        edge=e.origin,
                        fix={"action": "fit_features", "have": have, "want": want, "source": e.src, "options": options},
                    )
                )
    return {f"{n}.{p}": s for (n, p), s in schemas.items()}
