"""Compiler analysis for the Compiler Observatory extension (extensions/observatory). Core logic lives here.

Everything is computed from a real compile: the per-pass records the compiler hook gives (``compiler.compile``
with ``snapshots=True``), the circuits before and after, and the target description. Nothing is estimated.
What Qiskit does not record is reconstructed only where it can be checked, and is labelled as reconstructed:

* **Stages.** Qiskit does not say which stage of its pass manager ran a pass, so each record is assigned to one of
  six compile phases from the pass order and name (:func:`assign_phases`).
* **Instruction provenance.** Qiskit's passes do not keep instruction identity. :func:`provenance` aligns the
  source circuit with the routed circuit and the routed circuit with the compiled one, by dependency order and
  qubit sets, and reports how many instructions it could and could not attribute.
* **Custom passes.** A user's Python function ``run(circuit)`` registered in the extension's data folder, run in
  the caller's process on a circuit, and verified against the source for equivalence.
"""

from __future__ import annotations

import difflib
import json
import math
import re
import statistics
import threading
import time
import tracemalloc
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

NOT_GATES = {"barrier", "delay"}
TEXT_MAX = 15_000
DIFF_MAX_LINES = 400

# -- stages -------------------------------------------------------------------------------------------------------

#: The compile phases the pass records are assigned to, in order.
PHASES = ["high-level optimisation", "qubit mapping", "routing", "instruction translation", "low-level optimisation", "instruction scheduling"]
LAYOUT = {"SetLayout", "TrivialLayout", "DenseLayout", "SabreLayout", "VF2Layout", "SabrePreLayout", "CSPLayout", "NoiseAdaptiveLayout"}
SWAP_MAPPERS = {"SabreSwap", "BasicSwap", "LookaheadSwap", "StochasticSwap"}
TRANSLATION = {"UnitarySynthesis", "HighLevelSynthesis", "BasisTranslator", "UnrollCustomDefinitions", "Unroll3qOrMore"}
OPTIMISATION = {"Optimize1qGatesDecomposition", "Optimize1qGatesSimpleCommutation", "CommutativeCancellation", "CommutativeInverseCancellation", "ConsolidateBlocks", "TwoQubitPeepholeOptimization",
                "RemoveIdentityEquivalent", "InverseCancellation", "Collect2qBlocks", "Collect1qRuns", "OptimizeCliffordT", "Split2QUnitaries", "RemoveDiagonalGatesBeforeMeasure", "ElidePermutations"}
SCHEDULING = {"ALAPScheduleAnalysis", "ASAPScheduleAnalysis", "PadDelay", "PadDynamicalDecoupling", "ConstrainedReschedule", "TimeUnitConversion"}


def assign_phases(records: list[dict[str, Any]]) -> list[int]:
    """The phase (index into :data:`PHASES`) of each pass record. Phases only advance. A pass that belongs to a later phase
    by its name moves the compile there; any other pass stays where the compile is. Before a layout pass has run, a
    translation pass (Qiskit decomposes 3-qubit gates first) belongs to high-level optimisation."""
    has_layout = any(r["pass"] in LAYOUT for r in records)
    cur, out = 0, []
    for r in records:
        n = r["pass"]
        trig = 0
        if r.get("stage") == "tket":
            trig = 4
        elif n in LAYOUT:
            trig = 1
        elif n in SWAP_MAPPERS:
            trig = 2
        elif n in TRANSLATION and ((has_layout and cur >= 1) or (not has_layout and n in ("BasisTranslator", "UnrollCustomDefinitions"))):
            trig = 3
        elif n in OPTIMISATION and cur >= 3:
            trig = 4
        elif n in SCHEDULING:
            trig = 5
        cur = max(cur, trig)
        out.append(cur)
    return out


def phase_of_record(records: list[dict[str, Any]]) -> list[str]:
    return [PHASES[i] for i in assign_phases(records)]


# -- small helpers ------------------------------------------------------------------------------------------------


def _load(circuit: Any) -> Any:
    from qiskit import QuantumCircuit, qasm3

    return circuit if isinstance(circuit, QuantumCircuit) else qasm3.loads(str(circuit))


def _qasm(circuit: Any) -> str:
    from qiskit import qasm3

    try:
        return str(qasm3.dumps(_load(circuit)))
    except Exception as exc:  # noqa: BLE001 - e.g. a gate OpenQASM 3 export cannot name
        return f"// not exportable as OpenQASM 3: {type(exc).__name__}: {exc}"


def _clip(text: str | None) -> str | None:
    if text is None or len(text) <= TEXT_MAX:
        return text
    return text[:TEXT_MAX] + f"\n… ({len(text) - TEXT_MAX} more characters)"


def unified(a: str | None, b: str | None, from_name: str = "before", to_name: str = "after") -> str:
    """Unified line diff of two texts (clipped); empty when they are equal."""
    if a is None or b is None:
        return ""
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), from_name, to_name, n=2, lineterm=""))
    if len(lines) > DIFF_MAX_LINES:
        lines = lines[:DIFF_MAX_LINES] + [f"… ({len(lines) - DIFF_MAX_LINES} more diff lines)"]
    return "\n".join(lines)


def ops_of(circuit: Any) -> list[dict[str, Any]]:
    """Instructions as ``{"i", "name", "q", "c", "params"}`` (no barriers or delays); ``i`` indexes ``circuit.data``."""
    qc = _load(circuit)
    out = []
    for i, inst in enumerate(qc.data):
        name = inst.operation.name
        if name in NOT_GATES:
            continue
        params = []
        for p in inst.operation.params:
            try:
                params.append(round(float(p), 6))
            except (TypeError, ValueError):
                params.append(str(p))
        out.append({"i": i, "name": name, "q": tuple(qc.find_bit(q).index for q in inst.qubits), "c": tuple(qc.find_bit(c).index for c in inst.clbits), "params": params})
    return out


def op_text(op: dict[str, Any]) -> str:
    p = f"({', '.join(str(x) for x in op['params'])})" if op.get("params") else ""
    return f"{op['name']}{p} " + ",".join(f"q{q}" for q in op["q"])


def stats(circuit: Any, basis: list[str] | None = None) -> dict[str, Any]:
    """Counts of a circuit: operations, two-qubit gates, depth, SWAPs, measurements, active qubits."""
    from . import circuit as C

    m = C.metrics(circuit, basis=basis)
    return {"ops": m["gates"] + m["measurements"] + m["resets"], "gates": m["gates"], "single_qubit": m["single_qubit"], "two_qubit": m["two_qubit"] + m["multi_qubit"], "depth": m["depth"],
            "swaps": m["swaps"], "measurements": m["measurements"], "active_qubits": m["active_qubits"], "gate_counts": m["gate_counts"]}


def gate_delta(a: Any, b: Any) -> list[list[Any]]:
    """Rows ``[gate, in a, in b, change]`` over every gate name in either circuit."""
    ca = {k: v for k, v in stats(a)["gate_counts"].items()}
    cb = {k: v for k, v in stats(b)["gate_counts"].items()}
    return [[k, ca.get(k, 0), cb.get(k, 0), cb.get(k, 0) - ca.get(k, 0)] for k in sorted(set(ca) | set(cb))]


def layout_of(circuit: Any) -> dict[str, Any] | None:
    """The compile's placement of qubits: ``initial[v]`` is the physical qubit of logical qubit ``v``; ``final[p]``
    is where the state that started on physical qubit ``p`` ends after routing. None without a recorded layout."""
    lay = getattr(circuit, "layout", None)
    if lay is None:
        return None
    try:
        n_in = int(lay._input_qubit_count if lay._input_qubit_count is not None else circuit.num_qubits)  # noqa: SLF001
        return {"initial": [int(x) for x in lay.initial_index_layout(filter_ancillas=False)], "final": [int(x) for x in lay.routing_permutation()], "input_qubits": n_in}
    except Exception:  # noqa: BLE001 - a layout Qiskit cannot express as indices
        return None


# -- pipeline -----------------------------------------------------------------------------------------------------


def _rec_stats(r: dict[str, Any]) -> dict[str, Any]:
    return {"ops": r.get("ops"), "two_qubit": r.get("two_qubit"), "depth": r.get("depth"), "swaps": r.get("swaps")}


def _pass_row(r: dict[str, Any], phase: str) -> dict[str, Any]:
    return {"index": r["index"], "pass": r["pass"], "compiler": r.get("stage"), "kind": r["kind"], "phase": phase, "ms": r["ms"], "ops": r.get("ops"), "two_qubit": r.get("two_qubit"), "depth": r.get("depth"),
            "swaps": r.get("swaps"), "added": r.get("added") or {}, "removed": r.get("removed") or {}, "changed": bool(r.get("added") or r.get("removed")), "has_snapshot": bool(r.get("snapshot"))}


def _layout_text(lay: dict[str, Any] | None, n_virtual: int) -> str:
    if not lay:
        return "no layout was recorded for this compile (the target has no qubit placement)"
    lines = [f"logical qubit → physical qubit (initial placement, {lay['input_qubits']} logical on {len(lay['initial'])} physical)"]
    lines += [f"  q{v} → physical {p}" for v, p in enumerate(lay["initial"]) if v < n_virtual]
    moved = [(p, t) for p, t in enumerate(lay["final"]) if p != t]
    lines.append("routing permutation (where each physical qubit's state ends): " + (", ".join(f"{p}→{t}" for p, t in moved) if moved else "none (identity)"))
    return "\n".join(lines)


def pipeline(source: Any, compiled: Any, records: list[dict[str, Any]], *, nodes: list[Any] | None = None, spans: list[dict[str, Any]] | None = None, ir_ops: list[dict[str, Any]] | None = None,
             ir_doc: dict[str, Any] | None = None, qtd: dict[str, Any] | None = None, schedule: dict[str, Any] | None = None, check: dict[str, Any] | None = None) -> dict[str, Any]:
    """The nine inspectable stages of one compile, each with what went in, what came out, the passes in it, their time and counts.

    Stage boundaries after the Build Factory come from the per-pass records (see :func:`assign_phases`); the text going
    in and out of a stage is the circuit after the last pass that changed gate counts (the compiler records a snapshot
    only then), so a stage that only relabels qubits shows no text change and says so.
    """
    src_text = _qasm(source)
    comp_text = _qasm(compiled)
    s_stats, c_stats = stats(source), stats(compiled)
    phases = assign_phases(records)
    first_snap = {}
    stage_records: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r, ph in zip(records, phases, strict=True):
        stage_records[ph].append(r)
        first_snap.setdefault(ph, None)

    def snapshot_before(index: int) -> str | None:
        found = None
        for r in records:
            if r["index"] >= index:
                break
            if r.get("snapshot"):
                found = r["snapshot"]
        return found

    out: list[dict[str, Any]] = []
    out.append({"id": "source", "title": "Source program", "present": True, "origin": "Build Factory (assembled circuit of the workflow)", "ms": None, "passes": [],
                "in": None, "out": {"label": "source circuit (OpenQASM 3)", "text": _clip(src_text), "stats": s_stats},
                "notes": [f"{s_stats['gates']} gates, {s_stats['measurements']} measurements, depth {s_stats['depth']}"]})
    ir_in = "\n".join(f"{n}" for n in (nodes or [])) if nodes else None
    ir_out = "\n".join(f"{k:>4}  {op_text({'name': o.get('op'), 'q': o.get('q', []), 'params': o.get('params', [])})}" for k, o in enumerate(ir_ops or [])) if ir_ops else None
    ir_notes = []
    if ir_doc:
        ir_notes.append(f"IR {ir_doc.get('schema')}: {len(ir_doc.get('nodes') or {})} node(s), {len(ir_doc.get('stages') or [])} stage(s), content hash {str(ir_doc.get('content_hash'))[:16]}")
    if spans:
        ir_notes.append("operations per workflow node: " + ", ".join(f"{s['node']}: {s['end'] - s['first']}" for s in spans))
    out.append({"id": "ir", "title": "Qaulium IR generation", "present": bool(ir_ops or ir_doc), "origin": "Build Factory: graph → DAG → IR qstudio-ir/v0.4, assembled into operations", "ms": None, "passes": [],
                "in": {"label": "workflow nodes", "text": _clip(ir_in)} if ir_in else None, "out": {"label": "IR operations (assembled fragment)", "text": _clip(ir_out)} if ir_out else None, "notes": ir_notes})

    prev_stats = s_stats
    prev_text = src_text
    lay = layout_of(compiled)
    for idx, name in enumerate(PHASES):
        recs = stage_records.get(idx, [])
        sid = ["high-level", "mapping", "routing", "translation", "low-level", "scheduling"][idx]
        title = ["High-level optimisation", "Qubit mapping", "Routing", "Instruction translation", "Low-level optimisation", "Instruction scheduling"][idx]
        rows = [_pass_row(r, name) for r in recs]
        if recs:
            end = recs[-1]
            now = {"ops": end.get("ops"), "two_qubit": end.get("two_qubit"), "depth": end.get("depth"), "swaps": end.get("swaps")}
            t_in = snapshot_before(recs[0]["index"]) or src_text
            t_out = snapshot_before(end["index"] + 1) or src_text
        else:
            now, t_in, t_out = _rec_stats({"ops": prev_stats.get("ops"), "two_qubit": prev_stats.get("two_qubit"), "depth": prev_stats.get("depth"), "swaps": prev_stats.get("swaps")}), prev_text, prev_text
        notes: list[str] = []
        stage: dict[str, Any] = {"id": sid, "title": title, "present": bool(recs), "origin": "compiler pass records (phase assigned by pass order and name)", "ms": round(sum(r["ms"] for r in recs), 3), "passes": rows}
        before = {"ops": prev_stats.get("ops"), "two_qubit": prev_stats.get("two_qubit"), "depth": prev_stats.get("depth"), "swaps": prev_stats.get("swaps")}
        if idx == 1:
            stage["in"] = {"label": "logical qubits", "text": f"{s_stats['active_qubits']} qubit(s) in use by the program"}
            stage["out"] = {"label": "placement", "text": _layout_text(lay, int(lay["input_qubits"]) if lay else s_stats["active_qubits"])}
            if any(r["pass"] == "SabreLayout" and (r.get("added") or {}).get("swap") for r in recs):
                n = sum((r.get("added") or {}).get("swap", 0) for r in recs if r["pass"] == "SabreLayout")
                notes.append(f"SabreLayout chooses the layout and routes together: it inserted {n} SWAP(s), counted in the SWAP analysis; there is no separate routing pass")
        elif idx == 5:
            notes.append("no scheduling pass ran in this compile" if not recs else "scheduling passes ran in the compiler")
            sched = schedule
            if sched:
                tot = sched.get("total")
                stage["out"] = {"label": f"ASAP schedule computed from the target's durations ({sched.get('unit')})", "text": _clip(_schedule_text(sched))}
                stage["in"] = {"label": "compiled circuit", "text": f"{c_stats['gates']} gates, depth {c_stats['depth']}"}
                notes.append(f"schedule length {tot:.6g} {sched.get('unit')}" + (f"; {sched['note']}" if sched.get("note") else ""))
                stage["present"] = True
                stage["origin"] = "compiler pass records, plus the SDK's ASAP schedule from target durations (computed here, not by the compiler)" if not recs else stage["origin"]
        else:
            stage["in"] = {"label": "circuit before this stage", "text": _clip(t_in), "stats": before}
            stage["out"] = {"label": "circuit after this stage", "text": _clip(t_out), "stats": now}
            if recs and t_in == t_out:
                notes.append("no pass in this stage changed the gate counts, so the compiler recorded no new circuit text; qubit indices or gate order may still have changed")
            if not recs:
                notes.append("not present in this compile")
            if recs and recs[0].get("stage") == "tket":
                notes.append("pytket applies its passes as one optimisation sequence; they are shown here")
        if idx not in (1, 5):
            stage["diff"] = unified(t_in, t_out, f"before {title}", f"after {title}") if recs else ""
        stage["stats_in"], stage["stats_out"] = before, now
        stage["notes"] = notes
        out.append(stage)
        if recs:
            prev_stats = {**prev_stats, **now}
            prev_text = t_out

    out.append({"id": "executable", "title": "Target executable", "present": True, "origin": "compiled circuit for the target", "ms": None, "passes": [],
                "in": {"label": "circuit before code generation", "text": _clip(prev_text)}, "out": {"label": "compiled circuit (OpenQASM 3)", "text": _clip(comp_text), "stats": c_stats},
                "diff": unified(src_text, comp_text, "source", "target executable"),
                "notes": [f"{c_stats['gates']} gates, {c_stats['two_qubit']} two-qubit, depth {c_stats['depth']}, {c_stats['swaps']} SWAP(s) remaining"]
                + ([f"compile check against the source: {'same operation' if check.get('passed') else 'NOT the same operation'} ({check.get('method')})"] if check else [])})
    return {"stages": out, "source": s_stats, "compiled": c_stats, "total_ms": round(sum(r["ms"] for r in records), 3), "records": len(records)}


def _schedule_text(sched: dict[str, Any]) -> str:
    unit = sched.get("unit")
    rows = [f"{it['start']:.6g}–{it['end']:.6g} {unit}  {it['name']} " + ",".join(f"q{q}" for q in it["qubits"]) for it in sched.get("items", [])[:200]]
    if len(sched.get("items", [])) > 200:
        rows.append(f"… ({len(sched['items']) - 200} more)")
    return "\n".join(rows)


def history(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The transformation history: every pass that added or removed instructions, with what and where the compile stood after it."""
    phases = phase_of_record(records)
    return [{**_pass_row(r, ph)} for r, ph in zip(records, phases, strict=True) if r.get("added") or r.get("removed")]


def gate_timeline(records: list[dict[str, Any]], source_counts: dict[str, int]) -> dict[str, Any]:
    """Counts of every gate name at the start and after each pass that changed any count."""
    cols = [{"label": "source", "counts": dict(source_counts)}]
    for r in records:
        if r.get("added") or r.get("removed"):
            cols.append({"label": f"{r['index']} {r['pass']}", "counts": dict(r.get("gate_counts") or {})})
    names = sorted({k for c in cols for k in c["counts"]})
    return {"columns": [c["label"] for c in cols], "rows": [[n] + [c["counts"].get(n, 0) for c in cols] for n in names]}


def phase_times(records: list[dict[str, Any]]) -> list[tuple[str, float]]:
    phases = phase_of_record(records)
    acc: dict[str, float] = {}
    for r, ph in zip(records, phases, strict=True):
        acc[ph] = acc.get(ph, 0.0) + r["ms"]
    return [(p, round(acc[p], 3)) for p in PHASES if p in acc]


# -- dependency analysis ------------------------------------------------------------------------------------------


def dependency(circuit: Any) -> dict[str, Any]:
    """The dependency structure of a circuit: DAG size, layers and their width, the critical path, how independent the
    qubits are (connected components of the interaction graph) and which pairs interact."""
    from qiskit.converters import circuit_to_dag

    from . import circuit as C

    qc = _load(circuit)
    dag = circuit_to_dag(qc)
    layers = [len([n for n in layer["graph"].op_nodes() if n.op.name not in NOT_GATES]) for layer in dag.layers()]
    layers = [w for w in layers if w]
    ops = [o for o in ops_of(qc) if o["name"] not in ("measure", "reset")]
    pairs: dict[tuple[int, ...], int] = defaultdict(int)
    for o in ops:
        if len(o["q"]) >= 2:
            pairs[tuple(sorted(o["q"]))] += 1
    parent = list(range(qc.num_qubits))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    used = sorted({q for o in ops_of(qc) for q in o["q"]})
    for pr in pairs:
        for q in pr[1:]:
            parent[find(q)] = find(pr[0])
    groups: dict[int, list[int]] = defaultdict(list)
    for q in used:
        groups[find(q)].append(q)
    all_ops = ops_of(qc)
    cp = C.critical_path(qc)
    data_names = [qc.data[i].operation.name for i in cp]
    per_qubit = defaultdict(int)
    for o in all_ops:
        for q in o["q"]:
            per_qubit[q] += 1
    depth = max(1, len(layers))
    return {
        "operations": len(all_ops),
        "dag_edges": int(dag._multi_graph.num_edges()) if hasattr(dag, "_multi_graph") else None,  # noqa: SLF001
        "layers": len(layers),
        "layer_widths": layers,
        "max_parallelism": max(layers, default=0),
        "mean_parallelism": round(len(all_ops) / depth, 3),
        "critical_path_length": len(cp),
        "critical_path": [{"index": i, "name": nm} for i, nm in zip(cp, data_names, strict=True)],
        "interactions": sorted(([list(k), v] for k, v in pairs.items()), key=lambda kv: -kv[1]),
        "independent_groups": sorted(groups.values()),
        "per_qubit_operations": {int(q): n for q, n in sorted(per_qubit.items())},
    }


# -- provenance (source to target) --------------------------------------------------------------------------------


def _align(src: list[dict[str, Any]], dst: list[dict[str, Any]], *, expected: dict[int, tuple[int, int]] | None = None, p2v: dict[int, int] | None = None) -> dict[str, Any]:
    """Attribute each ``dst`` instruction to a ``src`` instruction (index in the lists), keeping dependency order.

    Per qubit, source instructions form a queue. A destination instruction goes to the earliest source instruction on
    the same qubit set (or, failing that, one whose qubits include its own); source instructions skipped on the way are
    eliminated or merged. ``p2v`` maps destination (physical) qubits to source (logical) ones and is updated by SWAPs the
    destination has that the source does not (routing). ``expected[i]`` is how many instructions (and two-qubit ones)
    source instruction ``i`` should become, which closes it once reached.
    """
    queues: dict[int, deque[int]] = defaultdict(deque)
    for i, s in enumerate(src):
        for q in s["q"]:
            queues[q].append(i)
    got: dict[int, list[int]] = defaultdict(list)
    closed: set[int] = set()
    unattributed: list[int] = []
    swaps: list[dict[str, Any]] = []
    pending: list[int] = []
    swaps_of: dict[int, list[int]] = defaultdict(list)
    skipped: set[int] = set()
    p2v = dict(p2v) if p2v is not None else None

    def drop(i: int) -> None:
        for q in src[i]["q"]:
            try:
                queues[q].remove(i)
            except ValueError:
                pass

    def close_if_done(i: int, d: dict[str, Any]) -> None:
        s = src[i]
        if expected is None:
            done = d["name"] == s["name"] and set(d["vq"]) == set(s["q"])
        else:
            tot, two = expected.get(i, (1, 1 if len(s["q"]) > 1 else 0))
            done = len(got[i]) >= tot and sum(1 for k in got[i] if len(dst[k]["q"]) > 1) >= two
        if done:
            closed.add(i)
            drop(i)

    for k, d in enumerate(dst):
        vq = tuple(p2v.get(p, -1) for p in d["q"]) if p2v is not None else d["q"]
        d["vq"] = vq
        if p2v is not None and d["name"] == "swap" and len(d["q"]) == 2:
            a, b = vq
            head_a = queues[a][0] if a >= 0 and queues[a] else None
            head_b = queues[b][0] if b >= 0 and queues[b] else None
            if head_a is not None and head_a == head_b and src[head_a]["name"] == "swap" and head_a not in closed:
                got[head_a].append(k)
                closed.add(head_a)
                drop(head_a)
                continue
            swaps.append({"dst": k, "physical": list(d["q"]), "logical": [a, b]})
            pending.append(len(swaps) - 1)
            pa, pb = d["q"]
            va, vb = p2v.get(pa, -1), p2v.get(pb, -1)
            p2v[pa], p2v[pb] = vb, va
            continue
        if any(v < 0 for v in vq):
            unattributed.append(k)
            continue
        target = None
        if len(vq) >= 2:
            for cand in queues[vq[0]]:
                if set(src[cand]["q"]) == set(vq):
                    target = cand
                    break
            if target is None:
                for cand in queues[vq[0]]:
                    if set(vq) <= set(src[cand]["q"]):
                        target = cand
                        break
            if target is not None:
                for q in src[target]["q"]:
                    while queues[q] and queues[q][0] != target:
                        j = queues[q][0]
                        skipped.add(j)
                        drop(j)
        elif queues[vq[0]]:
            target = queues[vq[0]][0]
            if d["name"] in ("measure", "reset"):  # never translated: match the same instruction, skipping single-qubit ones before it
                for cand in queues[vq[0]]:
                    if len(src[cand]["q"]) != 1:
                        break
                    if src[cand]["name"] == d["name"]:
                        target = cand
                        break
                while queues[vq[0]] and queues[vq[0]][0] != target:
                    j = queues[vq[0]][0]
                    skipped.add(j)
                    drop(j)
        if target is None:
            unattributed.append(k)
            continue
        got[target].append(k)
        for pi in list(pending):
            if set(swaps[pi]["logical"]) & set(src[target]["q"]):
                swaps_of[target].append(pi)
                swaps[pi]["before_src"] = target
                pending.remove(pi)
        close_if_done(target, d)
    eliminated = [i for i in range(len(src)) if not got[i]]
    return {"got": got, "unattributed": unattributed, "swaps": swaps, "swaps_of": swaps_of, "eliminated": eliminated}


def _expected_translation(op: Any, nq: int, basis: list[str] | None, cache: dict[Any, Any]) -> tuple[int, int] | None:
    """(instructions, two-qubit instructions) one instruction becomes when translated alone to ``basis`` (measured)."""
    from qiskit import QuantumCircuit, transpile

    if not basis:
        return None
    name = op.name
    if name in ("measure", "reset"):
        return (1, 0)
    key = (name, tuple(str(p) for p in op.params), nq)
    if key in cache:
        return cache[key]
    try:
        tmp = QuantumCircuit(nq)
        tmp.append(op, list(range(nq)))
        t = transpile(tmp, basis_gates=list(basis) + ["delay"], optimization_level=0)
        ops = [i for i in t.data if i.operation.name not in NOT_GATES]
        res = (len(ops), sum(1 for i in ops if len(i.qubits) > 1))
    except Exception:  # noqa: BLE001 - not every operation can be translated alone
        res = None
    cache[key] = res
    return res


def provenance(source: Any, compiled: Any, records: list[dict[str, Any]], *, basis: list[str] | None = None, spans: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Source-to-target instruction mapping, reconstructed (Qiskit keeps no instruction identity).

    Two alignments, both by dependency order and qubit sets: source → the circuit just before translation (the last
    snapshot of the compile before the translation phase, with SWAPs the router added) and that circuit → the compiled
    circuit. Instructions the alignment cannot place are counted, never hidden.
    """
    from qiskit import qasm3

    src_qc, comp_qc = _load(source), _load(compiled)
    src = ops_of(src_qc)
    lay = layout_of(comp_qc)
    n_in = src_qc.num_qubits
    initial = list(lay["initial"]) if lay else list(range(max(n_in, comp_qc.num_qubits)))
    phases = assign_phases(records)

    def last_snapshot_before(index: int) -> dict[str, Any] | None:
        found = None
        for r in records:
            if r["index"] >= index:
                break
            if r.get("snapshot"):
                found = r
        return found

    layout_at = next((r["index"] for r, ph in zip(records, phases, strict=True) if ph >= 1), len(records))
    cut = next((r["index"] for r, ph in zip(records, phases, strict=True) if ph >= 3), len(records))
    physical_from = next((r["index"] for r in records if r["pass"] in ("SabreLayout", "ApplyLayout") or r["pass"] in SWAP_MAPPERS), None)
    cache: dict[Any, Any] = {}

    def expectations(qc: Any, ops: list[dict[str, Any]]) -> dict[int, tuple[int, int]]:
        data = [i for i in qc.data if i.operation.name not in NOT_GATES]
        exp = {}
        for k, o in enumerate(ops):
            e = _expected_translation(data[k].operation, len(o["q"]), basis, cache) if k < len(data) else None
            if e:
                exp[k] = e
        return exp

    # circuit after high-level optimisation, still on logical qubits
    s1 = last_snapshot_before(layout_at)
    mid_qc = qasm3.loads(s1["snapshot"]) if s1 else src_qc
    mid = ops_of(mid_qc)
    leg0 = _align(src, mid, expected=expectations(src_qc, src) or None) if s1 else {"got": {i: [i] for i in range(len(src))}, "unattributed": [], "swaps": [], "swaps_of": {}, "eliminated": []}
    # circuit just before translation, on physical qubits
    s2 = last_snapshot_before(cut)
    pre_note = "the source circuit placed on the physical qubits (no pass before translation changed gate counts after layout)"
    if s2 is None or (s1 is not None and s2["index"] == s1["index"]):
        pre_qc, is_physical = mid_qc, False
    else:
        pre_qc = qasm3.loads(s2["snapshot"])
        is_physical = physical_from is not None and s2["index"] >= physical_from
        pre_note = f"the circuit after pass {s2['index']} {s2['pass']}"
    pre = ops_of(pre_qc)
    if not is_physical:
        pre = [{**o, "q": tuple(initial[q] if q < len(initial) else q for q in o["q"])} for o in pre]
    p2v = {p: v for v, p in enumerate(initial) if v < n_in}
    leg1 = _align(mid, pre, p2v=p2v)
    exp2 = expectations(pre_qc, pre)
    comp = ops_of(comp_qc)
    leg2 = _align(pre, comp, expected=exp2 or None)
    node_of: dict[int, str] = {}
    if spans and sum(s["end"] - s["first"] for s in spans) == len(src):
        for s in spans:
            for k in range(s["first"], s["end"]):
                node_of[k] = s["node"]
    rows = []
    for i, s in enumerate(src):
        mid_idx = leg0["got"].get(i, [])
        pre_idx = [p for m in mid_idx for p in leg1["got"].get(m, [])]
        comp_idx = sorted({c for p in pre_idx for c in leg2["got"].get(p, [])})
        sw = [leg1["swaps"][j] for m in mid_idx for j in leg1["swaps_of"].get(m, [])]
        if not comp_idx:
            status = "eliminated or merged (no compiled instruction attributed)"
        elif len(comp_idx) == 1 and comp[comp_idx[0]]["name"] == s["name"] and len(pre_idx) == 1:
            status = "kept"
        else:
            status = "translated"
        rows.append({"index": i, "op": op_text(s), "node": node_of.get(i), "logical": list(s["q"]), "physical": [initial[q] if q < len(initial) else None for q in s["q"]], "routing_swaps_before": len(sw),
                     "compiled": [op_text(comp[c]) for c in comp_idx[:8]] + ([f"… +{len(comp_idx) - 8}"] if len(comp_idx) > 8 else []), "compiled_count": len(comp_idx), "status": status})
    swap_rows = []
    mid_to_src = {m: i for i, ms in leg0["got"].items() for m in ms}
    for sw in leg1["swaps"]:
        k = sw["dst"]
        comp_idx = sorted(leg2["got"].get(k, []))
        before = mid_to_src.get(sw.get("before_src")) if sw.get("before_src") is not None else None
        swap_rows.append({"physical": sw["physical"], "logical": sw["logical"], "before_source_op": before, "before": op_text(src[before]) if before is not None else None, "compiled_count": len(comp_idx), "compiled": [op_text(comp[c]) for c in comp_idx]})
    attributed_comp = sum(len(v) for v in leg2["got"].values())
    n = max(1, len(src))
    return {
        "source_ops": len(src), "compiled_ops": len(comp), "rows": rows, "routing_swaps": swap_rows,
        "kept": sum(1 for r in rows if r["status"] == "kept"), "translated": sum(1 for r in rows if r["status"] == "translated"),
        "eliminated": sum(1 for r in rows if r["status"].startswith("eliminated")), "unattributed_before_translation": len(leg1["unattributed"]) + len(leg0["unattributed"]),
        "unattributed_compiled": len(leg2["unattributed"]), "compiled_attributed": attributed_comp,
        "attributed_fraction": round(1 - len(leg2["unattributed"]) / max(1, len(comp)), 4),
        "pre_translation": pre_note, "legs": {"high_level": s1 is not None, "routing": True}, "physical_pre": is_physical, "layout": lay,
        "node_of_ops": bool(node_of),
        "basis_known": bool(basis),
        "note": ("reconstructed by dependency-ordered alignment (Qiskit keeps no instruction identity); "
                 f"{len(leg2['unattributed'])} of {len(comp)} compiled instruction(s) could not be attributed, {len(leg1['unattributed'])} of {len(pre)} before translation, {len(leg0['unattributed'])} of {len(mid)} after high-level optimisation; check the totals before relying on a row"),
        "_n": n,
    }


def swap_analysis(records: list[dict[str, Any]], source: Any, compiled: Any, prov: dict[str, Any] | None = None, swap_cost: tuple[int, int] | None = None) -> dict[str, Any]:
    """SWAP insertion: which pass added how many, per physical pair when the alignment found them, and the two-qubit gate overhead."""
    s, c = stats(source), stats(compiled)
    per_pass = [{"index": r["index"], "pass": r["pass"], "added": (r.get("added") or {}).get("swap", 0), "removed": (r.get("removed") or {}).get("swap", 0)} for r in records if (r.get("added") or {}).get("swap") or (r.get("removed") or {}).get("swap")]
    inserted = sum(p["added"] for p in per_pass)
    pair_counts: dict[str, int] = defaultdict(int)
    for sw in (prov or {}).get("routing_swaps", []):
        pair_counts["–".join(str(x) for x in sorted(sw["physical"]))] += 1
    return {"source_swaps": s["swaps"], "swaps_inserted_by_passes": inserted, "per_pass": per_pass, "per_pair": sorted(pair_counts.items(), key=lambda kv: -kv[1]),
            "two_qubit_source": s["two_qubit"], "two_qubit_compiled": c["two_qubit"], "two_qubit_overhead": c["two_qubit"] - s["two_qubit"], "swap_translation": swap_cost,
            "overhead_ratio": round(c["two_qubit"] / s["two_qubit"], 3) if s["two_qubit"] else None}


# -- measurement --------------------------------------------------------------------------------------------------


def rss_bytes() -> int | None:
    """Resident set size of this process now, or None where it cannot be read."""
    try:
        import psutil

        return int(psutil.Process().memory_info().rss)
    except Exception:  # noqa: BLE001
        pass
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def measure_compile(sdk: Any, source: Any, target: str, *, level: int = 1, compiler: str = "qiskit", options: dict[str, Any] | None = None, repeats: int = 3, seed: int = 1234) -> dict[str, Any]:
    """Compile ``repeats`` times afresh (no cache) and report wall time (min, median, max), Studio's own time, the peak of
    Python allocations (tracemalloc, one extra run) and the process size before and after. Measured on this machine."""
    walls, own = [], []
    out = None
    for _ in range(max(1, repeats)):
        t0 = time.perf_counter()
        out = sdk.compiler.compile(source, target, optimization_level=level, compiler=compiler, options=options, seed=seed, on_pass=lambda rec: None)
        walls.append((time.perf_counter() - t0) * 1000)
        own.append(float(out["compile_ms"]))
    rss0 = rss_bytes()
    tracemalloc.start()
    sdk.compiler.compile(source, target, optimization_level=level, compiler=compiler, options=options, seed=seed, on_pass=lambda rec: None)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss1 = rss_bytes()
    return {"result": out, "wall_ms": {"min": round(min(walls), 3), "median": round(statistics.median(walls), 3), "max": round(max(walls), 3), "runs": len(walls)}, "studio_ms_median": round(statistics.median(own), 3),
            "peak_python_bytes": peak, "retained_python_bytes": cur, "rss_before": rss0, "rss_after": rss1}


def routing_methods() -> list[str]:
    """Routing methods the installed Qiskit offers (its stage plugins), without ``none``."""
    try:
        from qiskit.transpiler.preset_passmanagers.plugin import list_stage_plugins

        return [m for m in list_stage_plugins("routing") if m not in ("none",)]
    except Exception:  # noqa: BLE001
        return ["basic", "lookahead", "sabre"]


def layout_methods() -> list[str]:
    try:
        from qiskit.transpiler.preset_passmanagers.plugin import list_stage_plugins

        return [m for m in list_stage_plugins("layout")]
    except Exception:  # noqa: BLE001
        return ["default", "dense", "sabre", "trivial"]


def has_tket() -> bool:
    try:
        import pytket  # noqa: F401
        import pytket.extensions.qiskit  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def compare_strategies(sdk: Any, source: Any, target: str, *, level: int = 1, seed: int = 1234, axis: str = "routing", repeats: int = 2, include_tket: bool = True, verify_max_qubits: int = 12) -> list[dict[str, Any]]:
    """Compile with every routing method (or layout method) of the installed Qiskit, and pytket when installed. One row each,
    from a real compile: gates, two-qubit, depth, SWAPs, time, peak memory, and whether it computes the same operation."""
    rows: list[dict[str, Any]] = []
    key = "routing_method" if axis == "routing" else "layout_method"
    names = routing_methods() if axis == "routing" else layout_methods()
    configs: list[tuple[str, str, dict[str, Any] | None]] = [(m, "qiskit", {key: m}) for m in names]
    if include_tket and has_tket():
        configs.append(("pytket (its own placement and routing)", "pytket", None))
    for label, compiler, opts in configs:
        row: dict[str, Any] = {"method": label, "compiler": compiler, "axis": axis}
        try:
            m = measure_compile(sdk, source, target, level=level, compiler=compiler, options=opts, repeats=repeats, seed=seed)
            res = m["result"]
            mt = res["metrics"]
            row.update(gates=mt["gates"], two_qubit=mt["two_qubit_gates"], depth=mt["depth"], swaps=mt.get("swaps"), wall_ms=m["wall_ms"]["median"], peak_python_bytes=m["peak_python_bytes"])
            try:
                chk = sdk.verify.compiled_matches(source, res["circuit"])
                row["same_operation"] = chk.get("passed")
                row["check"] = chk.get("method")
            except Exception as exc:  # noqa: BLE001
                row["same_operation"], row["check"] = None, f"not checked: {str(exc)[:100]}"
        except Exception as exc:  # noqa: BLE001 - a method that does not compile is a result too
            row["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        rows.append(row)
    return rows


def best_row(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    ok = [r for r in rows if "error" not in r and r.get("same_operation") is not False]
    return min(ok, key=lambda r: (r["two_qubit"], r["depth"], r["gates"])) if ok else None


# -- custom passes and algorithms ---------------------------------------------------------------------------------

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MAX_CODE = 20_000
MAX_PASSES = 50
RUN_TIMEOUT_S = 30.0

TEMPLATE = '''# A pass: a function run(circuit) that takes a Qiskit QuantumCircuit and returns one.
# Available names: QuantumCircuit, math, np (NumPy), circuit_to_dag, dag_to_circuit.
def run(circuit):
    out = circuit.copy()
    # cancel adjacent identical self-inverse gates on the same qubits
    keep = []
    for inst in out.data:
        if keep and inst.operation.name in ("h", "x", "y", "z", "cx", "cz") and keep[-1].operation.name == inst.operation.name and keep[-1].qubits == inst.qubits:
            keep.pop()
        else:
            keep.append(inst)
    out.data = keep
    return out
'''


def _namespace() -> dict[str, Any]:
    import numpy as np
    from qiskit import QuantumCircuit
    from qiskit.converters import circuit_to_dag, dag_to_circuit

    return {"QuantumCircuit": QuantumCircuit, "math": math, "np": np, "circuit_to_dag": circuit_to_dag, "dag_to_circuit": dag_to_circuit, "__name__": "observatory_pass"}


def load_function(code: str, name: str = "pass") -> Any:
    """Compile user code and return its ``run`` function. The code runs in this process with full Python; it is a
    developer tool for the person's own code, not a sandbox for untrusted code (the extension host is the sandbox)."""
    if len(code) > MAX_CODE:
        raise ValueError(f"the pass is {len(code)} characters; the limit is {MAX_CODE}")
    ns = _namespace()
    try:
        exec(compile(code, f"<pass {name}>", "exec"), ns)  # noqa: S102 - the point of the feature: run the person's own pass
    except SyntaxError as exc:
        raise ValueError(f"line {exc.lineno}: {exc.msg}") from exc
    fn = ns.get("run")
    if not callable(fn):
        raise ValueError("define a function `run(circuit)` that returns a QuantumCircuit")
    return fn


def run_function(fn: Any, circuit: Any, timeout: float = RUN_TIMEOUT_S) -> tuple[Any, float]:
    """Run ``fn(circuit.copy())`` in this process; returns ``(circuit, ms)``. A function that does not finish within
    ``timeout`` seconds is reported (its thread cannot be stopped and is abandoned)."""
    from qiskit import QuantumCircuit

    qc = _load(circuit)
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["value"] = fn(qc.copy())
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    t0 = time.perf_counter()
    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(timeout)
    ms = (time.perf_counter() - t0) * 1000
    if th.is_alive():
        raise TimeoutError(f"the pass did not finish within {timeout:g} s")
    if "error" in box:
        e = box["error"]
        raise RuntimeError(f"{type(e).__name__}: {e}") from e
    out = box.get("value")
    if not isinstance(out, QuantumCircuit):
        raise TypeError(f"run(circuit) returned {type(out).__name__}, not a QuantumCircuit")
    if out.num_qubits != qc.num_qubits:
        raise ValueError(f"the pass changed the qubit count from {qc.num_qubits} to {out.num_qubits}")
    if getattr(qc, "_layout", None) is not None and getattr(out, "_layout", None) is None:
        out._layout = qc._layout  # noqa: SLF001 - keep the compile's placement so the check can account for it
    return out, ms


def _builtin_cancel_inverses(circuit: Any) -> Any:
    """Remove adjacent pairs of a self-inverse gate on the same qubits (no other instruction between them on those qubits)."""
    from qiskit.converters import circuit_to_dag, dag_to_circuit

    self_inverse = {"h", "x", "y", "z", "cx", "cz", "swap", "ccx"}
    dag = circuit_to_dag(circuit)
    changed = True
    while changed:
        changed = False
        for node in list(dag.topological_op_nodes()):
            if node.op.name not in self_inverse or node.cargs:
                continue
            succ = list(dag.op_successors(node))
            if len(succ) == 1 and succ[0].op.name == node.op.name and succ[0].qargs == node.qargs and not succ[0].cargs:
                dag.remove_op_node(succ[0])
                dag.remove_op_node(node)
                changed = True
                break
    return dag_to_circuit(dag)


def _builtin_merge_rotations(circuit: Any) -> Any:
    """Merge adjacent rotations of the same axis on one qubit into one, dropping it when the angle is a multiple of 4π (rx, ry, rz) or 2π (p)."""
    from qiskit.converters import circuit_to_dag, dag_to_circuit

    period = {"rz": 4 * math.pi, "rx": 4 * math.pi, "ry": 4 * math.pi, "p": 2 * math.pi}
    dag = circuit_to_dag(circuit)
    changed = True
    while changed:
        changed = False
        for node in list(dag.topological_op_nodes()):
            if node.op.name not in period or len(node.op.params) != 1:
                continue
            try:
                a = float(node.op.params[0])
            except (TypeError, ValueError):
                continue
            succ = list(dag.op_successors(node))
            if len(succ) == 1 and succ[0].op.name == node.op.name and succ[0].qargs == node.qargs:
                try:
                    b = float(succ[0].op.params[0])
                except (TypeError, ValueError):
                    continue
                total = (a + b) % period[node.op.name]
                dag.remove_op_node(succ[0])
                if min(total, period[node.op.name] - total) < 1e-12:
                    dag.remove_op_node(node)
                else:
                    dag.substitute_node(node, type(node.op)(total))
                changed = True
                break
    return dag_to_circuit(dag)


#: Optimisation algorithms shipped with the extension, written against the same interface as a user's pass.
BUILTIN = {
    "cancel-adjacent-inverses": (_builtin_cancel_inverses, "Remove adjacent pairs of a self-inverse gate (h, x, y, z, cx, cz, swap, ccx) on the same qubits."),
    "merge-rotations": (_builtin_merge_rotations, "Merge adjacent rx, ry, rz or p rotations on one qubit into one; drop it when the angle is a multiple of the period."),
}


def test_circuits() -> list[Any]:
    """Small circuits a pass is checked on before it is registered (with adjacent inverse pairs and rotations to optimise)."""
    from qiskit import QuantumCircuit

    a = QuantumCircuit(2)
    a.h(0)
    a.cx(0, 1)
    a.cx(0, 1)
    a.rz(0.3, 1)
    a.rz(0.4, 1)
    b = QuantumCircuit(3)
    b.h(0)
    b.cx(0, 1)
    b.cx(1, 2)
    b.t(2)
    b.cx(1, 2)
    b.x(0)
    b.x(0)
    b.ry(0.7, 1)
    c = QuantumCircuit(1)
    c.h(0)
    c.s(0)
    c.h(0)
    return [a, b, c]


def check_pass(sdk: Any, fn: Any) -> list[dict[str, Any]]:
    """Run ``fn`` on the test circuits; each result is checked with the SDK's exact equivalence."""
    rows = []
    for qc in test_circuits():
        out, ms = run_function(fn, qc)
        eq = sdk.verify.equivalent(qc, out)
        rows.append({"qubits": qc.num_qubits, "gates_before": len(qc.data), "gates_after": len(out.data), "equivalent": bool(eq["equivalent"]), "ms": round(ms, 3)})
    return rows


class Registry:
    """The person's registered passes, kept in the extension's data folder (``passes.json``)."""

    def __init__(self, folder: Path) -> None:
        self.file = Path(folder) / "passes.json"

    def all(self) -> list[dict[str, Any]]:
        try:
            doc = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [p for p in doc.get("passes", []) if isinstance(p, dict) and "name" in p and "code" in p]

    def get(self, name: str) -> dict[str, Any] | None:
        return next((p for p in self.all() if p["name"] == name), None)

    def _write(self, items: list[dict[str, Any]]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "passes": items}, indent=2), encoding="utf-8")
        tmp.replace(self.file)

    def register(self, sdk: Any, name: str, code: str, description: str = "") -> dict[str, Any]:
        """Validate and store a pass. It must load, run on the test circuits and keep each equivalent; otherwise nothing is stored."""
        name = (name or "").strip().lower()
        if not NAME_RE.match(name):
            raise ValueError("the name is 1–40 characters: lowercase letters, digits, - and _, starting with a letter or digit")
        if name in BUILTIN:
            raise ValueError(f"{name!r} is the name of a bundled algorithm")
        fn = load_function(code, name)
        tests = check_pass(sdk, fn)
        bad = [t for t in tests if not t["equivalent"]]
        if bad:
            raise ValueError(f"the pass changed the operation of {len(bad)} of {len(tests)} test circuits, so it was not registered (an optimisation must keep the circuit's operation)")
        items = [p for p in self.all() if p["name"] != name]
        if len(items) >= MAX_PASSES:
            raise ValueError(f"{MAX_PASSES} passes are registered: remove one first")
        rec = {"name": name, "description": (description or "")[:300], "code": code, "registered": time.strftime("%Y-%m-%d %H:%M:%S"), "tests": tests}
        items.append(rec)
        self._write(items)
        return rec

    def remove(self, name: str) -> bool:
        items = self.all()
        keep = [p for p in items if p["name"] != name]
        if len(keep) == len(items):
            return False
        self._write(keep)
        return True


#: Qiskit transpiler passes the harness can apply by name after a compile.
QISKIT_PASSES = ["Optimize1qGatesDecomposition", "CommutativeCancellation", "InverseCancellation", "RemoveIdentityEquivalent", "ConsolidateBlocks"]


def qiskit_pass_function(name: str, basis: list[str] | None) -> Any:
    """A ``run(circuit)`` function for one of :data:`QISKIT_PASSES`."""
    from qiskit.circuit.library import CXGate, CZGate
    from qiskit.transpiler import PassManager
    from qiskit.transpiler import passes as qp

    if name == "Optimize1qGatesDecomposition":
        built = [qp.Optimize1qGatesDecomposition(basis=basis)]
    elif name == "InverseCancellation":
        built = [qp.InverseCancellation([CXGate(), CZGate()])]
    elif name == "ConsolidateBlocks":
        built = [qp.Collect2qBlocks(), qp.ConsolidateBlocks(basis_gates=basis), qp.UnitarySynthesis(basis_gates=basis)]
    else:
        built = [getattr(qp, name)()]
    return lambda qc: PassManager(built).run(qc)


def algorithm(registry: Registry, spec: str, basis: list[str] | None = None) -> tuple[str, Any, str]:
    """``(label, function, description)`` for ``spec``: a Qiskit pass of the harness, a bundled algorithm, or a registered
    pass (optionally prefixed ``custom:`` or ``algo:``)."""
    spec = spec.strip()
    if spec in QISKIT_PASSES:
        return spec, qiskit_pass_function(spec, basis), "Qiskit transpiler pass"
    key = spec.split(":", 1)[1] if spec.startswith(("custom:", "algo:")) else spec
    if key in BUILTIN:
        return key, BUILTIN[key][0], BUILTIN[key][1]
    rec = registry.get(key)
    if rec is None:
        raise ValueError(f"no registered pass {key!r}; Qiskit: {', '.join(QISKIT_PASSES)}; bundled: {', '.join(BUILTIN)}; registered: {', '.join(p['name'] for p in registry.all()) or 'none'}")
    return key, load_function(rec["code"], key), rec.get("description", "")


def apply_algorithms(sdk: Any, registry: Registry, names: list[str], circuit: Any, source: Any, basis: list[str] | None = None) -> dict[str, Any]:
    """Apply passes in order to ``circuit`` in this process; report counts after each and check the result against ``source``."""
    cur = _load(circuit)
    steps = []
    for spec in names:
        label, fn, _ = algorithm(registry, spec, basis)
        before = stats(cur)
        cur, ms = run_function(fn, cur)
        after = stats(cur)
        steps.append({"pass": label, "ms": round(ms, 3), "before": before, "after": after})
    in_basis = None
    if basis:
        extra = sorted({i.operation.name for i in cur.data} - set(basis) - NOT_GATES - {"measure", "reset"})
        in_basis = {"ok": not extra, "outside": extra}
    verdict: dict[str, Any] | None = None
    if source is not None:
        try:
            verdict = dict(sdk.verify.compiled_matches(source, cur))
        except Exception as exc:  # noqa: BLE001 - e.g. above the exact-check size
            verdict = {"passed": None, "method": f"not checked: {str(exc)[:120]}"}
    return {"circuit": cur, "steps": steps, "basis": in_basis, "check": verdict}


# -- recommendations ----------------------------------------------------------------------------------------------


def recommendations(sdk: Any, source: Any, compiled: Any, records: list[dict[str, Any]], *, target: str, level: int, compiler: str, basis: list[str] | None, schedule: dict[str, Any] | None,
                    registry: Registry | None = None, seed: int = 1234, max_ops: int = 3000) -> list[dict[str, Any]]:
    """Rules that fire on this compile's measurements. Where a rule suggests an action, the action is tried now and its measured
    result is part of the evidence. Each item: ``finding``, ``evidence`` (list of measured statements), ``action``, ``measured_gain``."""
    out: list[dict[str, Any]] = []
    s, c = stats(source, basis), stats(compiled)
    total_ms = sum(r["ms"] for r in records) or 0.0
    swaps_added = sum((r.get("added") or {}).get("swap", 0) for r in records)
    small = s["ops"] <= max_ops
    alts: list[dict[str, Any]] = []
    if small and compiler == "qiskit":
        for lv in range(4):
            if lv == level:
                continue
            try:
                r = sdk.compiler.compile(source, target, optimization_level=lv, compiler="qiskit", seed=seed, on_pass=lambda rec: None)
                m = r["metrics"]
                alts.append({"what": f"optimisation level {lv}", "two_qubit": m["two_qubit_gates"], "depth": m["depth"], "gates": m["gates"], "swaps": m.get("swaps"), "ms": r["compile_ms"], "options": {"level": lv}})
            except Exception:  # noqa: BLE001
                continue
        for meth in routing_methods():
            try:
                r = sdk.compiler.compile(source, target, optimization_level=level, compiler="qiskit", options={"routing_method": meth}, seed=seed, on_pass=lambda rec: None)
                m = r["metrics"]
                alts.append({"what": f"routing_method={meth} at level {level}", "two_qubit": m["two_qubit_gates"], "depth": m["depth"], "gates": m["gates"], "swaps": m.get("swaps"), "ms": r["compile_ms"], "options": {"routing": meth}})
            except Exception:  # noqa: BLE001
                continue
    ok_alts = alts

    def better(metric: str) -> dict[str, Any] | None:
        pool = [a for a in ok_alts if a[metric] is not None and a[metric] < c[metric if metric != "two_qubit" else "two_qubit"]]
        return min(pool, key=lambda a: (a[metric], a["depth"], a["gates"])) if pool else None

    if s["two_qubit"] and swaps_added and swaps_added / max(1, s["two_qubit"]) >= 0.25:
        ev = [f"the compile added {swaps_added} SWAP(s) to a program with {s['two_qubit']} two-qubit gate(s) ({swaps_added / s['two_qubit']:.2f} per gate)", f"two-qubit gates went {s['two_qubit']} → {c['two_qubit']}"]
        b = better("two_qubit")
        gain = None
        act = "choose a layout that puts interacting qubits next to each other, or a target with better connectivity for this circuit"
        if b:
            gain = {"two_qubit_before": c["two_qubit"], "two_qubit_after": b["two_qubit"], "config": b["what"]}
            ev.append(f"measured now: {b['what']} gives {b['two_qubit']} two-qubit gates, depth {b['depth']} (this compile: {c['two_qubit']}, depth {c['depth']})")
            act = f"use {b['what']}"
        out.append({"finding": "excessive SWAP insertion", "evidence": ev, "action": act, "measured_gain": gain})
    layouts = [r["pass"] for r in records if r["pass"] in LAYOUT]
    if layouts and layouts[-1] == "TrivialLayout" and swaps_added:
        out.append({"finding": "poor qubit mapping", "evidence": [f"TrivialLayout was the layout used and {swaps_added} SWAP(s) followed"], "action": "use a level of 1 or higher, which chooses the layout from the circuit's interactions", "measured_gain": None})
    b2 = better("depth")
    if s["depth"] and c["depth"] / max(1, s["depth"]) >= 2 and b2 and b2["depth"] < c["depth"]:
        out.append({"finding": "depth growth", "evidence": [f"depth went {s['depth']} → {c['depth']} ({c['depth'] / s['depth']:.1f}×)", f"measured now: {b2['what']} gives depth {b2['depth']}"], "action": f"use {b2['what']}",
                    "measured_gain": {"depth_before": c["depth"], "depth_after": b2["depth"], "config": b2["what"]}})
    if s["gates"] and c["gates"] / s["gates"] >= 3:
        ev = [f"{s['gates']} gates became {c['gates']} ({c['gates'] / s['gates']:.1f}×)"]
        if basis and s.get("gate_counts"):
            nn = sorted(k for k in s["gate_counts"] if k not in set(basis) | {"measure", "barrier", "reset", "delay"})
            if nn:
                ev.append("source gates outside the target's instruction set: " + ", ".join(nn))
        out.append({"finding": "decomposition overhead", "evidence": ev, "action": "write the circuit with the target's native instructions where the operation allows", "measured_gain": None})
    if total_ms >= 20:
        top = max(records, key=lambda r: r["ms"], default=None)
        if top and top["ms"] / total_ms >= 0.4:
            changed = bool(top.get("added") or top.get("removed"))
            out.append({"finding": "compile-time hotspot", "evidence": [f"{top['pass']} (record {top['index']}) took {top['ms']:.1f} ms of {total_ms:.1f} ms ({top['ms'] / total_ms * 100:.0f}%)", "it changed gate counts" if changed else "it did not change gate counts"],
                        "action": "a lower optimisation level skips some work" if not changed else "this pass earned its time; nothing to change", "measured_gain": None})
    if schedule and schedule.get("unit") == "seconds" and schedule.get("total"):
        idle = sum(q["idle"] for q in schedule["per_qubit"].values())
        busy = sum(q["busy"] for q in schedule["per_qubit"].values())
        if busy and idle / (idle + busy) >= 0.5:
            out.append({"finding": "inefficient scheduling (idle qubits)", "evidence": [f"qubits are idle {idle / (idle + busy) * 100:.0f}% of their active time ({idle:.3g} s of {idle + busy:.3g} s)"], "action": "reorder independent operations or use dynamical decoupling where the target supports it", "measured_gain": None})
    if registry is not None and small:
        names = list(BUILTIN) + [p["name"] for p in registry.all()]
        for nm in names:
            try:
                res = apply_algorithms(sdk, registry, [nm], compiled, source, basis)
            except Exception:  # noqa: BLE001
                continue
            a, b3 = res["steps"][0]["before"], res["steps"][0]["after"]
            if res["check"] and res["check"].get("passed") and b3["gates"] < a["gates"]:
                out.append({"finding": f"your pass {nm!r} removes instructions", "evidence": [f"applied after the compile: gates {a['gates']} → {b3['gates']}, two-qubit {a['two_qubit']} → {b3['two_qubit']}, depth {a['depth']} → {b3['depth']}", f"compile check: same operation ({res['check'].get('method')})"],
                            "action": f"apply {nm} after compiling", "measured_gain": {"gates_before": a["gates"], "gates_after": b3["gates"], "config": nm}})
    if not small:
        out.append({"finding": "alternatives not tried", "evidence": [f"the source has {s['ops']} operations; recommendations that need extra compiles are limited to {max_ops}"], "action": "run the Optimisation lab on a smaller case", "measured_gain": None})
    return out
