"""Compare runs: what changed in the graph, the setup, and the results.

Result distributions are compared with the total-variation distance
(TVD = ½ Σ |p − q|: 0 identical, 1 disjoint). Numeric outputs (energies,
phases, factors, trained values) are compared value by value.
"""

from __future__ import annotations

from typing import Any

#: Lists longer than this (optimisation histories, ...) are not diffed entry by entry.
MAX_LIST = 8


def distributions(result: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    """Normalised distributions in a run result: Counts terminals and unmeasured
    stages' final-state probabilities."""
    out: dict[str, dict[str, float]] = {}
    if not result:
        return out
    for term in result.get("results", []):
        value = term.get("value")
        if term.get("kind") in ("Counts", "Sink") and isinstance(value, dict) and value and all(isinstance(v, int | float) for v in value.values()):
            total = float(sum(value.values()))
            if total > 0:
                out[f"{term['node']}.{term['port']}"] = {k: v / total for k, v in sorted(value.items())}
    for stage in result.get("stages", []):
        probs = stage.get("probabilities")
        if probs:
            out[f"{stage['id']}.probabilities"] = dict(sorted(probs.items()))
    return out


def tvd(p: dict[str, float], q: dict[str, float]) -> float:
    return round(0.5 * sum(abs(p.get(k, 0.0) - q.get(k, 0.0)) for k in set(p) | set(q)), 6)


def numbers(result: dict[str, Any] | None) -> dict[str, float]:
    """Numeric leaves of non-distribution outputs, keyed ``node.port[.path]``."""
    out: dict[str, float] = {}

    def walk(prefix: str, v: Any) -> None:
        if isinstance(v, bool):
            return
        if isinstance(v, int | float):
            out[prefix] = float(v)
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(f"{prefix}.{k}", x)
        elif isinstance(v, list) and len(v) <= MAX_LIST:
            for i, x in enumerate(v):
                walk(f"{prefix}[{i}]", x)

    for term in (result or {}).get("results", []):
        if term.get("kind") == "Counts":
            continue
        walk(f"{term['node']}.{term['port']}", term.get("value"))
    return out


def graph_diff(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    """Nodes added/removed/changed (by id, with changed params) and edges added/removed/changed."""
    na = {n["id"]: n for n in (a or {}).get("nodes", [])}
    nb = {n["id"]: n for n in (b or {}).get("nodes", [])}
    changed = []
    for nid in sorted(set(na) & set(nb)):
        pa, pb = na[nid].get("params") or {}, nb[nid].get("params") or {}
        keys = sorted(k for k in set(pa) | set(pb) if pa.get(k) != pb.get(k))
        if na[nid].get("type") != nb[nid].get("type") or keys:
            changed.append({"id": nid, "type": nb[nid].get("type"), "params": [{"name": k, "a": pa.get(k), "b": pb.get(k)} for k in keys]})

    def ekey(e: dict[str, Any]) -> str:
        return f"{e['source']}.{e['sourcePort']}->{e['target']}.{e['targetPort']}"

    def extras(e: dict[str, Any]) -> dict[str, Any]:
        return {k: e[k] for k in ("modifiers", "qubit_map") if e.get(k)}

    ea = {ekey(e): e for e in (a or {}).get("edges", [])}
    eb = {ekey(e): e for e in (b or {}).get("edges", [])}
    return {
        "nodes_added": sorted(set(nb) - set(na)),
        "nodes_removed": sorted(set(na) - set(nb)),
        "nodes_changed": changed,
        "edges_added": sorted(set(eb) - set(ea)),
        "edges_removed": sorted(set(ea) - set(eb)),
        "edges_changed": [{"edge": k, "a": extras(ea[k]), "b": extras(eb[k])} for k in sorted(set(ea) & set(eb)) if extras(ea[k]) != extras(eb[k])],
    }


def _changed(a: dict[str, Any] | None, b: dict[str, Any] | None) -> list[dict[str, Any]]:
    a, b = a or {}, b or {}
    return [{"name": k, "a": a.get(k), "b": b.get(k)} for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]


def run_diff(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    da, db = distributions(a.get("result")), distributions(b.get("result"))
    xa, xb = numbers(a.get("result")), numbers(b.get("result"))
    return {
        "a": a["id"],
        "b": b["id"],
        "same_ir": a["ir_hash"] == b["ir_hash"],
        "graph": graph_diff(a.get("graph"), b.get("graph")),
        "config": _changed(a.get("config"), b.get("config")),
        "versions": _changed(a.get("versions"), b.get("versions")),
        "distributions": [
            {"key": k, "tvd": tvd(da[k], db[k]) if k in da and k in db else None, "in": "both" if k in da and k in db else ("a" if k in da else "b")}
            for k in sorted(set(da) | set(db))
        ],
        "values": [
            {"key": k, "a": xa.get(k), "b": xb.get(k), "delta": (xb[k] - xa[k]) if k in xa and k in xb else None}
            for k in sorted(set(xa) | set(xb))
            if xa.get(k) != xb.get(k)
        ],
    }
