"""Graphs in Python: everything the canvas builds, built in code.

    from qstudio import Graph, VQC, ClassifierToOracle, Grover, Measure, edges

    g = Graph("VQC to Grover")
    vqc = g.add(VQC(n=4, dataset={"rule": "all_ones", "bits": [0, 1]}), "vqc")
    c2o = g.add(ClassifierToOracle(n=4), "c2o")
    search = g.add(Grover(n=4), "search")
    m = g.add(Measure(n=4), "m")
    g.connect(vqc.weights, c2o.weights)
    g.connect(c2o.oracle, search.oracle)                 # kind inferred (invoke)
    g.connect(c2o.num_solutions, search.num_solutions)
    g.connect(search.out, m["in"])                       # `in` is a Python keyword
    g.save("vqc_grover.qgraph.yaml")
    result = g.run(backend="menos", shots=4096, seed=7)

Node classes come from the node manifests, so they always match the
platform's nodes: parameters are checked by the same Build Factory the canvas
uses when you build, run or validate.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import qgraph


class Port:
    """One port of a node in a graph: ``node.out``, ``node["in"]``."""

    def __init__(self, node: Node, name: str) -> None:
        self.node, self.name = node, name

    def __repr__(self) -> str:
        return f"{self.node.id}.{self.name}"


class Node:
    """A block: its type, parameters and (once added to a graph) its id."""

    type: str = ""
    ports: tuple[str, ...] = ()

    def __init__(self, id: str | None = None, **params: Any) -> None:  # noqa: A002
        self.id = id
        self.params = params
        #: This node's compile choice (overrides the graph's for its stage).
        self.compile: dict[str, Any] | None = None

    def compile_with(self, compiler: str = "qiskit", level: int | None = None, **options: Any) -> Node:
        """Compile this node's stage with ``compiler`` ("qiskit" or "pytket") at ``level`` 0–3."""
        self.compile = compile_section(compiler, level, options)
        return self

    def __getitem__(self, port: str) -> Port:
        if self.ports and port not in self.ports:
            raise KeyError(f"{self.type} has no port {port!r}; its ports are {', '.join(self.ports)}")
        return Port(self, port)

    def __getattr__(self, name: str) -> Port:
        if name.startswith("_") or name not in type(self).ports:
            raise AttributeError(name)
        return Port(self, name)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "type": self.type}
        if self.params:
            out["params"] = self.params
        if self.compile:
            out["compile"] = self.compile
        return out

    def __repr__(self) -> str:
        return f"{type(self).__name__}(id={self.id!r}, {', '.join(f'{k}={v!r}' for k, v in self.params.items())})"


def compile_section(compiler: str, level: int | None, options: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"compiler": compiler}
    if level is not None:
        out["optimization_level"] = int(level)
    if options:
        out["options"] = options
    return out


class Edge:
    def __init__(self, source: Port, target: Port, kind: str | None = None, **extra: Any) -> None:
        self.source, self.target, self.kind, self.extra = source, target, kind, extra

    def to_json(self) -> dict[str, Any]:
        e: dict[str, Any] = {"source": self.source.node.id, "sourcePort": self.source.name, "target": self.target.node.id, "targetPort": self.target.name}
        e = {"id": qgraph.edge_id(e), **e}
        if self.kind:
            e["kind"] = self.kind
        e.update({k: v for k, v in self.extra.items() if v is not None})
        return e


class Graph:
    def __init__(self, name: str = "untitled", description: str | None = None) -> None:
        self.name, self.description = name, description
        self.nodes: list[Node] = []
        self.edges: list[Edge] = []
        self.library: dict[str, Any] = {}
        self.layout: dict[str, dict[str, float]] = {}
        #: What blocks should do (node id -> Verify spec), checked by ``verify``.
        self.specs: dict[str, dict[str, Any]] = {}
        #: How every stage is compiled, unless a node says otherwise.
        self.compile: dict[str, Any] | None = None

    def compile_with(self, compiler: str = "qiskit", level: int | None = None, **options: Any) -> Graph:
        """Compile every stage with ``compiler`` ("qiskit" or "pytket") at ``level`` 0–3, e.g. ``g.compile_with("pytket", 2)``."""
        self.compile = compile_section(compiler, level, options)
        return self

    # -- building -----------------------------------------------------------------------------
    def add(self, node: Node, id: str | None = None) -> Node:  # noqa: A002
        node.id = id or node.id or self._fresh(node.type)
        if any(n.id == node.id for n in self.nodes):
            raise ValueError(f"a node {node.id!r} is already in this graph")
        self.nodes.append(node)
        return node

    def connect(self, source: Port, target: Port, kind: str | None = None, extra: dict[str, Any] | None = None, *, modifiers: dict[str, Any] | None = None, qubit_map: list[int] | None = None) -> Edge:
        if extra:  # from edges.invoke(..., ctrl=1)
            modifiers = extra.get("modifiers", modifiers)
        for p in (source, target):
            if p.node not in self.nodes:
                raise ValueError(f"{p} is not in this graph; add its node first")
        edge = Edge(source, target, kind, modifiers=modifiers, qubit_map=qubit_map)
        self.edges.append(edge)
        return edge

    def node(self, node_id: str) -> Node:
        return next(n for n in self.nodes if n.id == node_id)

    def expect(self, node: Node | str, spec: dict[str, Any]) -> None:
        """Declare what a block should do; ``verify()`` and ``qstudio verify`` check it."""
        self.specs[node if isinstance(node, str) else str(node.id)] = spec

    def _fresh(self, base: str) -> str:
        taken = {n.id for n in self.nodes}
        i = 1
        while f"{base}{i}" in taken:
            i += 1
        return f"{base}{i}"

    # -- documents ----------------------------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        """The qstudio-graph document the canvas and the API take."""
        g: dict[str, Any] = {"schema": "qstudio-graph/v0.3", "name": self.name, "nodes": [n.to_json() for n in self.nodes], "edges": [e.to_json() for e in self.edges]}
        if self.library:
            g["library"] = self.library
        if self.compile:
            g["compile"] = self.compile
        return g

    def to_doc(self) -> dict[str, Any]:
        """As a workflow file (``qstudio-workflow/v1``): graph, layout, specs."""
        doc: dict[str, Any] = {"format": qgraph.WORKFLOW_FORMAT, "name": self.name, "graph": self.to_json()}
        if self.description:
            doc["description"] = self.description
        if self.layout:
            doc["layout"] = self.layout
        if self.specs:
            doc["verify"] = self.specs
        return doc

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> Graph:
        graph = doc.get("graph", doc)
        g = cls(str(graph.get("name") or doc.get("name") or "untitled"), doc.get("description"))
        from . import nodes as catalogue

        for n in graph.get("nodes", []):
            klass = catalogue.by_type(str(n["type"]))
            node = g.add(klass(**(n.get("params") or {})), str(n["id"]))
            node.compile = n.get("compile")
        for e in graph.get("edges", []):
            extra = {k: e[k] for k in ("modifiers", "qubit_map") if k in e}
            g.connect(Port(g.node(e["source"]), e["sourcePort"]), Port(g.node(e["target"]), e["targetPort"]), e.get("kind"), **extra)
        g.library = dict(graph.get("library") or {})
        g.compile = graph.get("compile")
        g.layout = dict(doc.get("layout") or {})
        g.specs = dict(doc.get("verify") or {})
        return g

    def save(self, path: str | Path) -> Path:
        """``.qgraph.yaml`` (readable, diffable) or ``.json`` (a workflow file), by suffix."""
        p = Path(path)
        doc = self.to_doc()
        p.write_text(json.dumps(doc, indent=2) + "\n" if p.suffix == ".json" else qgraph.dumps(doc))
        return p

    @classmethod
    def load(cls, path: str | Path) -> Graph:
        return cls.from_doc(load_doc(path))

    # -- running locally ----------------------------------------------------------------------
    def validate(self, backends: list[str] | None = None) -> dict[str, Any]:
        """Errors and warnings, exactly as the canvas shows them (no server needed)."""
        from qstudio_build import get_build_factory

        factory = get_build_factory()
        check = getattr(factory, "check", None)
        if check is not None:
            ir, errs, warns = check(self.to_json())
            return {"ok": ir is not None and not errs, "errors": [d.to_json() for d in errs], "warnings": [d.to_json() for d in warns]}
        try:
            factory.build(self.to_json())
            return {"ok": True, "errors": [], "warnings": []}
        except Exception as exc:
            return {"ok": False, "errors": [{"message": str(exc)}], "warnings": []}

    def build(self) -> dict[str, Any]:
        """The IR (qstudio-ir), deterministic for the same graph."""
        from qstudio_build import get_build_factory

        return get_build_factory().build(self.to_json()).data

    def run(self, backend: str = "menos", shots: int | None = None, seed: int | None = 1234, sweep: dict[str, Any] | None = None, **conditions: Any) -> dict[str, Any]:
        """Run on this machine (MENOS by default); the same runner the platform's workers use.

        ``sweep`` runs one circuit stage at many parameter values, compiled once:
        ``{"params": {"rot.theta[0]": {"range": {"start": 0, "stop": 3.14, "num": 21}}}}``.
        ``sweep_rows(result)`` gives its points as rows (e.g. for a DataFrame).
        """
        from qstudio_exec import RunConfig, run_graph

        cond = {k: v for k, v in {"shots": shots, "seed": seed, **conditions}.items() if v is not None}
        return run_graph(self.to_json(), RunConfig(backends=[backend], conditions={backend: cond}, sweep=sweep))

    def verify(self) -> dict[str, dict[str, Any]]:
        """Check every declared spec (``expect``) exactly; node id -> result."""
        from qstudio_verify import check_equivalent

        from .blocks import block_circuit

        graph = self.to_json()
        out = {}
        for node_id, spec in self.specs.items():
            node = next((n for n in graph["nodes"] if n["id"] == node_id), None)
            if node is None:
                out[node_id] = {"passed": False, "reason": f"no block {node_id!r} in this graph"}
                continue
            try:
                out[node_id] = check_equivalent(block_circuit(node, graph.get("library")), spec)
            except ValueError as exc:
                out[node_id] = {"passed": False, "reason": str(exc)}
        return out


def load_doc(path: str | Path) -> dict[str, Any]:
    """A workflow document from ``.qgraph.yaml``, ``.qstudio.json`` or a bare graph ``.json``."""
    p = Path(path)
    text = p.read_text()
    if p.suffix in (".yaml", ".yml"):
        return qgraph.loads(text)
    data = json.loads(text)
    return data if "graph" in data else {"format": qgraph.WORKFLOW_FORMAT, "name": data.get("name", p.stem), "graph": data}
