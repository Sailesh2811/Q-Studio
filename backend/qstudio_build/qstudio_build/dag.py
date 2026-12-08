"""Flat graph -> typed DAG.

Resolves node types and ports, type-checks every edge against the shared port
compatibility table, infers symbolic widths (``QReg[n]``) across edges, rejects
cycles (Tarjan SCC) and produces a deterministic topological order.
"""

from __future__ import annotations

import heapq
import json
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import jsonschema

from qstudio_nodes import EdgeClass, Kind, NodeImpl, PortSpec, Registry, UnknownNodeType, compat
from qstudio_nodes.base import NodeType
from qstudio_nodes.fragment import normal_modifiers
from qstudio_nodes.ports import SIZED_KINDS, EdgeKind, edge_kind_for

from .expand import FlatEdge, FlatGraph, export_compat
from .types import Diagnostic


@dataclass
class DagNode:
    path: str
    type: str
    impl: NodeImpl
    params: dict[str, Any]
    inputs: dict[str, PortSpec]
    outputs: dict[str, PortSpec]
    #: Resolved width per sized port name.
    widths: dict[str, int] = field(default_factory=dict)
    node_type: NodeType = NodeType.ALGORITHM
    unitary: bool = False


@dataclass(frozen=True)
class DagEdge:
    src: str
    sport: str
    dst: str
    dport: str
    edge_class: EdgeClass
    kind: Kind  # source kind
    origin: str
    edge_kind: EdgeKind = EdgeKind.DATAFLOW
    #: Normalised invocation modifiers (identity values dropped).
    modifiers: dict[str, Any] = field(default_factory=dict)
    #: Compose edges: destination qubit i <- source qubit qubit_map[i] (None = fresh ancilla).
    qubit_map: list[int | None] | None = None

    @property
    def key(self) -> str:
        return f"{self.src}.{self.sport}->{self.dst}.{self.dport}"

    @property
    def ctrl(self) -> int:
        return int(self.modifiers.get("ctrl", 0))


@dataclass
class Dag:
    nodes: dict[str, DagNode]
    edges: list[DagEdge]
    order: list[str]

    def incoming(self, path: str) -> list[DagEdge]:
        return [e for e in self.edges if e.dst == path]

    def outgoing(self, path: str) -> list[DagEdge]:
        return [e for e in self.edges if e.src == path]


def build_dag(flat: FlatGraph, registry: Registry, diags: list[Diagnostic]) -> Dag:
    nodes = _resolve_nodes(flat, registry, diags)
    edges = _check_edges(flat.edges, nodes, diags)
    _infer_widths(nodes, edges, diags)
    _check_exports(flat, nodes, diags)
    # An input whose connection was rejected already has an error; do not also
    # report it as unconnected.
    _check_required(nodes, edges, {(fe.dst, fe.dport) for fe in flat.edges}, diags)
    _check_fanout(edges, nodes, diags)
    cycles = find_cycles(sorted(nodes), [(e.src, e.dst) for e in edges])
    for scc in cycles:
        diags.append(
            Diagnostic(
                "cycle",
                "Cycle detected: " + " → ".join([*scc, scc[0]]) + ". Use a Loop node for variational feedback instead of a cyclic connection.",
                path=tuple(scc),
                fix={"action": "use_loop"},
            )
        )
    order = [] if cycles else topo_order(sorted(nodes), [(e.src, e.dst) for e in edges])
    return Dag(nodes, edges, order)


# -- nodes -------------------------------------------------------------------------

_VALIDATORS: dict[tuple[str, str], Any] = {}
_PARAM_RESULTS: dict[tuple[str, str, str], str | None] = {}
_MAX_MEMO = 50_000


def params_problem(manifest: Any, params: dict[str, Any]) -> str | None:
    """First schema violation as ``"<path>: <message>"``, memoised per distinct params."""
    key = (manifest.id, manifest.version, json.dumps(params, sort_keys=True, separators=(",", ":"), allow_nan=False))
    if key in _PARAM_RESULTS:
        return _PARAM_RESULTS[key]
    error = jsonschema.exceptions.best_match(params_validator(manifest).iter_errors(params))
    result = None
    if error is not None:
        where = ".".join(str(x) for x in error.absolute_path) or "params"
        result = f"{where}: {error.message}"
    if len(_PARAM_RESULTS) >= _MAX_MEMO:
        _PARAM_RESULTS.clear()
    _PARAM_RESULTS[key] = result
    return result


def params_validator(manifest: Any) -> Any:
    """One compiled validator per manifest; the schema itself is checked once.

    (``jsonschema.validate`` re-checks the schema on every call, which was
    ~97% of build time on large graphs.)
    """
    key = (manifest.id, manifest.version)
    v = _VALIDATORS.get(key)
    if v is None:
        cls = jsonschema.validators.validator_for(manifest.params_schema)
        cls.check_schema(manifest.params_schema)
        v = cls(manifest.params_schema)
        _VALIDATORS[key] = v
    return v


def _resolve_nodes(flat: FlatGraph, registry: Registry, diags: list[Diagnostic]) -> dict[str, DagNode]:
    out: dict[str, DagNode] = {}
    for path in sorted(flat.nodes):
        fn = flat.nodes[path]
        try:
            impl = registry.get(fn.type)
        except UnknownNodeType:
            diags.append(Diagnostic("unknown_node_type", f"Unknown node type {fn.type!r}.", node=path))
            continue
        ins, outs = impl.ports(fn.params)
        node = DagNode(path, fn.type, impl, dict(fn.params), {p.name: p for p in ins}, {p.name: p for p in outs})
        node.node_type = impl.node_type(fn.params)
        node.unitary = impl.is_unitary(fn.params)
        out[path] = node
    return out


def _port(node: DagNode, name: str, direction: str) -> PortSpec | None:
    return (node.outputs if direction == "out" else node.inputs).get(name)


def _check_edges(flat_edges: list[FlatEdge], nodes: dict[str, DagNode], diags: list[Diagnostic]) -> list[DagEdge]:
    out: list[DagEdge] = []
    for fe in flat_edges:
        s, d = nodes.get(fe.src), nodes.get(fe.dst)
        if s is None or d is None:
            missing = fe.src if s is None else fe.dst
            diags.append(Diagnostic("dangling_edge", f"Edge references missing node {missing!r}.", edge=fe.origin))
            continue
        sp, dp = _port(s, fe.sport, "out"), _port(d, fe.dport, "in")
        if sp is None:
            why = s.impl.missing_port_reason(fe.sport, "out", s.params) or f"{s.type} has no output port {fe.sport!r}."
            diags.append(Diagnostic("unknown_port", why, node=fe.src, edge=fe.origin, fix={"action": "remove_edge"}))
            continue
        if dp is None:
            why = d.impl.missing_port_reason(fe.dport, "in", d.params) or f"{d.type} has no input port {fe.dport!r}."
            diags.append(Diagnostic("unknown_port", why, node=fe.dst, edge=fe.origin, fix={"action": "remove_edge"}))
            continue
        c = compat(sp.kind, dp.kind)
        if not c.ok or c.edge_class is None:
            fix = {"action": "insert_measure"} if sp.kind is Kind.QREG and dp.kind in (Kind.COUNTS, Kind.BITSTRINGS, Kind.ANY, Kind.VALUES) else None
            diags.append(
                Diagnostic("incompatible_ports", f"{fe.src}.{fe.sport} → {fe.dst}.{fe.dport}: {c.reason}", node=fe.dst, edge=fe.origin, fix=fix)
            )
            continue
        edge = _typed_edge(fe, s, d, sp, c.edge_class, diags)
        if edge is not None:
            out.append(edge)
    seen: dict[tuple[str, str], DagEdge] = {}
    for e in out:
        if (e.dst, e.dport) in seen:
            diags.append(Diagnostic("multiple_inputs", f"Input {e.dst}.{e.dport} has more than one incoming connection.", node=e.dst, edge=e.origin))
        seen[(e.dst, e.dport)] = e
    return out


def _typed_edge(fe: FlatEdge, s: DagNode, d: DagNode, sp: PortSpec, edge_class: EdgeClass, diags: list[Diagnostic]) -> DagEdge | None:
    """Give an edge its formal kind and check the kind-specific rules."""
    kind = edge_kind_for(sp.kind, d.node_type is NodeType.MEASUREMENT)
    where = f"{fe.src}.{fe.sport} → {fe.dst}.{fe.dport}"
    ok = True
    if fe.declared_kind is not None and fe.declared_kind != kind.value:
        ok = False
        diags.append(
            Diagnostic(
                "edge_kind_mismatch",
                f"{where} is declared as a {fe.declared_kind!r} edge, but a {sp.kind.value} output into {d.type} is a {kind.value!r} edge.",
                node=fe.dst,
                edge=fe.origin,
            )
        )
    modifiers: dict[str, Any] = {}
    if fe.modifiers is not None:
        try:
            if not isinstance(fe.modifiers, dict):
                raise ValueError("modifiers must be an object")
            modifiers = normal_modifiers(fe.modifiers)
        except ValueError as exc:
            ok = False
            diags.append(Diagnostic("bad_modifiers", f"{where}: {exc}.", node=fe.dst, edge=fe.origin, fix={"action": "remove_modifiers"}))
    if modifiers and kind is not EdgeKind.INVOKE:
        ok = False
        diags.append(
            Diagnostic(
                "modifiers_not_allowed",
                f"{where}: only invoke edges (a Unitary/Oracle into a slot) take ctrl/inv/power/repeat modifiers; this is a {kind.value} edge.",
                node=fe.dst,
                edge=fe.origin,
                fix={"action": "remove_modifiers"},
            )
        )
    if kind is EdgeKind.INVOKE and not s.unitary:
        ok = False
        reason = s.impl.non_unitary_reason(s.params)
        if modifiers:
            msg = f"{where}: modifiers ({', '.join(sorted(modifiers))}) need a unitary gate, and {fe.src} is not unitary: {reason}."
            fix: dict[str, Any] = {"action": "remove_modifiers"}
        else:
            msg = f"{where}: {fe.src} cannot be invoked as a gate because it is not unitary: {reason}."
            fix = {"action": "remove_edge"}
        diags.append(Diagnostic("not_unitary", msg, node=fe.src, edge=fe.origin, fix=fix))
    qubit_map: list[int | None] | None = None
    if fe.qubit_map is not None:
        if kind is not EdgeKind.COMPOSE:
            ok = False
            diags.append(Diagnostic("qubit_map_not_allowed", f"{where}: a qubit map only applies to compose edges (qubits into qubits); this is a {kind.value} edge.", node=fe.dst, edge=fe.origin))
        elif not isinstance(fe.qubit_map, list) or not all(q is None or (isinstance(q, int) and not isinstance(q, bool)) for q in fe.qubit_map):
            ok = False
            diags.append(Diagnostic("bad_qubit_map", f"{where}: qubit_map must be a list of source qubit indices or null (fresh ancilla).", node=fe.dst, edge=fe.origin, fix={"action": "open_qubit_mapper"}))
        else:
            qubit_map = list(fe.qubit_map)
    if not ok:
        return None
    return DagEdge(fe.src, fe.sport, fe.dst, fe.dport, edge_class, sp.kind, fe.origin, kind, modifiers, qubit_map)


def _check_required(nodes: dict[str, DagNode], edges: list[DagEdge], attempted: set[tuple[str, str]], diags: list[Diagnostic]) -> None:
    connected = {(e.dst, e.dport) for e in edges} | attempted
    # Nodes whose params were already refused (schema or validate_params): one parameter error is enough.
    refused = {d.node for d in diags if d.code == "bad_params"}
    for path, n in sorted(nodes.items()):
        for p in n.inputs.values():
            if not p.optional and p.kind is not Kind.QREG and (path, p.name) not in connected:
                diags.append(Diagnostic("missing_input", f"{n.type} input {p.name!r} must be connected.", node=path))
            if p.kind is Kind.QREG and not p.optional and (path, p.name) not in connected:
                diags.append(Diagnostic("missing_input", f"{n.type} needs qubits on {p.name!r}.", node=path))
        # Inputs a parameter may stand in for (an lbm_* node's scenario): the node says what it lacks.
        mine = {name for (dst, name) in connected if dst == path}
        lacks = getattr(n.impl, "missing_inputs", None)
        for msg in lacks(n.params, mine) if lacks else []:
            diags.append(Diagnostic("missing_input", msg, node=path))
        # Params whose meaning depends on the connections (a secret, unless an oracle fills the slot).
        problems = getattr(n.impl, "connected_problems", None)
        for msg in problems(n.params, mine) if problems and path not in refused else []:
            diags.append(Diagnostic("bad_params", f"{n.type}: {msg}", node=path))


def _check_fanout(edges: list[DagEdge], nodes: dict[str, DagNode], diags: list[Diagnostic]) -> None:
    count: dict[tuple[str, str], int] = {}
    for e in edges:
        if e.edge_class is EdgeClass.COHERENT:
            count[(e.src, e.sport)] = count.get((e.src, e.sport), 0) + 1
    for (src, port), c in sorted(count.items()):
        if c > 1:
            diags.append(
                Diagnostic("no_cloning", f"{src}.{port} carries live qubits to {c} places; qubits cannot be copied (no-cloning). Use one connection.", node=src)
            )


# -- widths ------------------------------------------------------------------------


def _infer_widths(nodes: dict[str, DagNode], edges: list[DagEdge], diags: list[Diagnostic]) -> None:
    """Resolve symbolic arities: explicit params > inferred from edges > defaults."""
    values: dict[tuple[str, str], int] = {}  # (node, arity param) -> width
    explicit: set[tuple[str, str]] = set()
    for path, n in nodes.items():
        for p in [*n.inputs.values(), *n.outputs.values()]:
            if isinstance(p.arity, str) and p.arity in n.params:
                values[(path, p.arity)] = int(n.params[p.arity])
                explicit.add((path, p.arity))

    def width(node: DagNode, port: PortSpec) -> int | None:
        if isinstance(port.arity, int):
            return port.arity
        if isinstance(port.arity, str):
            return values.get((node.path, port.arity))
        return None

    sized = [e for e in edges if e.kind in SIZED_KINDS]
    # Worklist propagation: edges are processed in sorted order and an edge is
    # revisited only when a width on one of its nodes was just inferred
    # (linear in the graph instead of re-sweeping every edge per pass).
    incident: dict[str, list[int]] = {}
    for i, e in enumerate(sized):
        incident.setdefault(e.src, []).append(i)
        incident.setdefault(e.dst, []).append(i)
    queue = deque(range(len(sized)))
    queued = set(queue)

    def inferred(node: str) -> None:
        for j in incident.get(node, ()):
            if j not in queued:
                queued.add(j)
                queue.append(j)

    while queue:
        i = queue.popleft()
        queued.discard(i)
        e = sized[i]
        s, d = nodes[e.src], nodes[e.dst]
        sp, dp = s.outputs[e.sport], d.inputs[e.dport]
        ws, wd = width(s, sp), width(d, dp)
        if e.qubit_map is not None:
            # A mapped compose edge fixes the destination width, not the source's.
            if wd is None and isinstance(dp.arity, str):
                values[(d.path, dp.arity)] = len(e.qubit_map)
                inferred(d.path)
            continue
        # ctrl(k) adds k control qubits to the invoked gate.
        delta = e.ctrl
        if ws is not None and wd is None and isinstance(dp.arity, str):
            values[(d.path, dp.arity)] = ws + delta
            inferred(d.path)
        elif wd is not None and ws is None and isinstance(sp.arity, str) and wd - delta >= 1:
            values[(s.path, sp.arity)] = wd - delta
            inferred(s.path)

    for path, n in nodes.items():
        defaults = n.impl.manifest.defaults()
        for k, v in defaults.items():
            n.params.setdefault(k, v)
        for p in [*n.inputs.values(), *n.outputs.values()]:
            if isinstance(p.arity, str):
                if (path, p.arity) not in values and p.arity in n.params:
                    values[(path, p.arity)] = int(n.params[p.arity])
                if (path, p.arity) in values:
                    n.params[p.arity] = values[(path, p.arity)]
        try:
            problem = params_problem(n.impl.manifest, n.params)
        except (TypeError, ValueError) as exc:  # params that are not JSON at all
            problem = f"params: {exc}"
        if problem is not None:
            diags.append(Diagnostic("bad_params", f"{n.type} {problem}", node=path))
            continue
        for msg in n.impl.validate_params(n.params):
            diags.append(Diagnostic("bad_params", f"{n.type}: {msg}", node=path))
        # Ports and the formal type can depend on params (e.g. a block's θ
        # symbols, or its ops deciding unitarity); refresh them.
        n.node_type = n.impl.node_type(n.params)
        n.unitary = n.impl.is_unitary(n.params)
        ins, outs = n.impl.ports(n.params)
        n.inputs, n.outputs = {p.name: p for p in ins}, {p.name: p for p in outs}
        for p in [*n.inputs.values(), *n.outputs.values()]:
            w = width(n, p)
            if p.kind in SIZED_KINDS and w is not None:
                n.widths[p.name] = w

    for e in sized:
        s, d = nodes[e.src], nodes[e.dst]
        if e.sport not in s.outputs or e.dport not in d.inputs:
            continue  # ports changed with params; reported elsewhere
        ws, wd = s.widths.get(e.sport), d.widths.get(e.dport)
        if ws is None or wd is None:
            continue
        where = f"{e.src}.{e.sport} → {e.dst}.{e.dport}"
        sk, dk = s.outputs[e.sport].kind.value, d.inputs[e.dport].kind.value
        if e.qubit_map is not None:
            problem = qubit_map_problem(e.qubit_map, ws, wd)
            if problem:
                diags.append(Diagnostic("bad_qubit_map", f"{where}: {problem}", node=e.dst, edge=e.origin, fix={"action": "open_qubit_mapper"}))
        elif e.edge_kind is EdgeKind.COMPOSE and ws != wd:
            diags.append(
                Diagnostic(
                    "qubit_mismatch",
                    f"{where}: {e.src} hands over {ws} qubits but {e.dst} takes {wd}. Map the qubits (which source qubit goes where, with ancillas for the rest) or make the widths equal.",
                    node=e.dst,
                    edge=e.origin,
                    fix={"action": "open_qubit_mapper", "source_width": ws, "target_width": wd},
                )
            )
        elif ws + e.ctrl != wd:
            with_ctrl = f" (ctrl({e.ctrl}) makes it {ws + e.ctrl} wide)" if e.ctrl else ""
            diags.append(
                Diagnostic("width_mismatch", f"{where}: width mismatch, {sk}[{ws}]{with_ctrl} cannot connect to {dk}[{wd}].", node=e.dst, edge=e.origin)
            )
    _ = explicit


def qubit_map_problem(qubit_map: list[int | None], source_width: int, target_width: int) -> str | None:
    """Why a compose qubit map is invalid for these widths, or None."""
    if len(qubit_map) != target_width:
        return f"the qubit map has {len(qubit_map)} entries but the target takes {target_width} qubits."
    used = [q for q in qubit_map if q is not None]
    bad = [q for q in used if q < 0 or q >= source_width]
    if bad:
        return f"source qubit {bad[0]} does not exist (the source has {source_width} qubits)."
    if len(set(used)) != len(used):
        return "a source qubit is mapped twice; qubits cannot be copied (no-cloning)."
    return None


def _check_exports(flat: FlatGraph, nodes: dict[str, DagNode], diags: list[Diagnostic]) -> None:
    for ex in flat.exports:
        node = nodes.get(ex.endpoint[0])
        if node is None:
            diags.append(Diagnostic("bad_export", f"Composite port {ex.name!r} maps to missing node {ex.endpoint[0]!r}.", node=ex.composite))
            continue
        port = _port(node, ex.endpoint[1], ex.direction)
        if port is None:
            diags.append(Diagnostic("bad_export", f"Composite port {ex.name!r} maps to missing port {ex.endpoint[0]}.{ex.endpoint[1]}.", node=ex.composite))
            continue
        reason = export_compat(ex.kind, port.kind, ex.direction)
        if reason:
            diags.append(Diagnostic("bad_export", f"Composite port {ex.name!r}: {reason}", node=ex.composite))
        w = node.widths.get(port.name)
        if ex.arity is not None and w is not None and int(ex.arity) != w:
            diags.append(Diagnostic("bad_export", f"Composite port {ex.name!r} declares width {ex.arity} but maps to width {w}.", node=ex.composite))


# -- graph algorithms (hot paths; kept free of dynamic features for mypyc) -------------


def find_cycles(vertices: list[str], arcs: list[tuple[str, str]]) -> list[list[str]]:
    """Tarjan's SCC (iterative). Returns non-trivial SCCs, each sorted, list sorted."""
    adj: dict[str, list[str]] = {v: [] for v in vertices}
    for a, b in arcs:
        adj[a].append(b)
    for v in adj:
        adj[v].sort()
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    result: list[list[str]] = []
    counter = 0
    for root in vertices:
        if root in index:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        while work:
            v, i = work[-1]
            if i == 0:
                index[v] = low[v] = counter
                counter += 1
                stack.append(v)
                on_stack.add(v)
            succ = adj[v]
            if i < len(succ):
                work[-1] = (v, i + 1)
                w = succ[i]
                if w not in index:
                    work.append((w, 0))
                elif w in on_stack:
                    low[v] = min(low[v], index[w])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[v])
            if low[v] == index[v]:
                comp: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1 or v in adj[v]:
                    result.append(sorted(comp))
    result.sort()
    return result


def topo_order(vertices: list[str], arcs: list[tuple[str, str]]) -> list[str]:
    """Kahn's algorithm with a lexicographic tiebreak (deterministic)."""
    indeg: dict[str, int] = {v: 0 for v in vertices}
    adj: dict[str, list[str]] = {v: [] for v in vertices}
    for a, b in arcs:
        adj[a].append(b)
        indeg[b] += 1
    heap = [v for v in vertices if indeg[v] == 0]
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        v = heapq.heappop(heap)
        order.append(v)
        for w in adj[v]:
            indeg[w] -= 1
            if indeg[w] == 0:
                heapq.heappush(heap, w)
    return order
