"""Compiler Observatory: what each pass of Studio's compiler did to the workload, how long it took, how
configurations compare, and rule-based recommendations that cite their evidence."""

from __future__ import annotations

import difflib
import platform
import time
import tracemalloc
from typing import Any

#: The spec's stages, and the Qiskit passes that belong to each (by pass name: Qiskit's callback does not
#: say which stage of the pass manager a pass ran in, so a pass used in several stages is listed once).
PHASES: dict[str, set[str]] = {
    "initialisation": {"UnitarySynthesis", "HighLevelSynthesis", "Unroll3qOrMore", "ElidePermutations", "RemoveDiagonalGatesBeforeMeasure", "RemoveResetInZeroState", "OptimizeSwapBeforeMeasure", "SplitBlocks"},
    "layout": {"SetLayout", "TrivialLayout", "DenseLayout", "SabreLayout", "VF2Layout", "FullAncillaAllocation", "EnlargeWithAncilla", "ApplyLayout", "SabrePreLayout"},
    "routing": {"SabreSwap", "BasicSwap", "LookaheadSwap", "StochasticSwap", "VF2PostLayout", "CheckMap", "BarrierBeforeFinalMeasurements"},
    "translation": {"BasisTranslator", "GatesInBasis", "UnrollCustomDefinitions", "Decompose"},
    "optimisation": {"Optimize1qGatesDecomposition", "CommutativeCancellation", "ConsolidateBlocks", "InverseCancellation", "RemoveIdentityEquivalent", "Collect2qBlocks", "Collect1qRuns",
                     "OptimizeCliffordT", "ContractIdleWiresInControlFlow", "Optimize1qGatesSimpleCommutation", "CommutativeInverseCancellation"},
    "scheduling": {"ALAPScheduleAnalysis", "ASAPScheduleAnalysis", "PadDelay", "PadDynamicalDecoupling", "ConstrainedReschedule", "TimeUnitConversion", "InstructionDurationCheck", "ValidatePulseGates"},
}
SPEC_STAGES = ["parsing", "semantic analysis", "IR generation", "initialisation", "layout", "routing", "translation", "optimisation", "scheduling", "code generation"]
#: Where the first three and the last happen in Studio, outside the pass manager.
STUDIO_STAGES = {"parsing": "Build Factory (graph → DAG)", "semantic analysis": "Build Factory validation (ports, widths)", "IR generation": "Build Factory → IR qstudio-ir/v0.4, assembled into fragments", "code generation": "OpenQASM 3 / Python export of the compiled circuit"}


def phase_of(name: str) -> str:
    for ph, names in PHASES.items():
        if name in names:
            return ph
    return "analysis / other"


def _opts(payload: Any) -> dict[str, Any]:
    p = payload or {}
    return {"target": p.get("target") or "backend:menos", "level": int(p.get("level") if p.get("level") not in (None, "") else 1), "compiler": p.get("compiler") or "qiskit"}


def _fmt_counts(d: dict[str, int] | None) -> str:
    return ", ".join(f"{k}+{v}" if not k.startswith("-") else f"{k}{v}" for k, v in (d or {}).items())


def pipeline(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    o = _opts(payload)
    w = sdk.workload.stages(payload, o["target"], optimization_level=o["level"], compiler=o["compiler"], snapshots=True)
    sections = []
    for st in w["stages"]:
        passes = st["passes"]
        seen = {phase_of(p["pass"]) for p in passes if p["kind"] != "unobserved"}
        stage_rows = []
        for name in SPEC_STAGES:
            if name in STUDIO_STAGES:
                stage_rows.append([name, "present (in Studio, before the compiler)", STUDIO_STAGES[name]])
            elif o["compiler"] == "pytket" and any(p["stage"] == "tket" for p in passes) and name == "optimisation":
                stage_rows.append([name, "present", "TKET passes"])
            else:
                ps = [p["pass"] for p in passes if phase_of(p["pass"]) == name]
                stage_rows.append([name, "present" if name in seen else "not present in this compile", ", ".join(dict.fromkeys(ps)) or "—"])
        sections.append(r.table(f"Stage {st['id']}: the spec's stages", ["stage", "in this compile", "passes (grouped by name)"], stage_rows))
        rows = [[p["index"], p["pass"], p["stage"], phase_of(p["pass"]), p["kind"], p["ms"], p.get("ops"), p.get("two_qubit"), p.get("depth"), p.get("swaps"),
                 _fmt_counts(p.get("added")), ", ".join(f"{k}−{v}" for k, v in (p.get("removed") or {}).items())] for p in passes]
        sections.append(r.table(f"Stage {st['id']}: every pass, in order", ["#", "pass", "compiler", "stage (by name)", "kind", "ms", "ops", "2-qubit", "depth", "SWAPs", "added", "removed"], rows))
        prev = sdk.circuit.to_qasm3(st["source"]) if st["source"] is not None else ""
        diffs = []
        for p in passes:
            snap = p.get("snapshot")
            if not snap:
                continue
            d = "".join(difflib.unified_diff(prev.splitlines(True), snap.splitlines(True), "before", f"after {p['pass']}", n=1))
            diffs.append(f"### {p['index']} {p['pass']}\n{d[:6000]}")
            prev = snap
        sections.append(r.code(f"Stage {st['id']}: the circuit after each change (diffs; export any step from here)", "\n".join(diffs) or "No pass changed the circuit."))
        sections.append(r.code(f"Stage {st['id']}: compiled", sdk.circuit.to_qasm3(st["compiled"])))
    return r.report(f"Compile pipeline for {o['target']} (level {o['level']}, {o['compiler']})", sections,
                    notes=["Measured during this compile. Stages are assigned by pass name; Qiskit does not report which pass-manager stage ran a pass.",
                           "Per-instruction provenance through Qiskit's passes is not available (passes do not keep instruction identity); the diffs show where each change happened."],
                    data={"passes": [st["passes"] for st in w["stages"]]})


def performance(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    o = _opts(payload)
    w = sdk.workload.stages(payload, o["target"], optimization_level=o["level"], compiler=o["compiler"])
    sections = []
    for st in w["stages"]:
        if st["source"] is None:
            continue
        tracemalloc.start()
        t0 = time.perf_counter()
        out = sdk.compiler.compile(st["source"], o["target"], optimization_level=o["level"], compiler=o["compiler"], on_pass=lambda rec: None)
        wall = (time.perf_counter() - t0) * 1000
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        ms_in, ms_out = out["source_metrics"], out["metrics"]
        sections.append(r.kv(f"Stage {st['id']}", [("compile time (ms, wall)", round(wall, 2)), ("compile time (ms, Studio's own)", out["compile_ms"]), ("peak Python memory during the compile (bytes)", peak),
                                                   ("gates before → after", f"{ms_in['gates']} → {ms_out['gates']}"), ("two-qubit before → after", f"{ms_in['two_qubit_gates']} → {ms_out['two_qubit_gates']}"),
                                                   ("depth before → after", f"{ms_in['depth']} → {ms_out['depth']}"), ("SWAPs", ms_out.get("swaps"))]))
        passes = [p for p in out["passes"] or [] if p["kind"] != "unobserved"]
        top = sorted(passes, key=lambda p: -p["ms"])[:15]
        sections.append(r.bars(f"Stage {st['id']}: slowest passes", [(f"{p['index']} {p['pass']}", p["ms"]) for p in top], unit="ms"))
        by_phase: dict[str, float] = {}
        for p in passes:
            by_phase[phase_of(p["pass"])] = by_phase.get(phase_of(p["pass"]), 0.0) + p["ms"]
        sections.append(r.bars(f"Stage {st['id']}: time by stage", sorted(by_phase.items(), key=lambda kv: -kv[1]), unit="ms"))
        sections.append(r.table(f"Stage {st['id']}: counts after each changing pass", ["#", "pass", "ops", "2-qubit", "depth", "SWAPs"],
                                [[p["index"], p["pass"], p.get("ops"), p.get("two_qubit"), p.get("depth"), p.get("swaps")] for p in passes if p.get("added") or p.get("removed")]))
    import qiskit

    machine = [("system", platform.platform()), ("processor", platform.processor() or platform.machine()), ("CPUs", __import__("os").cpu_count()), ("Python", platform.python_version()), ("Qiskit", qiskit.__version__)]
    sections.append(r.kv("Measured on", machine))
    return r.report("Compiler performance", sections, notes=["Times are wall-clock on this machine for this compile, not a benchmark. Memory is Python's own allocations during the compile (tracemalloc), not the process size."])


def lab(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    p = payload or {}
    targets = [t.strip() for t in str(p.get("targets") or "backend:menos").split(",") if t.strip()]
    levels = [int(x) for x in str(p.get("levels") or "0,1,2,3").split(",") if x.strip()]
    compilers = [c.strip() for c in str(p.get("compilers") or "qiskit").split(",") if c.strip()]
    routings = [x.strip() for x in str(p.get("routing") or "").split(",") if x.strip()] or [None]
    configs = [(t, lv, c, ro) for t in targets for lv in levels for c in compilers for ro in routings]
    if len(configs) > 40:
        raise ValueError(f"{len(configs)} configurations: choose at most 40")
    w = sdk.workload.stages(payload, targets[0])
    src = next((s["source"] for s in w["stages"] if s["source"] is not None), None)
    if src is None:
        raise ValueError("no compiled stage to compare")
    rows = []
    for t, lv, c, ro in configs:
        try:
            out = sdk.compiler.compile(src, t, optimization_level=lv, compiler=c, options={"routing_method": ro} if ro and c == "qiskit" else None, seed=int(p.get("seed") or 1234))
            check = sdk.verify.compiled_matches(src, out["circuit"])
            m = out["metrics"]
            rows.append([t, lv, c, ro or "default", m["gates"], m["two_qubit_gates"], m["depth"], m.get("swaps"), out["compile_ms"], check.get("passed")])
        except Exception as exc:  # noqa: BLE001 - a configuration that does not compile is a result too
            rows.append([t, lv, c, ro or "default", None, None, None, None, None, f"refused: {str(exc)[:120]}"])
    ok = [x for x in rows if isinstance(x[5], int)]
    best = min(ok, key=lambda x: (x[5], x[6])) if ok else None
    sections = [r.table("Configurations (each one compiled now)", ["target", "level", "compiler", "routing", "gates", "2-qubit", "depth", "SWAPs", "compile ms", "same operation"], rows)]
    if best:
        sections.append(r.kv("Fewest two-qubit gates (then depth)", [("target", best[0]), ("level", best[1]), ("compiler", best[2]), ("routing", best[3]), ("two-qubit", best[5]), ("depth", best[6])]))
    return r.report("Optimisation laboratory", sections, notes=["'same operation' is Studio's compile check of each result against the source (exact up to 10 qubits)."])


def recommend(ctx: Any, payload: Any) -> dict[str, Any]:
    """Rules with measured evidence. A rule fires only on numbers from this compile."""
    sdk = ctx.sdk
    r = sdk.report
    o = _opts(payload)
    w = sdk.workload.stages(payload, o["target"], optimization_level=o["level"], compiler=o["compiler"])
    t = sdk.qtd.get(o["target"])
    basis = [i["name"] for i in t.get("instructions") or []] or None
    recs = []
    for st in w["stages"]:
        if st["source"] is None:
            continue
        mi = sdk.circuit.metrics(st["source"], basis=basis)
        mo = sdk.circuit.metrics(st["compiled"], basis=basis)
        passes = st["passes"]
        sid = st["id"]
        swaps_added = sum((p.get("added") or {}).get("swap", 0) for p in passes)
        cx_from_swaps = mo["two_qubit"] - mi["two_qubit"]
        if mi["two_qubit"] and swaps_added and swaps_added / max(1, mi["two_qubit"]) >= 0.5:
            recs.append(["excessive SWAPs", sid, f"routing added {swaps_added} SWAP(s) to {mi['two_qubit']} two-qubit gate(s)", "each SWAP is three two-qubit gates on most targets",
                         "try routing_method sabre or lookahead in the Optimisation lab, a higher level, or qubits that are better connected for this circuit"])
        layouts = [p["pass"] for p in passes if phase_of(p["pass"]) == "layout"]
        if "TrivialLayout" in layouts and swaps_added:
            recs.append(["poor mapping", sid, f"TrivialLayout ran and {swaps_added} SWAP(s) followed", "the trivial layout ignores which pairs interact", "use a level ≥ 1 (SabreLayout / VF2Layout)"])
        if mi["gates"] and mo["gates"] / mi["gates"] >= 3:
            recs.append(["decomposition overhead", sid, f"{mi['gates']} gates became {mo['gates']} ({mo['gates'] / mi['gates']:.1f}×)", "instructions outside the target's set are translated", f"use native instructions where you can ({', '.join(mi.get('not_native', [])) or 'none listed'} are not native)"])
        if mi["depth"] and mo["depth"] / mi["depth"] >= 2:
            recs.append(["excess depth", sid, f"depth {mi['depth']} became {mo['depth']}", "deeper circuits are exposed to more decoherence on hardware", "compare levels 2 and 3 in the lab"])
        if mi["multi_qubit"]:
            recs.append(["expensive multi-qubit decompositions", sid, f"{mi['multi_qubit']} gate(s) on 3+ qubits; two-qubit count went {mi['two_qubit']} → {mo['two_qubit']}", "a 3-qubit gate decomposes into several two-qubit gates", "check whether a cheaper construction (fewer controls, relative-phase gates) is acceptable"])
        if basis and mi.get("native_ratio") is not None and mi["native_ratio"] < 0.5:
            recs.append(["poor native-instruction compatibility", sid, f"{mi['native_ratio'] * 100:.0f}% of the source's operations are native to {o['target']}", "everything else is translated", "write circuits in the target's instructions or pick a target that has them"])
        if o["level"] < 3:
            alt = sdk.compiler.compile(st["source"], o["target"], optimization_level=3)
            gain = mo["two_qubit"] - alt["metrics"]["two_qubit_gates"]
            if gain > 0:
                recs.append(["redundant operations", sid, f"level 3 gives {alt['metrics']['two_qubit_gates']} two-qubit gates instead of {mo['two_qubit']}", "the current level leaves cancellable or mergeable gates", "compile at level 3"])
        sched = sdk.circuit.schedule(st["compiled"], t)
        if sched["unit"] == "seconds" and sched["total"]:
            idle = sum(q["idle"] for q in sched["per_qubit"].values())
            busy = sum(q["busy"] for q in sched["per_qubit"].values())
            if busy and idle / (idle + busy) >= 0.5:
                recs.append(["inefficient scheduling", sid, f"qubits are idle {idle / (idle + busy) * 100:.0f}% of their active time ({idle:.3g} s idle)", "idle qubits decohere", "reorder independent operations, or try dynamical decoupling where the target supports it"])
        _ = cx_from_swaps
    return r.report("Recommendations", [r.table("What the measurements suggest", ["finding", "stage", "evidence (measured)", "why it matters", "what could help"], recs, empty="No rule fired: nothing in this compile crossed a threshold.")],
                    notes=["Deterministic rules on this compile's numbers; thresholds: SWAPs ≥ 0.5 per two-qubit gate, 3× gate growth, 2× depth growth, < 50% native, ≥ 50% idle."])


HARNESS_PASSES = ["Optimize1qGatesDecomposition", "CommutativeCancellation", "InverseCancellation", "RemoveIdentityEquivalent", "ConsolidateBlocks"]


def pass_harness(ctx: Any, payload: Any) -> dict[str, Any]:
    """Apply chosen passes after Studio's compile, verify the result is the same operation, compare metrics."""
    from qiskit.circuit.library import CXGate, CZGate
    from qiskit.transpiler import PassManager
    from qiskit.transpiler import passes as qp

    sdk = ctx.sdk
    r = sdk.report
    o = _opts(payload)
    names = [n.strip() for n in str((payload or {}).get("passes") or "Optimize1qGatesDecomposition,CommutativeCancellation").split(",") if n.strip()]
    unknown = [n for n in names if n not in HARNESS_PASSES]
    if unknown:
        raise ValueError(f"unknown pass {unknown[0]}; available: {', '.join(HARNESS_PASSES)}")
    t = sdk.qtd.get(o["target"])
    basis = [i["name"] for i in t.get("instructions") or []] or None
    built = []
    for n in names:
        if n == "Optimize1qGatesDecomposition":
            built.append(qp.Optimize1qGatesDecomposition(basis=basis))
        elif n == "InverseCancellation":
            built.append(qp.InverseCancellation([CXGate(), CZGate()]))
        elif n == "ConsolidateBlocks":
            built.extend([qp.Collect2qBlocks(), qp.ConsolidateBlocks(basis_gates=basis), qp.UnitarySynthesis(basis_gates=basis)])
        else:
            built.append(getattr(qp, n)())
    w = sdk.workload.stages(payload, o["target"], optimization_level=o["level"])
    rows = []
    for st in w["stages"]:
        before = st["compiled"]
        t0 = time.perf_counter()
        after = PassManager(built).run(before)
        ms = (time.perf_counter() - t0) * 1000
        eq = sdk.verify.compiled_matches(st["source"], after) if st["source"] is not None else {"passed": None}
        mb, ma = sdk.circuit.metrics(before), sdk.circuit.metrics(after)
        rows.append([st["id"], mb["gates"], ma["gates"], mb["two_qubit"], ma["two_qubit"], mb["depth"], ma["depth"], round(ms, 2), eq.get("passed"), eq.get("method")])
    return r.report("Pass harness", [r.table("After Studio's compile, then " + " → ".join(names), ["stage", "gates before", "after", "2-qubit before", "after", "depth before", "after", "ms", "same operation", "check"], rows)],
                    notes=["The result is checked against the workflow's source circuit with Studio's compile check.", "Passes contributed by other extensions (compilerPasses) are not run here in this version."])
