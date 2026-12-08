"""Typed DAG -> stages -> IR body.

Roles:
* **wired** quantum nodes sit on qubit wires; coherent (QReg) edges join them
  into one segment, and every segment becomes one quantum stage (one circuit).
* **subroutine** quantum nodes feed an operator slot (Oracle/Unitary). They are
  not placed on wires; the consuming node calls them as a gate.
* **hybrid** nodes (training loops, classifier bridges) and **classical** nodes
  (sinks) each run as their own stage.

Every classical edge, and every operator produced by a hybrid stage, is an
execution boundary: it becomes an explicit binding between two stages.
"""

from __future__ import annotations

from typing import Any

from qstudio_nodes import EdgeClass, Engine, Kind

from .dag import Dag, DagEdge, find_cycles, topo_order
from .types import Diagnostic

CLASSICAL_KINDS = {Kind.PARAMS, Kind.BITSTRINGS, Kind.COUNTS, Kind.EXPECTATION, Kind.VALUES, Kind.TABLE, Kind.MODEL, Kind.ANY}


#: Values crossing a stage boundary inline in the run record up to this size (bytes).
BOUNDARY_MAX_BYTES = 1_000_000


def boundary_for(binding: dict[str, Any], nodes: dict[str, Any]) -> dict[str, Any]:
    """How a classical value crosses from one stage to the next (docs/CLASSICAL_CONTRACT.md).

    ``measure_to_classical`` when it leaves a measurement, else ``dataflow``;
    the format is the one the consuming classical node's contract declares for
    that input (JSON by default; ``ref`` for a Table, which crosses as a
    descriptor of its dataset version and steps); both stages run in the same
    worker unless the consumer's contract names a container image.
    """
    src = nodes.get(binding["from"]["node"], {})
    dst = nodes.get(binding["to"]["node"], {})
    kind = "measure_to_classical" if src.get("kind") == "measure" or binding["kind"] == "Counts" else "dataflow"
    contract = dst.get("classical") or {}
    port = next((p for p in contract.get("inputs", []) if p.get("name") == binding["to"]["port"]), {})
    image = contract.get("image", "in-process")
    # A Table crosses by reference: its descriptor, never its rows (CLASSICAL_CONTRACT.md, v0.4).
    fmt = port.get("format") or ("ref" if binding["kind"] == "Table" else "json")
    return {"type": kind, "format": fmt, "max_bytes": BOUNDARY_MAX_BYTES, "where": "same_worker" if image == "in-process" else "separate_container"}


class _UnionFind:
    def __init__(self, items: list[str]) -> None:
        self.parent = {i: i for i in items}

    def find(self, x: str) -> str:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            lo, hi = sorted((ra, rb))
            self.parent[hi] = lo


def build_ir_body(dag: Dag, diags: list[Diagnostic], warnings: list[Diagnostic]) -> dict[str, Any] | None:
    nodes = dag.nodes
    position = {p: i for i, p in enumerate(dag.order)}
    out_edges: dict[str, list[DagEdge]] = {p: [] for p in nodes}
    in_edges: dict[str, list[DagEdge]] = {p: [] for p in nodes}
    for e in dag.edges:
        out_edges[e.src].append(e)
        in_edges[e.dst].append(e)

    # -- roles ---------------------------------------------------------------------
    # A quantum node invoked as a gate (its Unitary/Oracle output feeds a slot)
    # is a "subroutine"; if it also sits on qubit wires it stays "wired" and is
    # additionally called: the IR's edges record each use separately.
    role: dict[str, str] = {}
    for path in dag.order:
        n = nodes[path]
        engine = n.impl.manifest.engine
        if engine is Engine.HYBRID:
            role[path] = "hybrid"
        elif engine is Engine.CLASSICAL:
            role[path] = "classical"
        elif any(e.edge_class is EdgeClass.SUBROUTINE for e in out_edges[path]) and not any(
            e.edge_class is EdgeClass.COHERENT for e in in_edges[path] + out_edges[path]
        ):
            role[path] = "subroutine"
            if any(e.edge_class is EdgeClass.CLASSICAL for e in out_edges[path]):
                diags.append(
                    Diagnostic(
                        "mixed_use",
                        f"{path} is only used as a gate (it is not on any qubit wire), so it never runs on its own and cannot produce classical outputs. Wire it on qubits, or use a second node for the classical result.",
                        node=path,
                    )
                )
        else:
            role[path] = "wired"

    # A compose edge must stay inside one circuit: hybrid and classical nodes
    # run as their own stages, so live qubits cannot cross into or out of them.
    for e in dag.edges:
        if e.edge_class is EdgeClass.COHERENT and (role[e.src] in ("hybrid", "classical") or role[e.dst] in ("hybrid", "classical")):
            diags.append(
                Diagnostic(
                    "coherent_boundary",
                    f"{e.src}.{e.sport} → {e.dst}.{e.dport}: qubits cannot survive an execution boundary ({e.src if role[e.src] in ('hybrid', 'classical') else e.dst} runs as a separate stage). Use a Measurement edge, or remove the boundary.",
                    node=e.dst,
                    edge=e.origin,
                    fix={"action": "insert_measure"},
                )
            )

    # -- operands (slot bindings) -------------------------------------------------
    operands: dict[str, dict[str, Any]] = {p: {} for p in nodes}
    for e in dag.edges:
        if e.edge_class is not EdgeClass.SUBROUTINE:
            continue
        if role[e.src] in ("subroutine", "wired"):
            ref: dict[str, Any] = {"sub": e.src}
        else:
            ref = {"bound": {"node": e.src, "port": e.sport}}
        if e.modifiers:
            ref["modifiers"] = dict(e.modifiers)
        operands[e.dst][e.dport] = ref

    # -- segments -> stage keys -------------------------------------------------------
    wired = [p for p in dag.order if role[p] == "wired"]
    uf = _UnionFind(wired)
    for e in dag.edges:
        if e.edge_class is EdgeClass.COHERENT and role.get(e.src) == "wired" and role.get(e.dst) == "wired":
            uf.union(e.src, e.dst)
    members: dict[str, list[str]] = {}
    for p in wired:
        members.setdefault(uf.find(p), []).append(p)
    for p in dag.order:
        if role[p] in ("hybrid", "classical"):
            members[p] = [p]
    stage_of_node: dict[str, str] = {}
    for key, ms in members.items():
        ms.sort(key=lambda x: position[x])
        for m in ms:
            stage_of_node[m] = key

    def subs_of(path: str, acc: set[str], chain: tuple[str, ...]) -> None:
        for slot in sorted(operands[path]):
            ref = operands[path][slot]
            sub = ref.get("sub")
            if sub is None or sub in acc:
                continue
            acc.add(sub)
            subs_of(sub, acc, (*chain, sub))

    stage_subs: dict[str, list[str]] = {}
    for key, ms in members.items():
        acc: set[str] = set()
        for m in ms:
            subs_of(m, acc, (m,))
        stage_subs[key] = sorted(acc, key=lambda x: position[x])

    # -- bindings & stage dependencies --------------------------------------------
    raw_inputs: dict[str, list[dict[str, Any]]] = {k: [] for k in members}
    dynamic_stage: set[str] = set()
    deps: dict[str, set[str]] = {k: set() for k in members}
    for key in members:
        for path in members[key] + stage_subs[key]:
            for e in in_edges[path]:
                if e.edge_class is EdgeClass.CLASSICAL:
                    src_key = stage_of_node.get(e.src)
                    if src_key is None:
                        continue  # already reported as mixed_use
                    if src_key == key and _dynamic_edge(e, nodes, role):
                        # Feed-forward inside one circuit: not a stage boundary.
                        raw_inputs[key].append({"node": path, "port": e.dport, "kind": e.kind.value, "src": src_key, "from_node": e.src, "from_port": e.sport, "dynamic": True})
                        dynamic_stage.add(key)
                        continue
                    raw_inputs[key].append({"node": path, "port": e.dport, "kind": e.kind.value, "src": src_key, "from_node": e.src, "from_port": e.sport})
                    deps[key].add(src_key)
            for slot, ref in sorted(operands[path].items()):
                if "bound" in ref:
                    src_key = stage_of_node[ref["bound"]["node"]]
                    raw_inputs[key].append(
                        {"node": path, "port": slot, "kind": "Oracle", "src": src_key, "from_node": ref["bound"]["node"], "from_port": ref["bound"]["port"]}
                    )
                    deps[key].add(src_key)

    for key in sorted(deps):
        if key in deps[key]:
            diags.append(
                Diagnostic(
                    "feedforward",
                    "A classical result feeds back into the same circuit it was measured from "
                    f"(segment containing {key}). Mid-circuit feed-forward is not supported; split the circuit.",
                    node=key,
                )
            )
    keys = sorted(members)
    arcs = sorted((d, k) for k in keys for d in deps[k] if d != k)
    for scc in find_cycles(keys, arcs):
        diags.append(Diagnostic("stage_cycle", "Execution stages depend on each other cyclically: " + " → ".join([*scc, scc[0]]) + ".", path=tuple(scc)))
    if diags:
        return None
    stage_order = topo_order(keys, arcs)
    stage_id = {k: f"s{i}" for i, k in enumerate(stage_order)}

    # -- qubit allocation and stage emission ---------------------------------------
    node_table: dict[str, Any] = {}
    for path in dag.order:
        n = nodes[path]
        manifest = n.impl.manifest
        entry: dict[str, Any] = {
            "type": n.type,
            "version": manifest.version,
            "kind": manifest.kind.value,
            "engine": manifest.engine.value,
            "role": role[path],
            "params": n.params,
            "widths": dict(sorted(n.widths.items())),
        }
        entry["node_type"] = n.node_type.value
        entry["is_unitary"] = n.unitary
        if manifest.classical:
            entry["classical"] = manifest.classical
        if operands[path]:
            entry["operands"] = {slot: dict(ref) for slot, ref in sorted(operands[path].items())}
        node_table[path] = entry

    stages: list[dict[str, Any]] = []
    bindings: list[dict[str, Any]] = []
    consumed: set[tuple[str, str]] = {(e.src, e.sport) for e in dag.edges}
    terminals: list[dict[str, Any]] = []

    for key in stage_order:
        sid = stage_id[key]
        ms = members[key]
        stage_engine = role[ms[0]] if role[ms[0]] in ("hybrid", "classical") else "quantum"
        stage: dict[str, Any] = {
            "id": sid,
            "engine": stage_engine,
            "nodes": ms,
            "subroutines": stage_subs[key],
            "depends_on": sorted({stage_id[d] for d in deps[key] if d != key}, key=lambda s: int(s[1:])),
        }
        inputs = []
        for r in raw_inputs[key]:
            src = {"stage": stage_id[r["src"]], "node": r["from_node"], "port": r["from_port"]}
            if r.get("dynamic"):
                inputs.append({"node": r["node"], "port": r["port"], "kind": r["kind"], "from": src, "dynamic": True})
                continue
            inputs.append({"node": r["node"], "port": r["port"], "kind": r["kind"], "from": src})
            binding = {"from": src, "to": {"stage": sid, "node": r["node"], "port": r["port"]}, "kind": r["kind"]}
            binding["boundary"] = boundary_for(binding, node_table)
            bindings.append(binding)
        stage["inputs"] = sorted(inputs, key=lambda x: (x["node"], x["port"]))

        outputs = []
        for path in ms:
            for pname, port in nodes[path].outputs.items():
                if port.kind in CLASSICAL_KINDS or (stage_engine == "hybrid" and port.kind in (Kind.ORACLE, Kind.UNITARY)):
                    outputs.append({"node": path, "port": pname, "kind": port.kind.value})
                    if (path, pname) not in consumed and port.kind in CLASSICAL_KINDS:
                        terminals.append({"stage": sid, "node": path, "port": pname, "kind": port.kind.value})
            if role[path] == "classical":
                for pname in nodes[path].inputs:
                    terminals.append({"stage": sid, "node": path, "port": pname, "kind": "Sink"})
        stage["outputs"] = outputs

        if stage_engine == "hybrid":
            # A variational loop is unrolled into one bounded stage: the bound
            # is part of the IR, so it is hashed and visible to routing.
            params = nodes[ms[0]].params
            if "max_iters" in params:
                stage["bounds"] = {"max_iters": int(params["max_iters"]), "optimizer": str(params.get("optimizer", "cobyla"))}

        if stage_engine == "quantum":
            alloc = _allocate(dag, ms, in_edges, diags)
            if alloc is None:
                return None
            layout, num_qubits = alloc
            measured = any(o["kind"] in ("Counts", "Bitstrings") for o in outputs)
            stage["num_qubits"] = num_qubits
            stage["layout"] = layout
            stage["target_hints"] = {"num_qubits": num_qubits, "measured": measured, "statevector_ok": num_qubits <= 30}
            if key in dynamic_stage:
                stage["target_hints"]["dynamic"] = True
            if not measured:
                warnings.append(
                    Diagnostic(
                        "unmeasured_stage",
                        f"Stage {sid} has no Measure node; simulators will report final-state probabilities and QPUs will reject it.",
                        node=ms[-1],
                        severity="warning",
                    )
                )
        stages.append(stage)

    edges = []
    for e in dag.edges:
        entry_e: dict[str, Any] = {"from": {"node": e.src, "port": e.sport}, "to": {"node": e.dst, "port": e.dport}, "kind": e.edge_kind.value}
        if e.modifiers:
            entry_e["modifiers"] = dict(e.modifiers)
        if e.qubit_map is not None:
            entry_e["qubit_map"] = list(e.qubit_map)
        edges.append(entry_e)
    edges.sort(key=lambda x: (x["from"]["node"], x["from"]["port"], x["to"]["node"], x["to"]["port"]))

    return {
        "nodes": node_table,
        "edges": edges,
        "stages": stages,
        "bindings": sorted(bindings, key=lambda b: (b["to"]["stage"], b["to"]["node"], b["to"]["port"])),
        "terminals": terminals,
    }


def _dynamic_edge(e: DagEdge, nodes: dict[str, Any], role: dict[str, str]) -> bool:
    """Bitstrings from a dynamic source to a dynamic sink, both on wires."""
    return (
        e.kind is Kind.BITSTRINGS
        and role.get(e.src) == "wired"
        and role.get(e.dst) == "wired"
        and nodes[e.src].impl.manifest.dynamic == "source"
        and nodes[e.dst].impl.manifest.dynamic == "sink"
    )


def _allocate(dag: Dag, members: list[str], in_edges: dict[str, list[DagEdge]], diags: list[Diagnostic]) -> tuple[dict[str, list[int]], int] | None:
    """Assign global qubit indices to each node's local layout.

    Local layout = QReg inputs (port order) + fresh QReg outputs + registers.
    """
    next_q = 0
    out_qubits: dict[tuple[str, str], list[int]] = {}
    layout: dict[str, list[int]] = {}

    def fresh(k: int) -> list[int]:
        nonlocal next_q
        qs = list(range(next_q, next_q + k))
        next_q += k
        return qs

    for path in members:
        n = dag.nodes[path]
        local: list[int] = []
        in_q: dict[str, list[int]] = {}
        coherent_in = {e.dport: e for e in in_edges[path] if e.edge_class is EdgeClass.COHERENT}
        for pname, p in n.inputs.items():
            if p.kind is not Kind.QREG:
                continue
            w = n.widths.get(pname)
            if pname in coherent_in:
                e = coherent_in[pname]
                src_qs = out_qubits[(e.src, e.sport)]
                if e.qubit_map is None:
                    qs = src_qs
                else:
                    # Mapped compose: target qubit i takes source qubit map[i];
                    # None allocates a fresh ancilla (|0⟩).
                    qs = [src_qs[j] if j is not None else fresh(1)[0] for j in e.qubit_map]
            elif w is None:
                diags.append(Diagnostic("unknown_width", f"Cannot determine the width of {path}.{pname}; set its size parameter.", node=path))
                return None
            else:
                qs = fresh(w)
            in_q[pname] = qs
            local.extend(qs)
        for pname, p in n.outputs.items():
            if p.kind is not Kind.QREG:
                continue
            if p.passthrough and p.passthrough in in_q:
                out_qubits[(path, pname)] = in_q[p.passthrough]
            else:
                w = n.widths.get(pname)
                if w is None:
                    diags.append(Diagnostic("unknown_width", f"Cannot determine the width of {path}.{pname}; set its size parameter.", node=path))
                    return None
                qs = fresh(w)
                out_qubits[(path, pname)] = qs
                local.extend(qs)
        for _name, size in n.impl.register_sizes(n.params).items():
            local.extend(fresh(size))
        layout[path] = local
    return layout, next_q
