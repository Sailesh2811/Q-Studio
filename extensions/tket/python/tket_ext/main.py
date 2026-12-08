"""TKET: optimise the open workflow's circuits with pytket passes, compile them with Studio's pytket compiler,
and compare with Qiskit; every result is checked against its source."""

from __future__ import annotations

import json
from typing import Any


def _p(payload: Any, key: str, default: Any = None) -> Any:
    v = (payload or {}).get(key)
    return default if v in (None, "") else v


def optimise(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    passes = [x.strip() for x in str(_p(payload, "passes", "FullPeepholeOptimise")).split(",") if x.strip()]
    w = sdk.workload.stages(payload, "backend:menos", optimization_level=0)
    sections = []
    for st in w["stages"]:
        src = st["source"]
        if src is None:
            continue
        out = sdk.interop.tket_optimise(src, passes)
        qc = out["circuit"]
        a, b = sdk.circuit.metrics(src), sdk.circuit.metrics(qc)
        same = None
        if src.num_qubits <= 12:
            x, y = src.remove_final_measurements(inplace=False), qc.remove_final_measurements(inplace=False)
            same = sdk.verify.equivalent(x, y)["equivalent"]
        rows = [[k, a[k], b[k]] for k in ("gates", "two_qubit", "depth", "measurements")]
        sections += [r.table(f"Stage {st['id']}: before and after", ["", "source", "after TKET"], rows),
                     r.kv(f"Stage {st['id']}: check", [("passes", ", ".join(f"{x['pass']} ({'changed' if x['changed'] else 'no change'})" for x in out["applied"])), ("same operation (exact unitary, ≤ 12 qubits)", same)]),
                     r.code(f"Stage {st['id']}: OpenQASM 3 after TKET", sdk.circuit.to_qasm3(qc)),
                     r.code(f"Stage {st['id']}: TKET JSON", json.dumps(out["tket_json"])[:20000])]
    return r.report("TKET optimisation", sections, notes=[f"pytket passes available: {', '.join(sdk.interop.TKET_PASSES)}."])


def compare(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    target = _p(payload, "target", "sdk:fake_manila")
    level = int(_p(payload, "level", 2))
    rows, checks = [], []
    for comp in ("qiskit", "pytket"):
        w = sdk.workload.stages(payload, target, optimization_level=level, compiler=comp)
        for st in w["stages"]:
            m = sdk.circuit.metrics(st["compiled"])
            rows.append([st["id"], comp, m["gates"], m["two_qubit"], m["depth"], m.get("swaps"), st["compile"].get("compile_ms") or st["compile"].get("ms")])
            if st["source"] is not None:
                c = sdk.verify.compiled_matches(st["source"], st["compiled"])
                checks.append([st["id"], comp, c.get("passed"), c.get("method"), c.get("reason")])
    return r.report(f"Qiskit and TKET for {target} (level {level})", [r.table("Compiled", ["stage", "compiler", "gates", "two-qubit", "depth", "SWAPs", "compile ms"], rows),
                                                                      r.table("Each compile against its source", ["stage", "compiler", "same operation", "method", "reason"], checks)],
                    notes=["Both compiles are Studio's own (qstudio_compile); the level maps to each compiler's preset."])
