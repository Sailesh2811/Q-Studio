"""Pure-Python reference implementation of the Build Factory."""

from __future__ import annotations

from typing import Any

from qstudio_nodes import Registry, default_registry
from qstudio_nodes.fragment import normal_modifiers

from .canonical import content_hash
from .dag import build_dag
from .expand import expand
from .migrate import upgrade_graph
from .routing import validate_ir
from .stages import build_ir_body
from .types import GRAPH_SCHEMA, IR_SCHEMA, LEGACY_GRAPH_SCHEMAS, BuildError, Diagnostic, IRDocument, TargetSpec, ValidationReport


def normalise_graph(graph: dict[str, Any], *, keep_edge_ids: bool = False) -> dict[str, Any]:
    """Strip UI-only fields so the graph hash reflects semantics only.

    ``keep_edge_ids`` retains user edge ids so diagnostics can point at them;
    they are never part of the IR or its hash.
    """

    def norm(g: dict[str, Any]) -> dict[str, Any]:
        nodes = []
        for n in g.get("nodes", []):
            entry: dict[str, Any] = {"id": str(n["id"]), "type": str(n["type"]), "params": n.get("params") or {}}
            if n.get("compile"):
                entry["compile"] = n["compile"]
            if entry["type"] == "composite" and isinstance(entry["params"].get("graph"), dict):
                entry["params"] = {**entry["params"], "graph": norm(entry["params"]["graph"])}
            nodes.append(entry)
        edges = []
        for e in g.get("edges", []):
            edge: dict[str, Any] = {"source": str(e["source"]), "sourcePort": str(e["sourcePort"]), "target": str(e["target"]), "targetPort": str(e["targetPort"])}
            if keep_edge_ids and e.get("id"):
                edge["id"] = str(e["id"])
            # A declared kind must equal the inferred one, so it carries no
            # meaning of its own: it is checked, but not hashed.
            if keep_edge_ids and e.get("kind") is not None:
                edge["kind"] = e["kind"]
            mods = _semantic_modifiers(e.get("modifiers"))
            if mods:
                edge["modifiers"] = mods
            if e.get("qubit_map") is not None:
                edge["qubit_map"] = e["qubit_map"]
            edges.append(edge)
        out: dict[str, Any] = {
            "nodes": sorted(nodes, key=lambda n: n["id"]),
            "edges": sorted(edges, key=lambda e: (e["source"], e["sourcePort"], e["target"], e["targetPort"])),
        }
        for k in ("inputs", "outputs"):
            if k in g:
                out[k] = sorted(g[k], key=lambda p: str(p["name"]))
        return out

    result = norm(graph)
    if graph.get("compile"):
        result["compile"] = graph["compile"]
    lib = graph.get("library") or {}
    if lib:
        result["library"] = {k: norm(v) for k, v in sorted(lib.items())}
    return result


def _semantic_modifiers(mods: Any) -> Any:
    """Modifiers without identity values, so ``{"inv": false}`` hashes like none."""
    if not isinstance(mods, dict):
        return mods
    try:
        return normal_modifiers(mods)
    except ValueError:
        return mods  # invalid: kept as written and reported by the DAG pass


COMPILE_KEYS = ("compiler", "optimization_level", "options")


def _compile_section(section: Any, where: str, errors: list[Diagnostic], node: str | None = None) -> dict[str, Any]:
    if not isinstance(section, dict):
        errors.append(Diagnostic("bad_compile", f"{where}: compile must be an object", node=node))
        return {}
    out: dict[str, Any] = {}
    for key, value in section.items():
        if key not in COMPILE_KEYS:
            errors.append(Diagnostic("bad_compile", f"{where}: unknown compile key {key!r}; use {', '.join(COMPILE_KEYS)}", node=node))
        elif key == "compiler" and not isinstance(value, str):
            errors.append(Diagnostic("bad_compile", f"{where}: compiler must be a name", node=node))
        elif key == "optimization_level" and (not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 3):
            errors.append(Diagnostic("bad_compile", f"{where}: optimization_level must be 0–3", node=node))
        elif key == "options" and not isinstance(value, dict):
            errors.append(Diagnostic("bad_compile", f"{where}: compile options must be an object", node=node))
        else:
            out[key] = value
    return out


def _stage_compile(graph: dict[str, Any], body: dict[str, Any], errors: list[Diagnostic]) -> None:
    """Compile options per stage: the graph's, overridden by its nodes' (one choice per stage)."""
    default = _compile_section(graph["compile"], "graph", errors) if graph.get("compile") else {}
    per_node = {str(n["id"]): _compile_section(n["compile"], str(n["id"]), errors, str(n["id"])) for n in graph.get("nodes", []) if n.get("compile")}
    for stage in body["stages"]:
        if stage["engine"] not in ("quantum", "hybrid"):
            continue
        chosen: dict[str, Any] | None = None
        owner = None
        for path in stage["nodes"]:
            top = path.split("/", 1)[0]
            own = per_node.get(top)
            if own is None:
                continue
            if chosen is not None and own != chosen:
                errors.append(Diagnostic("conflicting_compile", f"stage {stage['id']} is compiled once, but {owner} and {top} ask for different compile options", node=top))
                break
            chosen, owner = own, top
        merged = {**default, **(chosen or {})}
        if merged:
            stage["compile"] = merged


class PythonBuildFactory:
    """Reference implementation. The same source is mypyc-compiled into
    ``qstudio_build_native``, which constructs it with ``name="native"``."""

    def __init__(self, registry: Registry | None = None, name: str = "python") -> None:
        self.registry = registry or default_registry()
        self.name = name

    def check(self, graph: dict[str, Any]) -> tuple[IRDocument | None, list[Diagnostic], list[Diagnostic]]:
        """Build without raising: returns (ir or None, errors, warnings)."""
        errors: list[Diagnostic] = []
        warnings: list[Diagnostic] = []
        upgraded = upgrade_graph(graph)
        if upgraded is None:
            accepted = ", ".join((GRAPH_SCHEMA, *LEGACY_GRAPH_SCHEMAS))
            errors.append(Diagnostic("bad_schema", f"Unsupported graph schema {graph.get('schema')!r}; expected one of {accepted}."))
            return None, errors, warnings
        graph = upgraded
        normal = normalise_graph(graph)
        flat = expand(normalise_graph(graph, keep_edge_ids=True), errors)
        dag = build_dag(flat, self.registry, errors)
        self._check_versions(graph, errors)
        if errors:
            return None, errors, warnings
        # Plain import (not compiled with the native factory): Table fit check.
        from qstudio_build.datafit import check_tables

        check_tables(dag, errors)
        if errors:
            return None, errors, warnings
        body = build_ir_body(dag, errors, warnings)
        if body is None or errors:
            return None, errors, warnings
        _stage_compile(graph, body, errors)
        if errors:
            return None, errors, warnings
        doc: dict[str, Any] = {"schema": IR_SCHEMA, "graph_hash": content_hash(normal), **body}
        doc["content_hash"] = content_hash(doc)
        return IRDocument(doc), errors, warnings

    def build(self, graph: dict[str, Any]) -> IRDocument:
        ir, errors, _ = self.check(graph)
        if ir is None:
            raise BuildError(errors)
        return ir

    def validate(self, ir: IRDocument, targets: list[TargetSpec]) -> ValidationReport:
        return validate_ir(ir, targets)

    def _check_versions(self, graph: dict[str, Any], errors: list[Diagnostic]) -> None:
        for n in graph.get("nodes", []):
            want = n.get("version")
            if want and n.get("type") in self.registry:
                have = self.registry.get(n["type"]).manifest.version
                if want != have:
                    errors.append(Diagnostic("version_mismatch", f"Graph expects {n['type']}@{want} but this studio provides {have}.", node=str(n["id"])))
