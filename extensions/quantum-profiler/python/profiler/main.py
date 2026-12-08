"""Quantum Profiler: why a workload costs what it costs, where, and under which target. Metrics from the
compiled circuit, durations and errors only from the target's description, MENOS's account of its runs."""

from __future__ import annotations

from typing import Any

#: Thresholds of the bottleneck rules and of the efficiency view (stated in every report).
THRESHOLDS = {"swap_share": 0.3, "idle_share": 0.5, "depth_growth": 2.0, "low_parallelism": 1.2, "measure_share": 0.3, "error_exposure": 0.5}


def _opts(p: Any) -> dict[str, Any]:
    p = p or {}
    return {"target": p.get("target") or "backend:menos", "level": int(p.get("level") if p.get("level") not in (None, "") else 1)}


def _gate_errors(qtd: dict[str, Any]) -> dict[tuple[str, tuple[int, ...]], float]:
    out = {}
    for ins in qtd.get("instructions") or []:
        for pq in ins.get("per_qubits") or []:
            if pq.get("error") is not None:
                out[(ins["name"], tuple(pq["qubits"]))] = float(pq["error"])
    return out


def analyse(sdk: Any, compiled: Any, source: Any, qtd: dict[str, Any]) -> dict[str, Any]:
    basis = [i["name"] for i in qtd.get("instructions") or []] or None
    m = sdk.circuit.metrics(compiled, basis=basis)
    ms = sdk.circuit.metrics(source) if source is not None else None
    sched = sdk.circuit.schedule(compiled, qtd)
    errs = _gate_errors(qtd)
    exposure, rated, unrated = 0.0, 0, 0
    for it in sched["items"]:
        e = errs.get((it["name"], tuple(it["qubits"])))
        if e is None:
            unrated += 1
        else:
            exposure += e
            rated += 1
    props = {p["index"]: p for p in (qtd["qubits"].get("properties") or [])}
    idle_decay = None
    if sched["unit"] == "seconds" and props:
        idle_decay = sum(q["idle"] / props[i]["t2_s"] for i, q in sched["per_qubit"].items() if props.get(i, {}).get("t2_s") and q["idle"])
    pairs: dict[str, int] = {}
    for inst in compiled.data:
        if len(inst.qubits) == 2:
            k = "-".join(str(compiled.find_bit(q).index) for q in inst.qubits)
            pairs[k] = pairs.get(k, 0) + 1
    return {"metrics": m, "source_metrics": ms, "schedule": sched, "error_sum": exposure if rated else None, "rated": rated, "unrated": unrated, "idle_over_t2": idle_decay, "pairs": pairs}


def bottlenecks(a: dict[str, Any]) -> list[list[Any]]:
    m, ms, s = a["metrics"], a["source_metrics"], a["schedule"]
    out = []
    if m["two_qubit"] and m["swaps"] / max(1, m["two_qubit"]) >= THRESHOLDS["swap_share"]:
        out.append(["routing", f"{m['swaps']} SWAPs among {m['two_qubit']} two-qubit gates", "connectivity: the qubits that interact are not neighbours"])
    if ms and ms["depth"] and m["depth"] / ms["depth"] >= THRESHOLDS["depth_growth"]:
        out.append(["excess depth", f"depth {ms['depth']} → {m['depth']}", "translation and routing lengthened the critical path"])
    if m["depth"] and m["gates"] / m["depth"] < THRESHOLDS["low_parallelism"]:
        out.append(["limited parallelism", f"{m['gates'] / m['depth']:.2f} gates per layer", "most gates wait for the one before them"])
    if m["two_qubit"] and m["two_qubit_depth"] / max(1, m["depth"]) > 0.5:
        out.append(["two-qubit bottleneck", f"two-qubit depth {m['two_qubit_depth']} of total depth {m['depth']}", "two-qubit gates are the slowest and noisiest operations on most targets"])
    busy = sum(q["busy"] for q in s["per_qubit"].values())
    idle = sum(q["idle"] for q in s["per_qubit"].values())
    if busy and idle / (busy + idle) >= THRESHOLDS["idle_share"]:
        out.append(["idle time", f"{idle / (busy + idle) * 100:.0f}% of the qubits' active span is idle ({s['unit']})", "scheduling: qubits wait for others"])
    if m["gates"] and m["measurements"] / max(1, m["gates"] + m["measurements"]) >= THRESHOLDS["measure_share"]:
        out.append(["measurement-heavy", f"{m['measurements']} measurements for {m['gates']} gates", "measurements are slow and error-prone on hardware"])
    if a["error_sum"] is not None and a["error_sum"] >= THRESHOLDS["error_exposure"]:
        out.append(["error exposure", f"sum of rated gate errors {a['error_sum']:.3f} (estimate)", "the circuit is long for this target's error rates"])
    return out


def efficiency(a: dict[str, Any]) -> dict[str, Any]:
    """The Qaulium resource-efficiency view: each axis as a fraction, and which ones cross their line."""
    m, s = a["metrics"], a["schedule"]
    busy = sum(q["busy"] for q in s["per_qubit"].values())
    idle = sum(q["idle"] for q in s["per_qubit"].values())
    axes = [
        ("structure: depth per gate (1 = fully serial)", m["depth"] / max(1, m["gates"]), 0.8),
        ("connectivity: SWAPs per two-qubit gate", m["swaps"] / max(1, m["two_qubit"]) if m["two_qubit"] else 0.0, THRESHOLDS["swap_share"]),
        ("scheduling: idle share of active time", idle / (busy + idle) if busy + idle else None, THRESHOLDS["idle_share"]),
        ("parallel utilisation: busy share of qubit-time (qubits in use)", busy / (s["total"] * max(1, m["active_qubits"])) if s["total"] else None, None),
        ("error exposure: sum of rated errors (estimate)", a["error_sum"], THRESHOLDS["error_exposure"]),
        ("duration: critical-path time (s)" if s["unit"] == "seconds" else "duration: critical path (layers)", s["total"], None),
    ]
    limited = [name.split(":")[0] for name, v, line in axes if line is not None and v is not None and v >= line]
    return {"axes": axes, "limited_by": limited}


def profile(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    o = _opts(payload)
    qtd = sdk.qtd.get(o["target"])
    w = sdk.workload.stages(payload, o["target"], optimization_level=o["level"])
    sections = []
    for st in w["stages"]:
        a = analyse(sdk, st["compiled"], st["source"], qtd)
        m, s = a["metrics"], a["schedule"]
        sid = st["id"]
        sections.append(r.kv(f"Stage {sid}: circuit metrics (compiled)", [
            ("qubits in use", m["active_qubits"]), ("qubits in the program (a device's width after compiling)", m["qubits"]), ("gates", m["gates"]), ("single-qubit", m["single_qubit"]), ("two-qubit", m["two_qubit"]), ("multi-qubit", m["multi_qubit"]),
            ("depth", m["depth"]), ("two-qubit depth", m["two_qubit_depth"]), ("critical path (instructions)", len(m["critical_path"])), ("measurements", m["measurements"]), ("resets", m["resets"]),
            ("SWAPs", m["swaps"]), ("native ratio", m.get("native_ratio")), ("decomposition overhead (gates out / in)", round(m["gates"] / a["source_metrics"]["gates"], 3) if a["source_metrics"] and a["source_metrics"]["gates"] else None)]))
        notes = [s["note"]] if s.get("note") else []
        lanes = [{"label": f"q{q}", "items": [{"start": it["start"], "end": it["end"], "label": it["name"]} for it in s["items"] if q in it["qubits"]]} for q in m["active"]]
        sections.append({"kind": "timeline", "title": f"Stage {sid}: per-qubit timeline ({s['unit']})", "unit": s["unit"], "lanes": lanes, "notes": notes})
        sections.append(r.table(f"Stage {sid}: qubit utilisation", ["qubit", f"busy ({s['unit']})", f"idle ({s['unit']})", "utilisation", "first", "last"],
                                [[f"q{q}", v["busy"], v["idle"], v["utilisation"], v["first"], v["last"]] for q, v in s["per_qubit"].items() if v["first"] is not None]))
        sections.append(r.bars(f"Stage {sid}: two-qubit gates per qubit pair", sorted(a["pairs"].items(), key=lambda kv: -kv[1])))
        sections.append(r.kv(f"Stage {sid}: hardware-aware figures", [
            ("critical-path time" if s["unit"] == "seconds" else "critical path (layers)", s["total"]),
            ("sum of rated gate errors", a["error_sum"]), ("instructions with an error rate in the target", a["rated"]), ("without one", a["unrated"]),
            ("idle time / T2, summed over qubits", a["idle_over_t2"])], estimate=True,
            notes=["Estimates from the target's calibration: errors are summed, which is not a prediction of the result's fidelity (contributions are not always additive)."]))
        bn = bottlenecks(a)
        sections.append(r.table(f"Stage {sid}: bottlenecks", ["rule", "evidence", "what it means"], bn, empty="No rule crossed its threshold."))
        eff = efficiency(a)
        sections.append(r.table(f"Stage {sid}: resource-efficiency view", ["axis", "value", "line"], [[n, v, line] for n, v, line in eff["axes"]],
                                notes=["A Qaulium resource-efficiency model, not a universal quantum roofline: the axes are not comparable across technologies.",
                                       f"Limited by: {', '.join(eff['limited_by']) or 'nothing crosses its line'}."], estimate=True))
    rep = r.report(f"Profile on {o['target']} (level {o['level']})", sections,
                   notes=[f"Target source: {qtd['source']['kind']} ({qtd['source'].get('detail')}); calibration {qtd['source'].get('calibration_date') or 'none'}.", f"Thresholds: {THRESHOLDS}."])
    paths = sdk.report.save(rep, ctx.data / "reports", "profile")
    rep["notes"].append(f"Saved as {paths['html']} and {paths['json']}.")
    return rep


def compare(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    p = payload or {}
    sides = []
    for side in ("a", "b"):
        tgt = p.get(f"target_{side}") or "backend:menos"
        lv = int(p.get(f"level_{side}") or 1)
        qtd = sdk.qtd.get(tgt)
        w = sdk.workload.stages(payload, tgt, optimization_level=lv)
        st = w["stages"][0]
        sides.append((f"{tgt} L{lv}", analyse(sdk, st["compiled"], st["source"], qtd)))
    (na, a), (nb, b) = sides
    keys = ["gates", "two_qubit", "depth", "two_qubit_depth", "swaps", "measurements"]
    rows = [[k, a["metrics"][k], b["metrics"][k], b["metrics"][k] - a["metrics"][k]] for k in keys]
    rows.append([f"critical path ({a['schedule']['unit']} / {b['schedule']['unit']})", a["schedule"]["total"], b["schedule"]["total"], None])
    rows.append(["sum of rated gate errors (estimate)", a["error_sum"], b["error_sum"], None if a["error_sum"] is None or b["error_sum"] is None else b["error_sum"] - a["error_sum"]])
    return r.report("Comparison", [r.table("First stage, side by side", ["figure", na, nb, "difference (B − A)"], rows),
                                   r.table("Bottlenecks", ["side", "rule", "evidence"], [[na, *x[:2]] for x in bottlenecks(a)] + [[nb, *x[:2]] for x in bottlenecks(b)])],
                    notes=["Durations exist only for targets that give them; a simulator's critical path is in layers."])


def runtime(ctx: Any, payload: Any) -> dict[str, Any]:
    """MENOS's own account of a stored run (from its QEG): engine chosen, why, time, memory."""
    r = ctx.sdk.report
    qeg = (payload or {}).get("qeg")
    if not isinstance(qeg, dict) or qeg.get("qeg") != "qaulium-qeg/v1":
        raise ValueError("choose a run first")
    rows = []
    for st in qeg["stages"]:
        ex = st.get("execution") or {}
        rep = ex.get("engine_report") or {}
        plan = rep.get("plan") or {}
        rows.append([st["id"], ex.get("backend"), rep.get("engine"), rep.get("method") or plan.get("engine"), rep.get("exact"), rep.get("execute_seconds"), rep.get("sample_seconds"), rep.get("state_bytes"),
                     ex.get("compile_ms"), ex.get("run_ms"), "; ".join(f"{k}={v}" for k, v in plan.items() if k not in ("engine",))[:200] or None])
    run = qeg.get("run") or {}
    return r.report(f"Run {str(run.get('id'))[-8:]} on MENOS", [r.table("Stages", ["stage", "backend", "engine", "method", "exact", "execute s", "sample s", "state bytes", "compile ms", "run ms", "MENOS plan"], rows)],
                    notes=["From the run's stored record (MENOS's explain() and timings); nothing is re-run."])


def measure(ctx: Any, payload: Any) -> dict[str, Any]:
    """Run the open workflow's circuits on MENOS now and read the counters: MENOS's own account (engine, why,
    time, state memory) and the operating system's (CPU, memory, threads, I/O of this process)."""
    sdk = ctx.sdk
    r = sdk.report
    shots = int((payload or {}).get("shots") or 4000)
    w = sdk.workload.stages(payload, "backend:menos", optimization_level=0)
    sections = []
    for st in w["stages"]:
        qc = st["source"]
        if qc is None:
            continue
        why = sdk.engine.preflight(qc)
        if why:
            sections.append(r.text(f"Stage {st['id']}", f"MENOS does not run it: {why}"))
            continue
        out = sdk.engine.run(qc, shots=shots, seed=int((payload or {}).get("seed") or 1))
        plan = out.get("plan") or {}
        pc = out.get("process") or {}
        sections.append(r.kv(f"Stage {st['id']}: MENOS", [("engine", out.get("method")), ("exact", out.get("exact")), ("execute (s)", out.get("execute_seconds")), ("sample (s)", out.get("sample_seconds")),
                                                          ("state memory (bytes)", out.get("state_bytes")), ("MENOS version", out.get("menos_version")), ("why this engine", "; ".join(f"{k}={v}" for k, v in plan.items() if k != "engine")[:400] or None)]))
        sections.append(r.kv(f"Stage {st['id']}: this process, measured by the operating system around the run", [
            ("wall time (s)", pc.get("wall_s")), ("CPU time (s, all threads)", pc.get("cpu_s")), ("CPU time / wall time", pc.get("cpu_parallelism")),
            ("resident memory after (bytes)", pc.get("rss_after_bytes")), ("change in resident memory (bytes)", pc.get("rss_change_bytes")),
            ("peak resident memory of the process so far (bytes)", pc.get("peak_rss_bytes_process_lifetime")), ("threads after", pc.get("threads_after")),
            ("read (bytes)", pc.get("read_bytes")), ("written (bytes)", pc.get("write_bytes"))]))
    return r.report(f"MENOS run, measured ({shots} shots)", sections, notes=[
        "Measured on this machine now, for this run; not a benchmark. MENOS holds the interpreter lock while it runs, so the process is read just before and just after the run.",
        "Peak resident memory is the process's highest so far (it includes work before this run); \"not available\" where the operating system does not report a value."])
