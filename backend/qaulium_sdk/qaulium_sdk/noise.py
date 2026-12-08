"""Noise models as Kraus channels, simulated on MENOS's exact engine (``NoiseMethod.Exact``).

A model is a list of rules ``{"channel", "params", "gates"?: [...], "qubits"?: [...], "after"?: "each"}``
applied after each matching gate; ``{"channel": "readout", "p01", "p10", "qubits"?}`` sets readout error at
measurement. Channels (standard forms, e.g. Nielsen & Chuang §8.3):

* ``depolarizing`` (p): ρ → (1−p)ρ + p·I/2 (one qubit; two-qubit gates get it on each qubit, or
  ``depolarizing2`` for the two-qubit form)
* ``bit_flip`` (p), ``phase_flip`` (p), ``amplitude_damping`` (gamma), ``phase_damping`` (lambda)
* ``thermal_relaxation`` (t1, t2, time): amplitude damping γ = 1 − e^(−t/T1) and phase damping for the rest of
  T2 (requires T2 ≤ 2·T1), as the standard decomposition does
* ``readout`` (p01 = P(read 1 | was 0), p10 = P(read 0 | was 1))

Not representable here and refused with the reason: leakage (MENOS qubits are two-level), and crosstalk
between qubits not acted on by the gate.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .circuit import load

I2 = np.eye(2, dtype=complex)
X = np.array([[0, 1], [1, 0]], dtype=complex)
Y = np.array([[0, -1j], [1j, 0]], dtype=complex)
Z = np.array([[1, 0], [0, -1]], dtype=complex)


class NoiseError(ValueError):
    pass


def kraus(channel: str, p: dict[str, float]) -> list[np.ndarray]:
    if channel == "depolarizing":
        q = float(p["p"])
        return [math.sqrt(1 - 3 * q / 4) * I2, math.sqrt(q / 4) * X, math.sqrt(q / 4) * Y, math.sqrt(q / 4) * Z]
    if channel == "depolarizing2":
        q = float(p["p"])
        paulis = [I2, X, Y, Z]
        out = []
        for a in paulis:
            for b in paulis:
                w = 1 - 15 * q / 16 if a is I2 and b is I2 else q / 16
                out.append(math.sqrt(w) * np.kron(a, b))
        return out
    if channel == "bit_flip":
        q = float(p["p"])
        return [math.sqrt(1 - q) * I2, math.sqrt(q) * X]
    if channel == "phase_flip":
        q = float(p["p"])
        return [math.sqrt(1 - q) * I2, math.sqrt(q) * Z]
    if channel == "amplitude_damping":
        g = float(p["gamma"])
        return [np.array([[1, 0], [0, math.sqrt(1 - g)]], dtype=complex), np.array([[0, math.sqrt(g)], [0, 0]], dtype=complex)]
    if channel == "phase_damping":
        lam = float(p["lambda"])
        return [np.array([[1, 0], [0, math.sqrt(1 - lam)]], dtype=complex), np.array([[0, 0], [0, math.sqrt(lam)]], dtype=complex)]
    if channel == "thermal_relaxation":
        t1, t2, t = float(p["t1"]), float(p["t2"]), float(p["time"])
        if t2 > 2 * t1:
            raise NoiseError("thermal relaxation needs T2 ≤ 2·T1")
        g = 1 - math.exp(-t / t1)
        # Remaining dephasing so that coherences decay as e^(−t/T2): (1−λ)(1−γ) = e^(−2t/T2).
        lam = 1 - math.exp(-2 * t / t2) / (1 - g) if g < 1 else 1.0
        lam = min(max(lam, 0.0), 1.0)
        ad, pd = kraus("amplitude_damping", {"gamma": g}), kraus("phase_damping", {"lambda": lam})
        return [b @ a for a in ad for b in pd]
    if channel in ("leakage", "crosstalk"):
        raise NoiseError(f"{channel}: not representable on MENOS's two-level qubits / channel model in this version")
    raise NoiseError(f"unknown channel {channel!r}")


def check_kraus(ops: list[np.ndarray]) -> float:
    """How far Σ K†K is from the identity (0 for a valid channel)."""
    s = sum(k.conj().T @ k for k in ops)
    return float(np.max(np.abs(s - np.eye(s.shape[0]))))


def build(circuit: Any, model: list[dict[str, Any]]) -> tuple[Any, list[str]]:
    """A MENOS circuit with the model's channels inserted, and notes on what was applied."""
    import menos
    from qiskit.quantum_info import Operator

    qc = load(circuit)
    c = menos.Circuit(qc.num_qubits, max(1, qc.num_clbits))
    readout: dict[int, list[float]] = {}
    applied: dict[str, int] = {}
    rules = []
    for r in model:
        ch = r.get("channel")
        if ch == "readout":
            p01, p10 = float(r.get("p01", 0)), float(r.get("p10", 0))
            for q in r.get("qubits") or range(qc.num_qubits):
                readout[int(q)] = [1 - p01, p01, p10, 1 - p10]
            continue
        ops = kraus(ch, r.get("params") or {})
        if check_kraus(ops) > 1e-9:
            raise NoiseError(f"{ch}: its parameters do not give a valid channel")
        rules.append((r, ops))
    for inst in qc.data:
        name = inst.operation.name
        qs = [qc.find_bit(q).index for q in inst.qubits]
        if name == "barrier":
            continue
        if name == "measure":
            cb = qc.find_bit(inst.clbits[0]).index
            ro = readout.get(qs[0])
            if ro is not None:
                c.append_measure(qs[0], cb, ro)
            else:
                c.append_measure(qs[0], cb)
            continue
        if name in ("reset", "delay") or len(qs) > 5:
            raise NoiseError(f"{name}: not supported in a noisy MENOS run here")
        c.append_unitary(qs, list(Operator(inst.operation).data.flatten()))
        for r, ops in rules:
            if r.get("gates") and name not in r["gates"]:
                continue
            targets = [q for q in qs if not r.get("qubits") or q in r["qubits"]]
            if not targets:
                continue
            dim = ops[0].shape[0]
            if dim == 4:
                if len(qs) != 2:
                    continue
                c.append_channel(qs, [list(k.flatten()) for k in ops])
                applied[r["channel"]] = applied.get(r["channel"], 0) + 1
            else:
                for q in targets:
                    c.append_channel([q], [list(k.flatten()) for k in ops])
                    applied[r["channel"]] = applied.get(r["channel"], 0) + 1
    notes = [f"{k}: applied {v} time(s)" for k, v in sorted(applied.items())] + [f"readout error on qubit(s) {sorted(readout)}" for _ in [0] if readout]
    return c, notes


def run(circuit: Any, model: list[dict[str, Any]], *, shots: int = 4000, seed: int | None = 1) -> dict[str, Any]:
    """Counts of ``circuit`` under ``model`` on MENOS (exact noisy engine), with MENOS's own plan."""
    import menos

    from .engine import parse_plan_of

    qc = load(circuit)
    c, notes = build(qc, model)
    o = menos.RunOptions()
    o.shots = int(shots)
    if seed is not None:
        o.seed = int(seed)
    o.noise_method = menos.NoiseMethod.Exact
    r = menos.run(c, o)
    n = max(1, qc.num_clbits)
    return {"counts": {format(int(k, 16), f"0{n}b"): int(v) for k, v in dict(r.counts).items()}, "shots": int(shots), "engine": "menos", "plan": parse_plan_of(r), "applied": notes}
