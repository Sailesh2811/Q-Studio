"""S6: predictive bounds and the multi-objective cost (docs/middleware/PLAN.md §7.2–7.3).

**Point estimate (Studio's own formula, stated with its assumption):**

    P̂ = Π_gates (1 − ε_g) · Π_measured (1 − ε_ro,q) · Π_active exp(−t_idle,q / T1,q) · exp(−t_idle,q / T2,q)

Errors, durations, T1 and T2 come from the Device Profile snapshot. Idle
times come from an as-soon-as-possible schedule of the compiled circuit with
the snapshot's gate durations; when a duration is missing the idle term is
"not available" (never guessed) and P̂ omits it, saying so.

**Assumption:** independent, Markovian errors. Correlated and non-Markovian
errors make real results deviate.

**Interval:** empirical, from the predictor's measured residuals on a
calibration corpus (``bench/middleware/predictor.py``): P̂ against the
density-matrix fidelity under the profile's noise model. It is not a
confidence interval about hardware; it widens once real comparisons exist.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ASSUMPTION = "independent, Markovian errors; correlated and non-Markovian errors make real results deviate"
CALIBRATION_FILE = Path(__file__).resolve().parent / "data" / "predictor_calibration.json"
_SKIP = {"barrier", "delay"}


@dataclass
class Estimate:
    p_hat: float
    terms: dict[str, float]
    duration: float | None
    two_qubit: int
    depth: int
    measured: list[int]
    not_available: list[str] = field(default_factory=list)
    unrated: list[str] = field(default_factory=list)
    assumption: str = ASSUMPTION

    def to_dict(self) -> dict[str, Any]:
        return {"p_hat": self.p_hat, "terms": self.terms, "duration_s": self.duration, "two_qubit": self.two_qubit, "depth": self.depth, "measured_physical_qubits": self.measured, "not_available": self.not_available, "unrated_ops": self.unrated, "assumption": self.assumption}


def estimate(circuit: Any, profile: Any) -> Estimate:
    """P̂ of a circuit compiled onto ``profile``'s device (physical qubit indices)."""
    gates = {(g.name, tuple(g.qubits)): g for g in profile.gates}
    qubits = {q.index: q for q in profile.qubits}
    log_gate = log_ro = 0.0
    unrated: list[str] = []
    ready: dict[int, float] = {}
    busy: dict[int, float] = {}
    durations_ok = True
    measured: list[int] = []
    two_q = 0
    for inst in circuit.data:
        name = inst.operation.name
        if name in _SKIP:
            continue
        qs = tuple(circuit.find_bit(q).index for q in inst.qubits)
        cal = gates.get((name, qs))
        if name == "measure":
            measured.append(qs[0])
            ro = qubits.get(qs[0])
            if ro is None or ro.readout_error is None:
                unrated.append(f"measure{qs}")
            else:
                log_ro += math.log1p(-ro.readout_error)
        elif cal is None or cal.error is None:
            if name not in ("rz",):  # virtual Z: error-free by construction on these devices
                unrated.append(f"{name}{qs}")
        else:
            log_gate += math.log1p(-min(cal.error, 1 - 1e-12))
        if len(qs) == 2:
            two_q += 1
        dur = cal.duration if cal is not None else (0.0 if name == "rz" else None)
        if dur is None:
            durations_ok = False
            dur = 0.0
        start = max((ready.get(q, 0.0) for q in qs), default=0.0)
        for q in qs:
            ready[q] = start + dur
            busy[q] = busy.get(q, 0.0) + dur
    terms = {"gates": math.exp(log_gate), "readout": math.exp(log_ro)}
    not_available: list[str] = []
    total = max(ready.values(), default=0.0)
    if durations_ok and total > 0:
        log_t1 = log_t2 = 0.0
        missing_t = []
        for q, b in busy.items():
            idle = max(0.0, total - b)
            qc = qubits.get(q)
            if qc is None or qc.T1 is None or qc.T2 is None:
                missing_t.append(q)
                continue
            log_t1 -= idle / qc.T1
            log_t2 -= idle / qc.T2
        if missing_t:
            not_available.append(f"idle terms on qubits {missing_t} (no T1/T2)")
        terms["idle_T1"], terms["idle_T2"] = math.exp(log_t1), math.exp(log_t2)
    else:
        not_available.append("idle terms (a gate duration is missing from the snapshot)")
    p = 1.0
    for v in terms.values():
        p *= v
    return Estimate(p, terms, total if durations_ok else None, two_q, circuit.depth(), measured, not_available, unrated)


def load_calibration(path: Path = CALIBRATION_FILE) -> dict[str, Any] | None:
    return json.loads(path.read_text()) if path.exists() else None


def interval(p_hat: float, calibration: dict[str, Any] | None) -> dict[str, Any]:
    """The empirical interval from the measured residuals (fidelity − P̂), or "not available" without a corpus."""
    if not calibration:
        return {"low": None, "high": None, "method": "not available: no calibration corpus has been measured"}
    lo, hi = calibration["residual_q05"], calibration["residual_q95"]
    return {
        "low": max(0.0, p_hat + lo), "high": min(1.0, p_hat + hi),
        "method": f"empirical 5–95 % residual band of P̂ against density-matrix fidelity on {calibration['n']} corpus circuits ({calibration['device']}, measured {calibration['measured']})",
    }


#: The multi-objective cost (§7.3): Σ wᵢ · termᵢ. Weights come from the run policy's ``cost_weights``.
DEFAULT_WEIGHTS = {"depth": 1.0, "two_qubit": 3.0, "est_error": 10.0, "est_runtime": 1.0, "est_variance": 1.0}


def cost_terms(est: Estimate, *, shots_factor: float = 1.0) -> dict[str, float]:
    """Normalised terms: depth/100, 2q gates/10, 1 − P̂, runtime in ms, and the shot (variance) factor of the recipe."""
    return {"depth": est.depth / 100, "two_qubit": est.two_qubit / 10, "est_error": 1 - est.p_hat, "est_runtime": (est.duration or 0.0) * 1e3, "est_variance": shots_factor}


def score(terms: dict[str, float], weights: dict[str, float] | None = None) -> float:
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    return sum(w[k] * terms[k] for k in terms)


def restrict(profile: Any, physical: list[int]) -> Any:
    """The snapshot on ``physical`` qubits only, renumbered 0..k−1 in that order (for exact simulation)."""
    import dataclasses

    pos = {q: i for i, q in enumerate(physical)}
    qubits = tuple(dataclasses.replace(q, index=pos[q.index]) for q in profile.qubits if q.index in pos)
    gates = tuple(dataclasses.replace(g, qubits=tuple(pos[q] for q in g.qubits)) for g in profile.gates if all(q in pos for q in g.qubits))
    coupling = tuple((pos[a], pos[b]) for a, b in profile.coupling_map or () if a in pos and b in pos) if profile.coupling_map else None
    return dataclasses.replace(profile, num_qubits=len(physical), qubits=qubits, gates=gates, coupling_map=coupling, unavailable=())


def compact(circuit: Any) -> tuple[Any, list[int]]:
    """The circuit on its active physical qubits only (renumbered in ascending order), and those qubits."""
    from qiskit import QuantumCircuit

    active = sorted({circuit.find_bit(q).index for inst in circuit.data if inst.operation.name not in _SKIP for q in inst.qubits})
    pos = {q: i for i, q in enumerate(active)}
    out = QuantumCircuit(len(active), circuit.num_clbits)
    for inst in circuit.data:
        if inst.operation.name in _SKIP:
            continue
        out.append(inst.operation, [pos[circuit.find_bit(q).index] for q in inst.qubits], [circuit.find_bit(c).index for c in inst.clbits])
    return out, active


def exact_fidelity(circuit: Any, profile: Any) -> dict[str, float]:
    """What P̂ estimates, computed exactly on the compiled circuit's active qubits under the profile's noise model:
    ``success`` = ⟨ψ|ρ|ψ⟩ (density matrix, gate and relaxation noise) × Π (1 − readout error) over the measured
    qubits; and, for reference, ``hellinger`` = the Hellinger fidelity of the output distributions (which cannot
    see noise on near-uniform outputs, so P̂ is not compared with it)."""
    import numpy as np
    from qiskit.quantum_info import DensityMatrix, Statevector, hellinger_fidelity, state_fidelity
    from qiskit_aer import AerSimulator

    from .profiles import noise_model

    small, active = compact(circuit)
    sub = restrict(profile, active)
    measured = [small.find_bit(i.qubits[0]).index for i in small.data if i.operation.name == "measure"]
    body = small.remove_final_measurements(inplace=False)
    n = body.num_qubits
    psi = Statevector(body)
    qc = body.copy()
    qc.save_density_matrix()
    rho = DensityMatrix(AerSimulator(method="density_matrix", noise_model=noise_model(sub, readout_error=False)).run(qc).result().data(0)["density_matrix"])
    readout = float(np.prod([1 - (sub.qubits[q].readout_error or 0.0) for q in measured]))
    noisy = np.real(np.diag(rho.data))
    for q in measured:
        e = sub.qubits[q].readout_error or 0.0
        t = np.moveaxis(noisy.reshape([2] * n), n - 1 - q, 0)
        noisy = np.moveaxis(np.stack([(1 - e) * t[0] + e * t[1], e * t[0] + (1 - e) * t[1]]), 0, n - 1 - q).reshape(-1)

    def dist(p: Any) -> dict[str, float]:
        out: dict[str, float] = {}
        for idx, v in enumerate(p):
            if v > 1e-15:
                key = "".join(str((idx >> q) & 1) for q in reversed(measured))
                out[key] = out.get(key, 0.0) + float(v)
        return out

    return {"success": float(state_fidelity(psi, rho)) * readout, "hellinger": float(hellinger_fidelity(dist(psi.probabilities()), dist(noisy)))}
