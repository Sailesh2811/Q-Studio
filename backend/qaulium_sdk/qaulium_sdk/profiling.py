"""Shared SDK functions for the profiler extension (extensions/profiler). Core quantum logic lives here, not in the extension.

What this module does, for a *compiled* circuit and the target's description (QTD):

* :func:`timeline`: an as-soon-as-possible schedule built from a dependency graph (qubit and classical-bit
  wires), with per-instruction start/end, slack, the critical path and every instruction's predecessors;
* :func:`idle_analysis`, :func:`parallelism`, :func:`measurement_profile`: idle intervals (and what each one
  waited for), concurrency over time, measurement and classical (feed-forward) intervals;
* :func:`hardware`, :func:`error_exposure`: physical-qubit utilisation, connectivity, calibration-dependent
  figures and an *estimate* of error exposure;
* :func:`bottlenecks`: rules with their evidence and thresholds; :func:`roofline`: the quantum resource
  roofline (model and assumptions are stated in :data:`ROOFLINE_MODEL`);
* :func:`analyse` (everything for one circuit), :func:`compare`, report builders and
  :func:`reproducibility`.

Nothing is fabricated: a figure that needs data the circuit or the target does not give is ``None`` with the
reason beside it, and every estimate is labelled as one. Durations come only from the target; without them the
schedule is in layers (one layer per instruction) and says so.
"""

from __future__ import annotations

import hashlib
import html as _html
import json
import math
import platform
import sys
import time
from typing import Any

from . import circuit as _c

SCHEMA = "qaulium-profile/v1"
NOT_AVAILABLE = None

#: Thresholds of the bottleneck rules and of the roofline's walls (stated in every report).
THRESHOLDS: dict[str, float] = {
    "swap_share": 0.3,  # routing SWAPs per two-qubit gate of the compiled circuit
    "twoq_growth": 2.0,  # compiled two-qubit gates / source two-qubit gates
    "depth_growth": 2.0,  # compiled depth / source depth
    "low_parallelism": 1.2,  # mean concurrently running instructions (work / critical path)
    "two_qubit_cp_share": 0.5,  # share of the critical path's time (layers) spent in two-qubit gates
    "idle_share": 0.5,  # idle / (busy + idle) of the qubits' active spans
    "alap_idle_gain": 0.25,  # share of idle time a latest-start schedule would remove
    "measure_share": 0.3,  # measurements / (gates + measurements)
    "error_exposure": 0.5,  # sum of rated gate errors
    "decomposition_growth": 3.0,  # compiled gates / source gates
    "layout_error_ratio": 1.5,  # mean error of executed 2q gates / device median 2q error
    "calibration_age_days": 30.0,
    "coherence_fraction": 0.1,  # roofline wall: critical path <= this x the shortest T2 of the qubits used
    "success_target": 0.5,  # roofline wall: estimated success probability must stay >= this
}

MAX_ITEMS = 4000  # instructions sent to a view; the statistics always use all of them
KIND_ORDER = ("1q", "2q", "3q+", "measure", "reset", "delay", "control-flow")


# -- dependency graph and schedule ------------------------------------------------------------------------------


def _cond_bits(qc: Any, op: Any) -> list[int]:
    cond = getattr(op, "condition", None)
    if not cond:
        return []
    try:
        from qiskit.circuit import ClassicalRegister, Clbit

        target = cond[0]
        if isinstance(target, Clbit):
            return [qc.find_bit(target).index]
        if isinstance(target, ClassicalRegister):
            return [qc.find_bit(b).index for b in target]
    except Exception:  # noqa: BLE001 - expression conditions carry no bit list here
        return []
    return []


def _kind(name: str, nq: int) -> str:
    if name == "measure":
        return "measure"
    if name == "reset":
        return "reset"
    if name == "delay":
        return "delay"
    if name in ("if_else", "for_loop", "while_loop", "switch_case"):
        return "control-flow"
    return "1q" if nq == 1 else "2q" if nq == 2 else "3q+"


def _delay_seconds(op: Any, dt: float | None) -> float | None:
    try:
        unit = getattr(op, "unit", "dt")
        d = float(op.duration)
        if unit == "dt":
            return d * dt if dt else None
        return d * {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12}[unit]
    except Exception:  # noqa: BLE001
        return None


def timeline(circuit: Any, qtd: dict[str, Any] | None = None) -> dict[str, Any]:
    """The dependency graph and as-soon-as-possible schedule of a circuit against a target's durations.

    Every non-barrier instruction is a node; it depends on the previous instruction on each qubit and classical
    bit it touches (a barrier only orders). Start = latest end of its predecessors; ``slack`` = how much later
    it could start without lengthening the schedule (a latest-start pass). ``critical`` is slack 0; the
    ``critical_path`` is one longest chain. Without target durations (or when most instructions lack one) the
    unit is *layers*: each instruction takes one step.
    """
    qc = _c.load(circuit)
    dur = _c.durations_from(qtd) if qtd else {}
    dt = (qtd or {}).get("dt_s")
    raw: list[dict[str, Any]] = []
    last: dict[str, int] = {}
    real: dict[int, set[int]] = {}
    for i, inst in enumerate(qc.data):
        op = inst.operation
        qs = [qc.find_bit(q).index for q in inst.qubits]
        cs = sorted({qc.find_bit(c).index for c in inst.clbits} | set(_cond_bits(qc, op)))
        wires = [f"q{q}" for q in qs] + [f"c{c}" for c in cs]
        preds: set[int] = set()
        for w in wires:
            j = last.get(w)
            if j is not None:
                preds |= real[j] if raw[j]["barrier"] else {j}
        raw.append({"id": i, "name": op.name, "qubits": qs, "clbits": cs, "barrier": op.name == "barrier", "op": op})
        real[i] = preds
        for w in wires:
            last[w] = i
    nodes = [n for n in raw if not n["barrier"]]
    # Durations: from the target; an instruction without one is counted 0 and flagged.
    timed = bool(dur)
    missing: dict[str, int] = {}
    for n in nodes:
        d = None
        if timed:
            d = dur.get((n["name"], tuple(n["qubits"])))
            if d is None and n["name"] == "delay":
                d = _delay_seconds(n["op"], dt)
        n["dur"], n["missing"] = d, timed and d is None
    if timed and nodes and sum(1 for n in nodes if n["missing"]) / len(nodes) > 0.5:
        timed = False  # most instructions have no duration: layers are the honest unit
        for n in nodes:
            n["dur"], n["missing"] = None, False
    for n in nodes:
        if timed:
            if n["missing"]:
                missing[n["name"]] = missing.get(n["name"], 0) + 1
            n["d"] = n["dur"] if n["dur"] is not None else 0.0
        else:
            n["d"] = 1.0
    by_id = {n["id"]: n for n in nodes}
    for n in nodes:
        n["preds"] = sorted(real[n["id"]])
        n["succs"] = []
    for n in nodes:
        for p in n["preds"]:
            by_id[p]["succs"].append(n["id"])
    for n in nodes:  # raw order is a topological order
        n["start"] = max((by_id[p]["start"] + by_id[p]["d"] for p in n["preds"]), default=0.0)
        n["end"] = n["start"] + n["d"]
    total = max((n["end"] for n in nodes), default=0.0)
    eps = max(total, 1e-30) * 1e-9
    for n in reversed(nodes):
        n["lft"] = min((by_id[s]["lft"] - by_id[s]["d"] for s in n["succs"]), default=total)
        n["lst"] = n["lft"] - n["d"]
        n["slack"] = max(0.0, n["lst"] - n["start"])
        n["critical"] = n["slack"] <= eps
    # One longest chain: walk back from a last-finishing critical node along a predecessor that ends when it starts.
    path: list[int] = []
    ends = [n for n in nodes if n["critical"] and abs(n["end"] - total) <= eps]
    if ends:
        cur: dict[str, Any] | None = ends[0]
        while cur is not None:
            path.append(cur["id"])
            nxt = [by_id[p] for p in cur["preds"] if abs(by_id[p]["end"] - cur["start"]) <= eps and by_id[p]["critical"]]
            cur = nxt[0] if nxt else None
        path.reverse()
    items = [{
        "id": n["id"], "name": n["name"], "qubits": n["qubits"], "clbits": n["clbits"], "kind": _kind(n["name"], len(n["qubits"])),
        "start": n["start"], "end": n["end"], "duration": n["dur"] if timed else None, "missing": bool(n["missing"]),
        "slack": n["slack"], "critical": n["critical"], "preds": n["preds"], "lst": n["lst"],
    } for n in nodes]
    active = sorted({q for n in nodes for q in n["qubits"]})
    return {
        "unit": "seconds" if timed else "layers", "timed": timed, "total": total, "eps": eps, "n": len(items), "items": items,
        "critical_path": path, "active": active, "num_qubits": qc.num_qubits, "num_clbits": qc.num_clbits, "durations_missing": missing,
        "note": None if timed and not missing else ("no target durations: one layer per instruction" if not timed else f"{sum(missing.values())} instruction(s) have no duration in the target and count as 0"),
    }


def _lanes(tl: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    lanes: dict[int, list[dict[str, Any]]] = {q: [] for q in tl["active"]}
    for it in tl["items"]:
        for q in it["qubits"]:
            lanes[q].append(it)
    for v in lanes.values():
        v.sort(key=lambda it: (it["start"], it["id"]))
    return lanes


def _props(qtd: dict[str, Any] | None) -> dict[int, dict[str, Any]]:
    return {p["index"]: p for p in (((qtd or {}).get("qubits") or {}).get("properties") or [])}


# -- idle time ----------------------------------------------------------------------------------------------------


def idle_analysis(tl: dict[str, Any], qtd: dict[str, Any] | None = None) -> dict[str, Any]:
    """Per qubit: busy time, idle time between its first and last instruction, the time before its first and after
    its last, each internal idle interval with the instruction it waited for, and what a latest-start (ALAP)
    schedule would do to the idle time (an opportunity, computed from the same dependency graph)."""
    eps, total = tl["eps"], tl["total"]
    by_id = {it["id"]: it for it in tl["items"]}
    props = _props(qtd)
    lanes = _lanes(tl)
    per_qubit: dict[str, Any] = {}
    intervals: list[dict[str, Any]] = []
    busy_all = idle_all = alap_idle_all = 0.0
    for q, its in lanes.items():
        busy = sum(it["end"] - it["start"] for it in its)
        first, last = its[0]["start"], its[-1]["end"]
        idle = 0.0
        for a, b in zip(its, its[1:], strict=False):
            gap = b["start"] - a["end"]
            if gap > eps:
                idle += gap
                waited = max((by_id[p] for p in b["preds"]), key=lambda x: x["end"], default=None)
                why = None
                if waited is not None and waited["end"] >= b["start"] - eps and q not in waited["qubits"]:
                    why = {"id": waited["id"], "name": waited["name"], "qubits": waited["qubits"]}
                intervals.append({"qubit": q, "start": a["end"], "end": b["start"], "duration": gap, "after": a["id"], "before": b["id"], "waiting_on": why})
        # ALAP: every instruction at its latest start; the order on a lane is unchanged.
        alap = sorted(its, key=lambda it: (it["lst"], it["id"]))
        alap_idle = sum(max(0.0, y["lst"] - (x["lst"] + (x["end"] - x["start"]))) for x, y in zip(alap, alap[1:], strict=False))
        t2 = props.get(q, {}).get("t2_s")
        per_qubit[str(q)] = {
            "busy": busy, "idle": idle, "first": first, "last": last, "lead": first, "tail": max(0.0, total - last), "ops": len(its),
            "utilisation": round(busy / (last - first), 4) if last > first else 1.0, "occupancy": round(busy / total, 4) if total else None,
            "idle_alap": alap_idle, "t2_s": t2, "idle_over_t2": (idle / t2) if (tl["timed"] and t2) else None,
        }
        busy_all += busy
        idle_all += idle
        alap_idle_all += alap_idle
    intervals.sort(key=lambda x: -x["duration"])
    cause: dict[str, int] = {}
    for iv in intervals:
        w = iv["waiting_on"]
        k = "waiting for an instruction on another qubit" if w else "not explained by a dependency"
        cause[k] = cause.get(k, 0) + 1
    return {
        "unit": tl["unit"], "per_qubit": per_qubit, "busy": busy_all, "idle": idle_all, "idle_share": (idle_all / (busy_all + idle_all)) if busy_all + idle_all else None,
        "intervals": intervals[:200], "n_intervals": len(intervals), "causes": cause,
        "alap": {"idle": alap_idle_all, "reduction": max(0.0, idle_all - alap_idle_all), "reduction_share": (max(0.0, idle_all - alap_idle_all) / idle_all) if idle_all > eps else None},
        "idle_over_t2": sum(v["idle_over_t2"] for v in per_qubit.values() if v["idle_over_t2"] is not None) if tl["timed"] and any(v["idle_over_t2"] is not None for v in per_qubit.values()) else None,
    }


# -- parallelism ----------------------------------------------------------------------------------------------------


def _sweep(items: list[dict[str, Any]]) -> list[list[float]]:
    ev: list[tuple[float, int]] = []
    for it in items:
        if it["end"] > it["start"]:
            ev += [(it["start"], 1), (it["end"], -1)]
    ev.sort()
    seg: list[list[float]] = []
    k, prev = 0, 0.0
    for t, d in ev:
        if t > prev and k >= 0:
            if seg and seg[-1][2] == k and seg[-1][1] == prev:
                seg[-1][1] = t
            else:
                seg.append([prev, t, k])
        k += d
        prev = t
    return seg


def parallelism(tl: dict[str, Any]) -> dict[str, Any]:
    items, total = tl["items"], tl["total"]
    seg = _sweep(items)
    work = sum(it["end"] - it["start"] for it in items)
    seg2 = _sweep([it for it in items if it["kind"] in ("2q", "3q+")])
    time_at: dict[int, float] = {}
    for a, b, k in seg:
        time_at[int(k)] = time_at.get(int(k), 0.0) + (b - a)
    occupancy = sum((it["end"] - it["start"]) * len(it["qubits"]) for it in items)
    layer: dict[int, int] = {}
    for it in items:  # items are in a topological order
        layer[it["id"]] = 1 + max((layer[p] for p in it["preds"]), default=0)
    widths: dict[int, int] = {}
    for v in layer.values():
        widths[v] = widths.get(v, 0) + 1
    parent: dict[int, int] = {q: q for q in tl["active"]}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for it in items:
        if len(it["qubits"]) > 1:
            roots = [find(q) for q in it["qubits"]]
            for r in roots[1:]:
                parent[r] = roots[0]
    comps = sorted({find(q) for q in tl["active"]})
    series = seg
    if len(seg) > 600 and total:  # resample to 400 bins by time-weighted mean
        nb = 400
        w = total / nb
        acc = [0.0] * nb
        for a, b, k in seg:
            i0, i1 = int(a / w), min(nb - 1, int(b / w))
            for i in range(i0, i1 + 1):
                lo, hi = max(a, i * w), min(b, (i + 1) * w)
                if hi > lo:
                    acc[i] += k * (hi - lo)
        series = [[i * w, (i + 1) * w, acc[i] / w] for i in range(nb)]
    n_act = len(tl["active"])
    return {
        "unit": tl["unit"], "work": work, "span": total, "mean_concurrent": (work / total) if total else None, "peak_concurrent": max((k for *_, k in seg), default=0),
        "two_qubit_mean_concurrent": (sum((b - a) * k for a, b, k in seg2) / total) if total else None, "two_qubit_peak_concurrent": int(max((k for *_, k in seg2), default=0)),
        "qubit_occupancy": (occupancy / (total * n_act)) if total and n_act else None, "time_at_concurrency": {str(k): v for k, v in sorted(time_at.items())},
        "series": series, "layers": [widths[k] for k in sorted(widths)], "independent_blocks": len(comps),
        "block_sizes": sorted((sum(1 for q in tl["active"] if find(q) == r) for r in comps), reverse=True),
        "note": "mean concurrent = total instruction time / critical-path time (the span law's parallelism); it cannot exceed the number of qubits in use",
    }


# -- measurement and classical intervals ------------------------------------------------------------------------


def measurement_profile(tl: dict[str, Any], qtd: dict[str, Any] | None = None) -> dict[str, Any]:
    items = tl["items"]
    by_id = {it["id"]: it for it in items}
    lanes = _lanes(tl)
    meas = [it for it in items if it["kind"] == "measure"]
    rows = []
    for m in meas:
        q = m["qubits"][0] if m["qubits"] else None
        later = [it for it in lanes.get(q, []) if it["start"] >= m["end"] - tl["eps"] and it["id"] != m["id"]] if q is not None else []
        rows.append({"id": m["id"], "qubit": q, "clbits": m["clbits"], "start": m["start"], "end": m["end"], "duration": m["end"] - m["start"], "mid_circuit": bool(later), "terminal": not later})
    ff: list[dict[str, Any]] = []
    for it in items:
        if it["kind"] == "measure" or not it["clbits"]:
            continue
        for p in it["preds"]:
            pr = by_id[p]
            if pr["kind"] == "measure" and set(pr["clbits"]) & set(it["clbits"]):
                ff.append({"measure": p, "consumer": it["id"], "consumer_name": it["name"], "from": pr["end"], "to": it["start"], "wait": it["start"] - pr["end"], "clbits": sorted(set(pr["clbits"]) & set(it["clbits"]))})
    last_gate_end = max((it["end"] for it in items if it["kind"] not in ("measure",)), default=0.0)
    cap = ((qtd or {}).get("capabilities") or {}).get("mid_circuit_measure")
    t = (qtd or {}).get("measurement_groups")
    return {
        "unit": tl["unit"], "count": len(meas), "mid_circuit": sum(1 for r in rows if r["mid_circuit"]), "terminal": sum(1 for r in rows if r["terminal"]),
        "total_time": sum(r["duration"] for r in rows), "share_of_span": (sum(r["duration"] for r in rows) / (tl["total"] * max(1, len(tl["active"])))) if tl["total"] else None,
        "readout_window": [min(r["start"] for r in rows), max(r["end"] for r in rows)] if rows else None,
        "readout_tail": (tl["total"] - last_gate_end) if rows else None, "rows": rows[:300],
        "feed_forward": ff[:300], "feed_forward_count": len(ff),
        "classical_latency": None, "classical_note": "the target description gives no classical-processing latency: an interval is the wait the schedule shows between a measurement and the instruction that uses its result, not a modelled latency" if ff else "no classical dependency on a measurement (no feed-forward) in this circuit",
        "target_mid_circuit_measure": cap, "measurement_groups": t,
    }


# -- hardware, errors -------------------------------------------------------------------------------------------


def _undirected(edges: list[list[int]] | None) -> set[tuple[int, int]]:
    return {(min(a, b), max(a, b)) for a, b in (edges or [])}


def _two_q_errors(qtd: dict[str, Any] | None) -> dict[tuple[str, tuple[int, ...]], float]:
    out: dict[tuple[str, tuple[int, ...]], float] = {}
    for ins in (qtd or {}).get("instructions") or []:
        for pq in ins.get("per_qubits") or []:
            if pq.get("error") is not None:
                out[(ins["name"], tuple(pq["qubits"]))] = float(pq["error"])
    return out


def error_exposure(tl: dict[str, Any], qtd: dict[str, Any] | None) -> dict[str, Any]:
    """Sum of the target's rated errors over the instructions run, and idle time over T2: an *estimate* (errors are
    treated as independent; summing them is not a fidelity prediction). ``None`` where the target gives no rate."""
    errs = _two_q_errors(qtd)
    comp = {"1q": 0.0, "2q": 0.0, "measure": 0.0, "other": 0.0}
    comp_ln = dict(comp)
    rated = unrated = 0
    e2: list[float] = []
    for it in tl["items"]:
        e = errs.get((it["name"], tuple(it["qubits"])))
        if e is None:
            unrated += 1
            continue
        rated += 1
        k = it["kind"] if it["kind"] in ("1q", "2q", "measure") else "other"
        comp[k] += e
        comp_ln[k] += -math.log(max(1e-12, 1 - e))
        if it["kind"] == "2q":
            e2.append(e)
    total = sum(comp.values()) if rated else None
    total_ln = sum(comp_ln.values()) if rated else None
    idle = idle_analysis(tl, qtd)
    dec = idle["idle_over_t2"]
    success = math.exp(-(total_ln + (dec or 0.0))) if total_ln is not None else None
    return {
        "sum": total, "by_kind": {k: v for k, v in comp.items()} if rated else None, "neg_log_survival": total_ln, "neg_log_by_kind": comp_ln if rated else None, "rated": rated, "unrated": unrated,
        "idle_over_t2": dec, "mean_2q_error": (sum(e2) / len(e2)) if e2 else None, "estimated_success": success,
        "measured": None,
        "note": "estimate from the target's calibration: errors treated as independent, idle decoherence as exp(-idle/T2); not a prediction of the result's fidelity. No measured error rate is available here (this extension does not run on hardware)",
    }


def hardware(tl: dict[str, Any], metrics: dict[str, Any], qtd: dict[str, Any] | None, compiled: Any, source: Any = None, source_metrics: dict[str, Any] | None = None, now: float | None = None) -> dict[str, Any]:
    items = tl["items"]
    props = _props(qtd)
    conn = (qtd or {}).get("connectivity") or {}
    all2all = bool(conn.get("all_to_all"))
    edges = _undirected(conn.get("directed_edges"))
    count = ((qtd or {}).get("qubits") or {}).get("count")
    active = tl["active"]
    out: dict[str, Any] = {"target": (qtd or {}).get("id"), "kind": (qtd or {}).get("kind"), "device_qubits": count, "qubits_used": len(active), "qubit_utilisation": (len(active) / count) if count else None}
    # Gate durations as the schedule used them.
    gd: dict[str, dict[str, Any]] = {}
    for it in items:
        g = gd.setdefault(it["name"], {"name": it["name"], "count": 0, "time": 0.0, "critical": 0, "mean": None, "kind": it["kind"], "missing": 0})
        g["count"] += 1
        g["time"] += it["end"] - it["start"]
        g["critical"] += 1 if it["critical"] else 0
        g["missing"] += 1 if it["missing"] else 0
    for g in gd.values():
        g["mean"] = g["time"] / g["count"] if g["count"] else None
    out["gate_durations"] = sorted(gd.values(), key=lambda g: -g["time"])
    # Connectivity.
    pairs: dict[tuple[int, int], int] = {}
    for it in items:
        if len(it["qubits"]) == 2:
            k = (min(it["qubits"]), max(it["qubits"]))
            pairs[k] = pairs.get(k, 0) + 1
    off = sorted(k for k in pairs if edges and k not in edges)
    used_edges = sorted(pairs)
    inside = [e for e in edges if e[0] in active and e[1] in active]
    deg: dict[int, int] = {}
    for a, b in edges:
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    req: dict[int, set[int]] = {}
    if source is not None:
        sq = _c.load(source)
        for inst in sq.data:
            ids = [sq.find_bit(q).index for q in inst.qubits]
            if len(ids) >= 2 and inst.operation.name not in ("barrier",):
                for a in ids:
                    for b in ids:
                        if a != b:
                            req.setdefault(a, set()).add(b)
    src_pairs = {(min(a, b), max(a, b)) for a, ns in req.items() for b in ns}
    nonadj = None
    v2p = _virtual_to_physical(compiled)
    if src_pairs and edges and v2p:
        nonadj = sum(1 for a, b in src_pairs if a in v2p and b in v2p and (min(v2p[a], v2p[b]), max(v2p[a], v2p[b])) not in edges)
    out["connectivity"] = {
        "all_to_all": all2all, "device_edges": len(edges) if edges else None, "pairs_used": len(used_edges), "pair_counts": {f"{a}-{b}": n for (a, b), n in sorted(pairs.items(), key=lambda kv: -kv[1])},
        "pairs_not_on_device_edges": [f"{a}-{b}" for a, b in off], "edge_utilisation": (len(used_edges) / len(inside)) if inside else None,
        "device_max_degree": max(deg.values()) if deg else None, "source_max_degree": max((len(v) for v in req.values()), default=None) if req else None,
        "source_interaction_pairs": len(src_pairs) if src_pairs else None, "source_pairs_not_adjacent_in_layout": nonadj,
    }
    # Calibration.
    src = (qtd or {}).get("source") or {}
    age = None
    if src.get("calibration_date"):
        try:
            from datetime import datetime, timezone

            d = datetime.fromisoformat(str(src["calibration_date"]))
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            age = ((now if now is not None else time.time()) - d.timestamp()) / 86400
        except ValueError:
            age = None
    rows = []
    for q in active:
        p = props.get(q) or {}
        rows.append({"qubit": q, "t1_s": p.get("t1_s"), "t2_s": p.get("t2_s"), "readout_error": p.get("readout_error"), "frequency_hz": p.get("frequency_hz")})
    t2s = [r["t2_s"] for r in rows if r["t2_s"]]
    allt2 = [p["t2_s"] for p in props.values() if p.get("t2_s")]
    errs = _two_q_errors(qtd)
    ar2 = {n["name"] for n in (qtd or {}).get("instructions") or [] if n.get("arity") == 2}
    dev_2q = sorted(e for (n, qs), e in errs.items() if n in ar2 and len(qs) == 2)
    ex_2q = [errs[(it["name"], tuple(it["qubits"]))] for it in items if it["kind"] == "2q" and (it["name"], tuple(it["qubits"])) in errs]
    med = dev_2q[len(dev_2q) // 2] if dev_2q else None
    out["calibration"] = {
        "source": src.get("kind"), "detail": src.get("detail"), "date": src.get("calibration_date"), "age_days": age, "reference": src.get("calibration_ref"), "dependent_on_calibration": bool(props or errs),
        "qubits": rows, "min_t2_used_s": min(t2s) if t2s else None, "min_t2_device_s": min(allt2) if allt2 else None,
        "mean_2q_error_executed": (sum(ex_2q) / len(ex_2q)) if ex_2q else None, "median_2q_error_device": med, "best_2q_error_device": dev_2q[0] if dev_2q else None,
        "layout_error_ratio": ((sum(ex_2q) / len(ex_2q)) / med) if ex_2q and med else None,
    }
    # Measurement constraints.
    cap = ((qtd or {}).get("capabilities") or {}).get("mid_circuit_measure")
    out["measurement"] = {"mid_circuit_supported_by_target": cap, "readout_errors_used": [r["readout_error"] for r in rows if r["readout_error"] is not None] or None, "target_unavailable": [u for u in (qtd or {}).get("unavailable") or [] if "measure" in u.lower() or "simultan" in u.lower()][:6]}
    # Parallel-execution capacity: the most 2q gates the used qubits' couplings can run at once.
    out["parallel_capacity"] = {"max_simultaneous_2q": _max_matching(active, edges, all2all), "basis": "maximum matching of the target's couplings among the qubits used" if not all2all else "all-to-all: floor(qubits / 2)"}
    out["contention"] = {
        "observable": bool((qtd or {}).get("simultaneity") or (qtd or {}).get("measurement_groups")), "simultaneity": (qtd or {}).get("simultaneity"), "measurement_groups": (qtd or {}).get("measurement_groups"),
        "note": "shared control or readout resources are not described by this target: contention beyond qubit occupancy is not available" if not ((qtd or {}).get("simultaneity") or (qtd or {}).get("measurement_groups")) else "the target lists shared-resource constraints; they are shown, not modelled",
    }
    return out


def _virtual_to_physical(compiled: Any) -> dict[int, int] | None:
    try:
        lay = compiled.layout
        if lay is None:
            return None
        inv = lay.initial_layout.get_virtual_bits()
        return {int(lay.input_qubit_mapping[vq]): int(p) for vq, p in inv.items() if vq in lay.input_qubit_mapping}
    except Exception:  # noqa: BLE001
        return None


def _max_matching(active: list[int], edges: set[tuple[int, int]], all2all: bool) -> int | None:
    if all2all:
        return len(active) // 2
    if not edges:
        return None
    idx = {q: i for i, q in enumerate(active)}
    es = [(idx[a], idx[b]) for a, b in edges if a in idx and b in idx]
    if not es:
        return 0
    try:
        import rustworkx as rx

        g = rx.PyGraph()
        g.add_nodes_from(range(len(active)))
        g.add_edges_from_no_data(es)
        return len(rx.max_weight_matching(g, max_cardinality=True))
    except Exception:  # noqa: BLE001 - greedy is a lower bound; say so by returning it
        used: set[int] = set()
        n = 0
        for a, b in es:
            if a not in used and b not in used:
                used |= {a, b}
                n += 1
        return n


# -- compile passes ---------------------------------------------------------------------------------------------


def pass_effects(passes: list[dict[str, Any]] | None) -> dict[str, Any]:
    """What each recorded compiler pass changed (gates, two-qubit gates, depth, SWAPs) and how long it took."""
    if not passes:
        return {"available": False, "reason": "no per-pass record for this circuit (a stored program, or the compiler did not record passes)"}
    prev = None
    rows = []
    for p in passes:
        d = {k: (p.get(k) - prev.get(k)) if prev is not None and p.get(k) is not None and prev.get(k) is not None else 0 for k in ("ops", "two_qubit", "depth", "swaps")}
        rows.append({"stage": p.get("stage"), "pass": p.get("pass"), "kind": p.get("kind"), "ms": p.get("ms"), "ops": p.get("ops"), "two_qubit": p.get("two_qubit"), "depth": p.get("depth"), "swaps": p.get("swaps"), "delta": d})
        prev = p
    changed = [r for r in rows if any(r["delta"].values())]
    return {
        "available": True, "total_ms": sum(r["ms"] or 0 for r in rows), "n": len(rows), "changed": changed,
        "slowest": sorted(({"pass": r["pass"], "ms": r["ms"]} for r in rows), key=lambda x: -(x["ms"] or 0))[:6],
        "max_swaps_seen": max((r["swaps"] or 0 for r in rows), default=0),
        "largest_growth": max(changed, key=lambda r: r["delta"]["ops"], default=None) if any(r["delta"]["ops"] > 0 for r in changed) else None,
        "first": rows[0], "last": rows[-1],
    }


# -- bottlenecks and opportunities ------------------------------------------------------------------------------


def _rule(rid: str, title: str, value: Any, threshold: float | None, unit: str, meaning: str, suggestion: str, evidence: str | None, op: str = ">=", why_na: str | None = None) -> dict[str, Any]:
    if value is None or threshold is None:
        status = "not available"
    else:
        status = "triggered" if (value >= threshold if op == ">=" else value < threshold) else "ok"
    return {
        "id": rid, "title": title, "status": status, "value": value, "threshold": threshold, "op": op, "unit": unit, "evidence": evidence if status != "not available" else (why_na or "needs data the circuit or target does not give"),
        "meaning": meaning, "suggestion": suggestion, "severity": (round(value / threshold, 2) if status == "triggered" and threshold else None) if op == ">=" else None,
    }


def bottlenecks(a: dict[str, Any]) -> list[dict[str, Any]]:
    """Every rule with its value, its threshold and the evidence; ``status`` is triggered, ok or not available."""
    m, ms, tl, idle, par, hw, pe, err = a["metrics"], a.get("source_metrics"), a["timeline"], a["idle"], a["parallelism"], a["hardware"], a["passes"], a["errors"]
    T = THRESHOLDS
    out = []
    # excessive depth
    if ms and ms["depth"]:
        r = m["depth"] / ms["depth"]
        out.append(_rule("excess-depth", "Excessive depth", r, T["depth_growth"], "x", "translation and routing lengthened the critical path", "try a higher optimisation level, a better layout, or a target with native gates closer to the circuit", f"depth {ms['depth']} → {m['depth']} (x{r:.2f}); critical path {len(m['critical_path'])} instructions"))
    else:
        out.append(_rule("excess-depth", "Excessive depth", None, T["depth_growth"], "x", "", "", None, why_na="no source circuit to compare the compiled depth with"))
    # 2q bottleneck: share of the critical path spent in two-qubit gates
    cp = [it for it in tl["items"] if it["id"] in set(tl["critical_path"])]
    cp_total = sum(it["end"] - it["start"] for it in cp)
    cp2 = sum(it["end"] - it["start"] for it in cp if it["kind"] in ("2q", "3q+"))
    share = (cp2 / cp_total) if cp_total else None
    out.append(_rule("two-qubit-bottleneck", "Two-qubit bottleneck", share, T["two_qubit_cp_share"], "share", "two-qubit gates are the slowest and noisiest operations on most targets, and here they set the critical path", "reduce two-qubit gate count (better synthesis, layout, fewer SWAPs) or shorten the chain they form",
                     f"{cp2:.4g} of {cp_total:.4g} {tl['unit']} of the critical path ({share * 100:.0f}%) is in two-qubit gates; two-qubit depth {m['two_qubit_depth']} of depth {m['depth']}" if share is not None else None, why_na="no critical path"))
    # poor mapping
    ratio = hw["calibration"]["layout_error_ratio"]
    nonadj = hw["connectivity"]["source_pairs_not_adjacent_in_layout"]
    out.append(_rule("poor-mapping", "Poor mapping", ratio, T["layout_error_ratio"], "x", "the executed two-qubit gates sit on couplings whose error is above the device's typical coupling", "choose a layout on the device's best couplings (dense/sabre layout, or a calibration-aware layout)",
                     f"mean error of executed 2q gates {hw['calibration']['mean_2q_error_executed']:.4g} vs device median {hw['calibration']['median_2q_error_device']:.4g} (x{ratio:.2f})" + (f"; {nonadj} of {hw['connectivity']['source_interaction_pairs']} interacting pairs are not adjacent under the initial layout" if nonadj is not None else "") if ratio is not None else None,
                     why_na="the target gives no two-qubit error rates"))
    # routing
    swaps = max(m["swaps"], pe.get("max_swaps_seen", 0) if pe.get("available") else 0)
    sh = (swaps / m["two_qubit"]) if m["two_qubit"] else None
    g2 = (m["two_qubit"] / ms["two_qubit"]) if ms and ms["two_qubit"] else None
    ev = f"{swaps} SWAP(s) seen among {m['two_qubit']} two-qubit gates ({(sh or 0) * 100:.0f}%)"
    if g2 is not None:
        ev += f"; two-qubit gates {ms['two_qubit']} → {m['two_qubit']} (x{g2:.2f}: routing plus decomposition)"
    out.append(_rule("excess-routing", "Excessive routing", sh if (swaps or m["two_qubit"]) else None, T["swap_share"], "share", "the qubits that interact are not neighbours, so SWAPs (each three two-qubit gates) were added", "improve the layout, or restructure the circuit so interacting qubits are neighbours", ev, why_na="no two-qubit gates"))
    out.append(_rule("two-qubit-growth", "Two-qubit gate growth", g2, T["twoq_growth"], "x", "compiling multiplied the two-qubit gates", "inspect which pass added them (see the pass effects) and whether a native gate would absorb them", ev, why_na="no source two-qubit gates to compare with"))
    # limited parallelism
    mc = par["mean_concurrent"]
    lim = mc if len(tl["active"]) >= 2 else None
    out.append(_rule("limited-parallelism", "Limited parallelism", lim, T["low_parallelism"], "ops", "most instructions wait for the one before them", "look for independent sub-circuits to run side by side, or restructure serial chains (see independent blocks)",
                     f"mean {mc:.2f} instructions in flight over {len(tl['active'])} qubits; peak {par['peak_concurrent']}; {par['independent_blocks']} independent block(s)" if mc is not None else None, op="<", why_na="fewer than two qubits, or no schedule"))
    # inefficient scheduling
    ag = idle["alap"]["reduction_share"]
    out.append(_rule("inefficient-scheduling", "Inefficient scheduling", ag, T["alap_idle_gain"], "share", "instructions with slack start early and leave their qubits idle before the next use", "schedule as late as possible (ALAP) or insert dynamical decoupling where idle time is long",
                     f"a latest-start schedule would remove {idle['alap']['reduction']:.4g} of {idle['idle']:.4g} {tl['unit']} idle ({(ag or 0) * 100:.0f}%) without lengthening the circuit" if ag is not None else None, why_na="no idle time between instructions"))
    # expensive decomposition
    gg = (m["gates"] / ms["gates"]) if ms and ms["gates"] else None
    big = pe.get("largest_growth") if pe.get("available") else None
    out.append(_rule("expensive-decomposition", "Expensive decomposition", gg, T["decomposition_growth"], "x", "the target's native gates need many instructions per source gate", "pick a target or basis closer to the circuit's gates, or use a synthesis pass that targets fewer gates",
                     f"gates {ms['gates']} → {m['gates']} (x{gg:.2f}); not native in the source: {', '.join(m.get('not_native') or []) or 'none left'}" + (f"; largest single growth: {big['pass']} (+{big['delta']['ops']} ops)" if big else "") if gg is not None else None, why_na="no source circuit to compare with"))
    # idle
    out.append(_rule("excess-idle", "Excessive idle time", idle["idle_share"], T["idle_share"], "share", "qubits wait for others between their first and last instruction", "shorten the dependency chains that make qubits wait; reorder independent work into the gaps",
                     f"{(idle['idle_share'] or 0) * 100:.0f}% of the qubits' active span is idle ({tl['unit']}); idle/T2 summed {idle['idle_over_t2']:.3g}" if idle["idle_over_t2"] is not None and idle["idle_share"] is not None else (f"{(idle['idle_share'] or 0) * 100:.0f}% of the qubits' active span is idle ({tl['unit']})" if idle["idle_share"] is not None else None), why_na="no qubit with two instructions"))
    # measurement
    msh = (m["measurements"] / (m["gates"] + m["measurements"])) if m["gates"] + m["measurements"] else None
    out.append(_rule("measurement-heavy", "Measurement-heavy", msh, T["measure_share"], "share", "measurements are slow and error-prone on hardware", "measure fewer qubits, or defer measurement to the end", f"{m['measurements']} measurements for {m['gates']} gates" if msh is not None else None, why_na="no instructions"))
    # error exposure
    out.append(_rule("error-exposure", "Error exposure (estimate)", err["sum"], T["error_exposure"], "sum", "the circuit is long for this target's error rates", "shorten the circuit, or use a target or qubits with lower error rates",
                     f"sum of rated gate errors {err['sum']:.3f}; estimated success {err['estimated_success']:.3f} (independent errors assumed); {err['rated']} rated / {err['unrated']} unrated instructions" if err["sum"] is not None else None, why_na="the target gives no error rates"))
    age = hw["calibration"]["age_days"]
    out.append(_rule("stale-calibration", "Calibration age", age, T["calibration_age_days"], "days", "errors and durations come from a calibration snapshot of this age; a device drifts", "profile against a fresh calibration before trusting error estimates",
                     f"calibration {hw['calibration']['date']} is {age:.0f} days before this report" if age is not None else None, why_na="the target has no calibration date"))
    return out


def opportunities(a: dict[str, Any]) -> list[dict[str, Any]]:
    """Optimisation opportunities, each from a triggered rule, with the quantity the profile can state."""
    out = []
    for r in a["bottlenecks"]:
        if r["status"] != "triggered":
            continue
        q = None
        if r["id"] == "inefficient-scheduling":
            q = f"up to {a['idle']['alap']['reduction']:.4g} {a['timeline']['unit']} of idle removable by ALAP (computed on this dependency graph)"
        elif r["id"] == "excess-routing":
            q = f"each SWAP is three two-qubit gates: up to {3 * max(a['metrics']['swaps'], a['passes'].get('max_swaps_seen', 0) if a['passes'].get('available') else 0)} two-qubit gates come from SWAPs"
        elif r["id"] == "limited-parallelism":
            q = f"{a['parallelism']['independent_blocks']} independent block(s) of sizes {a['parallelism']['block_sizes']}"
        out.append({"rule": r["id"], "title": r["title"], "action": r["suggestion"], "quantified": q, "evidence": r["evidence"]})
    return out


# -- roofline ---------------------------------------------------------------------------------------------------

ROOFLINE_MODEL = (
    "Qaulium quantum resource roofline (a model of this tool, not a standard): the workload is one point (T, N), "
    "T = critical-path duration on the target and N = native two-qubit gates. Three limits bound what the target can do. "
    "(1) Parallel-capacity roof, N <= P x T / t2q: P is the most two-qubit gates the used qubits' couplings can run at once "
    "(a maximum matching), t2q their mean duration. The point's distance below the roof is its parallel utilisation; because "
    "T is already the dependency floor (the critical path), the gap is set by the circuit's structure, not by the scheduler. "
    "(2) Coherence wall, T <= f x T2min: the critical path should stay within a fraction f of the shortest T2 among the qubits used. "
    "(3) Error wall: with independent errors, success ~ exp(-(sum over gates of -ln(1-e) + idle/T2)); the wall is the N at which the "
    "estimated success falls to the target s*, the other gates' exposure held fixed. f and s* are assumptions (defaults below), not "
    "properties of the device. Inside the shaded region the workload is within all three limits under those assumptions. All figures "
    "are estimates from the target's calibration; no measured error rate enters."
)


def roofline(a: dict[str, Any], *, success_target: float | None = None, coherence_fraction: float | None = None, label: str = "") -> dict[str, Any]:
    st = success_target if success_target is not None else THRESHOLDS["success_target"]
    f = coherence_fraction if coherence_fraction is not None else THRESHOLDS["coherence_fraction"]
    tl, m, hw, err = a["timeline"], a["metrics"], a["hardware"], a["errors"]
    base: dict[str, Any] = {"label": label, "available": False, "reason": None, "model": ROOFLINE_MODEL, "assumptions": {"coherence_fraction": f, "success_target": st}}
    if not tl["timed"]:
        base["reason"] = "the target gives no gate durations, so there is no time axis: a roofline needs durations"
        return base
    n2 = [it for it in tl["items"] if it["kind"] == "2q"]
    if not n2:
        base["reason"] = "no two-qubit gates in the compiled circuit"
        return base
    t_cp = tl["total"]
    work2 = sum(it["end"] - it["start"] for it in n2)
    t2q = work2 / len(n2)
    p = hw["parallel_capacity"]["max_simultaneous_2q"]
    if not p or t2q <= 0 or t_cp <= 0:
        base["reason"] = "no two-qubit duration or no coupling among the qubits used in the target description"
        return base
    t2min = hw["calibration"]["min_t2_used_s"]
    wall_t = f * t2min if t2min else None
    e2 = err["mean_2q_error"]
    budget = math.log(1 / st)
    other = (err["neg_log_survival"] - err["neg_log_by_kind"]["2q"]) if err["neg_log_survival"] is not None else None
    dec = err["idle_over_t2"] or 0.0
    wall_n = None
    exhausted = False
    if e2 and other is not None:
        room = budget - other - dec
        exhausted = room <= 0
        wall_n = 0.0 if exhausted else room / -math.log(max(1e-12, 1 - e2))
    N = len(n2)
    util = work2 / (p * t_cp)
    head_t = (wall_t / t_cp) if wall_t else None
    head_n = (wall_n / N) if wall_n is not None else None
    limits = []
    if head_t is not None:
        limits.append(("coherence (critical-path duration)", head_t))
    if head_n is not None:
        limits.append(("gate errors", head_n))
    lim = min(limits, key=lambda x: x[1]) if limits else None
    base.update({
        "available": True, "reason": None,
        "point": {"T": t_cp, "N": N}, "capacity_floor_T": work2 / p, "parallel_capacity": p, "t2q_mean": t2q, "slope": p / t2q,
        "wall_T": wall_t, "wall_N": wall_n, "t2_min_used": t2min, "mean_2q_error": e2, "error_budget": budget, "other_exposure": other, "idle_exposure": dec, "error_budget_exhausted_by_other": exhausted,
        "utilisation": util, "headroom": {"coherence": head_t, "errors": head_n}, "limiting": lim[0] if lim else None,
        "inside": all(h >= 1 for h in (head_t, head_n) if h is not None) if limits else None,
        "estimated_success": err["estimated_success"],
        "caveats": [c for c in ("shortest T2 of the qubits used is not in the target: no coherence wall" if not wall_t else None, "no two-qubit error rate in the target: no error wall" if wall_n is None else None) if c],
    })
    return base


def _fmt_t(s: float) -> str:
    if s == 0:
        return "0"
    for lim, k, u in ((1, 1, "s"), (1e-3, 1e3, "ms"), (1e-6, 1e6, "µs"), (1e-9, 1e9, "ns")):
        if abs(s) >= lim:
            return f"{s * k:.3g} {u}"
    return f"{s * 1e12:.3g} ps"


def roofline_svg(rls: list[dict[str, Any]], title: str = "Quantum roofline") -> str:
    """The roofline chart as a self-contained SVG string (also used inside saved HTML reports). Colours are CSS
    variables with fallbacks, so it follows the page's theme in the view and prints in a report."""
    ok = [r for r in rls if r.get("available")]
    W, H, L, R, T, B = 760, 440, 70, 24, 36, 56
    if not ok:
        return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} 80" role="img" aria-label="{_html.escape(title)}"><text x="10" y="40" style="fill:var(--muted,#555);font:13px sans-serif">Roofline not available: {_html.escape(rls[0].get("reason") or "no data") if rls else "no data"}</text></svg>'
    xs = [r["point"]["T"] for r in ok] + [r["capacity_floor_T"] for r in ok] + [r["wall_T"] for r in ok if r["wall_T"]]
    ys = [r["point"]["N"] for r in ok] + [r["wall_N"] for r in ok if r["wall_N"]]
    x0, x1 = 10 ** math.floor(math.log10(min(xs)) - 0.3), 10 ** math.ceil(math.log10(max(xs)) + 0.3)
    y0, y1 = 0.7, 10 ** math.ceil(math.log10(max(ys)) + 0.3)

    def px(x: float) -> float:
        return L + (math.log10(x) - math.log10(x0)) / (math.log10(x1) - math.log10(x0)) * (W - L - R)

    def py(y: float) -> float:
        y = max(y, y0)
        return H - B - (math.log10(y) - math.log10(y0)) / (math.log10(y1) - math.log10(y0)) * (H - T - B)

    colours = ["var(--accent,#1b7f86)", "var(--warn,#b36b00)", "var(--ok,#2a7d2e)", "var(--error,#b3261e)"]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="{_html.escape(title)}" style="font:11px sans-serif">']
    o.append(f'<rect x="{L}" y="{T}" width="{W - L - R}" height="{H - T - B}" style="fill:var(--panel,#f4f4f4)"/>')
    for e in range(int(math.log10(x0)), int(math.log10(x1)) + 1):
        x = px(10 ** e)
        o.append(f'<line x1="{x:.1f}" y1="{T}" x2="{x:.1f}" y2="{H - B}" style="stroke:var(--line,#ccc)"/><text x="{x:.1f}" y="{H - B + 14}" text-anchor="middle" style="fill:var(--muted,#555)">{_fmt_t(10 ** e)}</text>')
    for e in range(0, int(math.log10(y1)) + 1):
        y = py(10 ** e)
        o.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W - R}" y2="{y:.1f}" style="stroke:var(--line,#ccc)"/><text x="{L - 6}" y="{y + 4:.1f}" text-anchor="end" style="fill:var(--muted,#555)">{10 ** e:g}</text>')
    o.append(f'<text x="{(L + W - R) / 2}" y="{H - 12}" text-anchor="middle" style="fill:var(--fg,#111)">critical-path duration T on the target (log)</text>')
    o.append(f'<text transform="translate(14 {(T + H - B) / 2}) rotate(-90)" text-anchor="middle" style="fill:var(--fg,#111)">native two-qubit gates N (log)</text>')
    seen = set()
    for i, r in enumerate(ok):
        c = colours[i % len(colours)]
        key = (r["slope"], r["wall_T"], r["wall_N"])
        if key not in seen:
            seen.add(key)
            s, wt, wn = r["slope"], r["wall_T"] or x1, r["wall_N"] if r["wall_N"] is not None else y1
            xl = max(x0, y0 / s)
            pts = [(xl, y0)]
            for k in range(0, 61):
                x = xl * (min(wt, x1) / xl) ** (k / 60) if min(wt, x1) > xl else xl
                pts.append((x, min(s * x, wn if wn > 0 else y0, y1)))
            pts.append((min(wt, x1), y0))
            o.append('<polygon points="' + " ".join(f"{px(x):.1f},{py(y):.1f}" for x, y in pts) + f'" style="fill:{c};opacity:.12"/>')
            xe = min(x1, y1 / s)
            o.append(f'<line x1="{px(xl):.1f}" y1="{py(s * xl):.1f}" x2="{px(xe):.1f}" y2="{py(s * xe):.1f}" style="stroke:{c};stroke-width:1.6"><title>parallel-capacity roof: N = {s:.3g} x T ({r["parallel_capacity"]} simultaneous 2q gates, mean {_fmt_t(r["t2q_mean"])} each)</title></line>')
            if r["wall_T"]:
                o.append(f'<line x1="{px(r["wall_T"]):.1f}" y1="{T}" x2="{px(r["wall_T"]):.1f}" y2="{H - B}" style="stroke:{c};stroke-dasharray:5 3"><title>coherence wall: T = {coherence_label(r)}</title></line>')
            if r["wall_N"] is not None and r["wall_N"] > 0:
                o.append(f'<line x1="{L}" y1="{py(r["wall_N"]):.1f}" x2="{W - R}" y2="{py(r["wall_N"]):.1f}" style="stroke:{c};stroke-dasharray:2 3"><title>error wall: N = {r["wall_N"]:.3g} (estimated success {r["assumptions"]["success_target"]:.2f})</title></line>')
        px_, py_ = px(r["point"]["T"]), py(r["point"]["N"])
        fx = px(r["capacity_floor_T"])
        o.append(f'<line x1="{px_:.1f}" y1="{py_:.1f}" x2="{fx:.1f}" y2="{py_:.1f}" style="stroke:{c};stroke-dasharray:1 3"/><circle cx="{fx:.1f}" cy="{py_:.1f}" r="4" style="fill:none;stroke:{c}"><title>time if every 2q gate ran at full parallel capacity: {_fmt_t(r["capacity_floor_T"])}</title></circle>')
        o.append(f'<circle cx="{px_:.1f}" cy="{py_:.1f}" r="5.5" style="fill:{c};stroke:var(--bg,#fff);stroke-width:1.5"><title>{_html.escape(r["label"] or "workload")}: T {_fmt_t(r["point"]["T"])}, N {r["point"]["N"]}, parallel utilisation {r["utilisation"] * 100:.0f}%</title></circle>')
        o.append(f'<text x="{px_ + 8:.1f}" y="{py_ - 8:.1f}" style="fill:var(--fg,#111)">{_html.escape(r["label"] or "workload")}</text>')
    o.append(f'<text x="{L + 6}" y="{T + 13}" style="fill:var(--muted,#555)">solid: parallel-capacity roof · dashed: coherence wall · dotted: error wall · open circle: capacity floor</text>')
    o.append("</svg>")
    return "".join(o)


def coherence_label(r: dict[str, Any]) -> str:
    return f"{r['assumptions']['coherence_fraction']:g} x shortest T2 of the qubits used ({_fmt_t(r['t2_min_used'])}) = {_fmt_t(r['wall_T'])}"


# -- reproducibility ------------------------------------------------------------------------------------------


def _sha(text: str | None) -> str | None:
    return None if text is None else "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _qasm(circuit: Any) -> str | None:
    if circuit is None:
        return None
    try:
        return _c.to_qasm3(circuit)
    except Exception:  # noqa: BLE001
        return None


def reproducibility(*, source: Any = None, compiled: Any = None, qtd: dict[str, Any] | None = None, options: dict[str, Any] | None = None, seeds: dict[str, Any] | None = None) -> dict[str, Any]:
    """Versions, seeds, hashes of the circuits and the target, and a UTC timestamp: what is needed to re-run a profile."""
    from importlib import metadata

    def ver(name: str) -> str | None:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return None

    from . import VERSION as sdk_version

    tq = None
    if qtd is not None:
        c = json.loads(json.dumps(qtd, default=str))
        (c.get("source") or {}).pop("fetched_at", None)  # when it was fetched is not what the target is
        tq = _sha(json.dumps(c, sort_keys=True, default=str))
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "schema": SCHEMA, "versions": {"python": platform.python_version(), "platform": platform.platform(), "qaulium-sdk": sdk_version, "qiskit": ver("qiskit"), "numpy": ver("numpy"), "menos": ver("menos"), "qstudio-api": ver("qstudio-api"), "qiskit-ibm-runtime": ver("qiskit-ibm-runtime")},
        "hashes": {"source_circuit": _sha(_qasm(source)), "compiled_circuit": _sha(_qasm(compiled)), "target": tq, "target_calibration_ref": ((qtd or {}).get("source") or {}).get("calibration_ref")},
        "target": (qtd or {}).get("id"), "options": options or {}, "seeds": seeds or {}, "thresholds": dict(THRESHOLDS), "interpreter": sys.version.split()[0],
    }


# -- one circuit, end to end -----------------------------------------------------------------------------------


def _public_timeline(tl: dict[str, Any]) -> dict[str, Any]:
    items = tl["items"]
    cut = len(items) > MAX_ITEMS
    keep = items[:MAX_ITEMS] if cut else items
    return {**{k: v for k, v in tl.items() if k not in ("items",)}, "items": keep, "truncated": cut, "n_total": len(items),
            "lanes": {str(q): [it["id"] for it in its if it in keep] if cut else [it["id"] for it in its] for q, its in _lanes(tl).items()}}


def analyse(compiled: Any, qtd: dict[str, Any] | None = None, *, source: Any = None, passes: list[dict[str, Any]] | None = None, compile_info: dict[str, Any] | None = None,
            success_target: float | None = None, coherence_fraction: float | None = None, label: str = "", options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything the profiler knows about one compiled circuit on one target (JSON-ready)."""
    basis = [i["name"] for i in (qtd or {}).get("instructions") or []] or None
    m = _c.metrics(compiled, basis=basis)
    ms = _c.metrics(source) if source is not None else None
    tl = timeline(compiled, qtd)
    idle = idle_analysis(tl, qtd)
    par = parallelism(tl)
    meas = measurement_profile(tl, qtd)
    hw = hardware(tl, m, qtd, compiled, source, ms)
    err = error_exposure(tl, qtd)
    pe = pass_effects(passes)
    a: dict[str, Any] = {
        "schema": SCHEMA, "label": label, "target": (qtd or {}).get("id"), "metrics": m, "source_metrics": ms, "timeline": tl, "idle": idle, "parallelism": par, "measurement": meas, "hardware": hw, "errors": err, "passes": pe,
        "decomposition": {"gates_ratio": (m["gates"] / ms["gates"]) if ms and ms["gates"] else None, "two_qubit_ratio": (m["two_qubit"] / ms["two_qubit"]) if ms and ms["two_qubit"] else None, "depth_ratio": (m["depth"] / ms["depth"]) if ms and ms["depth"] else None},
        "compile": {k: (compile_info or {}).get(k) for k in ("compiler", "optimization_level", "recipe", "compile_ms", "cached")},
    }
    a["bottlenecks"] = bottlenecks(a)
    a["opportunities"] = opportunities(a)
    a["roofline"] = roofline(a, success_target=success_target, coherence_fraction=coherence_fraction, label=label)
    a["repro"] = reproducibility(source=source, compiled=compiled, qtd=qtd, options=options)
    return a


def public(a: dict[str, Any]) -> dict[str, Any]:
    """``a`` with the timeline cut to what a view can draw (statistics were computed on all of it)."""
    return {**a, "timeline": _public_timeline(a["timeline"])}


# -- comparison -------------------------------------------------------------------------------------------------

#: (key, label, getter, direction): lower or higher is better; None = informational.
_FIGURES: list[tuple[str, str, Any, str | None]] = [
    ("gates", "gates", lambda a: a["metrics"]["gates"], "lower"),
    ("single_qubit", "single-qubit gates", lambda a: a["metrics"]["single_qubit"], "lower"),
    ("two_qubit", "two-qubit gates", lambda a: a["metrics"]["two_qubit"], "lower"),
    ("multi_qubit", "multi-qubit gates", lambda a: a["metrics"]["multi_qubit"], "lower"),
    ("depth", "depth (parallel layers)", lambda a: a["metrics"]["depth"], "lower"),
    ("two_qubit_depth", "two-qubit depth", lambda a: a["metrics"]["two_qubit_depth"], "lower"),
    ("critical_path_len", "critical path (instructions)", lambda a: len(a["metrics"]["critical_path"]), "lower"),
    ("critical_path_time", "critical-path time", lambda a: a["timeline"]["total"] if a["timeline"]["timed"] else None, "lower"),
    ("swaps", "SWAPs in the compiled circuit", lambda a: a["metrics"]["swaps"], "lower"),
    ("swaps_seen", "most SWAPs any pass held", lambda a: a["passes"].get("max_swaps_seen") if a["passes"].get("available") else None, "lower"),
    ("measurements", "measurements", lambda a: a["metrics"]["measurements"], None),
    ("resets", "resets", lambda a: a["metrics"]["resets"], None),
    ("native_ratio", "native ratio", lambda a: a["metrics"].get("native_ratio"), "higher"),
    ("decomposition", "decomposition overhead (gates out / in)", lambda a: a["decomposition"]["gates_ratio"], "lower"),
    ("active_qubits", "qubits in use", lambda a: a["metrics"]["active_qubits"], "lower"),
    ("idle_share", "idle share", lambda a: a["idle"]["idle_share"], "lower"),
    ("mean_concurrent", "mean concurrent instructions", lambda a: a["parallelism"]["mean_concurrent"], "higher"),
    ("error_sum", "sum of rated gate errors (estimate)", lambda a: a["errors"]["sum"], "lower"),
    ("success", "estimated success probability (estimate)", lambda a: a["errors"]["estimated_success"], "higher"),
    ("utilisation", "roofline parallel utilisation (estimate)", lambda a: a["roofline"].get("utilisation"), "higher"),
    ("compile_ms", "compile time (ms)", lambda a: a["compile"].get("compile_ms"), "lower"),
]


def compare(named: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """Side-by-side figures of analyses (the first is the reference), the difference of each from it, which side
    is better where a direction is meaningful, the triggered bottlenecks of each, and the roofline points."""
    labels = [n for n, _ in named]
    rows = []
    for key, label, get, direction in _FIGURES:
        vals = [get(a) for _, a in named]
        ref = vals[0]
        deltas = [None if v is None or ref is None else v - ref for v in vals]
        rel = [None if v is None or not ref else (v - ref) / abs(ref) for v in vals]
        best = None
        have = [(v, i) for i, v in enumerate(vals) if v is not None]
        if direction and len(have) > 1 and len({v for v, _ in have}) > 1:
            best = (min if direction == "lower" else max)(have)[1]
        rows.append({"key": key, "label": label, "direction": direction, "values": vals, "delta": deltas, "relative": rel, "best": best, "estimate": "estimate" in label})
    return {
        "labels": labels, "rows": rows,
        "bottlenecks": [[n, r["title"], r["evidence"]] for n, a in named for r in a["bottlenecks"] if r["status"] == "triggered"],
        "roofline": [dict(a["roofline"], label=n) for n, a in named],
        "units": [a["timeline"]["unit"] for _, a in named],
    }


# -- report builders ---------------------------------------------------------------------------------------------


def timeline_svg(a: dict[str, Any], max_items: int = 1500) -> str:
    """A static per-qubit timeline (critical path outlined) for saved HTML reports; the view draws its own interactive one."""
    tl = a["timeline"]
    lanes = _lanes(tl)
    total = tl["total"] or 1.0
    W, L, h = 900, 56, 20
    H = len(lanes) * h + 34
    cp = set(tl["critical_path"])
    colour = {"1q": "var(--accent,#1b7f86)", "2q": "var(--warn,#b36b00)", "3q+": "var(--error,#b3261e)", "measure": "var(--ok,#2a7d2e)", "reset": "var(--muted,#777)", "delay": "var(--faint,#999)", "control-flow": "var(--muted,#777)"}
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="per-qubit timeline" style="font:11px sans-serif">']
    n = 0
    for r, (q, its) in enumerate(lanes.items()):
        y = r * h
        o.append(f'<text x="{L - 6}" y="{y + 14}" text-anchor="end" style="fill:var(--muted,#555)">q{q}</text><rect x="{L}" y="{y + 2}" width="{W - L - 8}" height="{h - 4}" style="fill:var(--panel,#f4f4f4)"/>')
        for it in its:
            if n >= max_items:
                break
            n += 1
            x = L + it["start"] / total * (W - L - 8)
            w = max(1.0, (it["end"] - it["start"]) / total * (W - L - 8))
            stroke = "stroke:var(--fg,#111);stroke-width:1.5" if it["id"] in cp else "stroke:none"
            o.append(f'<rect x="{x:.1f}" y="{y + 3}" width="{w:.1f}" height="{h - 6}" style="fill:{colour.get(it["kind"], "#888")};{stroke}"><title>{_html.escape(it["name"])} q{it["qubits"]}: {it["start"]:.4g}–{it["end"]:.4g} {tl["unit"]}, slack {it["slack"]:.3g}</title></rect>')
    o.append(f'<text x="{W - 8}" y="{H - 6}" text-anchor="end" style="fill:var(--muted,#555)">{total:.4g} {tl["unit"]} · outlined = critical path</text></svg>')
    return "".join(o)


def stage_sections(r: Any, sid: str, a: dict[str, Any]) -> list[dict[str, Any]]:
    """The kit-format sections for one stage (``r`` is :mod:`qaulium_sdk.report`). Titles keep the extension's
    long-standing names; every estimate is marked ``estimate=True``."""
    m, ms, tl, idle, par, hw, err, pe = a["metrics"], a["source_metrics"], a["timeline"], a["idle"], a["parallelism"], a["hardware"], a["errors"], a["passes"]
    unit = tl["unit"]
    out = [
        r.kv(f"Stage {sid}: circuit metrics (compiled)", [
            ("qubits in use", m["active_qubits"]), ("qubits in the program (a device's width after compiling)", m["qubits"]), ("gates", m["gates"]), ("single-qubit", m["single_qubit"]), ("two-qubit", m["two_qubit"]), ("multi-qubit", m["multi_qubit"]),
            ("depth", m["depth"]), ("parallel depth (layers)", m["depth"]), ("two-qubit depth", m["two_qubit_depth"]), ("critical path (instructions)", len(m["critical_path"])), (f"critical path ({unit})", tl["total"]), ("measurements", m["measurements"]), ("resets", m["resets"]),
            ("SWAPs", m["swaps"]), ("native ratio", m.get("native_ratio")), ("decomposition overhead (gates out / in)", round(a["decomposition"]["gates_ratio"], 3) if a["decomposition"]["gates_ratio"] else None),
            ("two-qubit growth (out / in)", round(a["decomposition"]["two_qubit_ratio"], 3) if a["decomposition"]["two_qubit_ratio"] else None)]),
        r.table(f"Stage {sid}: gate durations as scheduled", ["instruction", "count", "mean duration", "total time", "on critical path", "without a duration"],
                [[g["name"], g["count"], g["mean"] if tl["timed"] else None, g["time"], g["critical"], g["missing"]] for g in hw["gate_durations"]], notes=[tl["note"]] if tl.get("note") else []),
        {"kind": "timeline", "title": f"Stage {sid}: per-qubit timeline ({unit})", "unit": unit, "lanes": [{"label": f"q{q}", "items": [{"start": it["start"], "end": it["end"], "label": it["name"]} for it in tl["items"] if q in it["qubits"]][:400]} for q in tl["active"]], "notes": [tl["note"]] if tl.get("note") else []},
        r.table(f"Stage {sid}: qubit utilisation", ["qubit", f"busy ({unit})", f"idle ({unit})", "utilisation", "occupancy of the whole run", "first", "last", "idle / T2"],
                [[f"q{q}", v["busy"], v["idle"], v["utilisation"], v["occupancy"], v["first"], v["last"], v["idle_over_t2"]] for q, v in idle["per_qubit"].items()]),
        r.table(f"Stage {sid}: longest idle intervals", ["qubit", "from", "to", f"length ({unit})", "waiting on"],
                [[f"q{iv['qubit']}", iv["start"], iv["end"], iv["duration"], (f"{iv['waiting_on']['name']} on q{iv['waiting_on']['qubits']}" if iv["waiting_on"] else "not explained by a dependency")] for iv in idle["intervals"][:15]], empty="No qubit waits between instructions."),
        r.kv(f"Stage {sid}: parallelism", [("mean concurrent instructions (work / critical path)", par["mean_concurrent"]), ("peak concurrent instructions", par["peak_concurrent"]), ("peak concurrent two-qubit gates", par["two_qubit_peak_concurrent"]),
                                           ("mean concurrent two-qubit gates", par["two_qubit_mean_concurrent"]), ("qubit occupancy (busy qubit-time / qubits in use x critical path)", par["qubit_occupancy"]), ("layers", len(par["layers"])), ("independent blocks of qubits", par["independent_blocks"])]),
        r.kv(f"Stage {sid}: measurements and classical intervals", [("measurements", a["measurement"]["count"]), ("mid-circuit", a["measurement"]["mid_circuit"]), ("terminal", a["measurement"]["terminal"]), (f"measurement time, summed ({unit})", a["measurement"]["total_time"]),
                                                                  ("readout tail after the last gate", a["measurement"]["readout_tail"]), ("feed-forward dependencies (measurement → instruction)", a["measurement"]["feed_forward_count"]), ("target supports mid-circuit measurement", a["measurement"]["target_mid_circuit_measure"])], notes=[a["measurement"]["classical_note"]]),
        r.bars(f"Stage {sid}: two-qubit gates per qubit pair", list(hw["connectivity"]["pair_counts"].items())),
        r.kv(f"Stage {sid}: hardware-aware figures", [
            ("target", hw["target"]), (f"critical-path time" if tl["timed"] else "critical path (layers)", tl["total"]), ("physical qubits used / device", f"{hw['qubits_used']} / {hw['device_qubits']}" if hw["device_qubits"] else hw["qubits_used"]),
            ("two-qubit couplings used / coupling edges among used qubits", f"{hw['connectivity']['pairs_used']} / {round(hw['connectivity']['pairs_used'] / hw['connectivity']['edge_utilisation'])}" if hw["connectivity"]["edge_utilisation"] else hw["connectivity"]["pairs_used"]),
            ("calibration date", hw["calibration"]["date"]), ("calibration age (days)", hw["calibration"]["age_days"]), ("shortest T2 among qubits used (s)", hw["calibration"]["min_t2_used_s"]),
            ("sum of rated gate errors", err["sum"]), ("instructions with an error rate in the target", err["rated"]), ("without one", err["unrated"]), ("idle time / T2, summed over qubits", err["idle_over_t2"]), ("estimated success probability", err["estimated_success"]),
            ("idle removable by latest-start scheduling", idle["alap"]["reduction"]), ("most simultaneous two-qubit gates the couplings allow", hw["parallel_capacity"]["max_simultaneous_2q"])], estimate=True,
            notes=[err["note"], hw["contention"]["note"]]),
        r.table(f"Stage {sid}: bottlenecks", ["rule", "status", "value", "threshold", "evidence", "what it means"],
                [[b["title"], b["status"], b["value"], b["threshold"], b["evidence"], b["meaning"]] for b in a["bottlenecks"]], notes=["Every rule is listed with its value and threshold; \"triggered\" means the value crossed it."]),
        r.table(f"Stage {sid}: optimisation opportunities", ["from rule", "action", "what the profile can state", "evidence"], [[o["title"], o["action"], o["quantified"], o["evidence"]] for o in a["opportunities"]], empty="No rule triggered, so no opportunity is proposed."),
    ]
    rl = a["roofline"]
    axes = [["structure: depth per gate (1 = fully serial)", m["depth"] / max(1, m["gates"]), 0.8], ["connectivity: SWAPs per two-qubit gate", (m["swaps"] / m["two_qubit"]) if m["two_qubit"] else 0.0, THRESHOLDS["swap_share"]],
            ["scheduling: idle share of active time", idle["idle_share"], THRESHOLDS["idle_share"]], ["parallel utilisation of the roofline (1 = at the parallel-capacity roof)", rl.get("utilisation"), None],
            ["coherence headroom: wall T / critical-path T", (rl.get("headroom") or {}).get("coherence"), 1.0], ["error headroom: wall N / two-qubit gates", (rl.get("headroom") or {}).get("errors"), 1.0],
            ["error exposure: sum of rated errors (estimate)", err["sum"], THRESHOLDS["error_exposure"]], [("duration: critical-path time (s)" if tl["timed"] else "duration: critical path (layers)"), tl["total"], None]]
    out.append(r.table(f"Stage {sid}: resource-efficiency view", ["axis", "value", "line"], axes, estimate=True,
                       notes=["The roofline model and its assumptions are in the next section; headroom below 1 means a wall is crossed under those assumptions.", f"Limiting: {rl.get('limiting') or ('not available: ' + str(rl.get('reason')))}."]))
    out.append(r.text(f"Stage {sid}: quantum roofline", rl["model"], estimate=True, notes=[f"assumptions: f = {rl['assumptions']['coherence_fraction']}, s* = {rl['assumptions']['success_target']}"] + ([f"not available: {rl['reason']}"] if not rl["available"] else rl["caveats"])))
    if pe.get("available"):
        out.append(r.table(f"Stage {sid}: what each compiler pass changed", ["stage", "pass", "ms", "gates", "two-qubit", "depth", "Δ gates", "Δ two-qubit", "Δ depth", "Δ SWAPs"],
                           [[p["stage"], p["pass"], p["ms"], p["ops"], p["two_qubit"], p["depth"], p["delta"]["ops"], p["delta"]["two_qubit"], p["delta"]["depth"], p["delta"]["swaps"]] for p in pe["changed"]], empty="No pass changed the gate counts or depth."))
    return out


def reproducibility_section(r: Any, rep: dict[str, Any]) -> dict[str, Any]:
    h = rep["hashes"]
    return r.kv("Reproducibility", [("generated (UTC)", rep["generated_at"]), ("target", rep["target"]), ("source circuit hash", h["source_circuit"]), ("compiled circuit hash", h["compiled_circuit"]), ("target hash", h["target"]), ("calibration reference", h["target_calibration_ref"]),
                                    *[(f"version: {k}", v) for k, v in rep["versions"].items()], ("options", json.dumps(rep["options"], sort_keys=True)), ("seeds", json.dumps(rep["seeds"], sort_keys=True)), ("thresholds", json.dumps(rep["thresholds"], sort_keys=True))])


def to_html(rep: dict[str, Any]) -> str:
    """The report as one self-contained HTML page: the tables of :func:`report.to_html` plus the roofline and the
    per-qubit timelines as inline SVG (no scripts, no outside resources)."""
    from . import report as _r

    page = _r.to_html(rep)
    figs = "".join(f"<h2>{_html.escape(f['title'])}</h2>" + (f"<p><em>{_html.escape(f['caption'])}</em></p>" if f.get("caption") else "") + f["svg"] for f in rep.get("figures") or [])
    i = page.find("<h2>")
    return page + figs if i < 0 else page[:i] + figs + page[i:]


def save_report(rep: dict[str, Any], folder: Any, name: str) -> dict[str, str]:
    from pathlib import Path

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    h, j = folder / f"{name}-{stamp}.html", folder / f"{name}-{stamp}.json"
    h.write_text(to_html(rep), encoding="utf-8")
    j.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    return {"html": str(h), "json": str(j)}
