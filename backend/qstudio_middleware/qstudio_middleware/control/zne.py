"""Zero-noise extrapolation (ZNE), Studio's own implementation (PLAN §15 "Also decided"; ledger §2 row 7).

Method: Temme, Bravyi, Gambetta, PRL 119, 180509 (2017). The noise is amplified by **gate folding**
(the circuit-level form; pulse stretching needs pulse access, which Studio does not have), the
expectation value is measured at several noise scale factors λ ≥ 1, and the curve is extrapolated to
λ = 0.

* **Global folding:** U → U (U†U)^k, scale 1 + 2k. A fractional scale folds only the last ``s`` gates
  once more: U (U†U)^k L†L, scale 1 + 2k + 2s/d (d = number of gates).
* **Local folding:** each gate G → G (G†G)^k; a fractional scale gives ``s`` gates (chosen with a
  seeded RNG) one extra G†G.

The scale actually achieved (an integer number of gates) is reported, and extrapolation uses it.

**Off by default** (:data:`ZNE_DEFAULT_ENABLED`). Folded circuits must be executed **without further
optimisation** (an optimising transpiler cancels U†U). Folding assumes gate noise grows linearly with
the number of gates; measurement errors are not scaled (combine with readout mitigation).

Overhead: one circuit per scale factor, each run with ``shots``: total shots = len(scales) × shots,
and folded circuits are up to max(λ) times deeper. Extrapolation amplifies shot noise: Richardson's
variance factor Σγ_j² is reported.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
from qiskit.circuit import QuantumCircuit

ZNE_DEFAULT_ENABLED = False
DEFAULT_SCALES: tuple[float, ...] = (1.0, 3.0, 5.0)
EXTRAPOLATORS = ("linear", "richardson", "exponential")
FOLDING = ("global", "local")

_NON_GATES = {"barrier", "measure", "delay"}

#: ``executor(circuits, shots) -> [(expectation, standard_error), ...]``
Executor = Callable[[list[QuantumCircuit], int], list[tuple[float, float]]]


class ZNEError(ValueError):
    """ZNE was refused or failed; the message says why."""


@dataclass(frozen=True)
class ZNEConfig:
    enabled: bool = ZNE_DEFAULT_ENABLED
    scale_factors: tuple[float, ...] = DEFAULT_SCALES
    folding: str = "global"
    extrapolator: str = "richardson"
    shots: int = 4000
    seed: int = 0


# ---------------------------------------------------------------- folding


def _split_measurements(circuit: QuantumCircuit) -> tuple[QuantumCircuit, list]:
    """Unitary body and the terminal measurements. Refuses mid-circuit measurements, resets and control flow."""
    body = circuit.copy_empty_like()
    tail = []
    seen_measure: set[int] = set()
    for inst in circuit.data:
        name = inst.operation.name
        qs = {circuit.find_bit(q).index for q in inst.qubits}
        if name == "measure":
            tail.append(inst)
            seen_measure |= qs
            continue
        if name == "barrier":
            if not seen_measure:
                body.append(inst)
            continue
        if qs & seen_measure:
            raise ZNEError("gate after a measurement: folding needs terminal measurements only")
        if name == "reset" or getattr(inst.operation, "blocks", None) or not hasattr(inst.operation, "inverse"):
            raise ZNEError(f"cannot fold {name!r}: folding needs a unitary circuit")
        body.append(inst)
    return body, tail


def _gate_count(body: QuantumCircuit) -> int:
    return sum(1 for inst in body.data if inst.operation.name not in _NON_GATES)


def _check_scale(scale: float) -> None:
    if not math.isfinite(scale) or scale < 1.0:
        raise ZNEError(f"scale factor {scale} must be ≥ 1")


def fold_global(circuit: QuantumCircuit, scale: float) -> tuple[QuantumCircuit, float]:
    """Global folding. Returns (folded circuit, achieved scale)."""
    _check_scale(scale)
    body, tail = _split_measurements(circuit)
    gates = [inst for inst in body.data if inst.operation.name not in _NON_GATES]
    d = len(gates)
    if d == 0:
        raise ZNEError("the circuit has no gates to fold")
    k = int((scale - 1.0) // 2)
    s = int(round((scale - 1.0 - 2 * k) / 2.0 * d))
    out = body.copy()
    inv = body.inverse()
    for _ in range(k):
        out.compose(inv, inplace=True)
        out.compose(body, inplace=True)
    if s:
        last = body.copy_empty_like()
        for inst in gates[d - s :]:
            last.append(inst)
        out.compose(last.inverse(), inplace=True)
        out.compose(last, inplace=True)
    for inst in tail:
        out.append(inst)
    return out, (d + 2 * k * d + 2 * s) / d


def fold_local(circuit: QuantumCircuit, scale: float, seed: int = 0) -> tuple[QuantumCircuit, float]:
    """Local (gate-by-gate) folding. Returns (folded circuit, achieved scale)."""
    _check_scale(scale)
    body, tail = _split_measurements(circuit)
    gate_idx = [i for i, inst in enumerate(body.data) if inst.operation.name not in _NON_GATES]
    d = len(gate_idx)
    if d == 0:
        raise ZNEError("the circuit has no gates to fold")
    k = int((scale - 1.0) // 2)
    s = int(round((scale - 1.0 - 2 * k) / 2.0 * d))
    extra = set(np.random.default_rng(seed).choice(gate_idx, size=s, replace=False).tolist()) if s else set()
    out = body.copy_empty_like()
    for i, inst in enumerate(body.data):
        out.append(inst)
        if inst.operation.name in _NON_GATES:
            continue
        inv = inst.replace(operation=inst.operation.inverse())
        for _ in range(k + (1 if i in extra else 0)):
            out.append(inv)
            out.append(inst)
    for inst in tail:
        out.append(inst)
    return out, (d + 2 * k * d + 2 * s) / d


def fold(circuit: QuantumCircuit, scale: float, method: str = "global", seed: int = 0) -> tuple[QuantumCircuit, float]:
    if method == "global":
        return fold_global(circuit, scale)
    if method == "local":
        return fold_local(circuit, scale, seed)
    raise ZNEError(f"unknown folding {method!r} ({', '.join(FOLDING)})")


# ---------------------------------------------------------------- extrapolation


@dataclass(frozen=True)
class Extrapolation:
    estimate: float
    stderr: float
    method: str
    variance_factor: float  # stderr² / (typical point variance); Σγ² for Richardson
    coefficients: tuple[float, ...] = ()


def extrapolate(
    scales: Sequence[float], values: Sequence[float], stderrs: Sequence[float], method: str = "richardson"
) -> Extrapolation:
    """Extrapolate to λ = 0 with propagated standard error.

    * ``linear``: weighted least-squares line (needs ≥ 2 points; stderr from (XᵀWX)⁻¹).
    * ``richardson``: the degree m−1 polynomial through m points; E(0) = Σ γ_j E_j with
      γ_j = Π_{i≠j} λ_i/(λ_i − λ_j); stderr = sqrt(Σ γ_j² σ_j²).
    * ``exponential``: E(λ) = a·e^(−bλ) (decay to 0, as for global depolarizing noise), fitted as
      weighted least squares on ln|E| (σ_ln = σ/|E|, delta method); refused when the values change
      sign or any |E| ≤ 2σ.
    """
    lam = np.asarray(scales, dtype=float)
    e = np.asarray(values, dtype=float)
    s = np.asarray(stderrs, dtype=float)
    if not (lam.size == e.size == s.size) or lam.size < 2:
        raise ZNEError("need at least two scale factors with values and standard errors")
    if len(set(lam.tolist())) != lam.size:
        raise ZNEError("scale factors must be distinct")
    s = np.maximum(s, 1e-12)
    mean_var = float(np.mean(s**2))
    if method == "richardson":
        gam = np.array([np.prod([lam[i] / (lam[i] - lam[j]) for i in range(lam.size) if i != j]) for j in range(lam.size)])
        est = float(gam @ e)
        var = float(np.sum(gam**2 * s**2))
        return Extrapolation(est, math.sqrt(var), method, var / mean_var, tuple(gam.tolist()))
    if method in ("linear", "exponential"):
        y, sy = e, s
        if method == "exponential":
            if np.any(np.sign(e) != np.sign(e[0])) or np.any(np.abs(e) <= 2 * s):
                raise ZNEError("exponential fit refused: values change sign or are within 2σ of zero")
            y, sy = np.log(np.abs(e)), s / np.abs(e)
        x = np.column_stack([np.ones_like(lam), lam])
        w = np.diag(1.0 / sy**2)
        cov = np.linalg.inv(x.T @ w @ x)
        beta = cov @ x.T @ w @ y
        if method == "linear":
            est, var = float(beta[0]), float(cov[0, 0])
        else:
            a = math.exp(beta[0]) * float(np.sign(e[0]))
            est, var = a, float(cov[0, 0]) * a * a
        return Extrapolation(est, math.sqrt(var), method, var / mean_var, tuple(beta.tolist()))
    raise ZNEError(f"unknown extrapolator {method!r} ({', '.join(EXTRAPOLATORS)})")


# ---------------------------------------------------------------- end to end


@dataclass(frozen=True)
class ZNEResult:
    estimate: float
    stderr: float
    raw_value: float  # λ = 1
    raw_stderr: float
    requested_scales: tuple[float, ...]
    scales: tuple[float, ...]  # achieved
    values: tuple[float, ...]
    stderrs: tuple[float, ...]
    extrapolator: str
    folding: str
    num_circuits: int
    shots_per_circuit: int
    total_shots: int
    shot_overhead: float  # total shots / shots of one unmitigated run
    max_depth_factor: float
    variance_factor: float
    warnings: tuple[str, ...] = field(default=())


def zne_estimate(
    circuit: QuantumCircuit,
    executor: Executor,
    *,
    scale_factors: Sequence[float] = DEFAULT_SCALES,
    folding: str = "global",
    extrapolator: str = "richardson",
    shots: int = 4000,
    seed: int = 0,
) -> ZNEResult:
    """Fold at each scale, run all circuits with ``executor``, extrapolate to zero noise."""
    if shots <= 0:
        raise ZNEError("shots must be positive")
    if 1.0 not in [float(x) for x in scale_factors]:
        raise ZNEError("include scale factor 1 (the unfolded circuit) so the raw value is reported")
    circs, achieved = [], []
    for lam in scale_factors:
        c, a = fold(circuit, float(lam), folding, seed)
        circs.append(c)
        achieved.append(a)
    results = executor(circs, shots)
    if len(results) != len(circs):
        raise ZNEError("executor returned the wrong number of results")
    vals = [float(v) for v, _ in results]
    errs = [float(s) for _, s in results]
    ex = extrapolate(achieved, vals, errs, extrapolator)
    i1 = [float(x) for x in scale_factors].index(1.0)
    warnings = []
    if abs(ex.estimate) > 1.0:
        warnings.append(f"extrapolated value {ex.estimate:.3f} is outside [-1, 1] for a Pauli observable")
    if ex.stderr > abs(vals[i1] - ex.estimate):
        warnings.append("the extrapolation's standard error exceeds the correction it makes; the bias reduction is not resolved")
    base_depth = max(circuit.depth(), 1)
    return ZNEResult(
        estimate=ex.estimate,
        stderr=ex.stderr,
        raw_value=vals[i1],
        raw_stderr=errs[i1],
        requested_scales=tuple(float(x) for x in scale_factors),
        scales=tuple(achieved),
        values=tuple(vals),
        stderrs=tuple(errs),
        extrapolator=extrapolator,
        folding=folding,
        num_circuits=len(circs),
        shots_per_circuit=shots,
        total_shots=shots * len(circs),
        shot_overhead=float(len(circs)),
        max_depth_factor=max(c.depth() for c in circs) / base_depth,
        variance_factor=ex.variance_factor,
        warnings=tuple(warnings),
    )


def maybe_zne(config: ZNEConfig, circuit: QuantumCircuit, executor: Executor) -> ZNEResult | None:
    """Run ZNE only when the config enables it (off by default); ``None`` means "not applied"."""
    if not config.enabled:
        return None
    return zne_estimate(
        circuit,
        executor,
        scale_factors=config.scale_factors,
        folding=config.folding,
        extrapolator=config.extrapolator,
        shots=config.shots,
        seed=config.seed,
    )


def parity_from_counts(counts: dict[str, int], z_on: Sequence[int]) -> tuple[float, float]:
    """⟨Z…Z⟩ on bits ``z_on`` and its shot-noise standard error sqrt((1 − E²)/shots)."""
    shots = sum(counts.values())
    if shots <= 0:
        raise ZNEError("no shots")
    tot = 0
    for k, c in counts.items():
        kk = k.replace(" ", "")
        ones = sum(1 for i in z_on if kk[-1 - i] == "1")
        tot += -c if ones % 2 else c
    e = tot / shots
    return e, math.sqrt(max(0.0, 1.0 - e * e) / shots)
