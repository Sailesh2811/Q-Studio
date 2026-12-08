"""Quantum Architect: instruction sets, architectures, an instruction simulator, a circuit designer, and the
compatibility verdict of a workload with a target. Everything comes from target descriptions (QTD), exact
linear algebra on small systems, MENOS, and Studio's compiler, through the SDK."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

TEMPLATES = json.loads((Path(__file__).resolve().parent / "templates.json").read_text(encoding="utf-8"))


def _sdk(ctx: Any) -> Any:
    return ctx.sdk


def _target(ctx: Any, payload: Any, key: str = "target") -> dict[str, Any]:
    tid = (payload or {}).get(key) or ctx.setting("qaulium.quantum-architect.default-target", "backend:menos")
    if str(tid).startswith("template:"):
        name = str(tid).split(":", 1)[1]
        if name not in TEMPLATES:
            raise ValueError(f"no template {name}")
        return TEMPLATES[name]
    return _sdk(ctx).qtd.get(tid)


def _num(v: Any) -> Any:
    return None if v is None else float(v)


def _per(ins: dict[str, Any], field: str) -> str | None:
    vals = [p.get(field) for p in ins.get("per_qubits") or [] if p.get(field) is not None]
    if not vals:
        return None
    unit = " s" if field == "duration_s" else ""
    return f"{min(vals):.3g}–{max(vals):.3g}{unit} over {len(vals)} qubit set(s)" if len(vals) > 1 else f"{vals[0]:.3g}{unit}"


def _matrix_text(name: str, nparams: int | None, sdk: Any) -> str | None:
    if nparams is None or nparams > 0:
        return None
    try:
        m = np.array(sdk.qtd.unitary(name))
    except Exception:  # noqa: BLE001 - measure, reset, delay: no matrix
        return None
    if m.shape[0] > 4:
        return f"{m.shape[0]}×{m.shape[0]} matrix"
    return "\n".join("  ".join(f"{z.real:+.3f}{z.imag:+.3f}i" for z in row) for row in m)


def explore(ctx: Any, payload: Any) -> dict[str, Any]:
    """Instruction Set Explorer: every instruction of a target with what the description gives; a comparison."""
    sdk = _sdk(ctx)
    r = sdk.report
    t = _target(ctx, payload)
    ins = t.get("instructions")
    sections = [r.kv("Target", [("id", t["id"]), ("source", f"{t['source']['kind']}: {t['source'].get('detail')}"), ("qubits", t["qubits"].get("count") or t["qubits"].get("max")),
                                 ("calibration", t["source"].get("calibration_date")), ("calibration reference", t["source"].get("calibration_ref"))])]
    if t["source"]["kind"] == "user-authored-template":
        sections.append(r.text("Template", "A labelled template of a computational model, not a description of any real device: it has no measured values."))
    if ins is None:
        sections.append(r.text("Instructions", "This target has no native instruction set: it takes any instruction its SDK can express."))
    else:
        rows = []
        for i in ins:
            rows.append([i["name"], i["type"], i["arity"], i["parameters"], i.get("definition"), "any qubits" if i.get("per_qubits") is None else f"{len(i['per_qubits'])} qubit set(s)",
                         _per(i, "duration_s"), _per(i, "error"), i.get("decomposition"), "yes" if i.get("classical") else "no"])
        sections.append(r.table("Instructions", ["name", "type", "arity", "parameters", "definition", "where it acts", "duration", "error", "decomposition", "classical"], rows))
        mats = [[i["name"], _matrix_text(i["name"], i["parameters"], sdk)] for i in ins if i["type"] == "gate" and i["arity"] and i["arity"] <= 2]
        sections.append(r.table("Matrices (Qiskit's definitions, exact)", ["instruction", "matrix"], [m for m in mats if m[1]], notes=["Parametrised instructions: use the Instruction simulator tab with values."]))
    other = (payload or {}).get("compare")
    if other:
        u = _target(ctx, payload, "compare")
        a = {i["name"] for i in ins or []}
        b = {i["name"] for i in u.get("instructions") or []}
        sections.append(r.table(f"Compared with {u['id']}", ["instruction", t["id"], u["id"]], [[n, "yes" if n in a else "—", "yes" if n in b else "—"] for n in sorted(a | b)],
                                notes=[] if (ins is not None and u.get("instructions") is not None) else ["One of the targets takes any instruction: the comparison lists only named ones."]))
    sections.append(r.items("Not given by this target's source", t.get("unavailable") or []))
    return r.report(f"Instruction set of {t['id']}", sections)


def architecture(ctx: Any, payload: Any) -> dict[str, Any]:
    """Hardware Architecture Visualiser: topology, directed coupling, per-qubit and per-edge properties."""
    sdk = _sdk(ctx)
    r = sdk.report
    t = _target(ctx, payload)
    edges = (t.get("connectivity") or {}).get("directed_edges")
    n = t["qubits"].get("count")
    sections = []
    if t["source"]["kind"] == "user-authored-template":
        sections.append(r.text("Template", t.get("model", "")))
    if edges is None:
        sections.append(r.text("Connectivity", "All to all: any two qubits can interact (no coupling map)." if t["connectivity"].get("all_to_all") else "Not given by the source."))
    else:
        nodes = sorted({q for e in edges for q in e} | set(range(n or 0)))
        errs: dict[tuple[int, int], Any] = {}
        durs: dict[tuple[int, int], Any] = {}
        for i in t.get("instructions") or []:
            if i.get("arity") == 2:
                for p in i.get("per_qubits") or []:
                    k = tuple(p["qubits"])
                    if p.get("error") is not None:
                        errs[k] = (i["name"], p["error"])
                    if p.get("duration_s") is not None:
                        durs[k] = (i["name"], p["duration_s"])
        sections.append({"kind": "graph", "title": f"Coupling ({len(edges)} directed edges)", "nodes": [{"id": q} for q in nodes],
                         "edges": [{"from": a, "to": b, "label": f"{a}→{b}" + (f" {errs[(a, b)][0]} error {errs[(a, b)][1]:.3g}" if (a, b) in errs else "")} for a, b in edges]})
        sections.append(r.table("Directed edges", ["from", "to", "two-qubit instruction", "error", "duration (s)"],
                                [[a, b, (errs.get((a, b)) or durs.get((a, b)) or [None])[0], (errs.get((a, b)) or [None, None])[1], (durs.get((a, b)) or [None, None])[1]] for a, b in edges]))
        degree = {q: sum(1 for e in edges if q in e) // 1 for q in nodes}
        sections.append(r.bars("Connections per qubit (directed edges touching it)", [(f"q{q}", degree[q]) for q in nodes]))
    props = t["qubits"].get("properties") or []
    if props:
        sections.append(r.table("Qubits (calibration)", ["qubit", "T1 (s)", "T2 (s)", "readout error", "P(0|1)", "P(1|0)", "frequency (Hz)"],
                                [[p["index"], p.get("t1_s"), p.get("t2_s"), p.get("readout_error"), p.get("prob_meas0_prep1"), p.get("prob_meas1_prep0"), p.get("frequency_hz")] for p in props]))
        sections.append(r.bars("Readout error per qubit", [(f"q{p['index']}", p.get("readout_error")) for p in props]))
    native = {}
    for i in t.get("instructions") or []:
        for p in i.get("per_qubits") or []:
            for q in p["qubits"]:
                native.setdefault(q, set()).add(i["name"])
    if native:
        sections.append(r.table("Native instructions per qubit", ["qubit", "instructions"], [[q, ", ".join(sorted(v))] for q, v in sorted(native.items())]))
    sections.append(r.kv("Timing", [("dt (s)", t.get("dt_s")), ("constraints", t.get("timing_constraints")), ("measurement groups", t.get("measurement_groups")), ("simultaneity", t.get("simultaneity"))]))
    if (payload or {}).get("compare"):
        u = _target(ctx, payload, "compare")
        def row(x: dict[str, Any]) -> list[Any]:
            ps = x["qubits"].get("properties") or []
            t1 = [p["t1_s"] for p in ps if p.get("t1_s")]
            ro = [p["readout_error"] for p in ps if p.get("readout_error") is not None]
            e = (x.get("connectivity") or {}).get("directed_edges")
            return [x["id"], x["qubits"].get("count"), "all to all" if e is None else len(e), len(x.get("instructions") or []) if x.get("instructions") is not None else "any",
                    float(np.median(t1)) if t1 else None, float(np.median(ro)) if ro else None, x["source"].get("calibration_date")]
        sections.append(r.table("Comparison", ["target", "qubits", "directed edges", "instructions", "median T1 (s)", "median readout error", "calibration"], [row(t), row(u)]))
    return r.report(f"Architecture of {t['id']}", sections, notes=[f"Source: {t['source']['kind']} ({t['source'].get('detail')})."])


def _state(label: str, n: int) -> np.ndarray:
    label = (label or "0" * n).strip()
    if label in ("+", "-", "i", "-i") and n == 1:
        s = 1 / math.sqrt(2)
        return {"+": np.array([s, s]), "-": np.array([s, -s]), "i": np.array([s, 1j * s]), "-i": np.array([s, -1j * s])}[label].astype(complex)
    if len(label) != n or set(label) - {"0", "1"}:
        raise ValueError(f"input state {label!r}: give {n} bit(s) like {'0' * n}, or + - i -i for one qubit")
    v = np.zeros(2**n, dtype=complex)
    v[int(label, 2)] = 1
    return v


def simulate_gate(ctx: Any, payload: Any) -> dict[str, Any]:
    """Interactive Instruction Simulator: matrix, input and output states, probabilities, Bloch vectors, a sweep,
    and the instruction's decomposition on a target compared with it. An inspection aid on small systems."""
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    name = str(p.get("gate") or "h")
    params = [float(x) for x in str(p.get("params") or "").replace(",", " ").split()] if p.get("params") else []
    U = np.array(sdk.qtd.unitary(name, params))
    n = int(round(math.log2(U.shape[0])))
    psi = _state(str(p.get("input") or "0" * n), n)
    out = U @ psi
    probs = {format(i, f"0{n}b"): float(abs(a) ** 2) for i, a in enumerate(out)}
    sections = [r.code("Matrix (exact)", "\n".join("  ".join(f"{z.real:+.4f}{z.imag:+.4f}i" for z in row) for row in U)),
                r.table("States", ["basis", "input amplitude", "output amplitude", "output probability"],
                        [[format(i, f"0{n}b"), f"{psi[i].real:+.4f}{psi[i].imag:+.4f}i", f"{out[i].real:+.4f}{out[i].imag:+.4f}i", probs[format(i, f"0{n}b")]] for i in range(2**n)])]
    vecs = []
    for q in range(n):
        for lbl, st in (("in", psi), ("out", out)):
            x, y, z = sdk.circuit.bloch(st, q)
            vecs.append({"label": f"q{q} {lbl}", "x": x, "y": y, "z": z})
    sections.append({"kind": "bloch", "title": "Bloch vectors (each qubit's reduced state)", "vectors": vecs,
                     "notes": ["Inside the sphere (shorter than 1) means that qubit is entangled with the others."] if n > 1 else []})
    if params:
        lo, hi, steps = float(p.get("sweep_from") or 0), float(p.get("sweep_to") or 2 * math.pi), int(p.get("sweep_steps") or 9)
        rows = []
        for k in range(max(2, min(steps, 50))):
            th = lo + (hi - lo) * k / (max(2, min(steps, 50)) - 1)
            o = np.array(sdk.qtd.unitary(name, [th] + params[1:])) @ psi
            rows.append([round(th, 6)] + [float(abs(a) ** 2) for a in o])
        sections.append(r.table(f"Sweep of the first parameter, {lo:g} to {hi:g}", ["value"] + [f"P({format(i, f'0{n}b')})" for i in range(2**n)], rows))
    target = p.get("target")
    if target:
        from qiskit import QuantumCircuit
        from qiskit.circuit.library import get_standard_gate_name_mapping

        g = type(get_standard_gate_name_mapping()[name])(*params) if params else get_standard_gate_name_mapping()[name]
        qc = QuantumCircuit(n)
        qc.append(g, list(range(n)))
        comp = sdk.compiler.compile(qc, target, optimization_level=1)
        eq = sdk.verify.compiled_matches(qc, comp["circuit"])
        sections.append(r.kv(f"Decomposition on {target}", [("instructions", comp["metrics"]["gates"]), ("two-qubit", comp["metrics"]["two_qubit_gates"]), ("depth", comp["metrics"]["depth"]),
                                                          ("same operation (Studio's compile check)", eq.get("passed")), ("check", eq.get("method"))]))
        sections.append(r.code("Decomposition (OpenQASM 3)", comp["qasm3"]))
    return r.report(f"{name}{'(' + ', '.join(f'{x:g}' for x in params) + ')' if params else ''}", sections, notes=["Exact linear algebra on this instruction alone: an inspection aid, not a simulation of a device."])


def verdict(ctx: Any, payload: Any) -> dict[str, Any]:
    """Compatibility verdict: can this workflow run on the target, and if not, exactly why."""
    sdk = _sdk(ctx)
    r = sdk.report
    t = _target(ctx, payload)
    tid = t["id"]
    reasons: list[str] = []
    rows = []
    mapping: list[list[Any]] = []
    try:
        w = sdk.workload.stages(payload, tid, optimization_level=int((payload or {}).get("level") or 1))
    except Exception as exc:  # noqa: BLE001 - the reason is the verdict
        return r.report(f"Not compatible with {tid}", [r.items("Why", [str(exc)])], summary="The workflow cannot be compiled for this target.")
    native = {i["name"] for i in t.get("instructions") or []} if t.get("instructions") is not None else None
    for st in w["stages"]:
        src, comp = st["source"], st["compiled"]
        ms = sdk.circuit.metrics(src) if src is not None else {}
        mc = sdk.circuit.metrics(comp)
        missing = sorted(set(ms.get("gate_counts", {})) - (native or set()) - {"measure", "barrier"}) if native is not None else []
        width = t["qubits"].get("count") or t["qubits"].get("max")
        if width is not None and src is not None and src.num_qubits > width:
            reasons.append(f"stage {st['id']}: {src.num_qubits} qubits, the target has {width}")
        caps = t.get("capabilities") or {}
        if caps.get("mid_circuit_measure") is False and src is not None:
            measured = set()
            for inst in src.data:
                qs = {src.find_bit(q).index for q in inst.qubits}
                if inst.operation.name == "measure":
                    measured |= qs
                elif inst.operation.name not in ("barrier",) and measured & qs:
                    reasons.append(f"stage {st['id']}: measures a qubit and keeps using it; {tid} runs only terminal measurements")
                    break
        rows.append([st["id"], ", ".join(st["nodes"]), ms.get("gates"), mc["gates"], ", ".join(missing) or "none", mc["swaps"], mc["depth"]])
        if comp.layout is not None and src is not None:
            first = list(comp.layout.initial_index_layout(filter_ancillas=True))
            last = list(comp.layout.final_index_layout(filter_ancillas=True))
            mapping.append([st["id"], ", ".join(f"q{v}: {first[v]}→{last[v]}" for v in range(src.num_qubits))])
    ok = not reasons
    sections = [r.table("Stages", ["stage", "nodes", "gates in", "gates out", "not native (translated)", "SWAPs added", "depth out"], rows),
                r.table("Logical to physical qubits (placed → after routing)", ["stage", "logical qubit: physical at start → at end"], mapping, empty="No placement recorded (the target has no coupling map)."),
                r.items("Why not" if not ok else "Notes", reasons or ["Every stage compiled for the target within its qubits; instructions it lacks were translated by the compiler (listed above)."])]
    if t.get("capabilities", {}).get("available") is False:
        sections.append(r.text("Running", t["capabilities"].get("unavailable_reason") or "This target does not run jobs."))
    return r.report(("Compatible with " if ok else "Not compatible with ") + tid, sections, summary="Judged on Studio's own compile for this target, not on a guess.")


def validate_circuit(ctx: Any, payload: Any) -> dict[str, Any]:
    """Circuit Designer: check an OpenQASM 3 circuit, show its metrics and (optionally) compile it for a target."""
    sdk = _sdk(ctx)
    r = sdk.report
    src = str((payload or {}).get("qasm") or "")
    if not src.strip():
        raise ValueError("write or paste a circuit (OpenQASM 3) first")
    qc = sdk.circuit.load(src)
    m = sdk.circuit.metrics(qc)
    sections = [r.kv("Circuit", [("qubits", m["qubits"]), ("classical bits", m["clbits"]), ("gates", m["gates"]), ("two-qubit", m["two_qubit"]), ("depth", m["depth"]), ("measurements", m["measurements"])]),
                r.code("As Studio reads it", sdk.circuit.to_qasm3(qc))]
    if (payload or {}).get("target"):
        comp = sdk.compiler.compile(qc, payload["target"], optimization_level=1)
        sections.append(r.kv(f"On {payload['target']}", [("gates", comp["metrics"]["gates"]), ("depth", comp["metrics"]["depth"]), ("SWAPs", comp["metrics"]["swaps"])]))
    if qc.num_qubits <= 12 and not any(i.operation.name in ("measure", "reset") for i in qc.data) and "engine.run" in ctx.granted:
        st = sdk.circuit.statevector(qc)
        sections.append(r.table("Final state (MENOS)", ["basis", "probability"], [[k, v] for k, v in sorted(sdk.circuit.probabilities(st).items())]))
    return r.report("Circuit check", sections)


def templates(ctx: Any, payload: Any) -> dict[str, Any]:
    r = _sdk(ctx).report
    return r.report("Technology templates", [r.table("Templates (labelled; no measured values)", ["id", "model", "connectivity", "native interaction"],
                                                       [[f"template:{k}", v["name"], v["connectivity_text"], v["interaction_text"]] for k, v in TEMPLATES.items()])])
