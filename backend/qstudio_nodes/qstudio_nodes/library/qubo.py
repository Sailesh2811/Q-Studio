"""Heater placement (Phase 2.0 M7, PROBLEMS.md P4): sweep results → QUBO, classical solvers, true ranks.

* ``qubo_builder`` fits the pairwise model of PROBLEMS.md P4 from a sweep of the empty set, the singles and
  the pairs (``J₀``, ``a_i = J({i}) − J₀``, ``b_ij = J({i,j}) − J({i}) − J({j}) + J₀``, derived there), adds the
  cardinality penalty ``A (Σ x − k)²`` with ``A = 1 + Σ|a_i| + Σ|b_ij|`` (PLAN.md §10, chosen), checks all 2ⁿ
  bitstrings, and maps the result to Ising form with ``x_i = (1 − Z_i)/2`` (Z_i = +1 on |0⟩).
* ``qubo_classical`` minimises the same penalised QUBO by brute force (every bitstring) and by seeded
  simulated annealing (single-bit flips, geometric temperature schedule; the schedule is chosen and reported).
* ``placement_rank`` ranks every placement of the exhaustive sweep by its simulated J and reports each candidate's
  true rank, the pairwise model's error against the simulations (max, RMS, Kendall τ, Spearman ρ) and the
  measured runtimes, with the fixed statement that brute force is cheaper and exact at this size.

Bit order: a bitstring's character ``n − 1 − i`` is site i (Qiskit's order, as in the QAOA nodes).
"""

from __future__ import annotations

import itertools
import math
import time
from typing import Any, Final

import numpy as np

from ..base import ClassicalContext, NodeImpl

#: The fixed statement every report carries (PROBLEMS.md P4).
STATEMENT: Final = (
    "At this size, exhaustive search is cheaper and exact: brute force over the QUBO checks every bitstring in "
    "milliseconds, and simulating every placement gives the true optimum. QAOA here is a measured, coupled "
    "pipeline, not a quantum advantage."
)
#: Widest QUBO the brute-force paths enumerate (2ⁿ bitstrings).
BRUTE_MAX: Final = 20


# -- reading sweep records ------------------------------------------------------------------------------


def _sites(values: dict[str, Any], axis: str | None) -> tuple[int, ...]:
    if axis is None:
        lists = [v for v in values.values() if isinstance(v, list)]
        if len(lists) != 1:
            raise ValueError("cannot tell which swept parameter holds the sites; set the 'axis' parameter (e.g. case.active_sites)")
        raw = lists[0]
    else:
        if axis not in values:
            raise ValueError(f"the sweep has no axis {axis!r} (its axes: {', '.join(values)})")
        raw = values[axis]
    if not isinstance(raw, list) or any(isinstance(s, bool) or not isinstance(s, int | float) or s != int(s) for s in raw):
        raise ValueError(f"the sites of a point must be a list of integers, got {raw!r}")
    return tuple(sorted(int(s) for s in raw))


def metric_value(value: Any, metric: str) -> float:
    """The metric of one point: a field_metrics record (``metrics[metric].value``) or a plain number."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, dict):
        m = (value.get("metrics") or {}).get(metric)
        if isinstance(m, dict) and isinstance(m.get("value"), int | float):
            return float(m["value"])
        if isinstance(value.get(metric), int | float):
            return float(value[metric])
    raise ValueError(f"a sweep point has no metric {metric!r}")


def placements(record: Any, metric: str, axis: str | None = None) -> dict[tuple[int, ...], dict[str, Any]]:
    """{sites: {"J", "cached", "elapsed_ms", "converged"}} from a sweep record (``qstudio.sweep/v1``) or a list of
    ``{active_sites, J}`` rows."""
    out: dict[tuple[int, ...], dict[str, Any]] = {}
    if isinstance(record, dict) and record.get("kind") == "qstudio.sweep/v1":
        for pt in record.get("points") or []:
            sites = _sites(pt.get("values") or {}, axis)
            value = pt.get("value")
            out[sites] = {
                "J": metric_value(value, metric),
                "cached": bool(pt.get("cached")),
                "elapsed_ms": pt.get("elapsed_ms"),
                "converged": value.get("converged") if isinstance(value, dict) else None,
            }
        return out
    if isinstance(record, list):
        for row in record:
            if not isinstance(row, dict) or "active_sites" not in row:
                raise ValueError("each row needs active_sites and the metric")
            out[_sites({"s": row["active_sites"]}, "s")] = {"J": metric_value(row, metric), "cached": False, "elapsed_ms": row.get("elapsed_ms"), "converged": row.get("converged")}
        return out
    raise ValueError("expected a sweep record (qstudio.sweep/v1, e.g. field_metrics with a sweep) or a list of {active_sites, J}")


# -- the QUBO -----------------------------------------------------------------------------------------


def bits_of(index: int, n: int) -> np.ndarray:
    return np.array([(index >> i) & 1 for i in range(n)], dtype=np.int8)


def all_bits(n: int) -> np.ndarray:
    """Every bitstring as rows of x (column i = site i), index b = Σ x_i 2^i."""
    idx = np.arange(2**n, dtype=np.int64)
    return ((idx[:, None] >> np.arange(n)) & 1).astype(np.float64)


def qubo_energy(x: np.ndarray, linear: np.ndarray, quadratic: np.ndarray, offset: float) -> np.ndarray:
    """``offset + Σ L_i x_i + Σ_{i<j} Q_ij x_i x_j`` for rows of x (Q upper triangular)."""
    x = np.atleast_2d(x)
    return offset + x @ linear + np.einsum("bi,ij,bj->b", x, quadratic, x)


def to_ising(linear: np.ndarray, quadratic: np.ndarray, offset: float) -> dict[str, Any]:
    """``x_i = (1 − Z_i)/2`` (derived): ``h_i = −L_i/2 − Σ_{j≠i} Q_ij/4``, ``J_ij = Q_ij/4``,
    ``const = offset + Σ L_i/2 + Σ_{i<j} Q_ij/4``. Energy ``const + Σ h_i Z_i + Σ_{i<j} J_ij Z_i Z_j``."""
    n = len(linear)
    q = np.triu(quadratic, 1)
    sym = q + q.T
    h = -linear / 2 - sym.sum(axis=1) / 4
    jj = q / 4
    const = float(offset + linear.sum() / 2 + q.sum() / 4)
    return {"h": h.tolist(), "J": [[i, j, float(jj[i, j])] for i in range(n) for j in range(i + 1, n) if jj[i, j] != 0.0], "const": const}


def ising_energy(z: np.ndarray, ising: dict[str, Any]) -> np.ndarray:
    z = np.atleast_2d(z)
    e = ising["const"] + z @ np.asarray(ising["h"])
    for i, j, c in ising["J"]:
        e = e + c * z[:, int(i)] * z[:, int(j)]
    return e


def build_qubo(points: dict[tuple[int, ...], dict[str, Any]], n: int, k: int, penalty: float | None = None) -> dict[str, Any]:
    """PROBLEMS.md P4's pairwise model, its penalised QUBO and Ising forms, and the 2ⁿ penalty check."""
    if n > BRUTE_MAX:
        raise ValueError(f"n = {n}: the penalty check enumerates 2ⁿ bitstrings; at most {BRUTE_MAX}")
    if not 1 <= k < n:
        raise ValueError(f"k must be 1…{n - 1}")
    need = [(), *((i,) for i in range(n)), *itertools.combinations(range(n), 2)]
    missing = [s for s in need if s not in points]
    if missing:
        raise ValueError(f"the sweep lacks {len(missing)} of the {len(need)} placements the model needs (the empty set, every single and every pair), e.g. {list(missing[0])}")
    for s in points:
        if any(not 0 <= i < n for i in s):
            raise ValueError(f"placement {list(s)} names a site outside 0…{n - 1}")
    j0 = points[()]["J"]
    a = np.array([points[(i,)]["J"] - j0 for i in range(n)])
    b = np.zeros((n, n))
    for i, j in itertools.combinations(range(n), 2):
        b[i, j] = points[(i, j)]["J"] - points[(i,)]["J"] - points[(j,)]["J"] + j0
    big_a = float(penalty) if penalty is not None else float(1.0 + np.abs(a).sum() + np.abs(b).sum())
    # A (Σx − k)² = A k² + A(1 − 2k) Σ x_i + 2A Σ_{i<j} x_i x_j   (x_i² = x_i; PROBLEMS.md P4)
    linear = a + big_a * (1 - 2 * k)
    quadratic = b + np.triu(np.full((n, n), 2.0 * big_a), 1)
    offset = j0 + big_a * k * k
    x = all_bits(n)
    energies = qubo_energy(x, linear, quadratic, offset)
    weight = x.sum(axis=1)
    best = int(np.argmin(energies))
    feasible_best = int(np.flatnonzero(weight == k)[np.argmin(energies[weight == k])])
    ising = to_ising(linear, quadratic, offset)
    obj_ising = to_ising(a, b, j0)
    z = 1 - 2 * x
    ising_err = float(np.max(np.abs(ising_energy(z, ising) - energies)))
    # The model reproduces its own inputs exactly (by construction); recorded as a check.
    fit = max(abs(float(qubo_energy(np.array([[1.0 if i in s else 0.0 for i in range(n)]]), a, b, j0)[0]) - points[s]["J"]) for s in need)
    model_ms = [p.get("elapsed_ms") for s, p in points.items() if len(s) <= 2]
    return {
        "kind": "qstudio.qubo/v1",
        "n": n,
        "k": k,
        "objective": {"linear": a.tolist(), "quadratic": b.tolist(), "offset": j0, "ising": obj_ising},
        "linear": linear.tolist(),
        "quadratic": quadratic.tolist(),
        "offset": offset,
        "penalty_A": big_a,
        "penalty_rule": "given" if penalty is not None else "A = 1 + Σ|a_i| + Σ|b_ij| (PLAN.md §10)",
        "ising": ising,
        "checks": {
            "penalty": {"bitstrings": int(2**n), "minimum_is_feasible": bool(weight[best] == k), "minimum": float(energies[best]), "minimum_sites": [i for i in range(n) if x[best, i]], "best_feasible_sites": [i for i in range(n) if x[feasible_best, i]]},
            "ising_max_abs_error": ising_err,
            "inputs_reproduced_max_abs_error": fit,
        },
        "model_inputs": {
            "points": len(need),
            "cached": sum(1 for s in need if points[s].get("cached")),
            "elapsed_ms": round(float(sum(m for m in model_ms if isinstance(m, int | float))), 2),
            "ignored": sorted([list(s) for s in points if len(s) > 2])[:5],
            "ignored_count": sum(1 for s in points if len(s) > 2),
        },
    }


def _matrices(qubo: dict[str, Any], objective: bool = False) -> tuple[np.ndarray, np.ndarray, float]:
    src = qubo["objective"] if objective else qubo
    return np.asarray(src["linear"], dtype=float), np.asarray(src["quadratic"], dtype=float), float(src["offset"])


def check_qubo(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("kind") != "qstudio.qubo/v1":
        raise ValueError("expected the qubo record of qubo_builder (qstudio.qubo/v1)")
    return value


def model_value(qubo: dict[str, Any], sites: tuple[int, ...] | list[int]) -> float:
    a, b, j0 = _matrices(qubo, objective=True)
    x = np.zeros(len(a))
    x[list(sites)] = 1.0
    return float(qubo_energy(x, a, b, j0)[0])


# -- classical solvers --------------------------------------------------------------------------------


def brute_force(qubo: dict[str, Any]) -> dict[str, Any]:
    n = int(qubo["n"])
    if n > BRUTE_MAX:
        raise ValueError(f"brute force enumerates 2ⁿ bitstrings; n = {n} is above {BRUTE_MAX}")
    lin, quad, off = _matrices(qubo)
    t = time.perf_counter()
    x = all_bits(n)
    e = qubo_energy(x, lin, quad, off)
    best = int(np.argmin(e))
    ms = (time.perf_counter() - t) * 1000
    sites = [i for i in range(n) if x[best, i]]
    return {"method": "brute_force", "sites": sites, "energy": float(e[best]), "model_J": model_value(qubo, sites), "feasible": len(sites) == int(qubo["k"]), "evaluations": int(2**n), "runtime_ms": round(ms, 3)}


def simulated_annealing(qubo: dict[str, Any], *, sweeps: int, restarts: int, seed: int, t_ratio: float) -> dict[str, Any]:
    """Seeded single-flip Metropolis annealing on the penalised QUBO (chosen schedule).

    Temperature falls geometrically from ``T₀`` = the largest single-flip energy change bound
    ``max_i (|L_i| + Σ_j |Q_ij|)`` to ``T₀ · t_ratio`` over ``sweeps`` sweeps of n flips; ``restarts``
    independent runs from random bitstrings; the best state seen is returned."""
    n = int(qubo["n"])
    lin, quad, off = _matrices(qubo)
    sym = np.triu(quad, 1) + np.triu(quad, 1).T
    t0 = float(np.max(np.abs(lin) + np.abs(sym).sum(axis=1)))
    rng = np.random.default_rng(seed)
    start = time.perf_counter()
    best_x: np.ndarray | None = None
    best_e = math.inf
    flips = 0
    temps = t0 * t_ratio ** (np.arange(sweeps) / max(1, sweeps - 1))
    for _ in range(restarts):
        x = rng.integers(0, 2, n).astype(np.float64)
        e = float(qubo_energy(x, lin, quad, off)[0])
        for temp in temps:
            for i in rng.permutation(n):
                # ΔE of flipping x_i: (1 − 2x_i)(L_i + Σ_j S_ij x_j)
                delta = (1 - 2 * x[i]) * (lin[i] + sym[i] @ x)
                flips += 1
                if delta <= 0 or rng.random() < math.exp(-delta / temp):
                    x[i] = 1 - x[i]
                    e += delta
                    if e < best_e - 1e-15:
                        best_e, best_x = e, x.copy()
        if e < best_e:
            best_e, best_x = e, x.copy()
    ms = (time.perf_counter() - start) * 1000
    assert best_x is not None
    sites = [i for i in range(n) if best_x[i]]
    return {
        "method": "simulated_annealing",
        "sites": sites,
        "energy": float(qubo_energy(best_x, lin, quad, off)[0]),
        "model_J": model_value(qubo, sites),
        "feasible": len(sites) == int(qubo["k"]),
        "evaluations": flips,
        "runtime_ms": round(ms, 3),
        "schedule": {"kind": "geometric", "T0": t0, "T_end": t0 * t_ratio, "sweeps": sweeps, "restarts": restarts, "seed": seed, "moves": "single-bit flips, Metropolis"},
    }


# -- ranking against the truth ------------------------------------------------------------------------


def _rank_stats(model: np.ndarray, truth: np.ndarray) -> dict[str, float]:
    from scipy.stats import kendalltau, spearmanr

    tau = kendalltau(model, truth)
    rho = spearmanr(model, truth)
    return {"kendall_tau": float(tau.statistic), "spearman_rho": float(rho.statistic)}


def rank_report(truth: dict[tuple[int, ...], dict[str, Any]], qubo: dict[str, Any] | None, candidates: dict[str, dict[str, Any]], k: int | None) -> dict[str, Any]:
    if k is None:
        sizes = {len(s) for s in truth}
        if len(sizes) != 1:
            raise ValueError(f"the truth sweep mixes placement sizes {sorted(sizes)}; set k")
        k = sizes.pop()
    rows = {s: p for s, p in truth.items() if len(s) == k}
    if not rows:
        raise ValueError(f"the truth sweep has no placement of {k} sites")
    order = sorted(rows, key=lambda s: (rows[s]["J"], s))
    js = np.array([rows[s]["J"] for s in order])
    # Rank 1 = the smallest J; equal values share the smallest rank.
    rank_of = {s: int(np.searchsorted(js, rows[s]["J"], side="left")) + 1 for s in order}
    n_sites = int(qubo["n"]) if qubo else max(max(s) for s in rows) + 1
    expected = math.comb(n_sites, k)
    out: dict[str, Any] = {
        "kind": "qstudio.placement-report/v1",
        "k": k,
        "placements": len(rows),
        "exhaustive": len(rows) == expected,
        "expected_placements": expected,
        "best": {"sites": list(order[0]), "J": rows[order[0]]["J"]},
        "worst": {"sites": list(order[-1]), "J": rows[order[-1]]["J"]},
        "top": [{"rank": rank_of[s], "sites": list(s), "J": rows[s]["J"]} for s in order[:10]],
        "truth_sweep": {
            "computed": sum(1 for p in rows.values() if not p.get("cached")),
            "cached": sum(1 for p in rows.values() if p.get("cached")),
            "elapsed_ms": round(float(sum(p["elapsed_ms"] for p in rows.values() if isinstance(p.get("elapsed_ms"), int | float))), 2),
            "converged": sum(1 for p in rows.values() if p.get("converged")),
        },
    }
    if qubo is not None:
        model = np.array([model_value(qubo, s) for s in order])
        err = model - js
        model_order = sorted(order, key=lambda s: (model_value(qubo, s), s))
        out["model_error"] = {
            "max_abs": float(np.max(np.abs(err))),
            "rms": float(np.sqrt(np.mean(err**2))),
            "max_rel": float(np.max(np.abs(err) / np.abs(js))),
            **_rank_stats(model, js),
            "model_best": {"sites": list(model_order[0]), "model_J": model_value(qubo, model_order[0]), "J": rows[model_order[0]]["J"], "true_rank": rank_of[model_order[0]]},
        }
        out["model_sweep"] = qubo.get("model_inputs")
    cands: dict[str, Any] = {}
    for name, c in candidates.items():
        sites = tuple(sorted(int(s) for s in c["sites"]))
        entry: dict[str, Any] = {"sites": list(sites), "feasible": len(sites) == k}
        if sites in rows:
            entry.update(J=rows[sites]["J"], true_rank=rank_of[sites], gap_to_best=rows[sites]["J"] - js[0])
        else:
            entry.update(J=None, true_rank=None, note=f"not a placement of {k} sites, so it has no rank")
        if qubo is not None and len(sites):
            entry["model_J"] = model_value(qubo, sites)
        for key in ("runtime_ms", "evaluations", "p", "shots", "iterations", "mixer", "init", "feasible_fraction", "seed"):
            if key in c:
                entry[key] = c[key]
        cands[name] = entry
    out["candidates"] = cands
    out["statement"] = STATEMENT
    return out


def _candidates(value: Any, label: str) -> dict[str, dict[str, Any]]:
    """Candidates from a qaoa_qubo result or a qubo_classical solutions record."""
    if value is None:
        return {}
    if isinstance(value, dict) and value.get("kind") == "qstudio.qubo-solutions/v1":
        return {f"{label}.{m}": v for m, v in value["solutions"].items()}
    if isinstance(value, dict) and value.get("kind") == "qstudio.qaoa-qubo/v1":
        out = {}
        for which in ("best_feasible", "most_frequent_feasible"):
            pick = value.get(which)
            if pick:
                out[f"{label}.{which}"] = {**pick, **{k: value[k] for k in ("p", "shots", "iterations", "mixer", "init", "feasible_fraction", "runtime_ms", "seed") if k in value}}
        return out
    raise ValueError(f"{label}: expected the result of qaoa_qubo or qubo_classical")


# -- nodes --------------------------------------------------------------------------------------------


class QuboBuilder(NodeImpl):
    """Sweep results (empty set, singles, pairs) → the pairwise model and its penalised QUBO (PROBLEMS.md P4)."""

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        record = ctx.inputs.get("points")
        if record is None:
            raise ValueError("qubo_builder needs the sweep of the empty set, the singles and the pairs on its 'points' input (field_metrics with a sweep)")
        p = ctx.params
        pts = placements(record, str(p.get("metric", "J")), p.get("axis"))
        penalty = p.get("penalty")
        return {"qubo": build_qubo(pts, int(p.get("n", 12)), int(p.get("k", 3)), None if penalty in (None, "auto") else float(penalty))}


class QuboClassical(NodeImpl):
    """Brute force and simulated annealing on the penalised QUBO."""

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        qubo = check_qubo(ctx.inputs.get("qubo"))
        p = ctx.params
        methods = p.get("methods", ["brute_force", "simulated_annealing"])
        sols: dict[str, Any] = {}
        if "brute_force" in methods:
            sols["brute_force"] = brute_force(qubo)
        if "simulated_annealing" in methods:
            sols["simulated_annealing"] = simulated_annealing(qubo, sweeps=int(p.get("sa_sweeps", 200)), restarts=int(p.get("sa_restarts", 10)), seed=int(p.get("seed", 7)), t_ratio=float(p.get("sa_t_ratio", 1e-4)))
        return {"solutions": {"kind": "qstudio.qubo-solutions/v1", "n": qubo["n"], "k": qubo["k"], "solutions": sols}}


class PlacementRank(NodeImpl):
    """True ranks of candidate placements among every simulated placement, and the model's error."""

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        truth_rec = ctx.inputs.get("truth")
        if truth_rec is None:
            raise ValueError("placement_rank needs the exhaustive sweep (every placement of k sites) on its 'truth' input")
        p = ctx.params
        truth = placements(truth_rec, str(p.get("metric", "J")), p.get("axis"))
        qubo = ctx.inputs.get("qubo")
        if qubo is not None:
            check_qubo(qubo)
        cands = {**_candidates(ctx.inputs.get("quantum"), "qaoa"), **_candidates(ctx.inputs.get("classical"), "classical")}
        k = p.get("k", qubo["k"] if qubo else None)
        report = rank_report(truth, qubo, cands, None if k is None else int(k))
        return {"report": report, **picks(report)}


#: The picks ``placement_rank`` hands on (port, candidate, label), each for a ``field_metrics`` that simulates it.
PICKS: Final = (("best", None, "exhaustive best"), ("qaoa_pick", "qaoa.most_frequent_feasible", "QAOA pick (most frequent feasible sample)"), ("brute_force_pick", "classical.brute_force", "brute-force pick on the QUBO"))

_PICK_HINT: Final = {"qaoa_pick": "connect qaoa_qubo to the quantum input (or QAOA sampled no feasible placement)", "brute_force_pick": "connect qubo_classical (with brute_force) to the classical input"}


def picks(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The exhaustive best and each method's pick as ``qstudio.placement-pick/v1`` records: connect one to a
    heater-placement ``field_metrics``' ``placement`` input to simulate (and watch) that placement. A method that
    was not connected or found no feasible placement gives ``sites: null`` and the reason."""
    out: dict[str, dict[str, Any]] = {}
    for port, cand, label in PICKS:
        rec: dict[str, Any] = {"kind": "qstudio.placement-pick/v1", "pick": port, "label": label}
        if cand is None:
            rec.update(sites=report["best"]["sites"], J=report["best"]["J"], true_rank=1)
        elif cand in report["candidates"]:
            c = report["candidates"][cand]
            rec.update(sites=c["sites"], J=c.get("J"), true_rank=c.get("true_rank"))
        else:
            rec.update(sites=None, J=None, true_rank=None, reason=f"no {cand} candidate: {_PICK_HINT[port]}")
        out[port] = rec
    return out
