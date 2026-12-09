"""Compiler Observatory: every stage and pass of Studio's compiler on the open workflow, measured on a real compile.

Thin by design: the analysis lives in ``qaulium_sdk.passes``; this module asks the SDK for the compiled workload,
calls those functions and lays the answers out as reports."""

from __future__ import annotations

import platform
from typing import Any


def _opts(payload: Any) -> dict[str, Any]:
    p = payload or {}
    lv = p.get("level")
    return {"target": p.get("target") or "backend:menos", "level": int(lv if lv not in (None, "") else 1), "compiler": p.get("compiler") or "qiskit", "seed": int(p.get("seed") or 1234)}


def _basis(sdk: Any, target: str) -> list[str] | None:
    return [i["name"] for i in sdk.qtd.get(target).get("instructions") or []] or None


def _workload(sdk: Any, payload: Any, o: dict[str, Any], snapshots: bool = False) -> list[dict[str, Any]]:
    return list(sdk.workload.stages(payload, o["target"], optimization_level=o["level"], compiler=o["compiler"], snapshots=snapshots)["stages"])


def _check(sdk: Any, st: dict[str, Any]) -> dict[str, Any] | None:
    if st["source"] is None:
        return None
    try:
        return dict(sdk.verify.compiled_matches(st["source"], st["compiled"]))
    except Exception as exc:  # noqa: BLE001 - above the exact-check size, or a circuit the check cannot read
        return {"passed": None, "method": f"not checked: {str(exc)[:100]}"}


def _kib(n: int | None) -> float | None:
    return None if n is None else round(n / 1024, 1)


def _counts(d: dict[str, int] | None, sign: str) -> str:
    return ", ".join(f"{k}{sign}{v}" for k, v in (d or {}).items())


# -- pipeline -----------------------------------------------------------------------------------------------------


def pipeline(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    o = _opts(payload)
    graph = ((payload or {}).get("workflow") or {}).get("graph")
    try:
        ir_doc = sdk.ir.build(graph) if isinstance(graph, dict) else None
    except Exception as exc:  # noqa: BLE001 - the IR is context; the compile below stands without it
        ctx.log(f"IR not built: {exc}", "warn")
        ir_doc = None
    t = sdk.qtd.get(o["target"])
    basis = _basis(sdk, o["target"])
    sections, pipelines = [], []
    for st in _workload(sdk, payload, o, snapshots=True):
        if st["source"] is None:
            continue
        sid = st["id"]
        recs = st["passes"]
        try:
            sched = sdk.circuit.schedule(st["compiled"], t)
        except Exception:  # noqa: BLE001
            sched = None
        chk = _check(sdk, st)
        pl = P.pipeline(st["source"], st["compiled"], recs, nodes=st["nodes"], spans=st["spans"], ir_ops=st["ops"], ir_doc=ir_doc, qtd=t, schedule=sched, check=chk)
        pipelines.append({"id": sid, **pl})
        rows = []
        for s in pl["stages"]:
            si, so = s.get("stats_in") or {}, s.get("stats_out") or {}
            rows.append([s["title"], "yes" if s["present"] else "not present in this compile", len(s["passes"]), s["ms"], so.get("ops"), so.get("two_qubit"), so.get("depth"), so.get("swaps"), "; ".join(s.get("notes") or [])[:200]])
        sections.append(r.table(f"Stage {sid}: the nine pipeline stages", ["stage", "ran", "passes", "ms", "ops after", "2-qubit after", "depth after", "SWAPs after", "notes"], rows))
        phases = P.phase_of_record(recs)
        sections.append(r.table(f"Stage {sid}: every compiler pass, in order", ["#", "pass", "compiler", "pipeline stage", "kind", "ms", "ops", "2-qubit", "depth", "SWAPs", "added", "removed"],
                                [[p["index"], p["pass"], p["stage"], ph, p["kind"], p["ms"], p.get("ops"), p.get("two_qubit"), p.get("depth"), p.get("swaps"), _counts(p.get("added"), "+"), _counts(p.get("removed"), "−")] for p, ph in zip(recs, phases, strict=True)]))
        hist = P.history(recs)
        sections.append(r.table(f"Stage {sid}: instruction transformation history (passes that added or removed instructions)", ["#", "pass", "pipeline stage", "ms", "ops", "2-qubit", "depth", "added", "removed"],
                                [[h["index"], h["pass"], h["phase"], h["ms"], h["ops"], h["two_qubit"], h["depth"], _counts(h["added"], "+"), _counts(h["removed"], "−")] for h in hist], empty="No pass changed any gate count."))
        tl = P.gate_timeline(recs, P.stats(st["source"])["gate_counts"])
        sections.append(r.table(f"Stage {sid}: gate counts after each change", ["gate", *tl["columns"]], tl["rows"]))
        sections.append(r.table(f"Stage {sid}: before and after (source against compiled)", ["gate", "source", "compiled", "change"], P.gate_delta(st["source"], st["compiled"])))
        sections.append(r.code(f"Stage {sid}: source → target diff (OpenQASM 3)", next((s["diff"] for s in pl["stages"] if s["id"] == "executable"), "") or "The compiled circuit is the same text as the source."))
    notes = ["Measured on a compile that ran now (the workflow is not run). Pipeline stages after the Build Factory are assigned from pass order and name: Qiskit does not report which part of its pass manager ran a pass.",
             "The compiler records the circuit text only after passes that changed gate counts, and up to 2,000 operations; a stage that only relabels qubits shows no text change."]
    return r.report(f"Compile pipeline for {o['target']} (level {o['level']}, {o['compiler']})", sections, notes=notes, data={"pipelines": pipelines, "target": o["target"], "level": o["level"], "compiler": o["compiler"]})


# -- qubit mapping, provenance, SWAPs ------------------------------------------------------------------------------


def mapping(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    o = _opts(payload)
    basis = _basis(sdk, o["target"])
    sections = []
    for st in _workload(sdk, payload, o, snapshots=True):
        if st["source"] is None:
            continue
        sid = st["id"]
        prov = P.provenance(st["source"], st["compiled"], st["passes"], basis=basis, spans=st["spans"])
        lay = prov["layout"]
        if lay:
            sections.append(r.table(f"Stage {sid}: logical to physical qubits", ["logical qubit", "physical qubit (initial)", "state ends on physical qubit (after routing)"],
                                    [[v, p, next((t for q, t in enumerate(lay["final"]) if q == p), None)] for v, p in enumerate(lay["initial"]) if v < lay["input_qubits"]],
                                    notes=["the last column is the routing permutation Qiskit reports: where the state that started on that physical qubit ends"]))
        else:
            sections.append(r.text(f"Stage {sid}: logical to physical qubits", "No qubit placement was recorded for this compile (the target has no coupling map to place on)."))
        sa = P.swap_analysis(st["passes"], st["source"], st["compiled"], prov)
        sections.append(r.kv(f"Stage {sid}: SWAP insertion", [("SWAPs in the source", sa["source_swaps"]), ("SWAPs inserted by passes", sa["swaps_inserted_by_passes"]), ("two-qubit gates: source → compiled", f"{sa['two_qubit_source']} → {sa['two_qubit_compiled']}"),
                                                           ("two-qubit overhead", sa["two_qubit_overhead"]), ("ratio compiled / source", sa["overhead_ratio"])]))
        if sa["per_pass"]:
            sections.append(r.table(f"Stage {sid}: SWAPs by pass", ["#", "pass", "SWAPs added", "SWAPs removed"], [[p["index"], p["pass"], p["added"], p["removed"]] for p in sa["per_pass"]]))
        sections.append(r.table(f"Stage {sid}: SWAPs the router inserted (reconstructed)", ["physical qubits", "logical qubits", "inserted before source instruction", "compiled instructions it became"],
                                [[s["physical"], s["logical"], s["before"], f"{s['compiled_count']}: " + ", ".join(s["compiled"][:3])] for s in prov["routing_swaps"]], empty="No SWAP the router inserted was found between the circuit before translation and the source."))
        if sa["per_pair"]:
            sections.append(r.bars(f"Stage {sid}: SWAPs per physical pair", [(k, float(v)) for k, v in sa["per_pair"]]))
        sections.append(r.kv(f"Stage {sid}: how complete the instruction mapping is", [("source instructions", prov["source_ops"]), ("compiled instructions", prov["compiled_ops"]), ("kept (one for one)", prov["kept"]), ("translated (one to several, or renamed)", prov["translated"]),
                                                                                       ("eliminated or merged", prov["eliminated"]), ("compiled instructions attributed", f"{prov['compiled_attributed']} of {prov['compiled_ops']}"),
                                                                                       ("not attributed (before translation, compiled)", f"{prov['unattributed_before_translation']}, {prov['unattributed_compiled']}"), ("circuit before translation used", prov["pre_translation"])],
                                notes=[prov["note"]]))
        sections.append(r.table(f"Stage {sid}: source instruction → compiled instructions", ["#", "source instruction", "workflow node", "logical", "physical (initial)", "SWAPs inserted before", "compiled instructions", "count", "status"],
                                [[x["index"], x["op"], x["node"], x["logical"], x["physical"], x["routing_swaps_before"], ", ".join(x["compiled"][:6]), x["compiled_count"], x["status"]] for x in prov["rows"][:400]]))
    return r.report("Qubit mapping and instruction provenance", sections, notes=["Qubit placement and the pass records are exact. The instruction-to-instruction mapping is reconstructed by dependency-ordered alignment because Qiskit's passes keep no instruction identity; the completeness table says how much it could place."])


# -- dependency analysis ------------------------------------------------------------------------------------------


def dependency(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    o = _opts(payload)
    sections = []
    for st in _workload(sdk, payload, o):
        if st["source"] is None:
            continue
        sid = st["id"]
        a, b = P.dependency(st["source"]), P.dependency(st["compiled"])
        sections.append(r.table(f"Stage {sid}: dependency structure", ["measure", "source", "compiled"], [
            ["operations", a["operations"], b["operations"]], ["DAG edges", a["dag_edges"], b["dag_edges"]], ["layers (parallel steps)", a["layers"], b["layers"]], ["critical path (operations)", a["critical_path_length"], b["critical_path_length"]],
            ["widest layer", a["max_parallelism"], b["max_parallelism"]], ["mean operations per layer", a["mean_parallelism"], b["mean_parallelism"]], ["independent qubit groups", len(a["independent_groups"]), len(b["independent_groups"])]]))
        sections.append(r.bars(f"Stage {sid}: source, operations per layer (first 40 layers)", [(f"layer {i}", float(w)) for i, w in enumerate(a["layer_widths"][:40])]))
        sections.append(r.bars(f"Stage {sid}: compiled, operations per layer (first 40 layers)", [(f"layer {i}", float(w)) for i, w in enumerate(b["layer_widths"][:40])]))
        sections.append(r.table(f"Stage {sid}: compiled critical path (one longest dependency chain)", ["position", "instruction index", "instruction"], [[i, c["index"], c["name"]] for i, c in enumerate(b["critical_path"][:200])]))
        sections.append(r.table(f"Stage {sid}: qubit pairs that interact (source logical, compiled physical)", ["source pair", "source gates", "compiled pair", "compiled gates"],
                                [[(a["interactions"][i][0] if i < len(a["interactions"]) else None), (a["interactions"][i][1] if i < len(a["interactions"]) else None),
                                  (b["interactions"][i][0] if i < len(b["interactions"]) else None), (b["interactions"][i][1] if i < len(b["interactions"]) else None)] for i in range(max(len(a["interactions"]), len(b["interactions"])))]))
        sections.append(r.kv(f"Stage {sid}: independent qubit groups", [("source", a["independent_groups"]), ("compiled", b["independent_groups"])],
                             notes=["qubits in different groups never interact, so their operations can be scheduled independently"]))
    return r.report("Dependency analysis", sections, notes=["Computed from the circuits' dependency DAGs (Qiskit's DAG of the source and of the compiled circuit)."])


# -- performance --------------------------------------------------------------------------------------------------


def performance(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    o = _opts(payload)
    repeats = max(1, min(int((payload or {}).get("repeats") or 3), 10))
    sections = []
    for st in _workload(sdk, payload, o):
        if st["source"] is None:
            continue
        sid = st["id"]
        m = P.measure_compile(sdk, st["source"], o["target"], level=o["level"], compiler=o["compiler"], repeats=repeats, seed=o["seed"])
        res = m["result"]
        si, so = res["source_metrics"], res["metrics"]
        sections.append(r.kv(f"Stage {sid}: this configuration", [("compile time, wall (ms): min / median / max over fresh compiles", f"{m['wall_ms']['min']} / {m['wall_ms']['median']} / {m['wall_ms']['max']} ({m['wall_ms']['runs']} runs)"),
                                                                 ("compile time, Studio's own (ms, median)", m["studio_ms_median"]), ("peak Python allocations during one compile (KiB, tracemalloc)", _kib(m["peak_python_bytes"])),
                                                                 ("process size before / after (MiB, RSS)", f"{m['rss_before'] / 2**20:.1f} / {m['rss_after'] / 2**20:.1f}" if m["rss_before"] else None),
                                                                 ("gates before → after", f"{si['gates']} → {so['gates']}"), ("two-qubit before → after", f"{si['two_qubit_gates']} → {so['two_qubit_gates']}"),
                                                                 ("depth before → after", f"{si['depth']} → {so['depth']}"), ("SWAPs", so.get("swaps"))]))
        passes = [p for p in res["passes"] or [] if p["kind"] != "unobserved"]
        sections.append(r.bars(f"Stage {sid}: slowest passes", [(f"{p['index']} {p['pass']}", p["ms"]) for p in sorted(passes, key=lambda p: -p["ms"])[:15]], unit="ms"))
        sections.append(r.bars(f"Stage {sid}: time by pipeline stage", P.phase_times(passes), unit="ms"))
        if o["compiler"] == "qiskit":
            rows = []
            for lv in range(4):
                mm = P.measure_compile(sdk, st["source"], o["target"], level=lv, compiler="qiskit", repeats=max(1, repeats - 1), seed=o["seed"])
                x = mm["result"]["metrics"]
                rows.append([lv, x["gates"], x["two_qubit_gates"], x["depth"], x.get("swaps"), mm["wall_ms"]["median"], _kib(mm["peak_python_bytes"])])
            sections.append(r.table(f"Stage {sid}: optimisation levels compared (each compiled now)", ["level", "gates", "2-qubit", "depth", "SWAPs", "compile ms (median)", "peak Python KiB"], rows))
    import qiskit

    sections.append(r.kv("Measured on", [("system", platform.platform()), ("processor", platform.processor() or platform.machine()), ("CPUs", __import__("os").cpu_count()), ("Python", platform.python_version()), ("Qiskit", qiskit.__version__)]))
    return r.report("Compiler performance and memory", sections, notes=["Times are wall-clock on this machine for these compiles, not a benchmark. Memory: tracemalloc counts Python allocations during one extra compile; RSS is the whole extension process and also holds memory freed to the allocator but not returned to the system."])


# -- laboratory ---------------------------------------------------------------------------------------------------


def lab(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    p = payload or {}
    targets = [t.strip() for t in str(p.get("targets") or "backend:menos").split(",") if t.strip()]
    levels = [int(x) for x in str(p.get("levels") or "0,1,2,3").split(",") if x.strip()]
    compilers = [c.strip() for c in str(p.get("compilers") or "qiskit").split(",") if c.strip()]
    routings = [x.strip() for x in str(p.get("routing") or "").split(",") if x.strip()] or [None]
    layouts = [x.strip() for x in str(p.get("layout") or "").split(",") if x.strip()] or [None]
    configs = [(t, lv, c, ro, ly) for t in targets for lv in levels for c in compilers for ro in routings for ly in layouts if not (c != "qiskit" and (ro or ly))]
    if len(configs) > 40:
        raise ValueError(f"{len(configs)} configurations: choose at most 40")
    w = sdk.workload.stages(payload, targets[0])
    src = next((s["source"] for s in w["stages"] if s["source"] is not None), None)
    if src is None:
        raise ValueError("no compiled stage to compare")
    rows = []
    for t, lv, c, ro, ly in configs:
        opts = {k: v for k, v in (("routing_method", ro), ("layout_method", ly)) if v and c == "qiskit"} or None
        try:
            out = sdk.compiler.compile(src, t, optimization_level=lv, compiler=c, options=opts, seed=int(p.get("seed") or 1234), on_pass=lambda rec: None)
            check = sdk.verify.compiled_matches(src, out["circuit"])
            m = out["metrics"]
            rows.append([t, lv, c, ro or "default", ly or "default", m["gates"], m["two_qubit_gates"], m["depth"], m.get("swaps"), out["compile_ms"], check.get("passed")])
        except Exception as exc:  # noqa: BLE001 - a configuration that does not compile is a result too
            rows.append([t, lv, c, ro or "default", ly or "default", None, None, None, None, None, f"refused: {str(exc)[:120]}"])
    ok = [x for x in rows if isinstance(x[6], int)]
    best = min(ok, key=lambda x: (x[6], x[7])) if ok else None
    sections = [r.table("Configurations (each one compiled now)", ["target", "level", "compiler", "routing", "layout", "gates", "2-qubit", "depth", "SWAPs", "compile ms", "same operation"], rows)]
    if best:
        sections.append(r.kv("Fewest two-qubit gates (then depth)", [("target", best[0]), ("level", best[1]), ("compiler", best[2]), ("routing", best[3]), ("layout", best[4]), ("two-qubit", best[6]), ("depth", best[7])]))
    reg = P.Registry(ctx.data)
    basis = _basis(sdk, targets[0])
    base = sdk.compiler.compile(src, targets[0], optimization_level=1, seed=int(p.get("seed") or 1234), on_pass=lambda rec: None)
    algo_rows = []
    for name in list(P.BUILTIN) + [x["name"] for x in reg.all()]:
        kind = "bundled" if name in P.BUILTIN else "registered by you"
        try:
            res = P.apply_algorithms(sdk, reg, [name], base["circuit"], src, basis)
            s = res["steps"][0]
            algo_rows.append([name, kind, s["before"]["gates"], s["after"]["gates"], s["before"]["two_qubit"], s["after"]["two_qubit"], s["before"]["depth"], s["after"]["depth"], s["ms"], (res["check"] or {}).get("passed")])
        except Exception as exc:  # noqa: BLE001
            algo_rows.append([name, kind, None, None, None, None, None, None, None, f"failed: {str(exc)[:100]}"])
    sections.append(r.table(f"Optimisation algorithms on this workflow (applied after a level-1 compile for {targets[0]})", ["algorithm", "from", "gates before", "after", "2-qubit before", "after", "depth before", "after", "ms", "same operation"], algo_rows))
    _ = basis
    return r.report("Optimisation laboratory", sections, notes=["'same operation' is Studio's compile check of each result against the source (exact up to 10 qubits).", "Algorithms you register (Passes tab) are listed here and run on your workflow."])


# -- routing strategies --------------------------------------------------------------------------------------------


def routing(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    o = _opts(payload)
    axis = (payload or {}).get("axis") or "routing"
    w = sdk.workload.stages(payload, o["target"])
    sections = []
    for st in w["stages"]:
        if st["source"] is None:
            continue
        rows = P.compare_strategies(sdk, st["source"], o["target"], level=o["level"], seed=o["seed"], axis=axis, repeats=2)
        best = P.best_row(rows)
        sections.append(r.table(f"Stage {st['id']}: {axis} strategies on {o['target']} at level {o['level']} (each compiled now)", [f"{axis} method", "compiler", "gates", "2-qubit", "depth", "SWAPs", "compile ms (median)", "peak Python KiB", "same operation", "result"],
                                [[x["method"], x["compiler"], x.get("gates"), x.get("two_qubit"), x.get("depth"), x.get("swaps"), x.get("wall_ms"), _kib(x.get("peak_python_bytes")), x.get("same_operation"), x.get("error") or x.get("check")] for x in rows]))
        if best:
            sections.append(r.bars(f"Stage {st['id']}: two-qubit gates by {axis} method", [(x["method"], float(x["two_qubit"])) for x in rows if "error" not in x]))
            sections.append(r.kv(f"Stage {st['id']}: fewest two-qubit gates (then depth)", [("method", best["method"]), ("two-qubit gates", best["two_qubit"]), ("depth", best["depth"]), ("SWAPs", best["swaps"])]))
    return r.report(f"{axis.capitalize()} strategy comparison", sections,
                    notes=[f"Methods listed are the ones the installed Qiskit offers ({', '.join(P.routing_methods() if axis == 'routing' else P.layout_methods())})" + ("; pytket is included because it is installed." if P.has_tket() else "; pytket is not installed here."),
                           "A method that does not apply to the target (for example, no routing is needed on an all-to-all target) gives the same circuit as the others."])


# -- recommendations ----------------------------------------------------------------------------------------------


def recommend(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    o = _opts(payload)
    basis = _basis(sdk, o["target"])
    t = sdk.qtd.get(o["target"])
    reg = P.Registry(ctx.data)
    rows = []
    for st in _workload(sdk, payload, o):
        if st["source"] is None:
            continue
        try:
            sched = sdk.circuit.schedule(st["compiled"], t)
        except Exception:  # noqa: BLE001
            sched = None
        for x in P.recommendations(sdk, st["source"], st["compiled"], st["passes"], target=o["target"], level=o["level"], compiler=o["compiler"], basis=basis, schedule=sched, registry=reg, seed=o["seed"]):
            rows.append([x["finding"], st["id"], " | ".join(x["evidence"]), x["action"], "; ".join(f"{k}: {v}" for k, v in (x["measured_gain"] or {}).items()) or None])
    return r.report("Recommendations", [r.table("What the measurements suggest", ["finding", "stage", "evidence (measured)", "what could help", "measured gain"], rows, empty="No rule fired: nothing in this compile crossed a threshold.")],
                    notes=["Every item cites numbers from this compile. Where an action is suggested it was tried now, and its result is in the evidence. Thresholds: SWAPs ≥ 0.25 per two-qubit gate, depth ≥ 2×, gates ≥ 3×, one pass ≥ 40% of compile time, idle ≥ 50%."])


# -- passes: harness, registration ---------------------------------------------------------------------------------


def pass_harness(ctx: Any, payload: Any) -> dict[str, Any]:
    """Apply passes (Qiskit's, bundled, or your own) in order, in this process, and check the result against the source."""
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    o = _opts(payload)
    p = payload or {}
    names = [n.strip() for n in str(p.get("passes") or "Optimize1qGatesDecomposition,CommutativeCancellation").split(",") if n.strip()]
    apply_to = p.get("apply_to") or "compiled"
    reg = P.Registry(ctx.data)
    basis = _basis(sdk, o["target"])
    sections = []
    for st in _workload(sdk, payload, o):
        if st["source"] is None:
            continue
        sid = st["id"]
        if apply_to == "source":
            res = P.apply_algorithms(sdk, reg, names, st["source"], None, None)
            try:
                eq = dict(sdk.verify.equivalent(st["source"], res["circuit"]))
            except Exception as exc:  # noqa: BLE001
                eq = {"equivalent": None, "method": f"not checked: {str(exc)[:100]}"}
            again = sdk.compiler.compile(res["circuit"], o["target"], optimization_level=o["level"], compiler=o["compiler"], seed=o["seed"], on_pass=lambda rec: None)
            base = st["compiled"]
            mb, ma = P.stats(base), again["metrics"]
            sections.append(r.table(f"Stage {sid}: passes applied to the source, then compiled", ["", "gates", "2-qubit", "depth", "SWAPs"], [
                ["source", P.stats(st["source"])["gates"], P.stats(st["source"])["two_qubit"], P.stats(st["source"])["depth"], P.stats(st["source"])["swaps"]],
                ["source after your passes", P.stats(res["circuit"])["gates"], P.stats(res["circuit"])["two_qubit"], P.stats(res["circuit"])["depth"], P.stats(res["circuit"])["swaps"]],
                ["compiled without them", mb["gates"], mb["two_qubit"], mb["depth"], mb["swaps"]], ["compiled after them", ma["gates"], ma["two_qubit_gates"], ma["depth"], ma.get("swaps")]]))
            sections.append(r.kv(f"Stage {sid}: equivalence of the optimised source", [("same operation", eq.get("equivalent")), ("method", eq.get("method")), ("largest difference", eq.get("max_difference"))]))
        else:
            res = P.apply_algorithms(sdk, reg, names, st["compiled"], st["source"], basis)
            sections.append(r.kv(f"Stage {sid}: result against the source", [("same operation", (res["check"] or {}).get("passed")), ("check", (res["check"] or {}).get("method")),
                                                                            ("all instructions in the target's set", res["basis"]["ok"] if res["basis"] else None), ("outside the set", ", ".join(res["basis"]["outside"]) if res["basis"] and res["basis"]["outside"] else None)]))
        sections.append(r.table(f"Stage {sid}: each pass (ran in the extension's process)", ["pass", "ms", "gates before", "after", "2-qubit before", "after", "depth before", "after"],
                                [[s["pass"], s["ms"], s["before"]["gates"], s["after"]["gates"], s["before"]["two_qubit"], s["after"]["two_qubit"], s["before"]["depth"], s["after"]["depth"]] for s in res["steps"]]))
    return r.report("Pass harness", sections, notes=[f"Applied to the {apply_to} circuit, in order: {' → '.join(names)}.", "Available: " + ", ".join([*P.QISKIT_PASSES, *P.BUILTIN, *[x["name"] for x in reg.all()]])])


def _registered_sections(ctx: Any, extra: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    P, r = ctx.sdk.passes, ctx.sdk.report
    reg = P.Registry(ctx.data)
    rows = [[n, "bundled", d, None] for n, (_, d) in P.BUILTIN.items()] + [[x["name"], "registered " + x["registered"], x["description"], f"{sum(1 for t in x['tests'] if t['equivalent'])}/{len(x['tests'])} test circuits equivalent"] for x in reg.all()]
    out = list(extra or [])
    out.append(r.table("Optimisation algorithms available", ["name", "from", "description", "checked"], rows))
    return out


def register_pass(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    P = sdk.passes
    p = payload or {}
    rec = P.Registry(ctx.data).register(sdk, str(p.get("name") or ""), str(p.get("code") or ""), str(p.get("description") or ""))
    ctx.log(f"registered pass {rec['name']}")
    sections = [r.table(f"Registered {rec['name']!r}: run on test circuits and checked for the same operation", ["qubits", "gates before", "gates after", "same operation", "ms"], [[t["qubits"], t["gates_before"], t["gates_after"], t["equivalent"], t["ms"]] for t in rec["tests"]]),
                r.code("Code", rec["code"])]
    return r.report("Pass registered", _registered_sections(ctx, sections), notes=["It is saved in this extension's data folder, appears in the Optimisation laboratory and the Pass harness, and runs in the extension's process."])


def remove_pass(ctx: Any, payload: Any) -> dict[str, Any]:
    name = str((payload or {}).get("name") or "").strip()
    gone = ctx.sdk.passes.Registry(ctx.data).remove(name)
    if not gone:
        raise ValueError(f"no registered pass {name!r}")
    return ctx.sdk.report.report(f"Removed {name!r}", _registered_sections(ctx))


def list_passes(ctx: Any, payload: Any) -> dict[str, Any]:
    reg = ctx.sdk.passes.Registry(ctx.data)
    secs = [ctx.sdk.report.code(f"{x['name']}: code", x["code"]) for x in reg.all()]
    return ctx.sdk.report.report("Optimisation algorithms", _registered_sections(ctx, []) + secs, notes=["Start a new one from the template in the Register tab."])
