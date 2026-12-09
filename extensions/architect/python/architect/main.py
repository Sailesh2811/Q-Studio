"""Quantum Architect 2.0: a circuit designer (design model, validation, import and export, blocks, composition and
decomposition), an instruction set explorer, hardware topology, an instruction and circuit simulator, technology
profiles, and the compatibility verdict of a workflow or a circuit with a target. Everything comes from target
descriptions (QTD), exact linear algebra on small systems, MENOS, and Studio's compiler, through the SDK; the
core logic lives in ``qaulium_sdk.design``."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

TEMPLATES = json.loads((Path(__file__).resolve().parent / "templates.json").read_text(encoding="utf-8"))


def _sdk(ctx: Any) -> Any:
    return ctx.sdk


def _target(ctx: Any, payload: Any, key: str = "target") -> dict[str, Any]:
    tid = (payload or {}).get(key) or ctx.setting("qaulium.architect.default-target", "backend:menos")
    return _target_by_id(ctx, str(tid))


def _target_by_id(ctx: Any, tid: str) -> dict[str, Any]:
    if tid.startswith("template:"):
        name = tid.split(":", 1)[1]
        if name not in TEMPLATES:
            raise ValueError(f"no template {name}")
        return TEMPLATES[name]
    return _sdk(ctx).qtd.get(tid)


def _design(ctx: Any, payload: Any) -> dict[str, Any]:
    p = payload or {}
    if p.get("design") is not None:
        return p["design"]
    if str(p.get("qasm") or "").strip():
        return _sdk(ctx).design.from_text(str(p["qasm"]), "qasm")
    if p.get("workflow"):  # run from the command palette: the open workflow's first quantum stage
        sdk = _sdk(ctx)
        stages = sdk.workload.stages(p, str(p.get("target") or "backend:menos"), optimization_level=0)["stages"]
        for st in stages:
            if st["source"] is not None:
                d = sdk.design.from_qiskit(st["source"])
                d.pop("warnings", None)
                return d
    raise ValueError("no circuit given: open the Circuit designer view (or pass a design)")


def _rng(stat: Any, scale: float = 1.0, unit: str = "") -> str | None:
    if not stat:
        return None
    f = lambda v: f"{v * scale:.3g}"  # noqa: E731
    return f"{f(stat['min'])} / {f(stat['median'])} / {f(stat['max'])}{unit} (min / median / max over {stat['n']})"


# -- instruction set explorer ------------------------------------------------------------------------------------------


def explore(ctx: Any, payload: Any) -> dict[str, Any]:
    """Instruction Set Explorer: every instruction of a target with what the description gives; comparison of
    several targets; the gates of a circuit against the target."""
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    t = _target(ctx, p)
    others = [x for x in re.split(r"[,\s]+", str(p.get("compare") or "").strip()) if x]
    ins = t.get("instructions")
    sections = [r.kv("Target", [("id", t["id"]), ("source", f"{t['source']['kind']}: {t['source'].get('detail')}"), ("qubits", t["qubits"].get("count") or t["qubits"].get("max")),
                                 ("calibration", t["source"].get("calibration_date")), ("calibration reference", t["source"].get("calibration_ref"))])]
    if t["source"]["kind"] == "user-authored-template":
        sections.append(r.text("Template", "A labelled template of a computational model, not a description of any real device: it has no measured values."))
    data: dict[str, Any] = {"targets": [{"id": t["id"], "source": t["source"], "rows": sdk.design.instruction_table(t) if ins is not None else None, "unavailable": t.get("unavailable") or []}]}
    if ins is None:
        sections.append(r.text("Instructions", "This target has no native instruction set: it takes any instruction its SDK can express."))
    else:
        rows = []
        for row, i in zip(sdk.design.instruction_table(t), ins):
            rows.append([row["name"], row["type"], row["arity"], row["parameters"], i.get("definition"), "any qubits" if row["where"] is None else f"{row['where']} qubit set(s)",
                         _rng(row["duration_s"], 1e9, " ns"), _rng(row["error"]), i.get("decomposition"), "yes" if i.get("classical") else "no"])
        sections.append(r.table("Instructions", ["name", "type", "arity", "parameters", "definition", "where it acts", "duration", "error", "decomposition", "classical"], rows))
        mats = []
        for i in ins:
            if i["type"] == "gate" and i["arity"] and i["arity"] <= 2 and i.get("parameters") == 0:
                try:
                    info = sdk.design.instruction_info(i["name"])
                except ValueError:
                    continue
                mats.append([i["name"], " | ".join("  ".join(row) for row in info["matrix_text"]), "exact closed form" if info["exact_text"] else "numeric"])
        sections.append(r.table("Matrices (Qiskit's definitions)", ["instruction", "matrix (rows separated by |)", "form"], mats,
                                notes=["Parametrised instructions: use the Instruction simulator or the Instruction set detail with values."]))
    if others:
        ts = [t] + [_target_by_id(ctx, o) for o in others]
        names = sorted({i["name"] for x in ts for i in x.get("instructions") or []})
        tables = [{r_["name"]: r_ for r_ in sdk.design.instruction_table(x)} for x in ts]

        def cell(tab: dict[str, Any], n: str, x: dict[str, Any]) -> str:
            if x.get("instructions") is None:
                return "takes any"
            if n not in tab:
                return "-"
            bits = ["native"]
            d, e = _rng(tab[n]["duration_s"], 1e9, " ns").split(" (")[0] if tab[n]["duration_s"] else None, _rng(tab[n]["error"]).split(" (")[0] if tab[n]["error"] else None
            if d:
                bits.append(f"duration {d}")
            if e:
                bits.append(f"error {e}")
            return ", ".join(bits)

        sections.append(r.table("Comparison", ["instruction"] + [x["id"] for x in ts], [[n] + [cell(tab, n, x) for tab, x in zip(tables, ts)] for n in names],
                                notes=["duration and error are min / median / max over the qubit sets the description lists", "a target that takes any instruction is shown as 'takes any'"]))
        data["compare"] = [{"id": x["id"], "instructions": [n for n in names if n in tab]} for tab, x in zip(tables, ts)]
        data["targets"] += [{"id": x["id"], "source": x["source"], "rows": sdk.design.instruction_table(x) if x.get("instructions") is not None else None, "unavailable": x.get("unavailable") or []} for x in ts[1:]]
    if p.get("design") is not None:
        for x in [t] + ([_target_by_id(ctx, o) for o in others] if others else []):
            c = sdk.design.compatibility(p["design"], x)
            sections.append(r.table(f"Gates of the circuit on {x['id']}", ["gate", "uses", "native", "duration (min / median / max)", "error (min / median / max)"],
                                    [[g["gate"], g["count"], g["native"], _rng(g["duration_s"], 1e9, " ns"), _rng(g["error"])] for g in c["gates"]],
                                    notes=[] if c["target_lists_instructions"] else ["this target takes any instruction its SDK can express, so native/not native does not apply"]))
            data.setdefault("circuit", []).append(c)
    sections.append(r.items("Not given by this target's source", t.get("unavailable") or []))
    return r.report(f"Instruction set of {t['id']}", sections, data=data)


def instruction(ctx: Any, payload: Any) -> dict[str, Any]:
    """One instruction's definition: exact matrix and properties (what the Explorer's detail view draws)."""
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    params = [x for x in re.split(r"[,\s]+", str(p.get("params") or "").strip()) if x]
    info = sdk.design.instruction_info(str(p.get("gate") or "h"), params)
    sections = [r.kv("Properties", [("qubits", info["qubits"]), ("parameters", info["parameters"]), ("unitary", info["unitary"]), ("hermitian", info["hermitian"]), ("self-inverse", info["self_inverse"]),
                                    ("diagonal", info["diagonal"]), ("Clifford", info["clifford"]), ("eigenphases / pi", info["eigenphases_over_pi"]), ("definition", info["definition_text"])]),
                r.table("Matrix", [f"col {j}" for j in range(info["dimension"])], info["matrix_text"], notes=["closed forms where every entry is recognised, otherwise 6 decimals"] if not info["exact_text"] else ["exact closed forms"])]
    return r.report(info["name"], sections, data=info)


# -- hardware topology ----------------------------------------------------------------------------------------------------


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
        degree = {q: sum(1 for e in edges if q in e) for q in nodes}
        sections.append(r.bars("Connections per qubit (directed edges touching it)", [(f"q{q}", degree[q]) for q in nodes]))
    props = t["qubits"].get("properties") or []
    if props:
        sections.append(r.table("Qubits (calibration)", ["qubit", "T1 (s)", "T2 (s)", "readout error", "P(0|1)", "P(1|0)", "frequency (Hz)"],
                                [[p["index"], p.get("t1_s"), p.get("t2_s"), p.get("readout_error"), p.get("prob_meas0_prep1"), p.get("prob_meas1_prep0"), p.get("frequency_hz")] for p in props]))
        sections.append(r.bars("Readout error per qubit", [(f"q{p['index']}", p.get("readout_error")) for p in props]))
    native: dict[int, set[str]] = {}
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


def topology(ctx: Any, payload: Any) -> dict[str, Any]:
    """Topology view data: the connectivity graph with calibration overlays and, for a circuit, its logical-to-physical mapping."""
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    t = _target(ctx, p)
    if t["source"]["kind"] == "user-authored-template":
        return r.report(f"Topology of {t['id']}", [r.text("Template", t.get("model", "") + " " + (t.get("connectivity_text") or ""))], summary="A template has no coupling map or calibration to draw.", data={"target": t["id"], "nodes": [], "edges": [], "reason": "a template, not a device"})
    compiled, err = None, None
    if p.get("design") is not None and (t.get("connectivity") or {}).get("directed_edges") is not None:
        try:
            qc = sdk.design.to_qiskit(p["design"])
            compiled = sdk.compiler.compile(qc, t["id"], optimization_level=int(p.get("level") or 1))["circuit"]
        except Exception as exc:  # noqa: BLE001 - the reason is part of the answer
            err = f"{type(exc).__name__}: {exc}"
    topo = sdk.design.topology(t, compiled)
    if err:
        topo["compile_error"] = err
    sections = [r.kv("Target", [("id", t["id"]), ("qubits", topo["qubits"]), ("calibration date", topo["calibration"]["date"]), ("calibration reference", topo["calibration"]["reference"]), ("source", topo["calibration"]["kind"])])]
    if topo.get("reason"):
        sections.append(r.text("Connectivity", topo["reason"]))
    if topo.get("mapping"):
        sections.append(r.table("Logical to physical qubits", ["logical", "placed on", "after routing"], [[m["logical"], m["initial"], m["final"]] for m in topo["mapping"]]))
    if err:
        sections.append(r.items("Compile for this target", [err]))
    return r.report(f"Topology of {t['id']}", sections, data=topo)


# -- instruction and circuit simulator -----------------------------------------------------------------------------------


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
    params = [float(sdk.design.evaluate(x)) for x in re.split(r"[,\s]+", str(p.get("params") or "").strip()) if x]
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
        lo = float(sdk.design.evaluate(p.get("sweep_from") or 0))
        hi = float(sdk.design.evaluate(p.get("sweep_to") or 2 * math.pi))
        steps = max(2, min(int(p.get("sweep_steps") or 9), 50))
        rows = []
        for k in range(steps):
            th = lo + (hi - lo) * k / (steps - 1)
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


def design_simulate(ctx: Any, payload: Any) -> dict[str, Any]:
    """State evolution of the designed circuit (exact linear algebra, step by step), cross-checked with MENOS."""
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    model = _design(ctx, p)
    tr = sdk.design.trace(model)
    last = tr["steps"][-1]
    sections = [r.kv("Evolution", [("operations simulated", len(tr["steps"]) - 1), ("complete", tr["complete"]), ("method", tr["method"]), ("stopped", tr["stopped"])])]
    sections.append(r.table("Final state of the simulated part", ["basis", "probability"], [[k, v] for k, v in sorted(last["probabilities"].items())]))
    data: dict[str, Any] = {"trace": tr, "menos": None}
    check: list[tuple[str, Any]] = []
    qc = sdk.design.to_qiskit(model)
    why = sdk.engine.preflight(qc)
    check.append(("MENOS can run the whole circuit", why is None))
    if why:
        check.append(("reason", why))
    elif tr["complete"] and "engine.run" in ctx.granted:
        sv = sdk.circuit.statevector(qc)
        exact = np.array([complex(a, b) for a, b in tr["final_state"]])
        check.append(("fidelity of MENOS's state with exact linear algebra", sdk.circuit.fidelity(sv, exact)))
    if why is None and "engine.run" in ctx.granted and qc.num_clbits and any(i.operation.name == "measure" for i in qc.data):
        shots = max(1, min(int(p.get("shots") or 1024), 100000))
        res = sdk.engine.run(qc, shots=shots, seed=int(p["seed"]) if p.get("seed") is not None else 1)
        data["menos"] = {"counts": res["counts"], "shots": shots, "plan": res.get("plan")}
        sections.append(r.table(f"Counts on MENOS ({shots} shots; rightmost bit is classical bit 0)", ["bits", "count", "fraction"], [[k, v, v / shots] for k, v in sorted(res["counts"].items())]))
    sections.append(r.kv("Cross-check", check))
    return r.report("Circuit simulation", sections, notes=["Probabilities and amplitudes are exact; counts are sampled."], data=data)


# -- compatibility ---------------------------------------------------------------------------------------------------------


def verdict(ctx: Any, payload: Any) -> dict[str, Any]:
    """Compatibility verdict: can this workflow (or designed circuit) run on the target, and if not, exactly why."""
    sdk = _sdk(ctx)
    r = sdk.report
    if (payload or {}).get("design") is not None:
        return _circuit_verdict(ctx, payload)
    t = _target(ctx, payload)
    tid = t["id"]
    reasons: list[str] = []
    rows = []
    mapping: list[list[Any]] = []
    try:
        w = sdk.workload.stages(payload, tid, optimization_level=int((payload or {}).get("level") or 1))
    except Exception as exc:  # noqa: BLE001 - the reason is the verdict
        return r.report(f"Not compatible with {tid}", [r.items("Why", [str(exc)])], summary="The workflow cannot be compiled for this target.", data={"compatible": False, "reasons": [str(exc)]})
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
    return r.report(("Compatible with " if ok else "Not compatible with ") + tid, sections, summary="Judged on Studio's own compile for this target, not on a guess.", data={"compatible": ok, "reasons": reasons})


def _circuit_verdict(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = _sdk(ctx)
    r = sdk.report
    t = _target(ctx, payload)
    tid = t["id"]
    model = payload["design"]
    qc = sdk.design.to_qiskit(model)
    reasons: list[str] = []
    compat = sdk.design.compatibility(model, t)
    width = (t.get("qubits") or {}).get("count") or (t.get("qubits") or {}).get("max")
    if width is not None and qc.num_qubits > width:
        reasons.append(f"{qc.num_qubits} qubits, the target has {width}")
    caps = t.get("capabilities") or {}
    if caps.get("mid_circuit_measure") is False:
        measured: set[int] = set()
        for inst in qc.data:
            qs = {qc.find_bit(q).index for q in inst.qubits}
            if inst.operation.name == "if_else":
                reasons.append(f"classical control (an if-block) is used; {tid} does not support mid-circuit measurement and feed-forward")
                break
            if inst.operation.name == "measure":
                measured |= qs
            elif inst.operation.name != "barrier" and measured & qs:
                reasons.append(f"measures a qubit and keeps using it; {tid} runs only terminal measurements")
                break
    sections = [r.table("Gates against the target", ["gate", "uses", "native", "duration (min / median / max)", "error (min / median / max)"],
                        [[g["gate"], g["count"], g["native"], _rng(g["duration_s"], 1e9, " ns"), _rng(g["error"])] for g in compat["gates"]],
                        notes=[] if compat["target_lists_instructions"] else ["this target takes any instruction its SDK can express"])]
    data: dict[str, Any] = {"compatible": None, "reasons": reasons, "compat": compat}
    if not reasons:
        try:
            comp = sdk.compiler.compile(qc, tid, optimization_level=int(payload.get("level") or 1))
            mc, ms = comp["metrics"], comp["source_metrics"]
            sections.append(r.kv(f"Compiled for {tid}", [("gates in", ms["gates"]), ("gates out", mc["gates"]), ("two-qubit gates out", mc["two_qubit_gates"]), ("SWAPs added", mc["swaps"]), ("depth out", mc["depth"]), ("compiler", comp["compiler"])]))
            lay = comp["circuit"].layout
            if lay is not None:
                first = list(lay.initial_index_layout(filter_ancillas=True))
                last = list(lay.final_index_layout(filter_ancillas=True))
                sections.append(r.table("Logical to physical qubits", ["logical", "placed on", "after routing"], [[i, first[i], last[i]] for i in range(len(first))]))
            if not any(i.operation.name in ("measure", "reset", "if_else") for i in qc.data) and qc.num_qubits <= 12:
                eq = sdk.verify.compiled_matches(qc, comp["circuit"])
                sections.append(r.kv("Does the compiled circuit do what the design does? (Studio's check)", [("same operation", eq.get("passed")), ("method", eq.get("method"))]))
        except Exception as exc:  # noqa: BLE001 - the reason is the verdict
            reasons.append(f"cannot be compiled for this target: {exc}")
    ok = not reasons
    data["compatible"] = ok
    if t.get("capabilities", {}).get("available") is False:
        sections.append(r.text("Running", t["capabilities"].get("unavailable_reason") or "This target does not run jobs."))
    sections.append(r.items("Why not" if not ok else "Notes", reasons or ["The circuit compiled for the target within its qubits; gates it lacks were translated by the compiler (see the table)."]))
    return r.report(("Compatible with " if ok else "Not compatible with ") + tid, sections, summary="Judged on Studio's own compile for this target, not on a guess.", data=data)


# -- circuit designer -------------------------------------------------------------------------------------------------------


def palette(ctx: Any, payload: Any) -> dict[str, Any]:
    """What the Circuit designer needs to start: the gate palette, formats and toolchains, saved blocks, profiles."""
    sdk = _sdk(ctx)
    r = sdk.report
    pal = sdk.design.palette()
    blocks = sdk.design.block_load(ctx.data)
    data = {"palette": pal, "formats": sdk.design.FORMATS, "toolchains": sdk.design.toolchains(), "tket_passes": list(sdk.interop.TKET_PASSES),
            "blocks": {k: {"note": v.get("note", ""), "qubits": v["design"]["qubits"], "ops": len(v["design"]["ops"])} for k, v in blocks.items()},
            "profiles": {k: {"name": v["name"]} for k, v in TEMPLATES.items()}}
    return r.report("Designer palette", [r.table("Gates", ["group", "gates"], [[g["title"], ", ".join(x["name"] for x in g["gates"])] for g in pal["groups"]])], data=data)


def validate_circuit(ctx: Any, payload: Any) -> dict[str, Any]:
    """Circuit Designer: check a design (or OpenQASM text), show its counts and whether MENOS can run it, and (optionally) compile it for a target."""
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    model = _design(ctx, p)
    s = sdk.design.summary(model)
    issues = s["issues"]
    sections = []
    if issues:
        sections.append(r.table("Problems", ["severity", "where", "message"], [[i["severity"], " / ".join(str(x) for x in i["path"]) or "circuit", i["message"]] for i in issues]))
    data: dict[str, Any] = {"ok": s["ok"], "issues": issues, "metrics": s["metrics"], "menos": s["menos"]}
    if s["ok"]:
        qc = sdk.design.to_qiskit(model)
        m = s["metrics"]
        if m:
            sections.append(r.kv("Circuit", [("qubits", m["qubits"]), ("classical bits", m["clbits"]), ("gates", m["gates"]), ("two-qubit", m["two_qubit"]), ("depth", m["depth"]), ("measurements", m["measurements"])]))
        else:
            sections.append(r.text("Circuit", f"Counts are not available for this circuit: {s.get('metrics_reason')}"))
        sections.append(r.kv("MENOS", [("can run it", s["menos"]["can_run"]), ("reason", s["menos"]["reason"])]))
        sections.append(r.code("As Studio reads it (OpenQASM 3)", sdk.circuit.to_qasm3(qc)))
        if p.get("target"):
            comp = sdk.compiler.compile(qc, p["target"], optimization_level=1)
            sections.append(r.kv(f"On {p['target']}", [("gates", comp["metrics"]["gates"]), ("depth", comp["metrics"]["depth"]), ("SWAPs", comp["metrics"]["swaps"])]))
    return r.report("Circuit check" if s["ok"] else "Circuit has problems", sections, summary="" if s["ok"] else "Fix the problems listed; nothing was run.", data=data)


def design_export(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    res = sdk.design.export(_design(ctx, p), str(p.get("format") or "qasm3"))
    label = next((f["label"] for f in sdk.design.FORMATS if f["id"] == res["format"]), res["format"])
    sections = [r.code(label, res["text"])] if res["text"] is not None else [r.items(f"{label}: not exported", [res["reason"]])]
    if res["warnings"]:
        sections.append(r.items("Warnings", res["warnings"]))
    return r.report(f"Export as {label}", sections, data=res)


def design_import(ctx: Any, payload: Any) -> dict[str, Any]:
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    if not str(p.get("text") or "").strip() and p.get("workflow"):
        return design_import_workflow(ctx, payload)
    model = sdk.design.from_text(str(p.get("text") or ""), str(p.get("format") or "qasm3"))
    warns = model.pop("warnings", [])
    s = sdk.design.summary(model)
    sections = [r.kv("Imported", [("qubits", model["qubits"]), ("classical registers", ", ".join(f"{c['name']}[{c['size']}]" for c in model["cregs"]) or None), ("operations", len(model["ops"])), ("custom gates", ", ".join(model["gates"]) or None)])]
    if warns:
        sections.append(r.items("Warnings", warns))
    return r.report("Imported circuit", sections, data={"design": model, "warnings": warns, "ok": s["ok"], "issues": s["issues"]})


def design_import_workflow(ctx: Any, payload: Any) -> dict[str, Any]:
    """The quantum stages of the open workflow as designs, and its Qaulium IR identity."""
    sdk = _sdk(ctx)
    r = sdk.report
    graph = ((payload or {}).get("workflow") or {}).get("graph")
    if graph is None:
        raise ValueError("open a workflow first")
    ir = sdk.ir.build(graph)
    w = sdk.workload.stages(payload, str((payload or {}).get("target") or "backend:menos"), optimization_level=0)
    stages, rows = [], []
    for st in w["stages"]:
        try:
            d = sdk.design.from_qiskit(st["source"])
            warns = d.pop("warnings", [])
            stages.append({"id": st["id"], "nodes": st["nodes"], "design": d, "warnings": warns})
            rows.append([st["id"], ", ".join(st["nodes"]), d["qubits"], len(d["ops"]), "; ".join(warns) or None])
        except Exception as exc:  # noqa: BLE001 - e.g. a composite oracle gate with no definition
            stages.append({"id": st["id"], "nodes": st["nodes"], "design": None, "error": str(exc)})
            rows.append([st["id"], ", ".join(st["nodes"]), None, None, f"not imported: {exc}"])
    sections = [r.kv("Qaulium IR of the workflow", [("schema", ir.get("schema")), ("content hash", ir.get("content_hash")), ("nodes", len(ir.get("nodes") or {})), ("stages", len(ir.get("stages") or []))]),
                r.table("Quantum stages", ["stage", "nodes", "qubits", "operations", "note"], rows)]
    return r.report("Workflow stages as circuits", sections, data={"stages": stages, "ir": {"schema": ir.get("schema"), "content_hash": ir.get("content_hash")}})


def design_transform(ctx: Any, payload: Any) -> dict[str, Any]:
    """Compose, decompose, group into a custom gate or an if-block, expand, TKET passes: returns the new design."""
    sdk = _sdk(ctx)
    r = sdk.report
    d = sdk.design
    p = payload or {}
    model = _design(ctx, p)
    act = str(p.get("action") or "decompose")
    extra: dict[str, Any] = {}
    if act == "decompose":
        res = d.decompose(model, p.get("indexes"), str(p.get("mode") or "one_level"), p.get("basis"))
        new = res["design"]
        extra = {"operations_before": res["before"], "operations_after": res["after"], "equivalent": res["equivalent"]}
    elif act == "make_gate":
        new = d.make_gate(model, p.get("indexes") or [], str(p.get("name") or ""))
    elif act == "wrap_if":
        new = d.wrap_if(model, p.get("indexes") or [], p.get("condition") or {}, p.get("else_indexes"))
    elif act == "unwrap_if":
        new = d.unwrap_if(model, int(p.get("index", -1)), str(p.get("keep") or "then"))
    elif act == "expand":
        new = d.expand_custom_model(model)
    elif act == "compose":
        block = p.get("block")
        if isinstance(block, str):
            saved = d.block_load(ctx.data)
            if block not in saved:
                raise ValueError(f"no saved block {block!r}")
            block = saved[block]["design"]
        new = d.compose(model, block, p.get("qubit_map"), mode=str(p.get("mode") or "inline"), name=p.get("name"))
    elif act == "tket":
        res = d.tket_optimise(model, list(p.get("passes") or []))
        new = res["design"]
        extra = {"applied": res["applied"]}
        new.pop("warnings", None)
    else:
        raise ValueError(f"unknown action {act!r} (decompose, make_gate, wrap_if, unwrap_if, expand, compose, tket)")
    new.pop("warnings", None)
    summary = d.summary(new)
    return r.report(f"Circuit transformation: {act}", [r.kv("Result", [("qubits", new["qubits"]), ("operations", len(new["ops"])), ("custom gates", ", ".join(new["gates"]) or None), *[(k, v) for k, v in extra.items()]])],
                    data={"design": new, "ok": summary["ok"], "issues": summary["issues"], **extra})


def design_blocks(ctx: Any, payload: Any) -> dict[str, Any]:
    """The reusable block library (kept in the extension's data folder): list, save, get, delete."""
    sdk = _sdk(ctx)
    r = sdk.report
    p = payload or {}
    act = str(p.get("action") or "list")
    name = str(p.get("name") or "")
    if act == "save":
        sdk.design.block_save(ctx.data, name, _design(ctx, p), str(p.get("note") or ""))
    elif act == "delete":
        if not sdk.design.block_delete(ctx.data, name):
            raise ValueError(f"no saved block {name!r}")
    blocks = sdk.design.block_load(ctx.data)
    out: dict[str, Any] = {"blocks": {k: {"note": v.get("note", ""), "qubits": v["design"]["qubits"], "ops": len(v["design"]["ops"])} for k, v in blocks.items()}}
    if act == "get":
        if name not in blocks:
            raise ValueError(f"no saved block {name!r}")
        out["design"] = blocks[name]["design"]
    return r.report("Saved blocks", [r.table("Blocks", ["name", "qubits", "operations", "note"], [[k, v["qubits"], v["ops"], v["note"] or None] for k, v in out["blocks"].items()], empty="No blocks saved yet.")], data=out)


# -- technology profiles --------------------------------------------------------------------------------------------------------


def templates(ctx: Any, payload: Any) -> dict[str, Any]:
    r = _sdk(ctx).report
    rows = [[f"template:{k}", v["name"], v["connectivity_text"], v["interaction_text"]] for k, v in TEMPLATES.items()]
    profiles = {k: {key: v.get(key) for key in ("name", "model", "programming_model", "native_operations", "strengths", "constraints", "connectivity_text", "interaction_text", "in_studio")} for k, v in TEMPLATES.items()}
    return r.report("Technology profiles", [r.table("Profiles (labelled models, not devices; no measured values)", ["id", "model", "connectivity", "native interaction"], rows)], data={"profiles": profiles})
