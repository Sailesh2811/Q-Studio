"""Verification: equivalence of circuits, and comparison of measured distributions."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .circuit import load, unitary


def equivalent(a: Any, b: Any, *, atol: float = 1e-8) -> dict[str, Any]:
    """Are two measurement-free circuits the same operation up to global phase? Exact (≤ 12 qubits)."""
    from qstudio_verify.equivalence import distance

    qa, qb = load(a), load(b)
    if qa.num_qubits != qb.num_qubits:
        return {"equivalent": False, "method": "exact", "reason": f"{qa.num_qubits} and {qb.num_qubits} qubits"}
    u, v = unitary(qa), unitary(qb)
    dist, phase = distance(u, v)
    return {"equivalent": bool(dist <= atol), "method": "exact unitary", "qubits": qa.num_qubits, "max_difference": dist, "global_phase": phase}


def compiled_matches(source: Any, compiled: Any) -> dict[str, Any]:
    """Does a compiled circuit do what its source does (layout and routing accounted for)? Studio's own check."""
    from qstudio_verify.transpile_check import check_compiled

    return check_compiled(load(source), load(compiled))


def tvd(p: dict[str, float], q: dict[str, float]) -> float:
    keys = set(p) | set(q)
    return 0.5 * sum(abs(p.get(k, 0.0) - q.get(k, 0.0)) for k in keys)


def normalise(counts: dict[str, int]) -> dict[str, float]:
    total = sum(counts.values()) or 1
    return {k: v / total for k, v in counts.items()}


def compare_counts(counts: dict[str, int], expected: dict[str, float], confidence: float = 0.99) -> dict[str, Any]:
    """Counts against an exact distribution: Studio's chi-squared test, the TVD, and Wilson intervals."""
    from qstudio_verify.statistics import check_distribution

    out = dict(check_distribution(counts, expected, confidence))
    out["tvd"] = tvd(normalise(counts), expected)
    out["intervals"] = {k: wilson(counts.get(k, 0), sum(counts.values()), confidence) for k in sorted(set(counts) | set(expected))}
    return out


def wilson(k: int, n: int, confidence: float = 0.95) -> list[float]:
    """Wilson score interval of a proportion k/n (Wilson 1927)."""
    if n == 0:
        return [0.0, 1.0]
    from scipy.stats import norm

    z = float(norm.ppf(1 - (1 - confidence) / 2))
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [max(0.0, centre - half), min(1.0, centre + half)]


def shots_for(tvd_target: float, outcomes: int, confidence: float = 0.95) -> int:
    """Shots so that the empirical distribution is within ``tvd_target`` in TVD with the given confidence.

    The bound: P(TVD > ε) ≤ (2^k − 2)·exp(−2nε²) (the Bretagnolle–Huber–Carol inequality, k outcomes), solved
    for n. A sufficient number, not a minimal one.
    """
    k = max(2, outcomes)
    return math.ceil((math.log(2**k - 2) - math.log(1 - confidence)) / (2 * tvd_target * tvd_target)) if k < 60 else -1


def as_array(d: dict[str, float], n: int) -> np.ndarray:
    v = np.zeros(2**n)
    for k, p in d.items():
        v[int(k, 2)] = p
    return v
