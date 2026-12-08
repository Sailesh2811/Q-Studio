"""Quantum Debugger: step a circuit, inspect its state, check its shots, replay runs, investigate errors.

Stepping simulates each prefix of the circuit on MENOS's dense engine (one MENOS run per step; the cost is
reported). MENOS has no checkpoint or per-gate API, so this is how a step is taken; the state is only for
simulators, and MENOS's dense engine is the only one that produces a statevector."""

from __future__ import annotations

import re
from typing import Any

import numpy as np

STEP_MAX_QUBITS = 16


def _source(ctx: Any, payload: Any) -> tuple[Any, dict[str, Any]]:
    w = ctx.sdk.workload.stages(payload, "backend:menos", optimization_level=0)
    idx = int((payload or {}).get("stage") or 0)
    if idx >= len(w["stages"]):
        raise ValueError(f"the workflow has {len(w['stages'])} compiled stage(s)")
    st = w["stages"][idx]
    if st["source"] is None:
        raise ValueError("this stage has no source circuit")
    return st["source"], st


def _gates(qc: Any) -> list[int]:
    return [i for i, inst in enumerate(qc.data) if inst.operation.name not in ("measure", "barrier")]


def _prefix(qc: Any, upto: int) -> Any:
    from qiskit import QuantumCircuit

    p = QuantumCircuit(qc.num_qubits)
    for i, inst in enumerate(qc.data):
        if i > upto:
            break
        if inst.operation.name in ("measure", "barrier"):
            continue
        if inst.operation.name in ("reset",) or getattr(inst.operation, "condition", None) is not None or inst.operation.name in ("if_else", "while_loop", "for_loop", "switch_case"):
            raise ValueError(f"instruction {i} ({inst.operation.name}) needs mid-circuit measurement or classical control, which MENOS's stepping cannot simulate (MENOS runs static circuits)")
        p.append(inst.operation, [p.qubits[qc.find_bit(q).index] for q in inst.qubits])
    return p


def _node_of(st: dict[str, Any], qc: Any) -> dict[int, str]:
    """Which workflow node each instruction came from. The IR's operations map onto the circuit in order; a
    measurement of k qubits becomes k instructions. When the counts do not line up, nothing is claimed."""
    spans = st.get("spans") or []
    ops = st.get("ops") or []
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


def steps(ctx: Any, payload: Any) -> dict[str, Any]:
    r = ctx.sdk.report
    qc, st = _source(ctx, payload)
    nodes = _node_of(st, qc)
    rows = []
    for i, inst in enumerate(qc.data):
        params = []
        for p in inst.operation.params:
            try:
                params.append(round(float(p), 6))
            except (TypeError, ValueError):
                params.append(str(p))
        rows.append([i, inst.operation.name, [qc.find_bit(q).index for q in inst.qubits], [qc.find_bit(c).index for c in inst.clbits] or "", params or "", nodes.get(i, "—")])
    why = ctx.sdk.engine.preflight(qc)
    return r.report(f"Stage {st['id']}: {len(qc.data)} instructions", [r.table("Instructions (the stage's circuit before compiling)", ["#", "instruction", "qubits", "classical bits", "parameters", "workflow node"], rows),
                                                                       r.kv("MENOS", [("runs this circuit", why is None), ("why not", why)])],
                    notes=["Step to an instruction in the State tab; a breakpoint runs forward until its condition holds."])


def _inspect(sdk: Any, qc: Any, upto: int, keep: list[int]) -> tuple[list[dict[str, Any]], np.ndarray]:
    r = sdk.report
    p = _prefix(qc, upto)
    if p.num_qubits > STEP_MAX_QUBITS:
        raise ValueError(f"{p.num_qubits} qubits: state inspection is done up to {STEP_MAX_QUBITS}")
    psi = sdk.circuit.statevector(p)
    from qiskit.quantum_info import Statevector

    exact = Statevector(p).data
    n = p.num_qubits
    probs = sorted(sdk.circuit.probabilities(psi).items(), key=lambda kv: -kv[1])[:32]
    amps = [[k, f"{psi[int(k, 2)].real:+.5f}{psi[int(k, 2)].imag:+.5f}i", abs(psi[int(k, 2)]), float(np.angle(psi[int(k, 2)])), v] for k, v in probs]
    sections = [r.table("Amplitudes (largest 32)", ["basis", "amplitude", "magnitude", "phase (rad)", "probability"], amps),
                {"kind": "bloch", "title": "Bloch vectors of each qubit", "vectors": [{"label": f"q{q}", **dict(zip("xyz", sdk.circuit.bloch(psi, q)))} for q in range(min(n, 12))]},
                r.table("Entanglement of each qubit with the rest (von Neumann entropy of its reduced state, bits)", ["qubit", "entropy"], [[f"q{q}", e] for q, e in enumerate(sdk.circuit.entanglement(psi)["per_qubit_entropy"])])]
    keep = [q for q in keep if 0 <= q < n][:3]
    if keep:
        rho = sdk.circuit.reduced_density(psi, keep)
        sections.append(r.code(f"Reduced density matrix of qubits {keep}", "\n".join("  ".join(f"{z.real:+.4f}{z.imag:+.4f}i" for z in row) for row in rho)))
    sections.append(r.kv("Check", [("fidelity of MENOS's state with exact linear algebra", sdk.circuit.fidelity(psi, exact)), ("MENOS runs for this step", 1)]))
    return sections, psi


def state(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    qc, st = _source(ctx, payload)
    upto = int((payload or {}).get("step") if (payload or {}).get("step") not in (None, "") else len(qc.data) - 1)
    if not -1 <= upto < len(qc.data):
        raise ValueError(f"the stage has instructions 0 to {len(qc.data) - 1} (−1 for the initial state)")
    keep = [int(x) for x in re.findall(r"\d+", str((payload or {}).get("qubits") or ""))]
    sections, _ = _inspect(sdk, qc, upto, keep)
    name = qc.data[upto].operation.name if 0 <= upto < len(qc.data) else "start"
    return sdk.report.report(f"State after instruction {upto} ({name})", sections, notes=["Simulator state (MENOS dense engine): not observable on hardware."])


def _condition(text: str) -> Any:
    t = text.strip()
    m = re.match(r"^p\(\s*([01]+)\s*\)\s*(>=|>|<=|<)\s*([0-9.eE-]+)$", t)
    if m:
        basis, op, v = m[1], m[2], float(m[3])
        return lambda psi: _cmp(float(abs(psi[int(basis, 2)]) ** 2) if int(basis, 2) < len(psi) else 0.0, op, v), f"P({basis}) {op} {v}"
    m = re.match(r"^entropy\(\s*q?(\d+)\s*\)\s*(>=|>|<=|<)\s*([0-9.eE-]+)$", t)
    if m:
        q, op, v = int(m[1]), m[2], float(m[3])
        from qaulium_sdk import circuit as C

        return lambda psi: _cmp(C.entropy(C.reduced_density(psi, [q])), op, v), f"entropy of q{q} {op} {v}"
    raise ValueError("a condition is like p(011) > 0.4 or entropy(q2) > 0.5")


def _cmp(a: float, op: str, b: float) -> bool:
    return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]


def run_to(ctx: Any, payload: Any) -> dict[str, Any]:
    """Run forward until a breakpoint: an instruction number, or a condition on the state."""
    sdk = ctx.sdk
    r = sdk.report
    qc, st = _source(ctx, payload)
    p = payload or {}
    start = int(p.get("from") or 0)
    gates = [i for i in _gates(qc) if i >= start]
    stop_at = int(p["at"]) if p.get("at") not in (None, "") else None
    cond, desc = _condition(p["condition"]) if p.get("condition") else (None, None)
    runs = 0
    for i in gates:
        if stop_at is not None and i < stop_at:
            continue
        psi = sdk.circuit.statevector(_prefix(qc, i))
        runs += 1
        if (stop_at is not None and i == stop_at) or (cond and cond(psi)):
            sections, _ = _inspect(sdk, qc, i, [])
            return r.report(f"Stopped after instruction {i} ({qc.data[i].operation.name})", sections,
                            notes=[f"Breakpoint: {desc or f'instruction {stop_at}'}.", f"Cost: {runs + 1} MENOS run(s) (one per step taken, one for this view)."])
        if runs > 200:
            break
    return r.report("The breakpoint was not reached", [r.kv("Searched", [("instructions", len(gates)), ("MENOS runs", runs), ("condition", desc), ("instruction", stop_at)])])


def shots(ctx: Any, payload: Any) -> dict[str, Any]:
    """Shot-level analysis: MENOS's counts against the exact distribution of the same circuit."""
    sdk = ctx.sdk
    r = sdk.report
    qc, st = _source(ctx, payload)
    p = payload or {}
    n_shots = int(p.get("shots") or 4000)
    seed = int(p.get("seed") or 7)
    if not qc.num_clbits:
        raise ValueError("the stage measures nothing: there are no shots to analyse")
    out = sdk.engine.run(qc, shots=n_shots, seed=seed)
    from qiskit.quantum_info import Statevector

    unmeasured = qc.remove_final_measurements(inplace=False)
    meas = {qc.find_bit(inst.clbits[0]).index: qc.find_bit(inst.qubits[0]).index for inst in qc.data if inst.operation.name == "measure"}
    sv = Statevector(unmeasured)
    probs = sv.probabilities_dict()
    expected: dict[str, float] = {}
    nb = qc.num_clbits
    for basis, pr in probs.items():
        bits = ["0"] * nb
        for c, q in meas.items():
            bits[nb - 1 - c] = basis[len(basis) - 1 - q]
        k = "".join(bits)
        expected[k] = expected.get(k, 0.0) + float(pr)
    cmp = sdk.verify.compare_counts(out["counts"], expected)
    anomalies = [[k, v] for k, v in out["counts"].items() if expected.get(k, 0.0) < 1e-12]
    rows = [[k, out["counts"].get(k, 0), out["counts"].get(k, 0) / n_shots, expected.get(k, 0.0), *cmp["intervals"].get(k, [None, None])] for k in sorted(set(out["counts"]) | set(expected))]
    marg = []
    for c in range(nb):
        ones = sum(v for k, v in out["counts"].items() if k[nb - 1 - c] == "1")
        marg.append([f"c{c}", ones / n_shots, sum(v for k, v in expected.items() if k[nb - 1 - c] == "1")])
    return r.report(f"{n_shots} shots on MENOS (seed {seed})", [
        r.table("Outcomes", ["outcome", "count", "frequency", "exact probability", "99% interval low", "high"], rows),
        r.kv("Against the exact distribution", [("chi-squared test passed (99%)", cmp.get("passed")), ("p-value", cmp.get("p_value")), ("total variation distance", cmp["tvd"]), ("method", cmp.get("method"))]),
        r.table("Anomalies (outcomes the exact distribution gives probability 0)", ["outcome", "count"], anomalies, empty="None."),
        r.table("Per classical bit", ["bit", "frequency of 1", "exact"], marg)],
        notes=["MENOS returns counts, not each shot in order: per-shot sequences and feed-forward decisions are not available."])


def replay(ctx: Any, payload: Any) -> dict[str, Any]:
    """Deterministic replay: the same seed gives the same counts; another seed differs only statistically."""
    sdk = ctx.sdk
    r = sdk.report
    qc, _ = _source(ctx, payload)
    if not qc.num_clbits:
        raise ValueError("the stage measures nothing")
    seed = int((payload or {}).get("seed") or 7)
    shots_ = int((payload or {}).get("shots") or 2000)
    a = sdk.engine.run(qc, shots=shots_, seed=seed)["counts"]
    b = sdk.engine.run(qc, shots=shots_, seed=seed)["counts"]
    c = sdk.engine.run(qc, shots=shots_, seed=seed + 1)["counts"]
    return r.report("Replay", [r.kv("Results", [("same seed, identical counts", a == b), ("another seed: total variation distance", sdk.verify.tvd(sdk.verify.normalise(a), sdk.verify.normalise(c)))]),
                               r.table("Counts", ["outcome", f"seed {seed}", f"seed {seed} again", f"seed {seed + 1}"], [[k, a.get(k, 0), b.get(k, 0), c.get(k, 0)] for k in sorted(set(a) | set(c))])],
                    notes=["Simulator replay with the same engine, seed and settings. A hardware run can only be reconstructed from its submitted program and records; it does not replay the device's physics."])


def investigate(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = ctx.sdk
    r = sdk.report
    target = (payload or {}).get("target") or "backend:menos"
    findings = []
    try:
        w = sdk.workload.stages(payload, target)
    except Exception as exc:  # noqa: BLE001 - the error is the finding
        return r.report("Investigation", [r.table("Findings", ["kind", "where", "what"], [["does not build or compile", "workflow", str(exc)]])])
    t = sdk.qtd.get(target)
    native = {i["name"] for i in t.get("instructions") or []} if t.get("instructions") is not None else None
    for st in w["stages"]:
        src, comp = st["source"], st["compiled"]
        if src is not None:
            for i, inst in enumerate(src.data):
                for p in inst.operation.params:
                    try:
                        if not np.isfinite(float(p)):
                            findings.append(["bad parameter", f"{st['id']} #{i}", f"{inst.operation.name} has a non-finite parameter"])
                    except (TypeError, ValueError):
                        findings.append(["unbound parameter", f"{st['id']} #{i}", f"{inst.operation.name}({p}): bound only when the workflow runs"])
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
                    notes=["Checks: parameters, MENOS's support, Studio's compile check, instructions left outside the target's set, determinism under a seed."])


def trace(ctx: Any, payload: Any) -> dict[str, Any]:
    r = ctx.sdk.report
    qeg = (payload or {}).get("qeg")
    if not isinstance(qeg, dict):
        raise ValueError("choose a run first")
    rows = [[i, e.get("type"), e.get("t"), e.get("stage") or e.get("node"), (e.get("message") or "")[:160]] for i, e in enumerate(qeg.get("events") or [])]
    lanes = {}
    for e in qeg.get("events") or []:
        if e.get("type") in ("stage_start", "stage_end") and e.get("stage"):
            lanes.setdefault(e["stage"], {})[e["type"]] = e.get("t")
    t0 = min((v.get("stage_start", 0) for v in lanes.values()), default=0)
    tl = {"kind": "timeline", "title": "Stages over time (s)", "unit": "s", "lanes": [{"label": k, "items": [{"start": v.get("stage_start", t0) - t0, "end": v.get("stage_end", v.get("stage_start", t0)) - t0, "label": k}]} for k, v in lanes.items()]}
    return r.report("Execution trace", [tl, r.table("Events", ["#", "type", "time", "stage", "message"], rows)], notes=["From the run's stored events."])
