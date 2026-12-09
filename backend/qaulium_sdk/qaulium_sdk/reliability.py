"""Shared SDK functions for the reliability extension (extensions/reliability). Core quantum logic lives here, not in the extension.

Every number these functions return is one of: **computed** (exact from the circuit or a target description),
**simulated** (a noise model run on MENOS), **estimated** (a model under assumptions the caller declares) or
**measured** (counts that came from a run). The functions say which; none presents a model as a measurement.

* Noise models: a versioned document (``qaulium-noise-model/v1``), validation, import/export, calibration import
  from a QTD, a Qiskit ``NoiseModel`` export (when ``qiskit-aer`` is installed) and generated Qiskit code, and a
  builder for MENOS that adds channels ``noise.py`` does not have (generalised amplitude damping, Pauli,
  coherent over-rotation, correlated two-qubit Pauli, spectator crosstalk, a leakage *proxy*, custom Kraus).
* Error budget terms, a fault-tolerant resource model with cited formulas, verification helpers, regression
  baselines and experiment-reliability statistics.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

import numpy as np

try:  # MENOS first: on Windows it must bind its LAPACK before Qiskit's compile stack loads another (a later SVD would crash)
    import menos  # noqa: F401
except ImportError:  # pragma: no cover - MENOS is part of this install
    pass

from . import noise as _noise
from .circuit import load, metrics, unitary
from .verify import normalise, tvd, wilson

MODEL_SCHEMA = "qaulium-noise-model/v1"

I2 = np.eye(2, dtype=complex)
X = np.array([[0, 1], [1, 0]], dtype=complex)
Y = np.array([[0, -1j], [1j, 0]], dtype=complex)
Z = np.array([[1, 0], [0, -1]], dtype=complex)
PAULI = {"I": I2, "X": X, "Y": Y, "Z": Z}

#: channel -> (arity in qubits, required parameters, what it is, source of the form)
CHANNELS: dict[str, dict[str, Any]] = {
    "depolarizing": {"arity": 1, "params": ["p"], "doc": "rho -> (1-p) rho + p I/2 on each qubit the gate touches", "ref": "Nielsen & Chuang 8.3"},
    "depolarizing2": {"arity": 2, "params": ["p"], "doc": "two-qubit depolarizing: (1-p) rho + p I/4", "ref": "Nielsen & Chuang 8.3"},
    "bit_flip": {"arity": 1, "params": ["p"], "doc": "X with probability p", "ref": "Nielsen & Chuang 8.3"},
    "phase_flip": {"arity": 1, "params": ["p"], "doc": "Z with probability p", "ref": "Nielsen & Chuang 8.3"},
    "amplitude_damping": {"arity": 1, "params": ["gamma"], "doc": "energy relaxation |1> to |0> with probability gamma", "ref": "Nielsen & Chuang 8.3"},
    "phase_damping": {"arity": 1, "params": ["lambda"], "doc": "loss of coherence without energy loss", "ref": "Nielsen & Chuang 8.3"},
    "thermal_relaxation": {"arity": 1, "params": ["t1", "t2", "time"], "doc": "T1 and T2 relaxation over a duration (T2 <= 2 T1)", "ref": "amplitude + phase damping decomposition"},
    "generalized_amplitude_damping": {"arity": 1, "params": ["gamma", "p_excited"], "doc": "relaxation toward a thermal state with excited population p_excited", "ref": "Nielsen & Chuang 8.3.5 (finite temperature)"},
    "pauli": {"arity": 1, "params": ["px", "py", "pz"], "doc": "a general one-qubit Pauli channel", "ref": "Pauli channel"},
    "coherent_rotation": {"arity": 1, "params": ["angle"], "doc": "a fixed over-rotation exp(-i angle/2 P) about axis P (X, Y or Z; default Z): a unitary (coherent) error", "ref": "coherent error"},
    "correlated_pauli2": {"arity": 2, "params": ["p"], "doc": "correlated two-qubit error: P (x) P with probability p (P = X, Y or Z; default Z), the qubits err together", "ref": "correlated Pauli noise"},
    "crosstalk": {"arity": 1, "params": ["p", "coupling"], "doc": "spectator crosstalk: after each matching gate, a Pauli error (default Z) with probability p on the neighbours of the gate's qubits listed in coupling", "ref": "model; the strength is yours, a target gives no crosstalk data"},
    "leakage_proxy": {"arity": 1, "params": ["p"], "doc": "PROXY for leakage: with probability p the qubit is replaced by |1> (a leaked qubit is read as 1 and never returns). MENOS qubits have two levels, so real leakage to a third level is not represented", "ref": "modelling assumption, not a leakage simulation"},
    "custom_kraus": {"arity": 0, "params": ["kraus"], "doc": "your own Kraus operators, each a matrix of [re, im] pairs; checked to be trace preserving", "ref": "any CPTP map"},
    "readout": {"arity": 0, "params": ["p01", "p10"], "doc": "assignment error: P(read 1 | was 0) = p01, P(read 0 | was 1) = p10", "ref": "measurement error"},
}
PROBABILITY_PARAMS = {"p", "gamma", "lambda", "p01", "p10", "px", "py", "pz", "p_excited"}


class ReliabilityError(ValueError):
    pass


# -- noise channels ------------------------------------------------------------------------------------------


def _parse_kraus(raw: Any) -> list[np.ndarray]:
    try:
        ops = []
        for m in raw:
            a = np.array([[complex(c[0], c[1]) if isinstance(c, (list, tuple)) else complex(c) for c in row] for row in m], dtype=complex)
            ops.append(a)
        dim = ops[0].shape[0]
        if dim not in (2, 4) or any(o.shape != (dim, dim) for o in ops):
            raise ValueError("matrices must all be 2x2 (one qubit) or all 4x4 (two qubits)")
        return ops
    except (IndexError, TypeError, ValueError) as exc:
        raise _noise.NoiseError(f"custom_kraus: not a list of square matrices of [re, im] pairs ({exc})") from exc


def kraus(channel: str, params: dict[str, Any] | None) -> list[np.ndarray]:
    """Kraus operators of any channel in :data:`CHANNELS` (the ones ``noise.kraus`` has, and more)."""
    p = params or {}
    try:
        if channel == "generalized_amplitude_damping":
            g, e = float(p["gamma"]), float(p["p_excited"])
            a, b = math.sqrt(1 - e), math.sqrt(e)
            return [a * np.array([[1, 0], [0, math.sqrt(1 - g)]], dtype=complex), a * np.array([[0, math.sqrt(g)], [0, 0]], dtype=complex),
                    b * np.array([[math.sqrt(1 - g), 0], [0, 1]], dtype=complex), b * np.array([[0, 0], [math.sqrt(g), 0]], dtype=complex)]
        if channel == "pauli":
            px, py, pz = float(p.get("px", 0)), float(p.get("py", 0)), float(p.get("pz", 0))
            if px + py + pz > 1 + 1e-12:
                raise _noise.NoiseError("pauli: px + py + pz must not exceed 1")
            return [math.sqrt(max(0.0, 1 - px - py - pz)) * I2, math.sqrt(px) * X, math.sqrt(py) * Y, math.sqrt(pz) * Z]
        if channel == "coherent_rotation":
            ax = str(p.get("axis", "Z")).upper()
            if ax not in ("X", "Y", "Z"):
                raise _noise.NoiseError("coherent_rotation: axis is X, Y or Z")
            th = float(p["angle"])
            return [math.cos(th / 2) * I2 - 1j * math.sin(th / 2) * PAULI[ax]]
        if channel == "correlated_pauli2":
            q, ax = float(p["p"]), str(p.get("pauli", "Z")).upper()
            if ax not in ("X", "Y", "Z"):
                raise _noise.NoiseError("correlated_pauli2: pauli is X, Y or Z")
            return [math.sqrt(1 - q) * np.eye(4, dtype=complex), math.sqrt(q) * np.kron(PAULI[ax], PAULI[ax])]
        if channel == "crosstalk":
            q, ax = float(p["p"]), str(p.get("pauli", "Z")).upper()
            if ax not in ("X", "Y", "Z"):
                raise _noise.NoiseError("crosstalk: pauli is X, Y or Z")
            return [math.sqrt(1 - q) * I2, math.sqrt(q) * PAULI[ax]]
        if channel == "leakage_proxy":
            q = float(p["p"])
            return [math.sqrt(1 - q) * I2, math.sqrt(q) * np.array([[0, 0], [1, 0]], dtype=complex), math.sqrt(q) * np.array([[0, 0], [0, 1]], dtype=complex)]
        if channel == "custom_kraus":
            return _parse_kraus(p["kraus"])
    except KeyError as exc:
        raise _noise.NoiseError(f"{channel}: missing parameter {exc.args[0]!r}") from exc
    if channel == "leakage":
        raise _noise.NoiseError("leakage: MENOS qubits are two-level, so leakage to a third level cannot be simulated; the 'leakage_proxy' channel is a labelled stand-in (a leaked qubit read as 1)")
    return _noise.kraus(channel, {k: v for k, v in p.items() if isinstance(v, (int, float))})


def channel_arity(channel: str, params: dict[str, Any] | None = None) -> int:
    a = CHANNELS.get(channel, {}).get("arity", 1)
    if channel == "custom_kraus":
        return 2 if _parse_kraus((params or {})["kraus"])[0].shape[0] == 4 else 1
    return a


# -- the model document --------------------------------------------------------------------------------------


def validate_model(model: Any, num_qubits: int | None = None) -> dict[str, Any]:
    """Check a list of rules. Returns ``{"rules": [...normalised...], "issues": [{"rule", "level", "message"}], "ok": bool}``.
    An *error* issue makes the rule unusable (it is dropped from ``rules``); a *warning* leaves it in."""
    rules: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    if not isinstance(model, list):
        return {"rules": [], "issues": [{"rule": None, "level": "error", "message": "a model is a list of rules"}], "ok": False}
    for i, raw in enumerate(model):
        def bad(msg: str, level: str = "error", i: int = i) -> None:
            issues.append({"rule": i, "level": level, "message": msg})

        if not isinstance(raw, dict) or "channel" not in raw:
            bad("a rule is an object with a 'channel'")
            continue
        ch = raw["channel"]
        if ch not in CHANNELS:
            bad(f"unknown channel {ch!r}; known: {', '.join(sorted(CHANNELS))}")
            continue
        r = {k: v for k, v in raw.items() if k in ("channel", "params", "gates", "qubits", "label", "p01", "p10", "kraus")}
        r["params"] = dict(raw.get("params") or {})
        if ch == "readout":
            r["p01"], r["p10"] = raw.get("p01", r["params"].get("p01", 0.0)), raw.get("p10", r["params"].get("p10", 0.0))
            r["params"] = {}
            ok = True
            for k in ("p01", "p10"):
                try:
                    v = float(r[k])
                    if not 0 <= v <= 1:
                        raise ValueError
                    r[k] = v
                except (TypeError, ValueError):
                    bad(f"readout: {k} must be a probability in [0, 1]")
                    ok = False
            if not ok:
                continue
        else:
            need = [k for k in CHANNELS[ch]["params"] if k not in r["params"] and not (ch == "crosstalk" and k == "coupling" and raw.get("coupling"))]
            if ch == "crosstalk" and raw.get("coupling") and "coupling" not in r["params"]:
                r["params"]["coupling"] = raw["coupling"]
            if ch == "pauli":
                need = []
            if ch == "coherent_rotation":
                need = [k for k in need if k != "axis"]
            if need:
                bad(f"{ch}: missing parameter(s) {', '.join(need)}")
                continue
            try:
                for k, v in list(r["params"].items()):
                    if k in PROBABILITY_PARAMS:
                        r["params"][k] = float(v)
                        if not 0 <= r["params"][k] <= 1:
                            raise ValueError(f"{k} = {v} is not a probability")
                    elif k in ("t1", "t2", "time", "angle"):
                        r["params"][k] = float(v)
                        if k != "angle" and r["params"][k] < 0:
                            raise ValueError(f"{k} must not be negative")
                if ch == "thermal_relaxation":
                    if r["params"]["t1"] <= 0 or r["params"]["t2"] <= 0:
                        raise ValueError("T1 and T2 must be positive")
                    if r["params"]["t2"] > 2 * r["params"]["t1"] + 1e-15:
                        raise ValueError("T2 must not exceed 2 T1")
                if ch == "crosstalk":
                    cp = r["params"]["coupling"]
                    r["params"]["coupling"] = [[int(a), int(b)] for a, b in cp]
                    if not r["params"]["coupling"]:
                        raise ValueError("coupling lists no qubit pairs")
                ops = kraus(ch, r["params"])
                dev = _noise.check_kraus(ops)
                if dev > 1e-9:
                    raise ValueError(f"not trace preserving (deviation {dev:.2g})")
            except (_noise.NoiseError, ValueError, TypeError, KeyError) as exc:
                bad(f"{ch}: {exc}")
                continue
            if ch == "leakage_proxy":
                bad("leakage_proxy is a stand-in: a leaked qubit is modelled as read 1 and never seeping back; real leakage to a third level is not simulated", "warning")
        for k in ("gates", "qubits"):
            if r.get(k) is not None:
                try:
                    r[k] = [str(g) for g in r[k]] if k == "gates" else [int(q) for q in r[k]]
                except (TypeError, ValueError):
                    bad(f"{k} must be a list")
                    r.pop(k, None)
                if not r.get(k):
                    r.pop(k, None)
        if num_qubits is not None:
            over = [q for q in (r.get("qubits") or []) if not 0 <= q < num_qubits]
            if over:
                bad(f"qubit(s) {over} are outside the circuit's {num_qubits} qubits: the rule will never apply", "warning")
        rules.append(r)
    return {"rules": rules, "issues": issues, "ok": not any(x["level"] == "error" for x in issues)}


def export_model(rules: list[dict[str, Any]], *, name: str = "noise model", description: str = "", source: dict[str, Any] | None = None, assumptions: list[str] | None = None) -> dict[str, Any]:
    """The JSON document for a model. ``source`` says where the numbers came from (a target's calibration, or the person)."""
    v = validate_model(rules)
    if not v["ok"]:
        raise ReliabilityError("; ".join(x["message"] for x in v["issues"] if x["level"] == "error"))
    return {"schema": MODEL_SCHEMA, "name": name, "description": description, "source": source or {"kind": "user-authored"}, "assumptions": assumptions or [], "rules": v["rules"]}


def import_model(doc: Any) -> dict[str, Any]:
    """Read a model document (JSON text, a ``qaulium-noise-model/v1`` object, or a bare list of rules). Raises on errors."""
    if isinstance(doc, (str, bytes)):
        try:
            doc = json.loads(doc)
        except json.JSONDecodeError as exc:
            raise ReliabilityError(f"not JSON: {exc}") from exc
    rules = doc if isinstance(doc, list) else doc.get("rules") if isinstance(doc, dict) else None
    if rules is None:
        raise ReliabilityError("expected a noise-model document or a list of rules")
    if isinstance(doc, dict) and doc.get("schema") not in (None, MODEL_SCHEMA):
        raise ReliabilityError(f"unknown schema {doc.get('schema')!r}; this reads {MODEL_SCHEMA}")
    v = validate_model(rules)
    if not v["ok"]:
        raise ReliabilityError("; ".join(x["message"] for x in v["issues"] if x["level"] == "error"))
    meta = doc if isinstance(doc, dict) else {}
    return {"schema": MODEL_SCHEMA, "name": meta.get("name", "imported model"), "description": meta.get("description", ""), "source": meta.get("source") or {"kind": "imported"},
            "assumptions": meta.get("assumptions") or [], "rules": v["rules"], "issues": v["issues"]}


def from_calibration(qtd: dict[str, Any], circuit: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Noise rules from a target's calibration for the operations ``circuit`` uses: per gate and qubit, depolarising
    from the reported error (1q: p = 2e, 2q: p = 16e/15, so the channel's average gate infidelity equals the report),
    thermal relaxation over the reported duration with that qubit's T1/T2, readout from P(1|0), P(0|1)."""
    qc = load(circuit)
    rules: list[dict[str, Any]] = []
    notes: list[str] = []
    props = {p["index"]: p for p in qtd["qubits"].get("properties") or []}
    used = {(inst.operation.name, tuple(qc.find_bit(q).index for q in inst.qubits)) for inst in qc.data}
    for ins in qtd.get("instructions") or []:
        for pq in ins.get("per_qubits") or []:
            qs = tuple(pq["qubits"])
            if (ins["name"], qs) not in used or ins["name"] == "measure":
                continue
            if pq.get("error") is not None and len(qs) == 1:
                rules.append({"channel": "depolarizing", "params": {"p": min(1.0, float(pq["error"]) * 2)}, "gates": [ins["name"]], "qubits": list(qs)})
            elif pq.get("error") is not None and len(qs) == 2:
                rules.append({"channel": "depolarizing2", "params": {"p": min(1.0, float(pq["error"]) * 16 / 15)}, "gates": [ins["name"]], "qubits": list(qs)})
            if pq.get("duration_s"):
                for q in qs:
                    p = props.get(q, {})
                    if p.get("t1_s") and p.get("t2_s") and p["t2_s"] <= 2 * p["t1_s"]:
                        rules.append({"channel": "thermal_relaxation", "params": {"t1": p["t1_s"], "t2": p["t2_s"], "time": pq["duration_s"]}, "gates": [ins["name"]], "qubits": [q]})
    for q, p in props.items():
        if p.get("prob_meas1_prep0") is not None and p.get("prob_meas0_prep1") is not None:
            rules.append({"channel": "readout", "p01": p["prob_meas1_prep0"], "p10": p["prob_meas0_prep1"], "qubits": [q]})
    notes.append("Depolarizing strength chosen so the channel's average gate infidelity equals the reported error (1q: p = 2e, 2q: p = 16e/15); thermal relaxation over the reported gate duration.")
    notes.append("Calibration-derived values are the target's recorded figures, not a measurement of any run. Crosstalk, leakage and idle-period noise are not in a target's description and are not added.")
    if not rules:
        notes.append("The target reports no errors, durations or readout probabilities: the model is empty.")
    return rules, notes


def model_source_of(qtd: dict[str, Any]) -> dict[str, Any]:
    s = qtd.get("source") or {}
    return {"kind": "calibration-import", "target": qtd.get("id"), "calibration_ref": s.get("calibration_ref"), "calibration_date": s.get("calibration_date"), "source_kind": s.get("kind")}


# -- building and running on MENOS ---------------------------------------------------------------------------


def compact_circuit(circuit: Any) -> tuple[Any, dict[int, int]]:
    """A compiled circuit for a large device keeps every device qubit; keep only the qubits something acts on, renumbered.
    Returns ``(circuit, {original index: new index})``."""
    from qiskit import QuantumCircuit

    qc = load(circuit)
    used = sorted({qc.find_bit(q).index for inst in qc.data for q in inst.qubits})
    if len(used) == qc.num_qubits:
        return qc, {q: q for q in used}
    mp = {q: i for i, q in enumerate(used)}
    out = QuantumCircuit(max(1, len(used)), qc.num_clbits)
    for inst in qc.data:
        out.append(inst.operation, [mp[qc.find_bit(q).index] for q in inst.qubits], [qc.find_bit(c).index for c in inst.clbits])
    return out, mp


def remap_model(rules: list[dict[str, Any]], mapping: dict[int, int]) -> list[dict[str, Any]]:
    """The model for a compacted circuit: qubit indices renumbered; rules on qubits nothing uses are dropped."""
    out = []
    for r in rules:
        r = json.loads(json.dumps(r))
        if r.get("qubits"):
            qs = [mapping[q] for q in r["qubits"] if q in mapping]
            if not qs:
                continue
            r["qubits"] = qs
        if r["channel"] == "crosstalk":
            r["params"]["coupling"] = [[mapping[a], mapping[b]] for a, b in r["params"]["coupling"] if a in mapping and b in mapping]
        out.append(r)
    return out


def build(circuit: Any, rules: list[dict[str, Any]]) -> tuple[Any, list[str]]:
    """A MENOS circuit with the model's channels inserted after each matching gate, and notes on what was applied.
    Differs from ``noise.build`` in: more channels, a qubit filter that also applies to two-qubit channels, and
    ``crosstalk`` rules, which act on neighbours of a gate's qubits."""
    import menos
    from qiskit.quantum_info import Operator

    qc = load(circuit)
    c = menos.Circuit(qc.num_qubits, max(1, qc.num_clbits))
    readout: dict[int, list[float]] = {}
    applied: dict[str, int] = {}
    active: list[tuple[dict[str, Any], list[np.ndarray]]] = []
    for r in rules:
        ch = r["channel"]
        if ch == "readout":
            p01, p10 = float(r.get("p01", 0)), float(r.get("p10", 0))
            for q in r.get("qubits") or range(qc.num_qubits):
                if 0 <= int(q) < qc.num_qubits:
                    readout[int(q)] = [1 - p01, p01, p10, 1 - p10]
            continue
        ops = kraus(ch, r.get("params"))
        if _noise.check_kraus(ops) > 1e-9:
            raise _noise.NoiseError(f"{ch}: its parameters do not give a valid channel")
        # An all-zero operator (probability 0 or 1 of a branch) adds nothing; MENOS's SVD path can fail on it.
        active.append((r, [k for k in ops if float(np.linalg.norm(k)) > 1e-14]))
    flat = lambda ops: [list(k.flatten()) for k in ops]  # noqa: E731
    for inst in qc.data:
        name = inst.operation.name
        qs = [qc.find_bit(q).index for q in inst.qubits]
        if name == "barrier":
            continue
        if name == "measure":
            cb = qc.find_bit(inst.clbits[0]).index
            ro = readout.get(qs[0])
            c.append_measure(qs[0], cb, ro) if ro is not None else c.append_measure(qs[0], cb)
            continue
        if name in ("reset", "delay") or len(qs) > 5:
            raise _noise.NoiseError(f"{name}: not supported in a noisy MENOS run here")
        c.append_unitary(qs, list(Operator(inst.operation).data.flatten()))
        for r, ops in active:
            ch = r["channel"]
            if r.get("gates") and name not in r["gates"]:
                continue
            if ch == "crosstalk":
                if len(qs) != 2 and not r.get("gates"):
                    continue
                spect = {n for a, b in r["params"]["coupling"] for q in qs for n in ((b,) if a == q else (a,) if b == q else ()) if n not in qs and 0 <= n < qc.num_qubits}
                for s in sorted(spect):
                    if not r.get("qubits") or s in r["qubits"]:
                        c.append_channel([s], flat(ops))
                        applied[ch] = applied.get(ch, 0) + 1
                continue
            if ops[0].shape[0] == 4:
                if len(qs) != 2 or (r.get("qubits") and not set(qs) <= set(r["qubits"])):
                    continue
                c.append_channel(qs, flat(ops))
                applied[ch] = applied.get(ch, 0) + 1
            else:
                for q in qs:
                    if not r.get("qubits") or q in r["qubits"]:
                        c.append_channel([q], flat(ops))
                        applied[ch] = applied.get(ch, 0) + 1
    notes = [f"{k}: applied {v} time(s)" for k, v in sorted(applied.items())]
    if readout:
        notes.append(f"readout error on qubit(s) {sorted(readout)}")
    return c, notes


def run_model(circuit: Any, rules: list[dict[str, Any]], *, shots: int = 4000, seed: int | None = 1) -> dict[str, Any]:
    """Counts of ``circuit`` under the model on MENOS's exact noisy engine (simulated). The circuit is compacted to the
    qubits in use first, and the model renumbered to match. Needs the ``engine.run`` permission when called from an extension."""
    import menos

    from .engine import parse_plan_of

    qc, mapping = compact_circuit(circuit)
    c, notes = build(qc, remap_model(rules, mapping))
    o = menos.RunOptions()
    o.shots = int(shots)
    if seed is not None:
        o.seed = int(seed)
    o.noise_method = menos.NoiseMethod.Exact
    r = menos.run(c, o)
    n = max(1, qc.num_clbits)
    return {"counts": {format(int(k, 16), f"0{n}b"): int(v) for k, v in dict(r.counts).items()}, "shots": int(shots), "engine": "menos", "plan": parse_plan_of(r), "applied": notes, "active_qubits": len(mapping)}


def hellinger_fidelity(p: dict[str, float], q: dict[str, float]) -> float:
    return float(sum(math.sqrt(p.get(k, 0) * q.get(k, 0)) for k in set(p) | set(q)) ** 2)


def tvd_interval(a: dict[str, int], b: dict[str, int], *, confidence: float = 0.95, resamples: int = 400, seed: int = 0) -> dict[str, Any]:
    """TVD of two count sets with a percentile-bootstrap interval (both sets resampled as multinomials): the
    spread caused by finite shots. A statistical interval, not a bound on systematic error."""
    rng = np.random.default_rng(seed)
    keys = sorted(set(a) | set(b))
    na, nb = sum(a.values()), sum(b.values())
    pa = np.array([a.get(k, 0) / na for k in keys])
    pb = np.array([b.get(k, 0) / nb for k in keys])
    point = 0.5 * float(np.abs(pa - pb).sum())
    sa = rng.multinomial(na, pa, size=resamples) / na
    sb = rng.multinomial(nb, pb, size=resamples) / nb
    dist = 0.5 * np.abs(sa - sb).sum(axis=1)
    lo, hi = np.quantile(dist, [(1 - confidence) / 2, 1 - (1 - confidence) / 2])
    return {"tvd": point, "low": float(lo), "high": float(hi), "confidence": confidence, "method": f"percentile bootstrap, {resamples} resamples"}


def compare_models(circuit: Any, models: dict[str, list[dict[str, Any]]], *, shots: int = 4000, seed: int = 3, runner: Any = None) -> dict[str, Any]:
    """Run the noise-free circuit and each model; distances of every distribution to the ideal and to each other.
    All simulated on MENOS (exact density-matrix engine, sampled shots)."""
    run = runner or run_model
    ideal = run(circuit, [], shots=shots, seed=seed)
    runs = {name: run(circuit, rules, shots=shots, seed=seed) for name, rules in models.items()}
    names = list(models)
    norm = {n: normalise(r["counts"]) for n, r in runs.items()}
    pi = normalise(ideal["counts"])
    outcomes = sorted(set(pi).union(*[set(p) for p in norm.values()]))
    return {
        "outcomes": outcomes, "ideal": pi, "distributions": norm, "applied": {n: r["applied"] for n, r in runs.items()},
        "to_ideal": {n: {"tvd": tvd(norm[n], pi), "hellinger_fidelity": hellinger_fidelity(norm[n], pi), "tvd_interval": tvd_interval(runs[n]["counts"], ideal["counts"], seed=seed)} for n in names},
        "pairwise": [{"a": a, "b": b, **tvd_interval(runs[a]["counts"], runs[b]["counts"], seed=seed)} for i, a in enumerate(names) for b in names[i + 1:]],
        "shots": shots,
    }


# -- Qiskit export -------------------------------------------------------------------------------------------

_Q1 = ["id", "rz", "sx", "x", "h", "s", "sdg", "t", "tdg", "ry", "rx", "p", "u1", "u2", "u3", "u"]
_Q2 = ["cx", "cz", "ecr", "swap", "cp", "cy", "rzz"]


def _split_gates(r: dict[str, Any], arity: int) -> tuple[list[str], list[str]]:
    g = r.get("gates")
    if not g:
        return (_Q1, []) if arity == 1 else ([], _Q2)
    return [x for x in g if x not in _Q2], [x for x in g if x in _Q2]


def qiskit_code(rules: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Python source that builds an equivalent ``qiskit_aer.noise.NoiseModel`` (needs qiskit-aer to run), and what could
    not be expressed. The Kraus operators are written out, so any channel here is reproduced exactly. Not exported:
    spectator crosstalk (Aer errors attach to the gate's own qubits)."""
    skipped: list[str] = []
    lines = ["# Generated by Qaulium Reliability Analyzer from a qaulium-noise-model/v1 document.", "import numpy as np", "from qiskit.quantum_info import Kraus",
             "from qiskit_aer.noise import NoiseModel, QuantumError, ReadoutError", "", "model = NoiseModel()"]

    def mat(ops: list[np.ndarray]) -> str:
        return "[" + ", ".join("np.array(" + repr(np.round(o, 15).tolist()) + ")" for o in ops) + "]"

    for i, r in enumerate(rules):
        ch = r["channel"]
        if ch == "readout":
            m = f"[[{1 - r['p01']!r}, {r['p01']!r}], [{r['p10']!r}, {1 - r['p10']!r}]]"
            for q in r.get("qubits") or ["ALL"]:
                lines.append(f"model.add_all_qubit_readout_error(ReadoutError({m}))" if q == "ALL" else f"model.add_readout_error(ReadoutError({m}), [{q}])")
            continue
        if ch == "crosstalk":
            skipped.append(f"rule {i}: crosstalk onto spectator qubits is not expressible as a gate error in Aer")
            continue
        ops = kraus(ch, r.get("params"))
        arity = ops[0].shape[0] // 2 if ops[0].shape[0] == 4 else 1
        one, two = _split_gates(r, arity)
        qs = r.get("qubits")
        if arity == 1:
            if one:
                if qs:
                    for q in qs:
                        lines.append(f"model.add_quantum_error(QuantumError(Kraus({mat(ops)})), {one!r}, [{q}])")
                else:
                    lines.append(f"model.add_all_qubit_quantum_error(QuantumError(Kraus({mat(ops)})), {one!r})")
            if two:
                if qs:
                    skipped.append(f"rule {i}: a qubit-restricted one-qubit channel on a two-qubit gate is not exported")
                else:
                    both = [np.kron(a, b) for a in ops for b in ops]
                    lines.append(f"model.add_all_qubit_quantum_error(QuantumError(Kraus({mat(both)})), {two!r})  # the channel on each qubit independently")
        else:
            if two or not r.get("gates"):
                gl = two or _Q2
                if qs and len(qs) == 2:
                    for a, b in ((qs[0], qs[1]), (qs[1], qs[0])):
                        lines.append(f"model.add_quantum_error(QuantumError(Kraus({mat(ops)})), {gl!r}, [{a}, {b}])")
                elif qs:
                    skipped.append(f"rule {i}: a two-qubit channel needs exactly two qubits to be exported on them")
                else:
                    lines.append(f"model.add_all_qubit_quantum_error(QuantumError(Kraus({mat(ops)})), {gl!r})")
            else:
                skipped.append(f"rule {i}: a two-qubit channel on one-qubit gates cannot be exported")
    lines.append("# `model` can be passed as AerSimulator(noise_model=model).")
    return "\n".join(lines), skipped


def qiskit_noise_model(rules: list[dict[str, Any]], *, timeout_s: float = 90.0) -> dict[str, Any]:
    """The Qiskit-Aer ``NoiseModel`` as a JSON dictionary when ``qiskit-aer`` is installed (``NoiseModel.to_dict()``),
    else ``{"available": False, "reason": ...}``. The generated code is always returned by :func:`qiskit_code`.

    Aer is loaded in a **separate process**: importing it into the process that runs MENOS loads a second LAPACK and
    crashes MENOS's later SVDs on some platforms."""
    import importlib.util
    import subprocess
    import sys

    code, skipped = qiskit_code(rules)
    if importlib.util.find_spec("qiskit_aer") is None:
        return {"available": False, "reason": "qiskit-aer is not installed here; the generated code builds the model where it is", "skipped": skipped, "code": code}
    tail = [
        "import json",
        "_d = model.to_dict(serializable=True)",
        "def _j(v):",
        "    if isinstance(v, dict): return {str(k): _j(x) for k, x in v.items()}",
        "    if isinstance(v, (list, tuple)): return [_j(x) for x in v]",
        "    if isinstance(v, complex): return [v.real, v.imag]",
        "    if hasattr(v, 'tolist'): return _j(v.tolist())",
        "    return v",
        "print('@@' + json.dumps(_j(_d)))",
    ]
    script = chr(10).join([code, *tail]) + chr(10)
    try:
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=timeout_s, check=False)  # noqa: S603 - our own generated code, no user text
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": f"qiskit-aer took longer than {timeout_s:g} s to build the model", "skipped": skipped, "code": code}
    marked = [ln for ln in done.stdout.splitlines() if ln.startswith("@@")]
    if done.returncode != 0 or not marked:
        return {"available": False, "reason": "qiskit-aer could not build the model: " + (done.stderr.strip().splitlines() or ["no output"])[-1][:300], "skipped": skipped, "code": code}
    return {"available": True, "model": json.loads(marked[-1][2:]), "skipped": skipped, "code": code}


# -- error budget --------------------------------------------------------------------------------------------


def error_budget(source: Any, compiled: Any, qtd: dict[str, Any], *, crosstalk_error: float | None = None, window: int = 6) -> dict[str, Any]:
    """The terms of an error budget for a compiled circuit from a target's own calibration. Every value is an *estimate*:
    the sum/product of reported errors, which assumes independent errors. ``None`` means the target gives no data.

    Decoherence is reported two ways: over the whole run (``decoherence``, includes the time gates take, which gate
    errors already partly contain) and over *idle* periods only (``idle``), which the estimated fidelity uses so
    nothing is counted twice.
    """
    from .circuit import schedule

    comp = load(compiled)
    errs: dict[tuple[str, tuple[int, ...]], float] = {}
    for ins in qtd.get("instructions") or []:
        for pq in ins.get("per_qubits") or []:
            if pq.get("error") is not None:
                errs[(ins["name"], tuple(pq["qubits"]))] = float(pq["error"])
    props = {p["index"]: p for p in qtd["qubits"].get("properties") or []}
    one = two = ro = 0.0
    unrated: dict[str, int] = {}
    per_qubit: dict[int, float] = {}
    rated: list[dict[str, Any]] = []
    for idx, inst in enumerate(comp.data):
        name = inst.operation.name
        qs = tuple(comp.find_bit(q).index for q in inst.qubits)
        if name == "barrier":
            continue
        if name == "measure":
            e = props.get(qs[0], {}).get("readout_error")
            if e is None:
                unrated["measure"] = unrated.get("measure", 0) + 1
                continue
            ro += e
        else:
            e = errs.get((name, qs))
            if e is None:
                unrated[name] = unrated.get(name, 0) + 1
                continue
            if len(qs) == 1:
                one += e
            else:
                two += e
        for q in qs:
            per_qubit[q] = per_qubit.get(q, 0.0) + e
        rated.append({"index": idx, "name": name, "qubits": list(qs), "error": e})
    sched = schedule(comp, qtd)
    timed = sched["unit"] == "seconds"
    deco: float | None = None
    idle: float | None = None
    idle_by_qubit: dict[int, float] = {}
    if timed:
        deco = 0.0
        idle = 0.0
        for q, v in sched["per_qubit"].items():
            t2 = props.get(q, {}).get("t2_s")
            if t2 and v["first"] is not None:
                deco += (v["last"] - v["first"]) / t2
                idle += v["idle"] / t2
                idle_by_qubit[q] = v["idle"] / t2
    mean2 = float(np.mean([v for (_, q), v in errs.items() if len(q) == 2])) if any(len(q) == 2 for (_, q) in errs) else None
    routing = None
    if source is not None and mean2 is not None:
        routing = max(0, metrics(comp)["two_qubit"] - metrics(source)["two_qubit"]) * mean2
    # Crosstalk: structural analysis (computed) of two-qubit gates that overlap in time on coupled neighbours.
    edges = {tuple(sorted(e)) for e in (qtd.get("connectivity") or {}).get("directed_edges") or []}
    xt: dict[str, Any] = {"available": False, "reason": "the target gives no coupling map" if not edges else "no durations to know which gates overlap in time" if not timed else None}
    if edges and timed:
        twoq = [it for it in sched["items"] if len(it["qubits"]) == 2 and it["name"] != "barrier"]
        pairs = []
        for i, a in enumerate(twoq):
            for b in twoq[i + 1:]:
                if a["start"] < b["end"] and b["start"] < a["end"] and not set(a["qubits"]) & set(b["qubits"]):
                    if any(tuple(sorted((x, y))) in edges for x in a["qubits"] for y in b["qubits"]):
                        pairs.append([a["index"], b["index"]])
        xt = {"available": True, "simultaneous_adjacent_two_qubit_pairs": len(pairs), "pairs": pairs[:50],
              "estimate": None if crosstalk_error is None else len(pairs) * float(crosstalk_error),
              "note": "The count is computed from the schedule and coupling map. The target gives no crosstalk strength: an error figure exists only if you supply an error per simultaneous pair."}
    # Error-sensitive regions: windows of consecutive rated operations with the highest summed error.
    regions = []
    if rated:
        w = max(1, min(window, len(rated)))
        sums = [(sum(r["error"] for r in rated[i:i + w]), i) for i in range(len(rated) - w + 1)]
        total = sum(r["error"] for r in rated) or 1.0
        taken: list[int] = []
        for s, i in sorted(sums, reverse=True):
            if any(abs(i - j) < w for j in taken):
                continue
            taken.append(i)
            seg = rated[i:i + w]
            regions.append({"first_instruction": seg[0]["index"], "last_instruction": seg[-1]["index"], "error_sum": s, "share": s / total, "qubits": sorted({q for r in seg for q in r["qubits"]}), "gates": [r["name"] for r in seg]})
            if len(regions) >= 3:
                break
    success = math.prod(1 - r["error"] for r in rated) if rated else None
    est_fid = None
    if success is not None:
        est_fid = success * (math.exp(-idle) if idle is not None else 1.0)
    cum = np.cumsum([r["error"] for r in rated]).tolist() if rated else []
    return {"one_qubit": one, "two_qubit": two, "readout": ro, "decoherence": deco, "idle": idle, "idle_by_qubit": idle_by_qubit, "routing": routing, "crosstalk": xt,
            "unrated": unrated, "per_qubit": per_qubit, "regions": regions, "operation_success_product": success, "estimated_fidelity": est_fid, "cumulative": cum,
            "idle_included_in_fidelity": idle is not None, "schedule_unit": sched["unit"], "rated_operations": len(rated),
            "assumptions": ["errors are independent and uncorrelated", "a gate's reported error already includes the decoherence during that gate",
                            "an idle qubit dephases at its T2 rate: factor exp(-idle time / T2) (not applied when the target gives no durations)",
                            "no crosstalk, leakage or control error (the target gives no data for them)", "operations without an error rate in the target count as perfect"]}


# -- fault-tolerant resource model ---------------------------------------------------------------------------

#: Published constants a person may choose as a starting point. They are model values, not measurements of any device.
FT_PRESETS = {"fowler2012": {"A": 0.1, "p_th": 1e-2, "source": "Fowler, Mariantoni, Martinis & Cleland, Phys. Rev. A 86, 032324 (2012): threshold about 1%, prefactor of order 0.1 (a rule of thumb fitted to simulations)"}}
SURFACE_CODE_FORMULA = "logical error per round p_L(d) ~ A (p/p_th)^((d+1)/2); rotated surface code with 2 d^2 - 1 physical qubits per logical qubit (Fowler et al. 2012)"
DISTILLATION_FORMULA = "15-to-1 distillation: output error ~ 35 p_in^3 per level, 15 input states per output (Bravyi & Kitaev, Phys. Rev. A 71, 022316 (2005)); the factory's own Clifford errors and code distance are not modelled"
SYNTHESIS_FORMULA = "rotation synthesis: T-count ~ 4 log2(1/eps) per z-rotation (Ross & Selinger, Phys. Rev. A 93, 032318 (2016), ancilla-free, leading term only)"


def surface_code_logical_error(d: int, p: float, p_th: float, a: float) -> float:
    return a * (p / p_th) ** ((d + 1) / 2)


def min_distance(p: float, p_th: float, a: float, eps: float, dmax: int = 199) -> int | None:
    d = 3
    while surface_code_logical_error(d, p, p_th, a) > eps * (1 + 1e-9):
        d += 2
        if d > dmax:
            return None
    return d


def distillation_levels(p_raw: float, target: float, max_levels: int = 4) -> dict[str, Any]:
    p, levels, trace = p_raw, 0, [p_raw]
    while p > target and levels < max_levels:
        nxt = 35 * p**3
        if nxt >= p:
            return {"reached": False, "levels": levels, "errors": trace, "reason": f"raw T-state error {p_raw:g} is above the 15-to-1 break-even (~{1 / math.sqrt(35):.3f}); distillation does not improve it"}
        p, levels = nxt, levels + 1
        trace.append(p)
    return {"reached": p <= target, "levels": levels, "errors": trace, "reason": None if p <= target else f"{max_levels} levels reach {p:.3g}, above the target {target:g}"}


ROTATION_GATES = {"rz": 1, "rx": 1, "ry": 1, "p": 1, "u1": 1, "crz": 2, "cp": 2, "cu1": 2, "rzz": 2, "rxx": 2, "u": 3, "u3": 3, "u2": 2}


def t_counts(source: Any, *, exact_check_max: int = 12) -> dict[str, Any]:
    """T-count and T-depth where the circuit has an *exact* Clifford+T form (checked), plus the number of non-Clifford
    rotations (which have no exact form and need synthesis)."""
    from qiskit import transpile

    from .verify import equivalent

    clifford_t = ["h", "s", "sdg", "t", "tdg", "x", "y", "z", "cx", "cz", "swap"]
    exact_names = set(clifford_t) | {"id", "ccx", "cswap", "sx", "sxdg"}
    body = load(source).remove_final_measurements(inplace=False)
    body.data = [i for i in body.data if i.operation.name not in ("barrier", "measure")]
    names = {i.operation.name for i in body.data}
    rotations = 0
    for inst in body.data:
        k = ROTATION_GATES.get(inst.operation.name)
        if k is None:
            continue
        try:
            angles = [float(x) for x in inst.operation.params]
        except (TypeError, ValueError):
            rotations += k
            continue
        if any(abs(a / (math.pi / 4) - round(a / (math.pi / 4))) > 1e-9 for a in angles):
            rotations += k
    out: dict[str, Any] = {"t_count": None, "t_depth": None, "why": None, "rotations": rotations}
    if rotations:  # the compiler would approximate these (to some precision); that is synthesis, not an exact rewrite
        out["why"] = f"{rotations} rotation(s) by angles that are not multiples of pi/4 have no exact Clifford+T form: they need synthesis to a chosen precision"
        return out
    if body.num_qubits > exact_check_max and not names <= exact_names:
        out["why"] = f"above {exact_check_max} qubits an exact rewrite is only taken from gates with a known exact Clifford+T form; this circuit also has {sorted(names - exact_names)}"
        return out
    try:
        ct = transpile(body, basis_gates=clifford_t, optimization_level=0)
        if body.num_qubits <= exact_check_max and not equivalent(body, ct)["equivalent"]:
            raise ValueError("the compiler's rewrite is an approximation (general rotation angles)")
        out["t_count"] = sum(1 for i in ct.data if i.operation.name in ("t", "tdg"))
        out["t_depth"] = int(ct.depth(lambda i: i.operation.name in ("t", "tdg")))
    except Exception as exc:  # noqa: BLE001 - not exactly Clifford+T
        out["why"] = f"no exact Clifford+T form: {str(exc)[:200]}"
    return out


def ft_estimate(*, p: float, p_th: float, a: float, eps_l: float, cycle_s: float, logical_qubits: int, logical_ops: int, logical_depth: int | None = None, cycles_per_op: float | None = None,
                distance: int | None = None, t_count: int | None = None, rotations: int = 0, synth_eps: float | None = None, p_t_raw: float | None = None,
                routing_overhead: float = 0.0, factory_tiles: float | None = None, factory_cycles_per_round: float | None = None, n_factories: int = 1,
                factory_qubits: float | None = None, factory_time_s: float | None = None) -> dict[str, Any]:
    """A fault-tolerant resource model under the declared constants. All outputs are *estimates* from published
    formulas (see :data:`SURFACE_CODE_FORMULA`, :data:`DISTILLATION_FORMULA`, :data:`SYNTHESIS_FORMULA`)."""
    out: dict[str, Any] = {"formulas": [SURFACE_CODE_FORMULA], "ok": False}
    if p >= p_th:
        out["reason"] = "p >= p_th: below threshold is required for the surface code to suppress errors"
        return out
    d = int(distance) if distance else min_distance(p, p_th, a, eps_l)
    if d is None:
        out["reason"] = "the target logical error needs a code distance above 199 with these constants"
        return out
    if d % 2 == 0:
        out["warning"] = "an even code distance gives no better protection than d - 1; odd distances are normal"
    pl = surface_code_logical_error(d, p, p_th, a)
    cpo = float(cycles_per_op) if cycles_per_op else float(d)
    per_logical = 2 * d * d - 1
    out.update({"ok": True, "distance": d, "distance_given": bool(distance), "logical_error_per_round": pl, "physical_per_logical": per_logical, "logical_qubits": logical_qubits,
                "data_and_measurement_qubits": logical_qubits * per_logical, "routing_qubits": routing_overhead * logical_qubits * per_logical, "logical_ops": logical_ops, "cycles_per_op": cpo,
                "runtime_s": logical_ops * cpo * cycle_s, "logical_failure_union_bound": min(1.0, logical_ops * pl), "meets_target": pl <= eps_l * (1 + 1e-9)})
    if logical_depth:
        out["runtime_depth_s"] = logical_depth * cpo * cycle_s
    tc = t_count
    synth_note = None
    if rotations:
        if synth_eps:
            per = 4 * math.log2(1 / synth_eps)
            out["rotation_t_count"] = rotations * per
            out["rotation_t_per_rotation"] = per
            tc = (tc or 0) + math.ceil(rotations * per)
            out["formulas"].append(SYNTHESIS_FORMULA)
        else:
            synth_note = f"{rotations} non-Clifford rotation(s) need synthesis into T gates: give a synthesis precision per rotation to include them"
    out["synthesis_note"] = synth_note
    out["t_count_total"] = tc
    if tc:
        raw = float(p_t_raw) if p_t_raw else p
        dist = distillation_levels(raw, eps_l)
        out["formulas"].append(DISTILLATION_FORMULA)
        out["factory"] = {"t_states": tc, "raw_t_error": raw, "raw_t_error_assumed": not p_t_raw, "target_error": eps_l, **dist, "raw_states_per_output": 15 ** dist["levels"], "raw_states_total": tc * 15 ** dist["levels"]}
        if dist["reached"] and dist["levels"] and factory_tiles and factory_cycles_per_round:
            per_state_cycles = dist["levels"] * factory_cycles_per_round
            out["factory"].update({"factory_logical_qubits": factory_tiles * n_factories, "factory_physical_qubits": factory_tiles * n_factories * per_logical,
                                   "time_per_t_state_s": per_state_cycles * cycle_s, "production_time_s": tc * per_state_cycles * cycle_s / n_factories})
        elif factory_qubits is not None and factory_time_s is not None:
            out["factory"].update({"factory_physical_qubits": float(factory_qubits) * n_factories, "time_per_t_state_s": float(factory_time_s), "production_time_s": tc * float(factory_time_s) / n_factories})
        out["total_physical_qubits"] = out["data_and_measurement_qubits"] + out["routing_qubits"] + (out["factory"].get("factory_physical_qubits") or 0)
    return out


# -- verification --------------------------------------------------------------------------------------------


def unitary_body(circuit: Any) -> Any:
    """The circuit without barriers and final measurements; refuses mid-circuit measurement, reset or control flow."""
    qc = load(circuit).remove_final_measurements(inplace=False)
    bad = sorted({i.operation.name for i in qc.data if i.operation.name in ("measure", "reset", "if_else", "for_loop", "while_loop", "switch_case")})
    if bad:
        raise ReliabilityError(f"not a unitary circuit: contains {bad}")
    qc.data = [i for i in qc.data if i.operation.name != "barrier"]
    return qc


def unitary_comparison(a: Any, b: Any, *, atol: float = 1e-8) -> dict[str, Any]:
    """Exact unitaries (<= 12 qubits): distance after the best global phase, process fidelity |Tr(U^dag V)|^2 / d^2."""
    from qstudio_verify.equivalence import distance

    ua, ub = unitary(unitary_body(a)), unitary(unitary_body(b))
    if ua.shape != ub.shape:
        return {"equivalent": False, "reason": f"{int(math.log2(ua.shape[0]))} and {int(math.log2(ub.shape[0]))} qubits"}
    dist, phase = distance(ua, ub)
    d = ua.shape[0]
    return {"equivalent": bool(dist <= atol), "max_difference": float(dist), "process_fidelity": float(abs(np.trace(ua.conj().T @ ub)) ** 2 / d**2), "global_phase": float(phase), "qubits": int(math.log2(d)), "method": "exact unitary (computed)"}


def _statevector(qc: Any, init: Any = None) -> np.ndarray:
    from qiskit.quantum_info import Statevector

    sv = Statevector(init) if init is not None else Statevector.from_int(0, 2**qc.num_qubits)
    return np.asarray(sv.evolve(qc).data)


def state_equivalence(a: Any, b: Any) -> dict[str, Any]:
    """Do the circuits prepare the same state from |0...0>, up to global phase? (<= 20 qubits, computed exactly)"""
    qa, qb = unitary_body(a), unitary_body(b)
    if qa.num_qubits != qb.num_qubits:
        return {"equivalent": False, "reason": f"{qa.num_qubits} and {qb.num_qubits} qubits"}
    if qa.num_qubits > 20:
        raise ReliabilityError("state comparison is exact up to 20 qubits")
    f = float(abs(np.vdot(_statevector(qa), _statevector(qb))) ** 2)
    return {"equivalent": f > 1 - 1e-10, "fidelity": f, "method": "statevector overlap from |0...0> (computed)"}


def randomised_equivalence(a: Any, b: Any, *, trials: int = 24, seed: int = 0, tol: float = 1e-8) -> dict[str, Any]:
    """Apply both circuits to random input states and compare the outputs (up to global phase; <= 16 qubits).
    Agreement on every trial is evidence, not proof: a pair differing only on a small subspace could pass; any
    disagreement is a definite 'not equivalent'. Mathematically, for Haar-random inputs a difference of operator
    distance e is caught with probability growing quickly with the number of trials."""
    from qiskit.quantum_info import random_statevector

    qa, qb = unitary_body(a), unitary_body(b)
    if qa.num_qubits != qb.num_qubits:
        return {"equivalent": False, "reason": f"{qa.num_qubits} and {qb.num_qubits} qubits", "trials": 0}
    if qa.num_qubits > 16:
        raise ReliabilityError("randomised state testing here is limited to 16 qubits")
    worst = 1.0
    for t in range(trials):
        s = random_statevector(2**qa.num_qubits, seed=seed + t).data
        worst = min(worst, float(abs(np.vdot(_statevector(qa, s), _statevector(qb, s))) ** 2))
    return {"equivalent": worst > 1 - tol, "worst_fidelity": worst, "trials": trials, "seed": seed, "method": "random input states, statevector overlaps (computed per trial)",
            "interpretation": "pass = no counterexample found in these trials (evidence, not proof)" if worst > 1 - tol else "counterexample found: the circuits differ"}


def pauli_comparison(a: Any, b: Any, paulis: list[str] | None = None) -> dict[str, Any]:
    """Expectation values of Pauli observables on the output state from |0...0>, circuit A against B (operator-level check)."""
    from qiskit.quantum_info import Pauli, Statevector

    qa, qb = unitary_body(a), unitary_body(b)
    if qa.num_qubits != qb.num_qubits:
        return {"rows": [], "reason": f"{qa.num_qubits} and {qb.num_qubits} qubits"}
    n = qa.num_qubits
    if n > 20:
        raise ReliabilityError("operator comparison is exact up to 20 qubits")
    if not paulis:
        paulis = ["".join("Z" if j == i else "I" for j in range(n - 1, -1, -1)) for i in range(n)] + ["".join("X" if j == i else "I" for j in range(n - 1, -1, -1)) for i in range(n)]
        paulis += ["".join("Z" if j in (i, i + 1) else "I" for j in range(n - 1, -1, -1)) for i in range(n - 1)]
        paulis += ["".join("X" if j in (i, i + 1) else "I" for j in range(n - 1, -1, -1)) for i in range(n - 1)]
    sa, sb = Statevector(_statevector(qa)), Statevector(_statevector(qb))
    rows = []
    for ps in paulis:
        if len(ps) != n or set(ps) - set("IXYZ"):
            raise ReliabilityError(f"{ps!r}: a Pauli string of {n} letters from I, X, Y, Z (leftmost = highest qubit)")
        ea, eb = float(np.real(sa.expectation_value(Pauli(ps)))), float(np.real(sb.expectation_value(Pauli(ps))))
        rows.append({"pauli": ps, "a": ea, "b": eb, "difference": abs(ea - eb)})
    return {"rows": rows, "max_difference": max((r["difference"] for r in rows), default=0.0), "method": "exact expectation values (computed)"}


def distribution_comparison(a: dict[str, int], b: dict[str, int], *, confidence: float = 0.95, permutations: int = 2000, seed: int = 0) -> dict[str, Any]:
    """Two measured distributions: TVD with a bootstrap interval, and a permutation-style test of 'same distribution':
    the TVD of two samples drawn from the pooled distribution is simulated, and the p-value is the share at least as
    large as the observed TVD. Low p = the distributions differ by more than shot noise explains."""
    rng = np.random.default_rng(seed)
    keys = sorted(set(a) | set(b))
    na, nb = sum(a.values()), sum(b.values())
    pooled = np.array([(a.get(k, 0) + b.get(k, 0)) / (na + nb) for k in keys])
    iv = tvd_interval(a, b, confidence=confidence, seed=seed)
    sa = rng.multinomial(na, pooled, size=permutations) / na
    sb = rng.multinomial(nb, pooled, size=permutations) / nb
    null = 0.5 * np.abs(sa - sb).sum(axis=1)
    p = float((1 + (null >= iv["tvd"] - 1e-12).sum()) / (permutations + 1))
    return {**iv, "p_value": p, "null_tvd_median": float(np.median(null)), "null_tvd_95": float(np.quantile(null, 0.95)), "shots": [na, nb], "same_distribution_at_1pct": p >= 0.01,
            "method": "TVD; percentile bootstrap interval; Monte Carlo test under the pooled distribution (" + str(permutations) + " draws)"}


def circuit_hash(circuit: Any) -> str:
    from .circuit import to_qasm3

    return hashlib.sha256(to_qasm3(circuit).encode()).hexdigest()


def baseline_record(circuit: Any, *, name: str = "", note: str = "") -> dict[str, Any]:
    """What a regression baseline stores: the circuit (OpenQASM 3), its hash, metrics, and its exact output probabilities (<= 18 qubits)."""
    from .circuit import to_qasm3

    qc = load(circuit)
    m = metrics(qc)
    rec: dict[str, Any] = {"schema": "qaulium-reliability-baseline/v1", "name": name, "note": note, "hash": circuit_hash(qc), "qasm3": to_qasm3(qc),
                           "metrics": {k: m[k] for k in ("qubits", "active_qubits", "gates", "single_qubit", "two_qubit", "depth", "two_qubit_depth", "measurements")}, "probabilities": None}
    try:
        body = unitary_body(qc)
        if body.num_qubits <= 18:
            sv = _statevector(body)
            pr = np.abs(sv) ** 2
            rec["probabilities"] = {format(i, f"0{body.num_qubits}b"): float(v) for i, v in enumerate(pr) if v > 1e-12}
    except ReliabilityError:
        pass
    return rec


def baseline_compare(record: dict[str, Any], circuit: Any, *, tolerance: float = 1e-6) -> dict[str, Any]:
    """Compare a circuit with a stored baseline: identical text, equivalence of the operation, metric changes, change of the exact output distribution."""
    now = baseline_record(circuit)
    out: dict[str, Any] = {"identical": now["hash"] == record["hash"], "metric_changes": {}, "equivalence": None, "probability_tvd": None}
    for k, v in record["metrics"].items():
        if now["metrics"].get(k) != v:
            out["metric_changes"][k] = [v, now["metrics"].get(k)]
    try:
        if record["metrics"]["qubits"] == now["metrics"]["qubits"]:
            if record["metrics"]["qubits"] <= 12:
                out["equivalence"] = unitary_comparison(record["qasm3"], circuit)
            elif record["metrics"]["qubits"] <= 16:
                out["equivalence"] = randomised_equivalence(record["qasm3"], circuit)
    except (ReliabilityError, Exception) as exc:  # noqa: BLE001
        out["equivalence"] = {"equivalent": None, "reason": str(exc)[:200]}
    if record.get("probabilities") is not None and now["probabilities"] is not None:
        out["probability_tvd"] = tvd(record["probabilities"], now["probabilities"])
    changed = (out["equivalence"] or {}).get("equivalent") is False or (out["probability_tvd"] or 0) > tolerance
    out["verdict"] = "unchanged" if out["identical"] else "behaviour changed" if changed else "text changed, behaviour the same" if (out["equivalence"] or {}).get("equivalent") or out["probability_tvd"] is not None else "text changed, behaviour not checked"
    out["new_hash"] = now["hash"]
    return out


# -- experiment reliability ----------------------------------------------------------------------------------

MIN_RUNS_DRIFT = 5
MIN_RUNS_DISPERSION = 3


def find_calibration(v: Any) -> dict[str, Any] | None:
    """A calibration identifier inside a run's execution graph, if it recorded one (``calibration_ref`` / ``calibration_date``)."""
    if isinstance(v, dict):
        if v.get("calibration_ref") or v.get("calibration_date"):
            return {"ref": v.get("calibration_ref"), "date": v.get("calibration_date")}
        for x in v.values():
            f = find_calibration(x)
            if f:
                return f
    if isinstance(v, list):
        for x in v:
            f = find_calibration(x)
            if f:
                return f
    return None


def experiment_stats(runs: list[dict[str, Any]], *, confidence: float = 0.95, target_halfwidth: float = 0.01) -> dict[str, Any]:
    """Reliability across runs of one workload. ``runs``: ``[{"id", "created", "counts", "calibration"?}]``, oldest first.
    Everything is computed from the counts of the runs (measured); no model is involved.

    * per run: Wilson interval of every outcome's frequency;
    * pairwise: TVD and a chi-squared test of homogeneity for each pair;
    * dispersion: observed variance of an outcome's frequency across runs against the binomial (shot-noise) variance;
      a ratio well above 1 means the runs differ by more than shot noise (needs at least 3 runs);
    * drift: regression and Spearman rank correlation of the main outcome's frequency against run order
      (needs at least 5 runs; low power with few);
    * calibration-aware: runs grouped by their recorded calibration when the records carry one;
    * shots: Wilson half-width reached and the shots a half-width target needs (worst case p = 1/2).
    """
    from scipy.stats import chi2, chi2_contingency, linregress, spearmanr

    if len(runs) < 2:
        raise ReliabilityError("at least two runs with measured counts are needed")
    outcomes = sorted({k for r in runs for k in r["counts"]})
    n = [sum(r["counts"].values()) for r in runs]
    freq = np.array([[r["counts"].get(k, 0) / sum(r["counts"].values()) for k in outcomes] for r in runs])
    main_i = int(np.argmax(freq.mean(axis=0)))
    z = float(__import__("scipy.stats", fromlist=["norm"]).norm.ppf(1 - (1 - confidence) / 2))
    per_run = []
    for r, tot in zip(runs, n, strict=True):
        top = max(r["counts"], key=lambda k: r["counts"][k])
        lo, hi = wilson(r["counts"][top], tot, confidence)
        mlo, mhi = wilson(r["counts"].get(outcomes[main_i], 0), tot, confidence)
        per_run.append({"id": r.get("id"), "created": r.get("created"), "shots": tot, "top": top, "top_frequency": r["counts"][top] / tot, "top_low": lo, "top_high": hi,
                        "main_frequency": r["counts"].get(outcomes[main_i], 0) / tot, "main_low": mlo, "main_high": mhi, "halfwidth": (mhi - mlo) / 2})
    arr = np.array([[r["counts"].get(k, 0) for k in outcomes] for r in runs])
    keep = arr.sum(axis=0) > 0
    chi = chi2_contingency(arr[:, keep]) if keep.sum() > 1 else None
    pairs = []
    for i in range(len(runs)):
        for j in range(i + 1, len(runs)):
            sub = arr[[i, j]][:, arr[[i, j]].sum(axis=0) > 0]
            pv = float(chi2_contingency(sub).pvalue) if sub.shape[1] > 1 else 1.0
            pairs.append({"a": runs[i].get("id"), "b": runs[j].get("id"), "tvd": tvd(normalise(runs[i]["counts"]), normalise(runs[j]["counts"])), "p_value": pv})
    out: dict[str, Any] = {"outcomes": outcomes, "main_outcome": outcomes[main_i], "per_run": per_run, "pairs": pairs, "z": z,
                           "homogeneity": None if chi is None else {"p_value": float(chi.pvalue), "dof": int(chi.dof), "consistent_at_1pct": bool(chi.pvalue >= 0.01)}}
    # dispersion of the main outcome (binomial shot-noise variance as reference)
    if len(runs) >= MIN_RUNS_DISPERSION:
        f = freq[:, main_i]
        pbar = float(np.average(f, weights=n))
        stat = float(sum(ni * (fi - pbar) ** 2 for ni, fi in zip(n, f, strict=True)) / (pbar * (1 - pbar))) if 0 < pbar < 1 else float("nan")
        dof = len(runs) - 1
        out["dispersion"] = {"outcome": outcomes[main_i], "pooled_frequency": pbar, "statistic": stat, "dof": dof, "ratio": stat / dof if dof and not math.isnan(stat) else None,
                             "p_value": float(chi2.sf(stat, dof)) if not math.isnan(stat) else None, "sd_observed": float(np.std(f, ddof=1)), "sd_shot_noise": float(math.sqrt(pbar * (1 - pbar) * float(np.mean(1 / np.array(n)))))}
    else:
        out["dispersion"] = None
    if len(runs) >= MIN_RUNS_DRIFT:
        f = freq[:, main_i]
        lr = linregress(range(len(f)), f)
        rho = spearmanr(range(len(f)), f)
        out["drift"] = {"outcome": outcomes[main_i], "slope_per_run": float(lr.slope), "slope_p_value": float(lr.pvalue), "spearman_rho": float(rho.statistic), "spearman_p_value": float(rho.pvalue),
                        "drift_detected_at_1pct": bool(lr.pvalue < 0.01 and rho.pvalue < 0.05), "runs": len(f)}
    else:
        out["drift"] = None
    # calibration-aware grouping
    groups: dict[str, list[int]] = {}
    for i, r in enumerate(runs):
        c = r.get("calibration")
        if c:
            groups.setdefault(str(c.get("ref") or c.get("date")), []).append(i)
    if len(groups) >= 2:
        pooled = {g: {k: sum(runs[i]["counts"].get(k, 0) for i in idx) for k in outcomes} for g, idx in groups.items()}
        garr = np.array([[pooled[g][k] for k in outcomes] for g in groups])
        garr = garr[:, garr.sum(axis=0) > 0]
        gc = chi2_contingency(garr) if garr.shape[1] > 1 else None
        names = list(groups)
        out["calibration"] = {"groups": {g: {"runs": len(idx), "shots": sum(n[i] for i in idx)} for g, idx in groups.items()}, "tvd_between_groups": [{"a": a, "b": b, "tvd": tvd(normalise(pooled[a]), normalise(pooled[b]))} for i, a in enumerate(names) for b in names[i + 1:]],
                              "p_value": None if gc is None else float(gc.pvalue), "runs_without_calibration": len(runs) - sum(len(v) for v in groups.values())}
    else:
        out["calibration"] = {"groups": {g: {"runs": len(idx)} for g, idx in groups.items()}, "reason": "fewer than two distinct calibrations recorded in these runs' records" if groups else "these runs' records carry no calibration identifier"}
    # shots
    out["shots"] = {"per_run": n, "mean": float(np.mean(n)), "halfwidth_worst_case_mean": float(z * 0.5 / math.sqrt(float(np.mean(n)))),
                    "shots_for_halfwidth_worst_case": math.ceil((z * 0.5 / target_halfwidth) ** 2), "target_halfwidth": target_halfwidth,
                    "note": "Wilson/normal half-width at p = 1/2 (the widest); a frequency near 0 or 1 needs fewer."}
    # reproducibility assessment: a verdict from stated rules
    reasons, level = [], "reproducible"
    if out["homogeneity"] and not out["homogeneity"]["consistent_at_1pct"]:
        level = "not reproducible within shot noise"
        reasons.append(f"chi-squared homogeneity p = {out['homogeneity']['p_value']:.3g} (below 0.01)")
    if out["dispersion"] and out["dispersion"]["ratio"] and out["dispersion"]["ratio"] > 2:
        level = "not reproducible within shot noise"
        reasons.append(f"variance of P({outcomes[main_i]}) is {out['dispersion']['ratio']:.2f}x the shot-noise variance")
    if out["drift"] and out["drift"]["drift_detected_at_1pct"]:
        level = "drifting"
        reasons.append("a monotone drift of the main outcome is detected")
    if not reasons:
        reasons.append("no difference beyond shot noise detected; with few runs this is absence of evidence, not proof")
    out["assessment"] = {"verdict": level, "reasons": reasons, "rules": "not reproducible if homogeneity p < 0.01 or dispersion ratio > 2; drifting if regression p < 0.01 and Spearman p < 0.05 (5+ runs)"}
    return out
