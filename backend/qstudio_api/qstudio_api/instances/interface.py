"""A workflow's API, derived from the graph itself.

* **Inputs** are the parameters of its nodes, typed by each node's manifest
  (JSON Schema): ``{"inputs": {"<node>": {"<param>": value}}}``. Defaults are
  the values saved in the graph. Structural parameters (a circuit block's
  ops, a composite's inner graph) are not inputs; to change those, deploy a
  new version.
* **Outputs** are the IR's terminals — every classical value nothing else
  consumes — keyed ``"<node>.<port>"``, typed by port kind.
* **Options**: shots and seed for the instance's backend.
* **Datasets**: a Dataset node takes ``{"dataset": "ds_…@3"}`` (a stored
  version of this workspace, or ``@latest``) **or** ``{"rows": [...]}`` (inline
  rows, at most 256 KB, with the deployed dataset's columns), plus its split
  and subsample settings.

A request's inputs are applied to a copy of the graph, which is built and
validated like any other (an inconsistent width is a 422 with the Build
Factory's reasons).
"""

from __future__ import annotations

import copy
from typing import Any

from qstudio_nodes import default_registry

#: Node types whose parameters are their structure, not inputs.
STRUCTURAL_TYPES = {"circuit_block", "composite"}
STRUCTURAL_PARAMS = {"ops", "graph", "exports", "symbols", "resolved"}
#: Inline rows a request may carry instead of a stored dataset.
INLINE_ROWS_MAX_BYTES = 256 * 1024
DATASET_REF = r"^ds_[0-9a-f]{32}@([0-9]+|latest)$"

#: JSON Schema per port kind for terminal values.
KIND_SCHEMA: dict[str, dict[str, Any]] = {
    "Counts": {"type": "object", "additionalProperties": {"type": "integer"}, "description": "bitstring -> shots"},
    "Bitstrings": {"type": "array", "items": {"type": "string", "pattern": "^[01]+$"}},
    "Expectation": {"type": "number"},
    "Params": {"type": "array", "items": {"type": "number"}},
    "Values": {},
    "Table": {"type": "object", "description": "a dataset Table's descriptor (dataset version, split and steps)"},
    "Model": {"type": "object", "description": "a trained model: parameters, circuit structure, classes"},
    "Any": {},
    "Sink": {},
}


class InputError(ValueError):
    pass


def _manifest_params(node_type: str) -> dict[str, Any]:
    registry = default_registry()
    if node_type not in registry:
        return {}
    manifest = registry.get(node_type).manifest
    return dict((manifest.to_json().get("params") or {}).get("properties") or {})


def input_schema(graph: dict[str, Any]) -> dict[str, Any]:
    """JSON Schema of ``inputs``: one object per node with its settable params."""
    props: dict[str, Any] = {}
    for node in graph.get("nodes", []):
        if node.get("type") in STRUCTURAL_TYPES:
            continue
        params = {k: v for k, v in _manifest_params(node["type"]).items() if k not in STRUCTURAL_PARAMS}
        if node.get("type") == "dataset":
            params = _dataset_inputs(params)
        if not params:
            continue
        current = dict(node.get("params") or {})
        if node.get("type") == "dataset" and current.get("dataset_id"):
            current["dataset"] = f"{current['dataset_id']}@{current.get('version') or 'latest'}"
        node_props = {}
        for name, schema in params.items():
            s = dict(schema)
            if name in current:
                s["default"] = current[name]
            node_props[name] = s
        props[node["id"]] = {"type": "object", "title": f"{node['id']} ({node['type']})", "properties": node_props, "additionalProperties": False}
    return {"type": "object", "properties": props, "additionalProperties": False}


def _dataset_inputs(params: dict[str, Any]) -> dict[str, Any]:
    """A Dataset node's request inputs: which data (a stored version, or inline rows) and how to split it."""
    keep = {k: v for k, v in params.items() if k in ("split", "subsample", "shuffle_seed")}
    return {
        "dataset": {"type": "string", "pattern": DATASET_REF, "description": "A stored dataset version of this workspace: dataset_id@version or dataset_id@latest."},
        "rows": {"type": "array", "items": {"type": "object"}, "minItems": 1, "description": f"Inline rows instead of a stored dataset (at most {INLINE_ROWS_MAX_BYTES // 1024} KB of JSON), with the deployed dataset's columns."},
        **keep,
    }


def output_schema(ir_data: dict[str, Any]) -> dict[str, Any]:
    props = {}
    for t in ir_data.get("terminals", []):
        props[f"{t['node']}.{t['port']}"] = {**KIND_SCHEMA.get(t["kind"], {}), "title": f"{t['node']}.{t['port']} ({t['kind']})"}
    return {"type": "object", "properties": props}


def apply_inputs(graph: dict[str, Any], inputs: dict[str, Any] | None) -> dict[str, Any]:
    """A copy of the graph with the request's inputs set (unknown names are refused)."""
    if not inputs:
        return graph
    if not isinstance(inputs, dict):
        raise InputError("inputs must be an object: {node: {param: value}}")
    out = copy.deepcopy(graph)
    by_id = {n["id"]: n for n in out.get("nodes", [])}
    schema = input_schema(graph)["properties"]
    for node_id, params in inputs.items():
        if node_id not in schema:
            raise InputError(f"no node {node_id!r} with settable inputs; inputs: {sorted(schema)}")
        if not isinstance(params, dict):
            raise InputError(f"inputs.{node_id} must be an object of parameters")
        allowed = schema[node_id]["properties"]
        node = by_id[node_id]
        for name, value in params.items():
            if name not in allowed:
                raise InputError(f"node {node_id!r} has no input {name!r}; it takes {sorted(allowed)}")
            if node.get("type") == "dataset" and name in ("dataset", "rows"):
                _set_data(node, name, value)
                continue
            node.setdefault("params", {})[name] = value
    return out


def _set_data(node: dict[str, Any], name: str, value: Any) -> None:
    """A Dataset node's data from a request: a stored version, or inline rows (re-resolved before building)."""
    import json
    import re

    p = node.setdefault("params", {})
    p.pop("resolved", None)
    p.pop("inline_rows", None)
    if name == "dataset":
        if not isinstance(value, str) or not re.match(DATASET_REF, value):
            raise InputError(f"inputs.{node['id']}.dataset must be dataset_id@version (or @latest), e.g. ds_…@3")
        ds, _, version = value.partition("@")
        p["dataset_id"], p["version"] = ds, (version if version == "latest" else int(version))
        return
    if not isinstance(value, list) or not value or not all(isinstance(r, dict) for r in value):
        raise InputError(f"inputs.{node['id']}.rows must be a non-empty array of row objects")
    size = len(json.dumps(value))
    if size > INLINE_ROWS_MAX_BYTES:
        raise InputError(f"inputs.{node['id']}.rows is {size} bytes of JSON; inline rows are limited to {INLINE_ROWS_MAX_BYTES}. Upload them as a dataset and pass its reference instead.")
    p["inline_rows"] = value


def outputs_of(result: dict[str, Any]) -> dict[str, Any]:
    return {f"{t['node']}.{t['port']}": t.get("value") for t in result.get("results", [])}
