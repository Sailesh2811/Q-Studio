"""Quantum Profiler: why a workload costs what it costs, where, and under which target. The analysis lives in
``qaulium_sdk.profiling``; this module reads the workflow, compiles it for the chosen target(s), and shapes
what the view and the saved report show. Durations and errors come only from the target's description;
MENOS's own account comes from its runs."""

from __future__ import annotations

from typing import Any

#: Thresholds of the bottleneck rules and the roofline (stated in every report); defined once, in the SDK.
from qaulium_sdk.profiling import THRESHOLDS  # noqa: F401  (re-exported: reports and tests name it here)

LEVELS = (0, 1, 2, 3)


def _num(p: dict[str, Any], key: str, default: float | None = None) -> float | None:
    v = p.get(key)
    return default if v in (None, "") else float(v)


def _opts(p: Any) -> dict[str, Any]:
    p = p or {}
    lv = p.get("level")
    return {
        "target": p.get("target") or "backend:menos", "level": int(lv if lv not in (None, "") else 1), "compiler": p.get("compiler") or None,
        "routing_method": p.get("routing_method") or None, "layout_method": p.get("layout_method") or None,
        "success_target": _num(p, "success_target"), "coherence_fraction": _num(p, "coherence_fraction"),
    }


def _compile_options(o: dict[str, Any]) -> dict[str, str]:
    return {k: o[k] for k in ("routing_method", "layout_method") if o.get(k)}


def _stages(sdk: Any, payload: Any, o: dict[str, Any]) -> list[dict[str, Any]]:
    """Compiled stages for one configuration. Routing or layout options need the compiler directly; otherwise the
    workflow's own compile (the one Studio observes) is used."""
    if not _compile_options(o):
        return sdk.workload.stages(payload, o["target"], optimization_level=o["level"], compiler=o["compiler"])["stages"]
    out = []
    for st in sdk.workload.stages(payload, o["target"], optimization_level=0)["stages"]:
        if st["source"] is None:
            raise ValueError("a routing or layout choice needs the stage's source circuit, which this stage does not have")
        c = sdk.compiler.compile(st["source"], o["target"], optimization_level=o["level"], compiler=o["compiler"] or "qiskit", options=_compile_options(o))
        out.append({**st, "compiled": c["circuit"], "passes": c["passes"], "compile": {k: c[k] for k in ("compiler", "optimization_level", "recipe", "compile_ms", "cached")}})
    return out


def _analyse_stage(sdk: Any, st: dict[str, Any], o: dict[str, Any], label: str = "") -> dict[str, Any]:
    qtd = sdk.qtd.get(o["target"])
    return sdk.profiling.analyse(st["compiled"], qtd, source=st["source"], passes=st.get("passes"), compile_info=st.get("compile"), success_target=o["success_target"], coherence_fraction=o["coherence_fraction"], label=label,
                                 options={"target": o["target"], "optimization_level": o["level"], "compiler": o["compiler"] or (st.get("compile") or {}).get("compiler"), "routing_method": o["routing_method"], "layout_method": o["layout_method"], "compile_seed": 1234})


def _correlation(st: dict[str, Any], a: dict[str, Any]) -> dict[str, Any]:
    """Compile timings (from the compile just done) beside the scheduled circuit time on the target: different
    things, shown side by side, never added."""
    c = st.get("compile") or {}
    pe = a["passes"]
    return {"compile_ms": c.get("compile_ms"), "cached": c.get("cached"), "passes_ms": pe.get("total_ms") if pe.get("available") else None, "slowest_passes": pe.get("slowest") if pe.get("available") else [],
            "scheduled_time": a["timeline"]["total"], "unit": a["timeline"]["unit"],
            "note": "compile time is wall time on this machine; scheduled time is the circuit's critical path on the target; they are different quantities and are not summed"}


def profile(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    prof = sdk.profiling
    o = _opts(payload)
    qtd = sdk.qtd.get(o["target"])
    sections: list[dict[str, Any]] = []
    figures: list[dict[str, Any]] = []
    data: list[dict[str, Any]] = []
    for st in _stages(sdk, payload, o):
        sid = st["id"]
        a = _analyse_stage(sdk, st, o, label=f"{sid} L{o['level']}")
        a["correlation"] = _correlation(st, a)
        sections += prof.stage_sections(r, sid, a)
        sections.append(prof.reproducibility_section(r, a["repro"]))
        figures.append({"title": f"Stage {sid}: per-qubit timeline", "caption": "Static copy; the view's timeline is interactive (dependencies, idle time, classical intervals).", "svg": prof.timeline_svg(a)})
        figures.append({"title": f"Stage {sid}: quantum roofline (estimate)", "caption": a["roofline"]["model"], "svg": prof.roofline_svg([a["roofline"]])})
        data.append({"id": sid, "nodes": st.get("nodes", []), "analysis": prof.public(a), "roofline_svg": prof.roofline_svg([a["roofline"]])})
    rep = r.report(f"Profile on {o['target']} (level {o['level']})", sections,
                   notes=[f"Target source: {qtd['source']['kind']} ({qtd['source'].get('detail')}); calibration {qtd['source'].get('calibration_date') or 'none'}.", f"Thresholds: {THRESHOLDS}."], data={"kind": "profile", "stages": data, "thresholds": dict(THRESHOLDS)})
    rep["figures"] = figures
    paths = prof.save_report(rep, ctx.data / "reports", "profile")
    rep["notes"].append(f"Saved as {paths['html']} and {paths['json']}.")
    rep["data"]["saved"] = paths
    return rep


def _sides(payload: dict[str, Any]) -> list[dict[str, Any]]:
    sides = payload.get("sides")
    if not sides:  # the original two-sided form
        sides = [{"target": payload.get("target_a"), "level": payload.get("level_a") or 1}, {"target": payload.get("target_b"), "level": payload.get("level_b") or 1}]
    if not 2 <= len(sides) <= 6:
        raise ValueError("compare two to six configurations")
    return sides


def compare(ctx: Any, payload: Any) -> dict[str, Any]:
    """Two to six configurations of the open workflow (level, compiler, target, routing or layout, calibration snapshot as a
    target) side by side, the first being the reference. ``source`` as a side's level profiles the circuit as authored."""
    sdk = ctx.sdk
    r = sdk.report
    prof = sdk.profiling
    p = payload or {}
    named: list[tuple[str, dict[str, Any]]] = []
    notes: list[str] = []
    for i, side in enumerate(_sides(p)):
        is_source = str(side.get("level")) == "source"
        o = _opts({**side, "level": 0 if is_source else side.get("level"), "success_target": p.get("success_target"), "coherence_fraction": p.get("coherence_fraction")})
        label = side.get("label") or (f"{o['target']} source" if is_source else f"{o['target']} L{o['level']}" + (f" {o['compiler']}" if o["compiler"] else "") + (f" route={o['routing_method']}" if o["routing_method"] else "") + (f" layout={o['layout_method']}" if o["layout_method"] else ""))
        label = f"{'ABCDEF'[i]}: {label}"
        try:
            st = _stages(sdk, payload, o)[0]
            if is_source:
                if st["source"] is None:
                    raise ValueError("no source circuit for this stage")
                st = {**st, "compiled": st["source"], "source": None, "passes": None, "compile": {}}
            named.append((label, _analyse_stage(sdk, st, o, label=label)))
        except Exception as exc:  # noqa: BLE001 - a side that cannot compile is reported, the others still compare
            notes.append(f"{label} could not be profiled: {exc}")
    if len(named) < 2:
        raise ValueError("fewer than two configurations could be profiled: " + "; ".join(notes))
    c = prof.compare(named)
    cols = ["figure"] + c["labels"] + [f"Δ {lb.split(':')[0]} vs A" for lb in c["labels"][1:]]
    rows = []
    for row in c["rows"]:
        if all(v is None for v in row["values"]):
            continue
        rows.append([row["label"] + (" (lower is better)" if row["direction"] == "lower" else " (higher is better)" if row["direction"] == "higher" else ""), *row["values"], *row["delta"][1:]])
    sections = [
        r.table("First stage, side by side", cols, rows, notes=["The first configuration is the reference. Critical path is in seconds only for targets that give durations, otherwise in layers: compare it only between like units."]),
        r.table("Bottlenecks that triggered", ["side", "rule", "evidence"], c["bottlenecks"], empty="No rule triggered on any side."),
        r.text("Quantum roofline (estimate)", c["roofline"][0]["model"], estimate=True, notes=["Points of every side on one chart; each distinct target draws its own walls."]),
        prof.reproducibility_section(r, named[0][1]["repro"]),
    ]
    rep = r.report("Comparison", sections, notes=notes + ["Durations exist only for targets that give them; a simulator's critical path is in layers."],
                   data={"kind": "compare", "comparison": c, "roofline_svg": prof.roofline_svg(c["roofline"], "Quantum roofline: comparison"), "thresholds": dict(THRESHOLDS),
                         "analyses": [{"label": n, "analysis": prof.public(a)} for n, a in named]})
    rep["figures"] = [{"title": "Quantum roofline (estimate)", "caption": c["roofline"][0]["model"], "svg": prof.roofline_svg(c["roofline"], "Quantum roofline: comparison")}]
    paths = prof.save_report(rep, ctx.data / "reports", "compare")
    rep["notes"].append(f"Saved as {paths['html']} and {paths['json']}.")
    return rep


def _stage_runtime(sdk: Any, st: dict[str, Any], qeg: dict[str, Any]) -> dict[str, Any]:
    ex = st.get("execution") or {}
    rep = ex.get("engine_report") or {}
    plan = rep.get("plan") or {}
    out: dict[str, Any] = {
        "id": st["id"], "backend": ex.get("backend"), "engine": rep.get("engine"), "method": rep.get("method") or plan.get("engine"), "exact": rep.get("exact"), "execute_seconds": rep.get("execute_seconds"), "sample_seconds": rep.get("sample_seconds"),
        "state_bytes": rep.get("state_bytes"), "compile_ms": ex.get("compile_ms") if ex.get("compile_ms") is not None else (st.get("compile") or {}).get("compile_ms"), "run_ms": ex.get("run_ms"),
        "plan": "; ".join(f"{k}={v}" for k, v in plan.items() if k != "engine")[:200] or None, "analysis": None,
    }
    comp = st.get("compiled") or {}
    if comp.get("qasm3"):  # profile the stored program against the stored run's target: nothing is re-run or re-compiled
        try:
            qc = sdk.workload.with_layout(sdk.circuit.load(comp["qasm3"]), comp.get("layout"))
            try:
                qtd = sdk.qtd.get(st.get("target") or qeg.get("target") or "backend:menos")
            except Exception:  # noqa: BLE001 - the target may no longer exist on this install
                qtd = None
            src = sdk.circuit.load(st["source"]["qasm3"]) if (st.get("source") or {}).get("qasm3") else None
            out["analysis"] = sdk.profiling.analyse(qc, qtd, source=src, passes=(st.get("compile") or {}).get("passes"), compile_info=st.get("compile"), label=f"run stage {st['id']}")
        except Exception as exc:  # noqa: BLE001
            out["analysis_error"] = str(exc)
    return out


def _check_qeg(q: Any) -> dict[str, Any]:
    if not isinstance(q, dict) or q.get("qeg") != "qaulium-qeg/v1":
        raise ValueError("choose a run first")
    return q


def runtime(ctx: Any, payload: Any) -> dict[str, Any]:
    """MENOS's own account of one stored run (engine chosen, why, time, memory), the stored compiled program profiled against
    its target, and, given a second run, the two side by side. Nothing is re-run."""
    sdk = ctx.sdk
    r = sdk.report
    p = payload or {}
    qegs = [_check_qeg(q) for q in ([p.get("qeg")] + ([p.get("qeg_b")] if p.get("qeg_b") else []))]
    sections: list[dict[str, Any]] = []
    stages_by_run = []
    for qi, qeg in enumerate(qegs):
        run = qeg.get("run") or {}
        tag = f"run {'AB'[qi]}" if len(qegs) > 1 else "run"
        rows = [_stage_runtime(sdk, st, qeg) for st in qeg["stages"]]
        stages_by_run.append((tag, run, rows))
        sections.append(r.table(f"{tag.capitalize()} {str(run.get('id'))[-8:]}: stages", ["stage", "backend", "engine", "method", "exact", "execute s", "sample s", "state bytes", "compile ms", "run ms", "MENOS plan"],
                                [[x["id"], x["backend"], x["engine"], x["method"], x["exact"], x["execute_seconds"], x["sample_seconds"], x["state_bytes"], x["compile_ms"], x["run_ms"], x["plan"]] for x in rows]))
        times = [(k, run.get(k)) for k in ("status", "created", "started", "finished") if run.get(k) is not None]
        if times:
            sections.append(r.kv(f"{tag.capitalize()} {str(run.get('id'))[-8:]}: record", times))
        for x in rows:
            if x["analysis"]:
                a = x["analysis"]
                sections.append(r.kv(f"{tag.capitalize()} stage {x['id']}: the stored program, profiled", [("gates", a["metrics"]["gates"]), ("two-qubit", a["metrics"]["two_qubit"]), ("depth", a["metrics"]["depth"]), (f"critical path ({a['timeline']['unit']})", a["timeline"]["total"]),
                                                                                                          ("triggered bottlenecks", ", ".join(b["title"] for b in a["bottlenecks"] if b["status"] == "triggered") or "none"), ("target", a["target"])]))
            elif x.get("analysis_error"):
                sections.append(r.text(f"{tag.capitalize()} stage {x['id']}", f"the stored program could not be profiled: {x['analysis_error']}"))
    if len(stages_by_run) == 2:
        (_, _, ra), (_, _, rb) = stages_by_run
        by = {x["id"]: x for x in rb}
        rows = []
        for x in ra:
            y = by.get(x["id"])
            if not y:
                continue
            for k, lab in (("compile_ms", "compile ms"), ("run_ms", "run ms"), ("execute_seconds", "execute s"), ("sample_seconds", "sample s"), ("state_bytes", "state bytes")):
                a_, b_ = x[k], y[k]
                rows.append([x["id"], lab, a_, b_, None if a_ is None or b_ is None else b_ - a_, None if not a_ or b_ is None else (b_ - a_) / a_])
        sections.append(r.table("Run B against run A", ["stage", "figure", "A", "B", "B − A", "relative"], rows, empty="The runs share no stage.", notes=["Timings are wall times of the two runs on whatever machine ran them; they are not a benchmark."]))
    stages_data = [{"tag": tag, "run": {k: run.get(k) for k in ("id", "status", "created", "started", "finished")}, "stages": [{k: v for k, v in x.items() if k != "analysis"} | ({"analysis": sdk.profiling.public(x["analysis"])} if x["analysis"] else {}) for x in rows]} for tag, run, rows in stages_by_run]
    return r.report("Run on MENOS" if len(qegs) == 1 else "Two runs", sections, notes=["From the runs' stored records (MENOS's explain() and timings); nothing is re-run."], data={"kind": "runtime", "runs": stages_data})


def measure(ctx: Any, payload: Any) -> dict[str, Any]:
    """Run the open workflow's circuits on MENOS now and read the counters: MENOS's own account (engine, why,
    time, state memory) and the operating system's (CPU, memory, threads, I/O of this process)."""
    sdk = ctx.sdk
    r = sdk.report
    shots = int((payload or {}).get("shots") or 4000)
    seed = int((payload or {}).get("seed") or 1)
    w = sdk.workload.stages(payload, "backend:menos", optimization_level=0)
    sections = []
    measured = []
    for st in w["stages"]:
        qc = st["source"]
        if qc is None:
            continue
        why = sdk.engine.preflight(qc)
        if why:
            sections.append(r.text(f"Stage {st['id']}", f"MENOS does not run it: {why}"))
            continue
        try:
            out = sdk.engine.run(qc, shots=shots, seed=seed)
        except Exception as exc:  # noqa: BLE001 - MENOS's own refusal or failure is the answer; nothing else runs in its place
            sections.append(r.text(f"Stage {st['id']}: MENOS", f"MENOS could not run this stage here: {exc}"))
            measured.append({"id": st["id"], "error": str(exc)})
            continue
        plan = out.get("plan") or {}
        pc = out.get("process") or {}
        sections.append(r.kv(f"Stage {st['id']}: MENOS", [("engine", out.get("method")), ("exact", out.get("exact")), ("execute (s)", out.get("execute_seconds")), ("sample (s)", out.get("sample_seconds")),
                                                          ("state memory (bytes)", out.get("state_bytes")), ("MENOS version", out.get("menos_version")), ("why this engine", "; ".join(f"{k}={v}" for k, v in plan.items() if k != "engine")[:400] or None)]))
        sections.append(r.kv(f"Stage {st['id']}: this process, measured by the operating system around the run", [
            ("wall time (s)", pc.get("wall_s")), ("CPU time (s, all threads)", pc.get("cpu_s")), ("CPU time / wall time", pc.get("cpu_parallelism")),
            ("resident memory after (bytes)", pc.get("rss_after_bytes")), ("change in resident memory (bytes)", pc.get("rss_change_bytes")),
            ("peak resident memory of the process so far (bytes)", pc.get("peak_rss_bytes_process_lifetime")), ("threads after", pc.get("threads_after")),
            ("read (bytes)", pc.get("read_bytes")), ("written (bytes)", pc.get("write_bytes"))]))
        a = sdk.profiling.analyse(qc, None, label=f"{st['id']} (as authored)")
        sections.append(r.kv(f"Stage {st['id']}: the circuit MENOS ran", [("gates", a["metrics"]["gates"]), ("two-qubit", a["metrics"]["two_qubit"]), ("depth", a["metrics"]["depth"]), ("qubits in use", a["metrics"]["active_qubits"]), ("critical path (layers)", a["timeline"]["total"])],
                             notes=["MENOS runs the circuit as authored, not a device-compiled one; there are no target durations, so the critical path is in layers."]))
        measured.append({"id": st["id"], "engine": out.get("method"), "execute_seconds": out.get("execute_seconds"), "sample_seconds": out.get("sample_seconds"), "state_bytes": out.get("state_bytes"), "process": pc,
                         "qubits": a["metrics"]["active_qubits"], "depth": a["metrics"]["depth"], "gates": a["metrics"]["gates"]})
    return r.report(f"MENOS run, measured ({shots} shots)", sections, notes=[
        "Measured on this machine now, for this run; not a benchmark. MENOS holds the interpreter lock while it runs, so the process is read just before and just after the run.",
        "Peak resident memory is the process's highest so far (it includes work before this run); \"not available\" where the operating system does not report a value."], data={"kind": "measure", "stages": measured, "seed": seed, "shots": shots})
