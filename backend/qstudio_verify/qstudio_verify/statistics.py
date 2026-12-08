"""Do measured counts match the distribution they should come from?

Two tests, both reported:

* Pearson's chi-squared goodness of fit (``scipy.stats.chisquare``): the
  counts fail when the p-value is below ``1 − confidence``. Outcomes the
  expected distribution gives probability 0 must not occur at all.
* Total-variation distance, with the bound that sampling noise alone stays
  under at that confidence: P(TVD ≥ t) ≤ 2ᵏ·exp(−2Nt²) for k outcomes and N
  shots (Weissman et al., 2003), so t = sqrt((k·ln 2 + ln(1/δ)) / 2N) with
  δ = 1 − confidence. Reported for readers who prefer a distance; the
  pass/fail verdict is the chi-squared test's.
"""

from __future__ import annotations

import math
from typing import Any

from scipy.stats import chisquare


def check_distribution(counts: dict[str, int], expected: dict[str, float], confidence: float = 0.99) -> dict[str, Any]:
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    total = sum(counts.values())
    if total <= 0:
        raise ValueError("no counts")
    norm = sum(expected.values())
    p = {k: v / norm for k, v in expected.items() if v > 0}
    impossible = {k: c for k, c in counts.items() if c and k not in p}
    keys = sorted(p)
    observed = [counts.get(k, 0) for k in keys]
    f_exp = [p[k] * total for k in keys]
    if len(keys) > 1:
        # Rescale tiny float drift so both sides sum to the same total.
        scale = sum(observed) / sum(f_exp) if sum(f_exp) else 1.0
        stat, p_value = chisquare(observed, [e * scale for e in f_exp])
        stat, p_value = float(stat), float(p_value)
    else:
        stat, p_value = 0.0, 1.0
    tvd = 0.5 * sum(abs(counts.get(k, 0) / total - p.get(k, 0.0)) for k in set(counts) | set(p))
    # Sampling noise alone keeps TVD below this at the given confidence (k outcomes, N shots).
    bound = math.sqrt((max(1, len(keys)) * math.log(2) + math.log(1 / (1 - confidence))) / (2 * total))
    passed = not impossible and p_value >= 1 - confidence
    out: dict[str, Any] = {
        "passed": passed,
        "confidence": confidence,
        "shots": total,
        "chi2": stat,
        "p_value": p_value,
        "tvd": tvd,
        "tvd_noise_bound": bound,
    }
    if impossible:
        out["reason"] = f"outcomes the expected distribution forbids occurred: {sorted(impossible)}"
    elif not passed:
        out["reason"] = f"chi-squared p = {p_value:.3g} < {1 - confidence:.3g}: the counts are unlikely under the expected distribution at {confidence:.0%} confidence"
    return out
