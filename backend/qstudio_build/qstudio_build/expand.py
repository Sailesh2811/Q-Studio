"""Graph normalisation and composite expansion.

Composites are inlined recursively. Inner node ids become path-prefixed
(``outer/inner/node``) so every node in the flat graph has a unique, stable id.
Edges crossing a composite boundary are rewired through the composite's
declared ``inputs``/``outputs``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from qstudio_nodes import compat
from qstudio_nodes.ports import Kind

from .types import Diagnostic

SEP = "/"
MAX_DEPTH = 256


@dataclass(frozen=True)
class FlatNode:
    path: str
    type: str
    params: dict[str, Any]


@dataclass(frozen=True)
class FlatEdge:
    src: str
    sport: str
    dst: str
    dport: str
    #: The user-facing edge id this edge came from (diagnostics only).
    origin: str
    #: v0.2 edge fields: declared kind (checked against the inferred one),
    #: invocation modifiers and a compose qubit map.
    declared_kind: str | None = None
    modifiers: Any = None
    qubit_map: Any = None

    @property
    def key(self) -> str:
        return f"{self.src}.{self.sport}->{self.dst}.{self.dport}"


@dataclass(frozen=True)
class Export:
    """A composite's declared port and the flat endpoint it maps to."""

    composite: str
    name: str
    kind: str
    arity: int | None
    direction: str  # "in" | "out"
    endpoint: tuple[str, str]


@dataclass
class FlatGraph:
    nodes: dict[str, FlatNode] = field(default_factory=dict)
    edges: list[FlatEdge] = field(default_factory=list)
    exports: list[Export] = field(default_factory=list)


def _edge_id(e: dict[str, Any]) -> str:
    return str(e.get("id") or f"{e['source']}.{e['sourcePort']}->{e['target']}.{e['targetPort']}")


def _endpoints(spec: Any) -> list[tuple[str, str]]:
    """``["n", "p"]`` or ``[["n", "p"], ...]`` -> list of (node, port)."""
    if spec and isinstance(spec[0], str):
        return [(str(spec[0]), str(spec[1]))]
    return [(str(a), str(b)) for a, b in spec]


def expand(graph: dict[str, Any], diags: list[Diagnostic]) -> FlatGraph:
    library: dict[str, Any] = graph.get("library", {})
    flat = FlatGraph()
    _inline(graph, "", library, flat, diags, depth=0, refs=())
    flat.edges.sort(key=lambda e: e.key)
    return flat


def _inline(
    g: dict[str, Any],
    prefix: str,
    library: dict[str, Any],
    flat: FlatGraph,
    diags: list[Diagnostic],
    depth: int,
    refs: tuple[str, ...],
) -> tuple[dict[tuple[str, str], list[tuple[str, str]]], dict[tuple[str, str], tuple[str, str]]]:
    """Inline ``g`` under ``prefix``.

    Returns maps for the *composites inside g*: ``(composite, in_port) ->
    [(flat node, port)]`` and ``(composite, out_port) -> (flat node, port)``.
    """
    if depth > MAX_DEPTH:
        diags.append(Diagnostic("nesting_too_deep", f"Composite nesting exceeds {MAX_DEPTH} levels.", node=prefix.rstrip(SEP)))
        return {}, {}

    in_map: dict[tuple[str, str], list[tuple[str, str]]] = {}
    out_map: dict[tuple[str, str], tuple[str, str]] = {}
    seen: set[str] = set()

    for raw in g.get("nodes", []):
        nid = str(raw["id"])
        if SEP in nid or not nid:
            diags.append(Diagnostic("bad_node_id", f"Node id {nid!r} must be non-empty and must not contain '{SEP}'.", node=prefix + nid))
            continue
        if nid in seen:
            diags.append(Diagnostic("duplicate_node", f"Duplicate node id {nid!r}.", node=prefix + nid))
            continue
        seen.add(nid)
        path = prefix + nid
        ntype = str(raw["type"])
        params = dict(raw.get("params") or {})
        if ntype != "composite":
            flat.nodes[path] = FlatNode(path, ntype, params)
            continue

        definition, ref = _resolve_composite(params, library)
        if definition is None:
            diags.append(Diagnostic("unknown_composite", f"Composite {path!r} references unknown definition {params.get('ref')!r}.", node=path))
            continue
        if ref is not None and ref in refs:
            chain = (*refs, ref)
            diags.append(Diagnostic("recursive_composite", "Composite definitions recurse: " + " → ".join(chain) + ".", node=path, path=chain))
            continue
        inner_refs = (*refs, ref) if ref is not None else refs
        inner_in, inner_out = _inline(definition, path + SEP, library, flat, diags, depth + 1, inner_refs)
        _export_ports(path, definition, inner_in, inner_out, in_map, out_map, flat, diags)

    for raw in g.get("edges", []):
        eid = prefix + _edge_id(raw)
        src = (str(raw["source"]), str(raw["sourcePort"]))
        dst = (str(raw["target"]), str(raw["targetPort"]))
        srcs = [out_map[src]] if src in out_map else [(prefix + src[0], src[1])]
        dsts = in_map.get(dst, [(prefix + dst[0], dst[1])])
        for s in srcs:
            for d in dsts:
                flat.edges.append(FlatEdge(s[0], s[1], d[0], d[1], eid, raw.get("kind"), raw.get("modifiers"), raw.get("qubit_map")))
    return in_map, out_map


def _resolve_composite(params: dict[str, Any], library: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    if "graph" in params and params["graph"]:
        return params["graph"], None
    ref = params.get("ref")
    if ref is not None and ref in library:
        return library[ref], str(ref)
    return None, None


def _export_ports(
    path: str,
    definition: dict[str, Any],
    inner_in: dict[tuple[str, str], list[tuple[str, str]]],
    inner_out: dict[tuple[str, str], tuple[str, str]],
    in_map: dict[tuple[str, str], list[tuple[str, str]]],
    out_map: dict[tuple[str, str], tuple[str, str]],
    flat: FlatGraph,
    diags: list[Diagnostic],
) -> None:
    cid = path.rsplit(SEP, 1)[-1]
    prefix = path + SEP
    for spec in definition.get("inputs", []):
        targets: list[tuple[str, str]] = []
        for node, port in _endpoints(spec["to"]):
            # The inner endpoint may itself be a composite port.
            targets.extend(inner_in.get((node, port), [(prefix + node, port)]))
        in_map[(cid, str(spec["name"]))] = targets
        for t in targets:
            flat.exports.append(Export(path, str(spec["name"]), str(spec["kind"]), spec.get("arity"), "in", t))
    for spec in definition.get("outputs", []):
        node, port = _endpoints(spec["from"])[0]
        src = inner_out.get((node, port), (prefix + node, port))
        out_map[(cid, str(spec["name"]))] = src
        flat.exports.append(Export(path, str(spec["name"]), str(spec["kind"]), spec.get("arity"), "out", src))


def export_compat(declared: str, actual: Kind, direction: str) -> str | None:
    d = Kind(declared)
    c = compat(actual, d) if direction == "out" else compat(d, actual)
    return None if c.ok else c.reason
