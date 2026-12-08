"""``.qgraph.yaml``: a graph as a readable, diffable text file.

The file holds exactly what the canvas saves (``qstudio-workflow/v1``: the
graph and its layout), laid out for review in Git:

```yaml
schema: qstudio-graph/v0.3
name: VQC to Grover
nodes:
  vqc:
    type: vqc
    params:
      max_iters: 150
      n: 4
  c2o:
    type: classifier_to_oracle
    params: {n: 4}
edges:
  dataflow:
  - vqc.weights -> c2o.weights
  invoke:
  - c2o.oracle -> search.oracle
layout:
  vqc: [0, 40]
  c2o: [290, 40]
```

* one block per node, nodes in the graph's order, parameter keys sorted;
* edges grouped by kind (``dataflow``, ``compose``, ``invoke``, ``measure``;
  their order within the graph carries no meaning, so a round trip may
  reorder them across kinds),
  each ``source.port -> target.port``; an edge with ``modifiers`` or a
  ``qubit_map`` is a mapping ``{edge: …, modifiers: …}``;
* canvas positions only in ``layout``, at the end, so moving a block changes
  one line there and editing code never touches it;
* a scenario's block map (an ``lbm_*`` node's ``scenario.map``, Phase 2.0 M6) keeps one row per
  line, top row first, so a diff shows the cells that changed;
* optional ``compile`` (how stages are compiled: graph-wide, or on a node),
  ``library`` (composite definitions) and ``verify`` (what blocks should do,
  checked by ``qstudio verify``).

Writing the same graph twice gives the same text. Comments in a file are not
kept when a tool rewrites it.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

WORKFLOW_FORMAT = "qstudio-workflow/v1"
EDGE_KINDS = ("dataflow", "compose", "invoke", "measure")
_EDGE = re.compile(r"^\s*([^.\s]+)\.(\S+)\s*->\s*([^.\s]+)\.(\S+)\s*$")


class QGraphError(ValueError):
    pass


class _Dumper(yaml.SafeDumper):
    """Block style for structure; short lists of scalars inline ([0, 40])."""


def _list(dumper: yaml.SafeDumper, data: list[Any]) -> Any:
    flow = len(data) <= 8 and all(isinstance(v, (int, float, str, bool)) and not (isinstance(v, str) and "->" in v) for v in data)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=flow)


def _str(dumper: yaml.SafeDumper, data: str) -> Any:
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_Dumper.add_representer(list, _list)
_Dumper.add_representer(str, _str)


class _Rows(list[str]):
    """A scenario block map's rows: always one row per line, so a diff shows the cells that changed."""


def _rows(dumper: yaml.SafeDumper, data: list[str]) -> Any:
    return dumper.represent_sequence("tag:yaml.org,2002:seq", list(data), flow_style=False)


_Dumper.add_representer(_Rows, _rows)


def _sorted(value: Any) -> Any:
    if isinstance(value, dict):
        out = {k: _sorted(value[k]) for k in sorted(value)}
        rows = out.get("rows")
        if "legend" in out and isinstance(rows, list) and all(isinstance(r, str) for r in rows):
            out["rows"] = _Rows(rows)  # a scenario map (qstudio_physics.scenario_map); its row order is the picture
        return out
    if isinstance(value, list):
        return [_sorted(v) for v in value]
    return value


def edge_id(e: dict[str, Any]) -> str:
    return f"{e['source']}.{e['sourcePort']}->{e['target']}.{e['targetPort']}"


def dumps(doc: dict[str, Any]) -> str:
    """A workflow (``{graph, layout, …}``, as the canvas saves it) or a bare graph, as .qgraph.yaml text."""
    graph = doc.get("graph", doc)
    layout = doc.get("layout") or {}
    out: dict[str, Any] = {"schema": graph.get("schema", "qstudio-graph/v0.3"), "name": graph.get("name") or doc.get("name") or "untitled"}
    if doc.get("description"):
        out["description"] = doc["description"]
    nodes: dict[str, Any] = {}
    for n in graph.get("nodes", []):
        entry: dict[str, Any] = {"type": n["type"]}
        if "params" in n:
            entry["params"] = _sorted(n["params"] or {})
        if n.get("compile"):
            entry["compile"] = _sorted(n["compile"])
        nodes[str(n["id"])] = entry
    out["nodes"] = nodes
    groups: dict[str, list[Any]] = {}
    inferred = _inferred_kinds(graph) if any(not e.get("kind") for e in graph.get("edges", [])) else {}
    for e in graph.get("edges", []):
        kind = e.get("kind") or inferred.get(edge_id(e), "dataflow")
        text = f"{e['source']}.{e['sourcePort']} -> {e['target']}.{e['targetPort']}"
        extra = {k: _sorted(e[k]) for k in ("modifiers", "qubit_map") if e.get(k) not in (None, {}, [])}
        groups.setdefault(kind, []).append({"edge": text, **extra} if extra else text)
    if groups:
        out["edges"] = {k: groups[k] for k in (*EDGE_KINDS, *sorted(set(groups) - set(EDGE_KINDS))) if k in groups}
    if graph.get("compile"):
        out["compile"] = _sorted(graph["compile"])
    if graph.get("library"):
        out["library"] = _sorted(graph["library"])
    if doc.get("verify"):
        out["verify"] = _sorted(doc["verify"])
    if layout:
        out["layout"] = {nid: [_num(p["x"]), _num(p["y"])] for nid, p in layout.items() if isinstance(p, dict)}
    return yaml.dump(out, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)


def _inferred_kinds(graph: dict[str, Any]) -> dict[str, str]:
    """Edge kinds the Build Factory infers from the port types (for edges that declare none)."""
    try:
        from qstudio_build import get_build_factory

        ir = get_build_factory().build(graph)
    except Exception:
        return {}
    out = {}
    for e in ir.data.get("edges", []):
        out[f"{e['from']['node']}.{e['from']['port']}->{e['to']['node']}.{e['to']['port']}"] = e["kind"]
    return out


def _num(v: Any) -> Any:
    f = float(v)
    return int(f) if f.is_integer() else round(f, 2)


def loads(text: str) -> dict[str, Any]:
    """.qgraph.yaml text as a workflow document (``qstudio-workflow/v1``), ready for the canvas or the API."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise QGraphError(f"not valid YAML: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), dict):
        raise QGraphError("a .qgraph.yaml file needs a 'nodes' mapping (node id: {type, params})")
    nodes = []
    for nid, entry in data["nodes"].items():
        if not isinstance(entry, dict) or "type" not in entry:
            raise QGraphError(f"node {nid!r} needs a 'type'")
        node: dict[str, Any] = {"id": str(nid), "type": str(entry["type"])}
        if "params" in entry:
            node["params"] = entry["params"] or {}
        if entry.get("compile"):
            node["compile"] = entry["compile"]
        nodes.append(node)
    edges = []
    for kind, items in (data.get("edges") or {}).items():
        for item in items or []:
            text = item["edge"] if isinstance(item, dict) else item
            m = _EDGE.match(str(text))
            if not m:
                raise QGraphError(f"edge {text!r} is not 'source.port -> target.port'")
            e: dict[str, Any] = {"source": m[1], "sourcePort": m[2], "target": m[3], "targetPort": m[4]}
            e = {"id": edge_id(e), **e, "kind": str(kind)}
            if isinstance(item, dict):
                e.update({k: item[k] for k in ("modifiers", "qubit_map") if k in item})
            edges.append(e)
    ids = {n["id"] for n in nodes}
    for e in edges:
        for end in ("source", "target"):
            if e[end] not in ids:
                raise QGraphError(f"edge {edge_id(e)} refers to unknown node {e[end]!r}")
    graph: dict[str, Any] = {"schema": str(data.get("schema", "qstudio-graph/v0.3")), "name": str(data.get("name", "untitled")), "nodes": nodes, "edges": edges}
    if data.get("compile"):
        graph["compile"] = data["compile"]
    if data.get("library"):
        graph["library"] = data["library"]
    doc: dict[str, Any] = {"format": WORKFLOW_FORMAT, "name": graph["name"], "graph": graph}
    if data.get("description"):
        doc["description"] = data["description"]
    layout = {str(k): {"x": v[0], "y": v[1]} for k, v in (data.get("layout") or {}).items()}
    if layout:
        doc["layout"] = layout
    if data.get("verify"):
        doc["verify"] = data["verify"]
    return doc
