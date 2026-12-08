"""Schema migrations: graphs (v0.1, v0.2 -> v0.3) and IR documents (v0.2 -> v0.3).

Graphs: v0.2 added optional edge fields (``kind``, ``modifiers``,
``qubit_map``); v0.3 adds optional ``compile`` options (graph and node) and
no required field, so every older graph means exactly what it meant and the
upgrade only renames the schema. Edge kinds are inferred (and any declared
kind is checked) by the DAG pass, which knows the port types.

IR: v0.3 adds the classical contract on classical nodes (``classical``) and a
``boundary`` on every stage-to-stage binding (docs/CLASSICAL_CONTRACT.md).
v0.4 adds the ``Table`` and ``Model`` port kinds and the ``ref`` boundary
format (a dataset Table crosses as a descriptor, by reference); a v0.3 IR has
neither, so it upgrades unchanged apart from re-deriving the same contracts and
boundaries. ``upgrade_ir`` brings v0.2 and v0.3 IR up, so old runs re-run.
"""

from __future__ import annotations

import copy
from typing import Any

from .types import GRAPH_SCHEMA, IR_SCHEMA, LEGACY_GRAPH_SCHEMAS, LEGACY_IR_SCHEMAS


def upgrade_graph(graph: dict[str, Any]) -> dict[str, Any] | None:
    """The graph as the current schema, or None if its schema is unknown."""
    schema = graph.get("schema", GRAPH_SCHEMA)
    if schema == GRAPH_SCHEMA:
        return graph
    if schema in LEGACY_GRAPH_SCHEMAS:
        return {**graph, "schema": GRAPH_SCHEMA}
    return None


def upgrade_ir(ir: dict[str, Any]) -> dict[str, Any]:
    """A stored IR as the current schema (unchanged if it already is). Raises on an unknown one."""
    schema = ir.get("schema")
    if schema == IR_SCHEMA:
        return ir
    if schema not in LEGACY_IR_SCHEMAS:
        raise ValueError(f"unknown IR schema {schema!r}; this build reads {IR_SCHEMA} and {', '.join(LEGACY_IR_SCHEMAS)}")
    from qstudio_nodes import default_registry

    from .stages import boundary_for

    out = copy.deepcopy(ir)
    registry = default_registry()
    for entry in out["nodes"].values():
        if entry["type"] in registry:
            contract = registry.get(entry["type"]).manifest.classical
            if contract:
                entry["classical"] = contract
    for binding in out.get("bindings", []):
        binding["boundary"] = boundary_for(binding, out["nodes"])
    out["schema"] = IR_SCHEMA
    out["upgraded_from"] = schema
    return out
