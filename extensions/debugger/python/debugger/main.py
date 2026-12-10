"""Qaulium Quantum Debugger: a thin service over ``qaulium_sdk.debugging`` (the logic lives in the SDK).

A debug session is *stateless on this side*: the view keeps the session's state (circuit, seed, steps taken,
breakpoints, checkpoints), sends it with every request, and the SDK replays it. Pausing and cancelling happen at
instruction boundaries: the view runs forward in chunks and stops between them; a single MENOS call is atomic and
cannot be interrupted mid-gate.

Every state view is simulator-only. The hardware-observable view uses counts only."""

from __future__ import annotations

import json
import re
from typing import Any

SIM = "Simulator-only: the state below exists inside a simulator. A real device exposes only measurement outcomes."


def _dbg(ctx: Any) -> Any:
    return ctx.sdk.debugging


def _stage(ctx: Any, payload: Any) -> tuple[Any, dict[str, Any]]:
    w = ctx.sdk.workload.stages(payload, "backend:menos", optimization_level=0)
    idx = int((payload or {}).get("stage") or 0)
    if idx >= len(w["stages"]):
        raise ValueError(f"the workflow has {len(w['stages'])} compiled stage(s)")
    st = w["stages"][idx]
    if st["source"] is None:
        raise ValueError("this stage has no source circuit")
    return st["source"], st


def _circuit(ctx: Any, payload: Any) -> tuple[Any, str, dict[int, str]]:
    """The circuit to debug: pasted OpenQASM, or the open workflow's stage (before compiling)."""
    p = payload or {}
    text = str(p.get("qasm") or "").strip()
    if text:
        return _dbg(ctx).load_circuit(text), "pasted OpenQASM", {}
    qc, st = _stage(ctx, p)
    return qc, f"workflow stage {st['id']}", _node_of(st, qc)


def _node_of(st: dict[str, Any], qc: Any) -> dict[int, str]:
    """Which workflow node each instruction came from (the IR's operations map onto the circuit in order; when the
    counts do not line up, nothing is claimed)."""
    spans, ops = st.get("spans") or [], st.get("ops") or []
    if not spans or not ops:
        return {}
    width = [len(o.get("q") or []) if o.get("op") == "measure" else 1 for o in ops]
    if sum(width) != len(qc.data):
        return {}
    starts = [sum(width[:i]) for i in range(len(ops) + 1)]
    out = {}
    for sp in spans:
        for i in range(starts[sp["first"]], starts[min(sp["end"], len(ops))]):
            out[i] = sp["node"]
    return out


def _ints(text: Any) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", str(text or ""))]


def _err(exc: Exception) -> ValueError:
    return ValueError(str(exc))


# -- the session ---------------------------------------------------------------------------------------------------


def session(ctx: Any, payload: Any) -> dict[str, Any]:
    """One request of the view's debug session. ``op``: open, over, into, out, run, checkpoint, restore, goto, reset,
    add_breakpoint, remove_breakpoint, toggle_breakpoint, set_reference, cancel, verify, hardware, samples, bundle."""
    dbg, r = _dbg(ctx), ctx.sdk.report
    p = payload or {}
    op = p.get("op") or "open"
    eng = ctx.sdk.engine
    nodes: dict[int, str] = {}
    label = None
    try:
        if op == "open":
            qc, label, nodes = _circuit(ctx, p)
            s = dbg.DebugSession(qc, seed=int(p.get("seed") or 0), reference=p.get("reference") or None, engine=eng)
        else:
            if not isinstance(p.get("state"), dict):
                raise ValueError("no session: open one first")
            s = dbg.DebugSession.from_state(p["state"], engine=eng)
    except dbg.DebugError as exc:
        raise _err(exc) from exc
    stop = None
    error = None
    extra: dict[str, Any] = {}
    try:
        if op == "over":
            s.step_over()
        elif op == "into":
            s.step_into()
        elif op == "out":
            s.step_out()
        elif op == "run":
            stop = s.run(max_steps=int(p["max_steps"]) if p.get("max_steps") else 25, into=bool(p.get("into")))
            error = stop.get("error")
        elif op == "checkpoint":
            extra["checkpoint"] = s.checkpoint(str(p.get("name") or ""))
        elif op == "restore":
            s.restore(str(p.get("name")))
        elif op == "goto":
            s.goto(int(p.get("steps")))
        elif op == "reset":
            s.reset()
        elif op == "add_breakpoint":
            extra["breakpoint"] = s.add_breakpoint(at=p.get("at"), op=p.get("bp_op") or None, condition=p.get("condition"), max_hits=int(p["max_hits"]) if p.get("max_hits") else None)
        elif op == "remove_breakpoint":
            s.remove_breakpoint(int(p.get("id")))
        elif op == "toggle_breakpoint":
            for b in s.breakpoints:
                if b.id == int(p.get("id")):
                    b.enabled = not b.enabled
        elif op == "set_reference":
            s.reference_spec = p.get("reference") or None
            s.reference = s._reference(s.reference_spec)
        elif op == "cancel":
            s.cancel()
            s._event("cancel", s.current(), "cancelled at an instruction boundary")
        elif op == "verify":
            extra["verify"] = s.verify_position()
        elif op == "hardware":
            extra["hardware"] = s.hardware_view(shots=int(p.get("shots") or 4000), seed=int(p.get("seed") or 1), qubits=_ints(p.get("qubits")) or None, tomography_qubits=_ints(p.get("tomography_qubits")) or None)
        elif op == "samples":
            extra["samples"] = s.sample_sequence(int(p.get("shots") or 2000))
        elif op == "bundle":
            extra["bundle"] = s.bundle(str(p.get("note") or ""))
        elif op != "open":
            raise ValueError(f"unknown session operation {op!r}")
    except dbg.DebugError as exc:
        if op in ("over", "into", "out", "run", "restore", "goto", "verify", "hardware", "samples"):
            error = str(exc)  # the failure is part of the answer: the state, the trace and the bundle still come back
        else:
            raise _err(exc) from exc
    view = s.view(_ints(p.get("qubits")), top=int(p.get("top") or 32))
    cur = s.frames[0].i if s.frames else len(s.qc.data)
    listing = dbg.instructions(s.qc)
    for row in listing:
        row["status"] = "done" if row["index"] < cur or not s.frames else ("current" if row["index"] == cur else "pending")
        row["node"] = nodes.get(row["index"]) or (p.get("nodes") or {}).get(str(row["index"]))
    data = {
        "op": op, "source": label, "state": s.to_state(), "view": view, "error": error, "stop": stop, "position": s.position, "finished": s.finished, "cancelled": s._cancel.is_set(),
        "stack": s.frame_listing(), "instructions": listing, "dependencies": dbg.dependencies(s.qc), "issues": s.issues, "trace": s.trace[-300:],
        "breakpoints": [b.to_dict() for b in s.breakpoints], "checkpoints": [{"name": c["name"], "steps": len(c["actions"])} for c in s.checkpoints.values()],
        "condition_help": dbg.CONDITION_HELP, "nodes": {str(k): v for k, v in nodes.items()}, "steps": len(s.actions), "num_clbits": s.qc.num_clbits, **extra,
    }
    rows = [[e["n"], e["type"], e["steps"], e["path"], e["detail"][:140]] for e in s.trace[-40:]]
    return r.report(f"Debug session: {'finished' if s.finished else 'at instruction ' + str(s.position)}", [r.kv("Session", [("circuit", label), ("qubits", s.n), ("steps taken", len(s.actions)), ("position", s.position), ("stack", " › ".join(f.label for f in s.frames) or "—")]),
                                                                                                          r.table("Recent events", ["#", "type", "step", "instruction", "detail"], rows, empty="No events yet.")],
                    notes=[SIM, "Pause and cancel act at instruction boundaries; one MENOS call is atomic."], data=data)


# -- the earlier one-shot commands, now over the same core -----------------------------------------------------------


def steps(ctx: Any, payload: Any) -> dict[str, Any]:
    r, dbg = ctx.sdk.report, _dbg(ctx)
    qc, label, nodes = _circuit(ctx, payload)
    rows = [[i["index"], i["name"], i["qubits"], i["clbits"] or "", i["params"] or "", "yes" if i["enterable"] else "", nodes.get(i["index"], "—")] for i in dbg.instructions(qc)]
    dep = dbg.dependencies(qc)
    drows = [[d["index"], d["name"], d["layer"], ", ".join(map(str, d["after"])) or "—", ", ".join(map(str, d["before"])) or "—"] for d in dep["instructions"]]
    issues = dbg.check(qc, engine=ctx.sdk.engine)
    why = ctx.sdk.engine.preflight(qc)
    return r.report(f"{label}: {len(rows)} instructions", [
        r.table("Instructions (before compiling)", ["#", "instruction", "qubits", "classical bits", "parameters", "can step into", "workflow node"], rows),
        r.table("Dependencies (an instruction waits for the latest earlier one on each of its wires)", ["#", "instruction", "layer", "depends on", "needed by"], drows),
        r.kv("Dependency summary", [("parallel layers", dep["layers"]), ("longest dependency chain", " → ".join(map(str, dep["critical_path"])))]),
        r.table("Invalid or suspicious instructions", ["where", "severity", "code", "what"], [[i["path"] or "circuit", i["severity"], i["code"], i["message"]] for i in issues], empty="None found."),
        r.kv("MENOS", [("runs this circuit", why is None), ("why not", why)])], notes=["Step to an instruction in the Session tab; a breakpoint runs forward until its condition holds."])


def _state_sections(r: Any, v: dict[str, Any]) -> list[dict[str, Any]]:
    amps = [[a["basis"], f"{a['re']:+.5f}{a['im']:+.5f}i", a["magnitude"], a["phase"], a["prob"]] for a in v["amplitudes"]]
    sections = [r.table(f"Amplitudes, largest {len(amps)} ({SIM})", ["basis", "amplitude", "magnitude", "phase (rad)", "probability"], amps),
                {"kind": "bloch", "title": "Bloch vectors of each qubit (simulator-only)", "vectors": [{"label": f"q{b['qubit']}", "x": b["x"], "y": b["y"], "z": b["z"]} for b in v["bloch"][:12]]},
                r.table("Entanglement of each qubit with the rest (von Neumann entropy of its reduced state, bits; simulator-only)", ["qubit", "entropy"], [[f"q{q}", e] for q, e in enumerate(v["entanglement"]["per_qubit_entropy"])])]
    if v.get("reduced"):
        rd = v["reduced"]
        sections.append(r.code(f"Reduced density matrix of qubits {rd['qubits']} (purity {rd['purity']:.4f}; simulator-only)", "\n".join("  ".join(f"{a:+.4f}{b:+.4f}i" for a, b in zip(ra, rb, strict=True)) for ra, rb in zip(rd["re"], rd["im"], strict=True))))
    return sections


def state(ctx: Any, payload: Any) -> dict[str, Any]:
    """The state after top-level instruction ``step`` (-1 = initial), with an engine cross-check."""
    dbg, r = _dbg(ctx), ctx.sdk.report
    p = payload or {}
    qc, label, _ = _circuit(ctx, p)
    s = dbg.DebugSession(qc, seed=int(p.get("seed") or 0), engine=ctx.sdk.engine)
    last = len(s.qc.data) - 1
    # by default: the state just before the circuit's final measurements (a measurement collapses the simulated state)
    unmeasured = max((i for i, ins in enumerate(s.qc.data) if ins.operation.name not in ("measure", "barrier")), default=-1)
    upto = int(p["step"]) if p.get("step") not in (None, "") else unmeasured
    if not -1 <= upto <= last:
        raise ValueError(f"the circuit has instructions 0 to {last} (−1 for the initial state)")
    try:
        while not s.finished and s.frames[0].i <= upto:
            s.step_over()
    except dbg.DebugError as exc:
        raise _err(exc) from exc
    v = s.view(_ints(p.get("qubits")))
    sections = _state_sections(r, v)
    try:
        ver = s.verify_position()
        sections.append(r.table("The same state from other engines (fidelity with the session's state)", ["engine", "fidelity", "why not"], [[x["engine"], x["fidelity"], x["reason"]] for x in ver["rows"]]))
    except dbg.DebugError as exc:
        sections.append(r.kv("Cross-check", [("not done", str(exc))]))
    name = s.qc.data[upto].operation.name if 0 <= upto < len(s.qc.data) else "start"
    return r.report(f"State after instruction {upto} ({name})", sections, notes=[SIM])


def run_to(ctx: Any, payload: Any) -> dict[str, Any]:
    """Run forward to an instruction and/or until a condition holds."""
    dbg, r = _dbg(ctx), ctx.sdk.report
    p = payload or {}
    qc, _, _ = _circuit(ctx, p)
    s = dbg.DebugSession(qc, seed=int(p.get("seed") or 0), engine=ctx.sdk.engine)
    try:
        s.add_breakpoint(at=p.get("at"), condition=p.get("condition"))
        start = int(p.get("from") or 0)
        while not s.finished and s.frames[0].i < start:
            s.step_over()
        res = s.run(max_steps=5000)
    except dbg.DebugError as exc:
        raise _err(exc) from exc
    if res["reason"] != "breakpoint":
        return r.report("The breakpoint was not reached", [r.kv("Result", [("reason", res["reason"]), ("steps taken", res["steps"]), ("error", res.get("error"))])])
    v = s.view()
    return r.report(f"Stopped at instruction {res['position']}", _state_sections(r, v), notes=[f"Breakpoint {res['breakpoint']['at'] or ''} {res['breakpoint']['condition'] or ''}".strip() + f" after {res['steps']} step(s).", SIM])


def shots(ctx: Any, payload: Any) -> dict[str, Any]:
    """Shot-level analysis: MENOS's counts against the exact distribution, and how an ordered sample converges."""
    dbg, r = _dbg(ctx), ctx.sdk.report
    p = payload or {}
    qc, _, _ = _circuit(ctx, p)
    n_shots, seed = int(p.get("shots") or 4000), int(p.get("seed") or 7)
    if not qc.num_clbits:
        raise ValueError("the circuit measures nothing: there are no shots to analyse")
    try:
        why = ctx.sdk.engine.preflight(qc)
        if why:
            raise ValueError(f"MENOS cannot run this circuit: {why}")
        out = ctx.sdk.engine.run(qc, shots=n_shots, seed=seed)
        expected = dbg.exact_distribution(qc)
        a = dbg.analyze_counts(out["counts"], expected)
    except dbg.DebugError as exc:
        raise _err(exc) from exc
    seq = dbg.sequence_from_distribution(expected, min(n_shots, 20000), seed)
    ag = a["against_exact"]
    return r.report(f"{n_shots} shots on MENOS (seed {seed})", [
        r.table("Outcomes (counts: observable on hardware)", ["outcome", "count", "frequency", "exact probability (simulator-only)", "99% interval low", "high"], [[x["outcome"], x["count"], x["frequency"], x["exact"], x["low"], x["high"]] for x in a["rows"]]),
        r.kv("Against the exact distribution", [("chi-squared test passed (99%)", ag["passed"]), ("p-value", ag["p_value"]), ("total variation distance", ag["tvd"]), ("method", ag["method"]), ("Shannon entropy of the counts (bits)", a["shannon_entropy_bits"]), ("effective number of outcomes", a["effective_outcomes"])]),
        r.table("Anomalies (outcomes the exact distribution gives probability 0)", ["outcome", "count"], a["impossible"], empty="None."),
        r.table("Per classical bit (from counts)", ["bit", "frequency of 1", "95% low", "95% high", "<Z>", "<Z> std. error"], [[f"c{m['bit']}", m["p1"], m["low"], m["high"], m["z_expectation"], m["z_se"]] for m in a["marginals"]]),
        r.table("Bit-pair correlations <Z⊗Z> (from counts)", ["bits", "<ZZ>", "std. error"], [[f"c{c['a']}, c{c['b']}", c["zz"], c["se"]] for c in a["correlations"]], empty="One bit only."),
        r.table(f"Convergence of an ordered sample of {seq['shots']} shots (drawn from the exact distribution, seed {seed})", ["shots", "TVD to exact", "1/sqrt(shots)", "distinct outcomes"], [[c["shots"], c["tvd"], c["scale"], c["support"]] for c in seq["convergence"]]),
        r.code("First 50 shots of that sample, in order", " ".join(seq["first"]))],
        notes=["MENOS returns counts, not each shot in order: the ordered sample is drawn by the SDK from the exact distribution (simulator-generated), to show convergence; per-shot feed-forward is not available."])


def replay(ctx: Any, payload: Any) -> dict[str, Any]:
    """Deterministic replay: the same seed gives the same counts; another seed differs only statistically."""
    sdk = ctx.sdk
    r = sdk.report
    qc, _, _ = _circuit(ctx, payload)
    if not qc.num_clbits:
        raise ValueError("the circuit measures nothing")
    seed = int((payload or {}).get("seed") or 7)
    shots_ = int((payload or {}).get("shots") or 2000)
    why = sdk.engine.preflight(qc)
    if why:
        raise ValueError(f"MENOS cannot run this circuit: {why}")
    a = sdk.engine.run(qc, shots=shots_, seed=seed)["counts"]
    b = sdk.engine.run(qc, shots=shots_, seed=seed)["counts"]
    c = sdk.engine.run(qc, shots=shots_, seed=seed + 1)["counts"]
    return r.report("Replay", [r.kv("Results", [("same seed, identical counts", a == b), ("another seed: total variation distance", sdk.verify.tvd(sdk.verify.normalise(a), sdk.verify.normalise(c)))]),
                               r.table("Counts", ["outcome", f"seed {seed}", f"seed {seed} again", f"seed {seed + 1}"], [[k, a.get(k, 0), b.get(k, 0), c.get(k, 0)] for k in sorted(set(a) | set(c))])],
                    notes=["Simulator replay with the same engine, seed and settings. A hardware run can only be reconstructed from its submitted program and records; it does not replay the device's physics.",
                           "To replay a stepped session (steps, measurement outcomes, breakpoints), use Reproduce with the session's bundle."])


def reproduce(ctx: Any, payload: Any) -> dict[str, Any]:
    """Rebuild a failure-reproduction bundle and check it reaches the same state or the same failure."""
    dbg, r = _dbg(ctx), ctx.sdk.report
    b = (payload or {}).get("bundle")
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except ValueError as exc:
            raise ValueError(f"the bundle is not JSON: {exc}") from exc
    if not isinstance(b, dict):
        raise ValueError("paste a bundle (JSON) exported from a debug session")
    try:
        res = dbg.reproduce(b, engine=ctx.sdk.engine)
    except dbg.DebugError as exc:
        raise _err(exc) from exc
    return r.report("Reproduced" if res["reproduced"] else "Not reproduced", [
        r.table("Checks", ["check", "expected", "got", "ok"], [[c["what"], c["expected"], c["got"], c["ok"]] for c in res["checks"]]),
        r.kv("Replay", [("steps replayed", res["steps_replayed"]), ("seed", res["seed"]), ("software versions that differ", res["version_differences"] or "none")])],
        notes=["Replayed from the bundle's circuit, seed and steps. Mid-circuit measurement outcomes come from the seeded generator, so they repeat exactly."])


def compare(ctx: Any, payload: Any) -> dict[str, Any]:
    """Simulator versus reference: MENOS, exact linear algebra and Aer (when installed) on the same circuit."""
    dbg, r = _dbg(ctx), ctx.sdk.report
    p = payload or {}
    qc, label, _ = _circuit(ctx, p)
    try:
        c = dbg.compare_engines(qc, shots=int(p.get("shots") or 4000), seed=int(p.get("seed") or 1), engine=ctx.sdk.engine)
    except dbg.DebugError as exc:
        raise _err(exc) from exc
    rows = [[e["engine"], e["available"], e.get("state_fidelity"), e.get("max_probability_difference"), e.get("counts_tvd_vs_exact"), e.get("chi2_passed_99"), e.get("method"), e.get("reason") or e.get("counts_note") or ""] for e in c["engines"]]
    return r.report(f"Simulator versus reference: {label}", [
        r.table("Engines (the reference is exact linear algebra)", ["engine", "ran", "state fidelity with reference", "max probability difference", "counts TVD to exact", "chi-squared passed (99%)", "method", "note"], rows),
        r.table("Engine against engine (counts)", ["a", "b", "TVD"], [[x["a"], x["b"], x["tvd"]] for x in c["pairs"]], empty="Fewer than two engines produced counts.")],
        notes=[c["note"], "Aer runs in a child process (it and MENOS carry separate LAPACK libraries)."])


def investigate(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    target = (payload or {}).get("target") or "backend:menos"
    findings: list[list[Any]] = []
    try:
        w = sdk.workload.stages(payload, target)
    except Exception as exc:  # noqa: BLE001 - the error is the finding
        return r.report("Investigation", [r.table("Findings", ["kind", "where", "what"], [["does not build or compile", "workflow", str(exc)]])])
    t = sdk.qtd.get(target)
    native = {i["name"] for i in t.get("instructions") or []} if t.get("instructions") is not None else None
    for st in w["stages"]:
        src, comp = st["source"], st["compiled"]
        if src is None:
            continue
        for i in sdk.debugging.check(src, engine=sdk.engine):
            if i["severity"] != "info":
                findings.append([i["code"].replace("_", " "), f"{st['id']} {i['path'] or ''}".strip(), i["message"]])
        why = sdk.engine.preflight(src)
        if why:
            findings.append(["not runnable on MENOS", st["id"], why])
        chk = sdk.verify.compiled_matches(src, comp)
        if chk.get("passed") is False:
            findings.append(["compiler inconsistency", st["id"], f"the compiled circuit differs from its source ({chk.get('method')}, max difference {chk.get('max_difference')})"])
        if native is not None:
            left = sorted({inst.operation.name for inst in comp.data} - native - {"barrier", "measure"})
            if left:
                findings.append(["unsupported instruction", st["id"], f"{', '.join(left)} remain after compiling for {target}"])
        if src.num_clbits and not why and src.num_qubits <= 20:
            out = sdk.engine.run(src, shots=4000, seed=3)
            ref = sdk.engine.run(src, shots=4000, seed=3)
            if out["counts"] != ref["counts"]:
                findings.append(["non-determinism", st["id"], "two runs with the same seed differ"])
    return r.report("Investigation", [r.table("Findings", ["kind", "where", "what"], findings, empty="Nothing found: every stage builds, compiles to the same operation and runs on MENOS.")],
                    notes=["Checks: parameters, unsupported constructs, MENOS's support, Studio's compile check, instructions left outside the target's set, determinism under a seed."])


def trace(ctx: Any, payload: Any) -> dict[str, Any]:
    r = ctx.sdk.report
    qeg = (payload or {}).get("qeg")
    if not isinstance(qeg, dict):
        raise ValueError("choose a run first")
    evs = qeg.get("events") or []
    rows = [[i, e.get("type"), e.get("t"), e.get("stage") or e.get("node"), (e.get("message") or "")[:160]] for i, e in enumerate(evs)]
    lanes: dict[str, dict[str, Any]] = {}
    for e in evs:
        if e.get("type") in ("stage_start", "stage_end") and e.get("stage"):
            lanes.setdefault(e["stage"], {})[e["type"]] = e.get("t")
    t0 = min((v.get("stage_start", 0) for v in lanes.values()), default=0)
    tl = {"kind": "timeline", "title": "Stages over time (s)", "unit": "s", "lanes": [{"label": k, "items": [{"start": v.get("stage_start", t0) - t0, "end": v.get("stage_end", v.get("stage_start", t0)) - t0, "label": k}]} for k, v in lanes.items()]}
    kinds: dict[str, int] = {}
    for e in evs:
        kinds[str(e.get("type"))] = kinds.get(str(e.get("type")), 0) + 1
    return r.report("Execution trace", [tl, r.kv("Event counts by type", list(kinds.items())), r.table("Events", ["#", "type", "time", "stage", "message"], rows)], notes=["From the run's stored events (a stored run is a record of what happened, not a re-execution)."])
