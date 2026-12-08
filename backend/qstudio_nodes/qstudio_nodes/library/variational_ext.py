"""Phase 2.2 Part C, Tier 1: variational quantum deflation (excited states) and QAOA with custom cost and mixer.

* ``VQD`` (Higgott, Wang, Brierley 2019): the k lowest energies, each found by minimising
  <H> + sum_j beta_j |<psi(theta)|psi_j>|^2 over the states psi_j already found. The overlaps are computed by
  compute-uncompute: the probability of |0...0> after U(theta) then U(theta_j)^dagger, read as the expectation of the
  projector, 2^-n sum over every Z-string (exact on statevector backends, estimated from shots otherwise).
* ``QAOAProblem``: QAOA on a diagonal cost Hamiltonian from a problem builder (MaxCut, Max-k-SAT, TSP, QUBO) or
  given as Z-strings, with the X mixer, the ring XY mixer or any custom mixer given as Pauli terms. Every builder's
  cost is checked against its classical objective on every bitstring.

Bit order is Qiskit's: in a Pauli label or a bitstring, character i is qubit n - 1 - i.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np

from ..base import HybridContext, NodeImpl
from ..fragment import Fragment, sym
from .hybrid import _loop, _opt_kwargs, compose, energy, start_point
from .qml import _inverse, _renamed
from .variational import optimize, parse_hamiltonian, real_amplitudes, require_symbol

# -- VQD ----------------------------------------------------------------------------------------------------


def zero_projector_terms(n: int) -> list[tuple[float, str]]:
    """|0...0><0...0| = prod_q (I + Z_q)/2 = 2^-n sum over all Z-strings."""
    return [(2.0**-n, "".join("Z" if b else "I" for b in bits)) for bits in itertools.product((0, 1), repeat=n)]


def overlap_circuit(ansatz: Fragment) -> Fragment:
    """U(theta) then U(phi)^dagger: P(0...0) = |<psi(phi)|psi(theta)>|^2."""
    n = ansatz.num_qubits
    return compose(n, [("ansatz", ansatz), ("ansatz_dagger", _inverse(_renamed(ansatz, "theta", "phi")))])


class VQD(NodeImpl):
    """The k lowest eigenvalues of a Pauli Hamiltonian, one variational optimisation per state."""

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        p = ctx.params
        n = int(p["n"])
        k = int(p.get("k", 2))
        ansatz = ctx.operands.get("ansatz") or real_amplitudes(n, int(p.get("reps", 2)))
        size = require_symbol(ansatz, "theta", "ansatz")
        terms = parse_hamiltonian(p["hamiltonian"], n)
        frag = compose(n, [("ansatz", ansatz)])
        ov = overlap_circuit(ansatz)
        proj = zero_projector_terms(n)
        betas = [float(b) for b in p.get("betas") or []]
        if not betas:
            # Higgott et al.: beta must exceed the gap to the state sought; 2 sum |c| bounds every gap of H.
            betas = [2.0 * sum(abs(c) for c, label in terms if set(label) != {"I"}) + 1.0] * (k - 1)
        if len(betas) < k - 1:
            raise ValueError(f"betas needs {k - 1} values (one per state already found), got {len(betas)}")
        found: list[list[float]] = []
        energies: list[float] = []
        overlaps: list[list[float]] = []
        histories: list[list[float]] = []
        evaluations = 0
        restarts = int(p.get("restarts", 2))
        for state in range(k):

            def cost(theta: np.ndarray, state: int = state) -> float:
                e = energy(ctx, frag, theta, terms)
                t = [float(v) for v in theta]
                for j, phi in enumerate(found):
                    vals = ctx.evaluate(ov, {"theta": t, "phi": phi}, [lbl for _, lbl in proj])
                    e += betas[j] * sum(c * v for (c, _), v in zip(proj, vals, strict=True))
                return e

            best = None
            for attempt in range(restarts):
                seed = None if ctx.seed is None else ctx.seed + 101 * state + attempt
                x0 = start_point(ctx, size) if attempt == 0 and state == 0 else np.random.default_rng(seed).uniform(-math.pi, math.pi, size)
                res = optimize(cost, x0, **{**_opt_kwargs(ctx), "seed": seed})
                evaluations += res.evaluations
                if best is None or res.value < best.value:
                    best = res
            assert best is not None
            theta = [float(v) for v in best.x]
            e_state = energy(ctx, frag, np.array(theta), terms)
            ovs = []
            for phi in found:
                vals = ctx.evaluate(ov, {"theta": theta, "phi": phi}, [lbl for _, lbl in proj])
                ovs.append(float(sum(c * v for (c, _), v in zip(proj, vals, strict=True))))
            found.append(theta)
            energies.append(e_state)
            overlaps.append(ovs)
            histories.append(best.history)
            ctx.log(f"state {state}: energy {e_state:.6f}" + (f", overlaps with earlier states {[round(o, 6) for o in ovs]}" if ovs else ""))
        return {
            "energies": {"values": energies, "betas": betas, "overlaps": overlaps, "evaluations": evaluations, "histories": histories},
            "params": {"values": found},
        }


# -- QAOA with custom cost and mixer ------------------------------------------------------------------------


def z_label(n: int, qubits: list[int]) -> str:
    label = ["I"] * n
    for q in qubits:
        label[n - 1 - q] = "Z"
    return "".join(label)


def qubo_to_z(q: np.ndarray, offset: float = 0.0) -> dict[tuple[int, ...], float]:
    """x^T Q x + offset with x_i = (1 - Z_i)/2, as {sorted qubit tuple: coefficient} (the empty tuple is the constant)."""
    n = q.shape[0]
    out: dict[tuple[int, ...], float] = {(): float(offset)}

    def add(key: tuple[int, ...], c: float) -> None:
        out[key] = out.get(key, 0.0) + c

    for i in range(n):
        for j in range(n):
            c = float(q[i, j])
            if not c:
                continue
            if i == j:  # x_i^2 = x_i = (1 - Z_i)/2
                add((), c / 2)
                add((i,), -c / 2)
            else:  # x_i x_j = (1 - Z_i - Z_j + Z_i Z_j)/4
                add((), c / 4)
                add((i,), -c / 4)
                add((j,), -c / 4)
                add(tuple(sorted((i, j))), c / 4)
    return {k: v for k, v in out.items() if abs(v) > 1e-15}


def maxcut_cost(n: int, edges: list[list[float]]) -> tuple[dict[tuple[int, ...], float], Any]:
    """Minimise -cut: sum_w w (Z_i Z_j - 1)/2."""
    z: dict[tuple[int, ...], float] = {}
    for e in edges:
        i, j, w = int(e[0]), int(e[1]), float(e[2]) if len(e) > 2 else 1.0
        z[tuple(sorted((i, j)))] = z.get(tuple(sorted((i, j))), 0.0) + w / 2
        z[()] = z.get((), 0.0) - w / 2

    def objective(bits: list[int]) -> float:
        return -sum((float(e[2]) if len(e) > 2 else 1.0) for e in edges if bits[int(e[0])] != bits[int(e[1])])

    return z, objective


def maxsat_cost(n: int, clauses: list[list[int]]) -> tuple[dict[tuple[int, ...], float], Any]:
    """Minimise the number of unsatisfied clauses. Literal +v (v >= 1) is true when x_(v-1) = 1, -v when it is 0; a
    clause is unsatisfied when every literal is false, the projector prod_l (1 + s_l Z_v)/2 (s = +1 for +v, -1 for -v),
    expanded into Z-strings."""
    z: dict[tuple[int, ...], float] = {}
    for clause in clauses:
        lits = [(abs(int(v)) - 1, 1 if int(v) > 0 else -1) for v in clause]
        if any(not 0 <= q < n for q, _ in lits) or len({q for q, _ in lits}) != len(lits):
            raise ValueError(f"clause {clause}: literals must name distinct variables 1..{n}")
        for subset in itertools.product((0, 1), repeat=len(lits)):
            key = tuple(sorted(q for (q, _), b in zip(lits, subset, strict=True) if b))
            sign = math.prod(s for (_, s), b in zip(lits, subset, strict=True) if b)
            z[key] = z.get(key, 0.0) + sign / 2 ** len(lits)

    def objective(bits: list[int]) -> float:
        return float(sum(1 for c in clauses if not any((bits[abs(v) - 1] == 1) == (v > 0) for v in c)))

    return z, objective


def tsp_cost(dist: list[list[float]], penalty: float | None = None) -> tuple[dict[tuple[int, ...], float], Any, int]:
    """TSP with city 0 fixed first: x_(i,t) (city i = 1..m-1 at step t = 1..m-1) on qubit (i - 1)(m - 1) + (t - 1).
    Cost: the tour length (legs between consecutive steps, and from and back to city 0) plus penalty times the one-hot
    violations (each city once, each step once). Default penalty: the sum of all distances, larger than any tour."""
    d = np.array(dist, dtype=float)
    m = d.shape[0]
    k = m - 1
    nq = k * k
    a = float(penalty) if penalty is not None else float(d.sum())
    q = np.zeros((nq, nq))
    offset = 0.0

    def v(i: int, t: int) -> int:
        return (i - 1) * k + (t - 1)

    for t in range(1, m - 1):  # leg from step t to t + 1
        for i in range(1, m):
            for j in range(1, m):
                if i != j:
                    q[v(i, t), v(j, t + 1)] += d[i, j]
    for i in range(1, m):
        q[v(i, 1), v(i, 1)] += d[0, i]  # from city 0 to the first step
        q[v(i, k), v(i, k)] += d[i, 0]  # back to city 0
    # (1 - sum_t x_it)^2 for each city and (1 - sum_i x_it)^2 for each step
    groups = [[v(i, t) for t in range(1, m)] for i in range(1, m)] + [[v(i, t) for i in range(1, m)] for t in range(1, m)]
    for g in groups:
        offset += a
        for x in g:
            q[x, x] -= a
        for x, y in itertools.combinations(g, 2):
            q[x, y] += 2 * a

    def objective(bits: list[int]) -> float:
        x = np.array(bits, dtype=float)
        return float(x @ q @ x + offset)

    return qubo_to_z(q, offset), objective, nq


def tour_of(bits: list[int], m: int) -> list[int] | None:
    """The tour a TSP bitstring encodes (city 0 first), or None when it is not a permutation."""
    k = m - 1
    tour = [0]
    for t in range(1, m):
        cities = [i for i in range(1, m) if bits[(i - 1) * k + (t - 1)]]
        if len(cities) != 1:
            return None
        tour.append(cities[0])
    return tour if len(set(tour)) == m else None


def build_cost(p: dict[str, Any]) -> tuple[int, dict[tuple[int, ...], float], Any]:
    """(qubits, Z-polynomial, classical objective of a bit list) for the chosen problem."""
    problem = p.get("problem", "maxcut")
    if problem == "maxcut":
        n = int(p["n"])
        z, obj = maxcut_cost(n, [list(e) for e in p.get("edges") or []])
        return n, z, obj
    if problem == "maxsat":
        n = int(p["n"])
        z, obj = maxsat_cost(n, [list(c) for c in p.get("clauses") or []])
        return n, z, obj
    if problem == "tsp":
        z, obj, nq = tsp_cost(p["distances"], p.get("penalty"))
        return nq, z, obj
    if problem == "qubo":
        q = np.array(p["qubo"], dtype=float)
        if q.ndim != 2 or q.shape[0] != q.shape[1]:
            raise ValueError("qubo must be a square matrix")
        off = float(p.get("offset", 0.0))

        def obj(bits: list[int]) -> float:
            x = np.array(bits, dtype=float)
            return float(x @ q @ x + off)

        return q.shape[0], qubo_to_z(q, off), obj
    if problem == "custom":
        n = int(p["n"])
        z: dict[tuple[int, ...], float] = {}
        for c, label in parse_hamiltonian(p["cost"], n):
            if set(label) - {"I", "Z"}:
                raise ValueError(f"a custom QAOA cost must be diagonal (I and Z only); got {label}")
            key = tuple(sorted(q for q in range(n) if label[n - 1 - q] == "Z"))
            z[key] = z.get(key, 0.0) + c

        def obj(bits: list[int]) -> float:
            return float(sum(c * (-1) ** sum(bits[q] for q in key) for key, c in z.items()))

        return n, z, obj
    raise ValueError(f"unknown problem {problem!r}; use maxcut, maxsat, tsp, qubo or custom")


def _rotation(f: Fragment, n: int, label: str, param: dict[str, Any]) -> None:
    """exp(-i param/2 P) for a Pauli string P (symbolic param)."""
    qs = [q for q in range(n) if label[n - 1 - q] != "I"]
    if not qs:
        return
    for q in qs:
        c = label[n - 1 - q]
        if c == "X":
            f.g("h", q)
        elif c == "Y":
            f.g("sdg", q).g("h", q)
    for a, b in zip(qs, qs[1:], strict=False):
        f.g("cx", a, b)
    f.g("rz", qs[-1], params=[param])
    for a, b in reversed(list(zip(qs, qs[1:], strict=False))):
        f.g("cx", a, b)
    for q in qs:
        c = label[n - 1 - q]
        if c == "X":
            f.g("h", q)
        elif c == "Y":
            f.g("h", q).g("s", q)


def qaoa_circuit(n: int, z: dict[tuple[int, ...], float], p: int, mixer: str, mixer_terms: list[tuple[float, str]], init: str, scale: float) -> Fragment:
    """thetas = [gamma_1..gamma_p, beta_1..beta_p]. Cost layer: exp(-i gamma c Z_S) for each term; mixer layer:
    exp(-i beta c P) for each mixer term, in the order given (exact when they commute, a product formula otherwise)."""
    f = Fragment(n)
    if init == "plus":
        for q in range(n):
            f.g("h", q)
    elif init == "zero":
        pass
    elif set(init) <= {"0", "1"} and len(init) == n:
        for q in range(n):
            if init[n - 1 - q] == "1":
                f.g("x", q)
    else:
        raise ValueError("initial_state must be plus, zero or an n-bit string")
    for layer in range(p):
        for key, c in sorted(z.items()):
            if key and c:
                _rotation(f, n, z_label(n, list(key)), sym("theta", layer, mul=2.0 * c / scale))
        for c, label in mixer_terms:
            _rotation(f, n, label, sym("theta", p + layer, mul=2.0 * c))
    f.symbols["theta"] = 2 * p
    return f


def mixer_terms_for(n: int, mixer: str, custom: list[Any] | None) -> list[tuple[float, str]]:
    if mixer == "x":
        return [(1.0, "".join("X" if i == n - 1 - q else "I" for i in range(n))) for q in range(n)]
    if mixer == "xy":
        pairs = [(q, (q + 1) % n) for q in range(n)] if n > 2 else [(0, 1)]
        out = []
        for i, j in pairs:
            for pp in ("X", "Y"):
                label = ["I"] * n
                label[n - 1 - i] = label[n - 1 - j] = pp
                out.append((0.5, "".join(label)))
        return out
    if mixer == "custom":
        if not custom:
            raise ValueError("mixer custom needs mixer_terms: [coefficient, Pauli label] pairs")
        return parse_hamiltonian(custom, n)
    raise ValueError(f"unknown mixer {mixer!r}; use x, xy or custom")


class QAOAProblem(NodeImpl):
    """QAOA on a built (or given) diagonal cost, with the X, XY or a custom mixer; samples the optimised circuit."""

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        prm = ctx.params
        n, z, objective = build_cost(prm)
        p = int(prm.get("p", 2))
        mixer = str(prm.get("mixer", "x"))
        terms_m = mixer_terms_for(n, mixer, prm.get("mixer_terms"))
        init = str(prm.get("initial_state", "plus"))
        scale = max([abs(c) for key, c in z.items() if key] + [1e-300])
        frag = qaoa_circuit(n, z, p, mixer, terms_m, init, scale)
        cost_terms = [(c, z_label(n, list(key))) for key, c in sorted(z.items())]
        res = optimize(lambda t: energy(ctx, frag, t, cost_terms), start_point(ctx, 2 * p), **_opt_kwargs(ctx))
        shots = int(prm.get("shots", 2048))
        measured = Fragment(n, ops=list(frag.ops), symbols=dict(frag.symbols)).measure(list(range(n)), "c")
        counts = ctx.sample(measured, {"theta": res.x}, shots)

        def bits_of(s: str) -> list[int]:
            return [int(s[n - 1 - q]) for q in range(n)]

        best = min(counts, key=lambda s: (objective(bits_of(s)), -counts[s], s))
        total = sum(counts.values())
        out: dict[str, Any] = {
            "problem": prm.get("problem", "maxcut"),
            "n": n,
            "p": p,
            "mixer": mixer,
            "energy": res.value,
            "sampled_mean": sum(objective(bits_of(s)) * c for s, c in counts.items()) / total,
            "best_sampled": {"bits": best, "cost": objective(bits_of(best)), "count": counts[best]},
            "angle_scale": scale,
        }
        if prm.get("problem") == "tsp":
            m = len(prm["distances"])
            out["best_sampled"]["tour"] = tour_of(bits_of(best), m)
            out["feasible_fraction"] = sum(c for s, c in counts.items() if tour_of(bits_of(s), m)) / total
        ctx.log(f"done: <cost> {res.value:.5g} after {res.evaluations} evaluations; best sampled cost {out['best_sampled']['cost']:.5g}")
        return {
            "result": out,
            "counts": counts,
            "params": {"values": res.x, "history": res.history},
            "energy": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)},
        }
