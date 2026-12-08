"""Phase 2.2 Part C, Tier 1: amplitude amplification and amplitude estimation without phase estimation.

* ``AmplitudeAmplification``: Q^k A|0> for any state preparation A and any oracle (Brassard, Høyer, Mosca, Tapp).
* ``AmplitudeEstimationQPEFree``: iterative (Grinko et al.), maximum-likelihood (Suzuki et al.) and faster (Nakaji)
  amplitude estimation. Each runs several circuits Q^k A|0> through the stage's backend and combines the counts
  classically; none needs the controlled powers and inverse QFT of the canonical algorithm.

The good states are those with every objective qubit equal to 1, so the oracle S_chi is a (multi-)controlled Z on
the objective qubits. With a = P(good) = sin^2(theta), Q = A S_0 A^dagger S_chi rotates by 2 theta, and
P(good after Q^k A) = sin^2((2k + 1) theta). Explanations are original; the papers are cited in the manifests.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..base import ExpandContext, HybridContext, NodeImpl
from ..fragment import Fragment
from .primitives import zero_controlled_z

# -- the Grover operator for an arbitrary A -------------------------------------------------------------------


def default_state_prep(probability: float) -> Fragment:
    """One qubit with P(1) = probability: RY(2 asin(sqrt(p)))."""
    if not 0.0 <= probability <= 1.0:
        raise ValueError(f"probability must lie in [0, 1] (got {probability})")
    return Fragment(1).g("ry", 0, params=[2 * math.asin(math.sqrt(probability))])


def objective_oracle(n: int, objective: list[int]) -> Fragment:
    """S_chi: phase -1 on every basis state whose objective qubits are all 1."""
    f = Fragment(n)
    zero_controlled_z(f, list(objective))
    return f


def grover_q(a_op: Fragment, oracle: Fragment) -> Fragment:
    """Q = A S_0 A^dagger S_chi (up to a global sign, which does not matter uncontrolled)."""
    n = a_op.num_qubits
    if oracle.num_qubits != n:
        raise ValueError(f"the oracle acts on {oracle.num_qubits} qubits but the state preparation on {n}")
    q = Fragment(n)
    q.subs["A"] = a_op
    q.subs["oracle"] = oracle
    qs = list(range(n))
    q.call("oracle", qs)
    q.call("A", qs, inv=True)
    for i in qs:
        q.g("x", i)
    zero_controlled_z(q, qs)
    for i in qs:
        q.g("x", i)
    q.call("A", qs)
    return q


def amplified(a_op: Fragment, oracle: Fragment, k: int) -> Fragment:
    """Q^k A |0...0> as one unitary fragment."""
    n = a_op.num_qubits
    f = Fragment(n)
    f.subs["A"] = a_op
    qs = list(range(n))
    f.call("A", qs)
    if k > 0:
        f.subs["Q"] = grover_q(a_op, oracle)
        f.call("Q", qs, pow=k)
    return f


def _objective(params: dict[str, Any], n: int) -> list[int]:
    obj = params.get("objective_qubits")
    if obj is None:
        return [n - 1]
    out = [int(q) for q in obj]
    if not out or len(set(out)) != len(out) or not all(0 <= q < n for q in out):
        raise ValueError(f"objective_qubits must be distinct qubits in 0..{n - 1} (got {obj})")
    return out


class AmplitudeAmplification(NodeImpl):
    """Generalised amplitude amplification: Q^k A|0> for an arbitrary state preparation A and oracle.

    The ``state_prep`` slot takes A (any unitary); the ``oracle`` slot marks the good states with a phase of -1.
    Without an oracle, the good states are those whose objective qubits are all 1."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params.get("n", 2))
        a_op = ctx.operands.get("state_prep")
        if a_op is None:
            raise ValueError("amplitude amplification needs a state preparation: connect a block's Unitary output to the state_prep slot")
        if a_op.num_qubits != n:
            raise ValueError(f"the state_prep slot acts on {a_op.num_qubits} qubits but n = {n}")
        oracle = ctx.operands.get("oracle") or objective_oracle(n, _objective(ctx.params, n))
        return amplified(a_op, oracle, int(ctx.params.get("iterations", 1)))


# -- amplitude estimation without QPE -------------------------------------------------------------------------


def _good_fraction(counts: dict[str, int], n: int, objective: list[int]) -> tuple[int, int]:
    """(good shots, all shots): good means every objective qubit reads 1 (bit q is character n - 1 - q)."""
    good = sum(c for b, c in counts.items() if all(b[n - 1 - q] == "1" for q in objective))
    return good, sum(counts.values())


def chernoff_interval(p: float, shots: int, rounds: int, alpha: float) -> tuple[float, float]:
    """Hoeffding/Chernoff interval for a probability, with the failure probability alpha split over ``rounds``."""
    eps = math.sqrt(math.log(2 * rounds / alpha) / (2 * shots))
    return max(0.0, p - eps), min(1.0, p + eps)


def clopper_pearson(good: int, shots: int, alpha: float) -> tuple[float, float]:
    """The exact (Clopper–Pearson) binomial interval at confidence 1 - alpha."""
    from scipy.stats import beta

    lo = 0.0 if good == 0 else float(beta.ppf(alpha / 2, good, shots - good + 1))
    hi = 1.0 if good == shots else float(beta.ppf(1 - alpha / 2, good + 1, shots - good))
    return lo, hi


class _Rounds:
    """Runs Q^k A|0> for the powers asked, counting oracle calls (one call = one application of Q, per shot)."""

    def __init__(self, ctx: HybridContext, a_op: Fragment, oracle: Fragment, objective: list[int]) -> None:
        self.ctx, self.a_op, self.oracle, self.objective = ctx, a_op, oracle, objective
        self.n = a_op.num_qubits
        self.oracle_calls = 0
        self.circuits = 0
        self.log: list[dict[str, Any]] = []
        self._frags: dict[int, Fragment] = {}

    def run(self, k: int, shots: int) -> tuple[int, int]:
        frag = self._frags.get(k)
        if frag is None:
            body = amplified(self.a_op, self.oracle, k)
            frag = Fragment(self.n, ops=list(body.ops), symbols=dict(body.symbols), subs=dict(body.subs)).measure(list(self.objective), "c")
            self._frags[k] = frag
        self.circuits += 1
        try:
            counts = self.ctx.sample(frag, {}, shots, seed_offset=self.circuits)
        except TypeError:  # a sampler without fresh seeds (outside the runner)
            counts = self.ctx.sample(frag, {}, shots)
        m = len(self.objective)
        good = sum(c for b, c in counts.items() if b == "1" * m)
        total = sum(counts.values())
        self.oracle_calls += k * total
        self.log.append({"k": k, "shots": total, "good": good})
        return good, total


def iterative_ae(r: _Rounds, epsilon: float, alpha: float, shots: int, method: str = "beta", min_ratio: float = 2.0) -> dict[str, Any]:
    """Iterative amplitude estimation (Grinko, Gacon, Zoufal, Woerner 2021).

    theta / (2 pi) is kept in an interval [l, u] inside [0, 1/4]. Each round picks the largest power k (growing at
    least by ``min_ratio``) for which (4k + 2) times the interval still lies in one half of the circle, so the
    measured P(good) = (1 - cos(2 pi (4k + 2) theta/(2 pi))) / 2 can be inverted without ambiguity. A confidence
    interval for that probability (Clopper–Pearson, or Chernoff) maps back to a narrower interval for theta.
    Rounds that reuse the same k pool their shots. Stops when the interval for theta is below epsilon / pi.
    """
    max_rounds = int(math.log(min_ratio * math.pi / 8 / epsilon) / math.log(min_ratio)) + 1
    lo, hi = 0.0, 0.25
    k, upper = 0, True
    powers, goods, totals = [0], [], []
    rounds = 0
    while hi - lo > epsilon / math.pi:
        rounds += 1
        if rounds > 10 * max_rounds:
            raise RuntimeError("iterative amplitude estimation did not converge; raise shots or epsilon")
        k, upper = _next_k(powers[-1], upper, (lo, hi), min_ratio)
        powers.append(k)
        good, total = r.run(k, shots)
        goods.append(good)
        totals.append(total)
        pool_good, pool_total = good, total
        j = len(powers) - 2
        while j >= 1 and powers[j] == k:
            pool_good += goods[j - 1]
            pool_total += totals[j - 1]
            j -= 1
        if method == "chernoff":
            p_lo, p_hi = chernoff_interval(pool_good / pool_total, pool_total, max_rounds, alpha)
        else:
            p_lo, p_hi = clopper_pearson(pool_good, pool_total, alpha / max_rounds)
        if upper:
            t_lo, t_hi = math.acos(1 - 2 * p_lo) / (2 * math.pi), math.acos(1 - 2 * p_hi) / (2 * math.pi)
        else:
            t_lo, t_hi = 1 - math.acos(1 - 2 * p_hi) / (2 * math.pi), 1 - math.acos(1 - 2 * p_lo) / (2 * math.pi)
        scale = 4 * k + 2
        hi = (math.floor(scale * hi) + t_hi) / scale
        lo = (math.floor(scale * lo) + t_lo) / scale
    a_lo, a_hi = math.sin(2 * math.pi * lo) ** 2, math.sin(2 * math.pi * hi) ** 2
    return {"estimate": (a_lo + a_hi) / 2, "confidence_interval": [a_lo, a_hi], "confidence": 1 - alpha, "powers": powers[1:]}


def _next_k(k: int, upper: bool, interval: tuple[float, float], min_ratio: float) -> tuple[int, bool]:
    lo, hi = interval
    old = 4 * k + 2
    big = int(1 / (2 * (hi - lo)))
    scale = big - (big - 2) % 4
    while scale >= min_ratio * old:
        t_lo = scale * lo - int(scale * lo)
        t_hi = scale * hi - int(scale * hi)
        if t_lo <= t_hi <= 0.5 and t_lo <= 0.5:
            return (scale - 2) // 4, True
        if t_hi >= 0.5 and t_hi >= t_lo >= 0.5:
            return (scale - 2) // 4, False
        scale -= 4
    return k, upper


def max_likelihood_ae(r: _Rounds, evaluations: int, shots: int, alpha: float, grid: int = 20001) -> dict[str, Any]:
    """Maximum-likelihood amplitude estimation (Suzuki et al. 2020), exponential schedule k = 0, 1, 2, 4, ...

    The likelihood of theta given h_k good shots out of N at power k is prod_k sin^2((2k+1) theta)^h_k
    cos^2((2k+1) theta)^(N - h_k). It is maximised by a grid search over [0, pi/2] and a bounded refinement. The
    interval is the Fisher one: Var(theta) = 1 / sum_k 4 N (2k + 1)^2, mapped to a = sin^2(theta) by the delta
    method, at confidence 1 - alpha (normal quantile).
    """
    from scipy.optimize import minimize_scalar
    from scipy.stats import norm

    powers = [0] + [2**j for j in range(evaluations - 1)]
    data = [(k, *r.run(k, shots)) for k in powers]

    def nll(theta: float) -> float:
        tot = 0.0
        for k, h, n in data:
            ang = (2 * k + 1) * theta
            s, c = max(math.sin(ang) ** 2, 1e-300), max(math.cos(ang) ** 2, 1e-300)
            tot -= h * math.log(s) + (n - h) * math.log(c)
        return tot

    thetas = np.linspace(0, math.pi / 2, grid)
    vals = np.zeros_like(thetas)
    for k, h, n in data:
        ang = (2 * k + 1) * thetas
        vals -= h * np.log(np.maximum(np.sin(ang) ** 2, 1e-300)) + (n - h) * np.log(np.maximum(np.cos(ang) ** 2, 1e-300))
    i = int(np.argmin(vals))
    step = thetas[1] - thetas[0]
    res = minimize_scalar(nll, bounds=(max(0.0, thetas[i] - step), min(math.pi / 2, thetas[i] + step)), method="bounded", options={"xatol": 1e-12})
    theta = float(res.x) if res.fun <= vals[i] else float(thetas[i])
    fisher = sum(4 * n * (2 * k + 1) ** 2 for k, _, n in data)
    z = float(norm.ppf(1 - alpha / 2))
    a = math.sin(theta) ** 2
    half = z * abs(math.sin(2 * theta)) / math.sqrt(fisher)
    return {"estimate": a, "confidence_interval": [max(0.0, a - half), min(1.0, a + half)], "confidence": 1 - alpha, "powers": powers, "theta": theta}


def faster_ae(r: _Rounds, delta: float, maxiter: int, shots: tuple[int, int]) -> dict[str, Any]:
    """Faster amplitude estimation (Nakaji 2020) on the problem rescaled by 1/4, so theta <= pi/6.

    With c_k = 1 - 2 P(good after Q^k A) = cos(2 (2k + 1) theta) and k = 2^(j-1), the first stage inverts c_k
    directly while 2 (2k + 1) theta is known to stay inside [0, pi], narrowing theta each time (Chernoff
    intervals, failure probability delta split over the rounds). Once the angle could leave that range, the
    second stage also measures at k + k0 (k0 from the switch) to learn the sign of sin(2 (2k + 1) theta): that picks
    the half-circle, and the cosine interval is inverted on it. (Here the sine only decides the half-circle, and only
    when it is 3 standard errors from 0; otherwise the interval keeps both branches that agree with the previous
    one. The interval itself comes from the cosine's Chernoff bound: a simplification of the paper's second stage.) The returned interval is the last one for theta,
    mapped back to the unscaled amplitude (a = 4 sin^2(theta)).
    """
    t_lo, t_hi = 0.0, math.asin(0.5)
    j0 = None
    for j in range(1, maxiter + 1):
        k = 2 ** (j - 1)
        factor = 2 * (2 * k + 1)
        if j0 is None:
            good, total = r.run(k, shots[0])
            c_lo, c_hi = _cos_interval(good, total, maxiter, delta)
            t_lo, t_hi = max(t_lo, math.acos(c_hi) / factor), min(t_hi, math.acos(c_lo) / factor)
            if 2 ** (j + 1) * t_hi >= 3 * math.pi / 8 and j < maxiter:
                # Nakaji's switch: the next angle could pass pi. Then B = 2^(j+1) theta lies in about [3 pi/8, 3 pi/4],
                # so sin B is far from 0 in the second stage's identity below.
                j0 = j
        else:
            k0 = 2 ** (j0 - 1)
            good, total = r.run(k, shots[1])
            c_lo, c_hi = _cos_interval(good, total, maxiter, delta)
            good2, total2 = r.run(k + k0, shots[1])
            c2 = 1 - 2 * good2 / total2
            # cos(A + B) = cos A cos B - sin A sin B with A = factor theta, B = 4 k0 theta (known roughly)
            b = 4 * k0 * (t_lo + t_hi) / 2
            c = 1 - 2 * good / total
            s = (c * math.cos(b) - c2) / math.sin(b)
            # standard error of s from the two binomial estimates (b treated as exact)
            s_err = math.sqrt((1 - c * c) / total * math.cos(b) ** 2 + (1 - c2 * c2) / total2 + 1e-12) / abs(math.sin(b))
            # A = factor theta lies in factor * [t_lo, t_hi]. Each half-circle branch of the cosine interval, shifted by
            # whole turns, is intersected with it; the sine picks a branch only when it is 3 standard errors from 0
            # (A near 0 or pi otherwise), else the interval keeps the hull of both branches.
            c_branch = (math.acos(c_hi), math.acos(c_lo))
            branches = {1: [c_branch], -1: [(2 * math.pi - c_branch[1], 2 * math.pi - c_branch[0])]}
            pieces: dict[int, list[tuple[float, float]]] = {1: [], -1: []}
            lo_a, hi_a = factor * t_lo, factor * t_hi
            for sign, (b_lo, b_hi) in ((sg, br) for sg, brs in branches.items() for br in brs):
                for m in range(math.floor(lo_a / (2 * math.pi)) - 1, math.floor(hi_a / (2 * math.pi)) + 2):
                    x, y = max(lo_a, b_lo + 2 * math.pi * m), min(hi_a, b_hi + 2 * math.pi * m)
                    if x <= y:
                        pieces[sign].append((x, y))
            chosen = pieces[1] + pieces[-1]
            if abs(s) >= 3 * s_err and pieces[1 if s > 0 else -1]:
                chosen = pieces[1 if s > 0 else -1]
            if chosen:
                t_lo, t_hi = min(p[0] for p in chosen) / factor, max(p[1] for p in chosen) / factor
    a_lo, a_hi = 4 * math.sin(t_lo) ** 2, min(1.0, 4 * math.sin(t_hi) ** 2)
    return {"estimate": (a_lo + a_hi) / 2, "confidence_interval": [a_lo, a_hi], "confidence": 1 - delta, "switched_at": j0}


def _cos_interval(good: int, total: int, rounds: int, delta: float) -> tuple[float, float]:
    p_lo, p_hi = chernoff_interval(good / total, total, rounds, delta)
    return 1 - 2 * p_hi, 1 - 2 * p_lo


def rescaled(a_op: Fragment, objective: list[int]) -> tuple[Fragment, list[int]]:
    """A' on n + 1 qubits with P'(good) = P(good) / 4: an extra qubit in RY(2 asin(1/2)) joins the objective."""
    n = a_op.num_qubits
    f = Fragment(n + 1)
    f.subs["A"] = a_op
    f.call("A", list(range(n)))
    f.g("ry", n, params=[2 * math.asin(0.5)])
    return f, [*objective, n]


class AmplitudeEstimationQPEFree(NodeImpl):
    """Amplitude estimation without phase estimation: iterative, maximum-likelihood or faster."""

    METHODS = ("iterative", "max_likelihood", "faster")

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        method = params.get("method", "iterative")
        return [] if method in self.METHODS else [f"method must be one of {list(self.METHODS)} (got {method!r})"]

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        p = ctx.params
        method = str(p.get("method", "iterative"))
        a_op = ctx.operands.get("state_prep") or default_state_prep(float(p.get("probability", 0.3)))
        n = a_op.num_qubits
        objective = _objective(p, n)
        if method == "faster":
            a_op, objective = rescaled(a_op, objective)
            n += 1
        r = _Rounds(ctx, a_op, objective_oracle(n, objective), objective)
        shots = int(p.get("shots", 200))
        alpha = float(p.get("alpha", 0.05))
        if method == "iterative":
            out = iterative_ae(r, float(p.get("epsilon", 0.01)), alpha, shots, str(p.get("confint", "beta")))
        elif method == "max_likelihood":
            out = max_likelihood_ae(r, int(p.get("evaluations", 5)), shots, alpha)
        else:
            out = faster_ae(r, alpha, int(p.get("maxiter", 6)), (shots, shots))
        out.update(method=method, oracle_calls=r.oracle_calls, circuits=r.circuits, rounds=r.log)
        lo, hi = out["confidence_interval"]
        ctx.log(f"{method}: a = {out['estimate']:.5f} in [{lo:.5f}, {hi:.5f}] after {r.circuits} circuits and {r.oracle_calls} oracle calls")
        return {"estimate": out}
