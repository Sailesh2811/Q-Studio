"""Hybrid (quantum-classical loop) nodes: Loop, VQE, QAOA, VQC, ClassifierToOracle.

Each runs as its own bounded stage: the router hands it ``evaluate`` and
``sample`` bound to the stage's backend, and the node drives an optimizer for
at most ``max_iters`` iterations. Outputs are classical hand-offs.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from ..base import HybridContext, NodeImpl
from ..fragment import Fragment
from .primitives import phase_oracle
from .variational import (
    angle_encoding,
    initial_point,
    ising_hamiltonian,
    maxcut_hamiltonian,
    optimize,
    parse_hamiltonian,
    pauli,
    qaoa_ising,
    qaoa_maxcut,
    real_amplitudes,
    require_symbol,
)


def compose(n: int, parts: list[tuple[str, Fragment]]) -> Fragment:
    """Apply each named fragment in turn across all ``n`` qubits."""
    f = Fragment(n)
    for name, part in parts:
        if part.num_qubits != n:
            raise ValueError(f"{name} acts on {part.num_qubits} qubits but this node has {n}")
        f.subs[name] = part
        f.call(name, list(range(n)))
    return f


def energy(ctx: HybridContext, frag: Fragment, theta: np.ndarray, terms: list[tuple[float, str]]) -> float:
    labels = [label for _, label in terms]
    values = ctx.evaluate(frag, {"theta": [float(t) for t in theta]}, labels)
    return float(sum(c * v for (c, _), v in zip(terms, values, strict=True)))


def _opt_kwargs(ctx: HybridContext) -> dict[str, Any]:
    p = ctx.params
    return {
        "method": str(p.get("optimizer", "cobyla")),
        "maxiter": int(p.get("max_iters", 150)),
        "tol": float(p.get("tol", 1e-6)),
        "seed": ctx.seed,
        "log": ctx.log,
        "control": ctx.control,
        "gradient_rule": str(p.get("gradient", "finite_difference")),
        "time_cap_s": float(p["time_cap_s"]) if p.get("time_cap_s") else None,
        "learning_rate": float(p.get("learning_rate", 0.1)),
    }


def start_point(ctx: HybridContext, size: int) -> Any:
    """The optimizer's start: ``initial_params`` when given (a warm start, e.g. from a simulator run), else the seeded
    random point. A wrong length is refused, never padded or cut."""
    given = ctx.params.get("initial_params")
    if given is None:
        return initial_point(size, ctx.seed)
    import numpy as np

    values = [float(v) for v in given]
    if len(values) != size:
        raise ValueError(f"initial_params has {len(values)} values; the ansatz has {size} parameters")
    return np.asarray(values, dtype=float)


def _loop(res: Any) -> dict[str, Any]:
    """How the loop ended, for the stage's outputs."""
    return {"iterations": res.iterations, "stopped": res.stopped, "restarted_from_checkpoint": res.restarted_from_checkpoint}


class Loop(NodeImpl):
    """Generic variational loop: minimise <H> over the body's ``theta``."""

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        body = ctx.operands.get("body")
        if body is None:
            raise ValueError("Loop needs a body: connect a circuit block (using symbol 'theta') to its body slot")
        k = require_symbol(body, "theta", "body")
        terms = parse_hamiltonian(ctx.params["hamiltonian"], body.num_qubits)
        frag = compose(body.num_qubits, [("body", body)])
        res = optimize(lambda t: energy(ctx, frag, t, terms), initial_point(k, ctx.seed), **_opt_kwargs(ctx))
        ctx.log(f"done: value {res.value:.6f} after {res.evaluations} evaluations")
        return {
            "params": {"values": res.x, "history": res.history},
            "value": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)},
        }


class VQE(NodeImpl):
    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        n = int(ctx.params["n"])
        ansatz = ctx.operands.get("ansatz") or real_amplitudes(n, int(ctx.params.get("reps", 2)))
        k = require_symbol(ansatz, "theta", "ansatz")
        terms = parse_hamiltonian(ctx.params["hamiltonian"], n)
        frag = compose(n, [("ansatz", ansatz)])
        res = optimize(lambda t: energy(ctx, frag, t, terms), start_point(ctx, k), **_opt_kwargs(ctx))
        ctx.log(f"done: energy {res.value:.6f} after {res.evaluations} evaluations")
        return {
            "params": {"values": res.x, "history": res.history},
            "energy": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)},
        }


def edge_problems(params: dict[str, Any]) -> list[str]:
    """MaxCut edges that are not two distinct qubits of 0..n-1 (checked at build, not first at run time)."""
    try:
        n = int(params["n"])
    except (KeyError, TypeError, ValueError):
        return []
    out = []
    for e in params.get("edges") or []:
        a, b = (e[0], e[1]) if isinstance(e, (list, tuple)) and len(e) >= 2 else (None, None)
        ok = isinstance(a, (int, float)) and isinstance(b, (int, float)) and float(a).is_integer() and float(b).is_integer()
        if not ok or not (0 <= int(a) < n and 0 <= int(b) < n) or int(a) == int(b):
            shown = [int(x) if isinstance(x, float) and x.is_integer() else x for x in e] if isinstance(e, (list, tuple)) else e
            out.append(f"edge {shown} is not a pair of distinct qubits in 0..{n - 1}")
    return out


class QAOA(NodeImpl):
    """QAOA for weighted MaxCut; samples the optimised circuit for the best cuts."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return edge_problems(params)

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        n = int(ctx.params["n"])
        edges = [list(e) for e in ctx.params["edges"]]
        for e in edges:
            if not (0 <= int(e[0]) < n and 0 <= int(e[1]) < n) or int(e[0]) == int(e[1]):
                raise ValueError(f"edge {e} is not a pair of distinct nodes in 0..{n - 1}")
        p = int(ctx.params.get("p", 2))
        frag = qaoa_maxcut(n, edges, p)
        terms = maxcut_hamiltonian(n, edges)
        res = optimize(lambda t: energy(ctx, frag, t, terms), start_point(ctx, 2 * p), **_opt_kwargs(ctx))
        measured = Fragment(n, ops=list(frag.ops), symbols=dict(frag.symbols)).measure(list(range(n)), "c")
        counts = ctx.sample(measured, {"theta": res.x}, int(ctx.params.get("shots", 2048)))

        def cut(bits: str) -> float:
            return sum((float(e[2]) if len(e) > 2 else 1.0) for e in edges if bits[n - 1 - int(e[0])] != bits[n - 1 - int(e[1])])

        best_value = max(cut(b) for b in counts)
        best = sorted(b for b in counts if cut(b) == best_value)
        ctx.log(f"done: expected cut {-res.value:.4f}; best sampled cut {best_value} {best}")
        return {
            "params": {"values": res.x, "history": res.history},
            "energy": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)},
            "counts": counts,
            "best": best,
        }


class QAOAQubo(NodeImpl):
    """QAOA on the Ising form of a QUBO (``qubo_builder``), with linear Z terms (PLAN.md §10).

    ``mixer: x`` minimises the penalised QUBO from |+⟩ⁿ; ``mixer: xy`` minimises the objective alone with the
    ring XY mixer from a weight-k state, which keeps every sample at k sites [Q1, Q2]. The circuit's angles act on
    the Ising coefficients divided by their largest magnitude (chosen, so γ is O(1) for any units of J); energies
    are reported in the QUBO's own units. The optimised circuit is then sampled; ``best_feasible`` is the sampled
    k-site placement with the smallest model value, ``most_frequent_feasible`` the most sampled one.
    """

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        import time

        from .qubo import check_qubo, model_value

        t0 = time.perf_counter()
        qubo = check_qubo(ctx.inputs.get("qubo"))
        n, k = int(qubo["n"]), int(qubo["k"])
        prm = ctx.params
        p = int(prm.get("p", 2))
        mixer = str(prm.get("mixer", "x"))
        init = str(prm.get("init", "dicke" if mixer == "xy" else "plus"))
        ising = qubo["ising"] if mixer == "x" else qubo["objective"]["ising"]
        h = [float(v) for v in ising["h"]]
        couplings = [[int(i), int(j), float(c)] for i, j, c in ising["J"]]
        scale = max([abs(v) for v in h] + [abs(c) for _, _, c in couplings] + [1e-300])
        frag = qaoa_ising(n, [v / scale for v in h], [[i, j, c / scale] for i, j, c in couplings], p, mixer=mixer, init=init, k=k)
        terms = ising_hamiltonian(n, h, couplings, float(ising["const"]))
        res = optimize(lambda t: energy(ctx, frag, t, terms), initial_point(2 * p, ctx.seed), **_opt_kwargs(ctx))
        shots = int(prm.get("shots", 4096))
        measured = Fragment(n, ops=list(frag.ops), symbols=dict(frag.symbols)).measure(list(range(n)), "c")
        counts = ctx.sample(measured, {"theta": res.x}, shots)

        def sites(bits: str) -> list[int]:
            return [q for q in range(n) if bits[n - 1 - q] == "1"]

        feasible = {b: c for b, c in counts.items() if b.count("1") == k}
        total = sum(counts.values())
        out: dict[str, Any] = {
            "kind": "qstudio.qaoa-qubo/v1",
            "n": n,
            "k": k,
            "p": p,
            "mixer": mixer,
            "init": init,
            "shots": total,
            "seed": ctx.seed,
            "optimizer": str(prm.get("optimizer", "cobyla")),
            "iterations": res.iterations,
            "evaluations": res.evaluations,
            "energy": res.value,
            "energy_of": "penalised QUBO" if mixer == "x" else "objective (pairwise model)",
            "angle_scale": scale,
            "feasible_fraction": sum(feasible.values()) / total if total else 0.0,
            "distinct_samples": len(counts),
        }
        if feasible:
            scored = sorted(feasible, key=lambda b: (model_value(qubo, sites(b)), b))
            top = max(feasible, key=lambda b: (feasible[b], -model_value(qubo, sites(b))))
            out["best_feasible"] = {"sites": sites(scored[0]), "bits": scored[0], "count": feasible[scored[0]], "model_J": model_value(qubo, sites(scored[0]))}
            out["most_frequent_feasible"] = {"sites": sites(top), "bits": top, "count": feasible[top], "model_J": model_value(qubo, sites(top))}
        out["runtime_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        ctx.log(f"done: energy {res.value:.6g} after {res.evaluations} evaluations; feasible fraction {out['feasible_fraction']:.3f}" + (f"; best feasible {out['best_feasible']['sites']}" if feasible else "; no feasible sample"))
        return {
            "result": out,
            "params": {"values": res.x, "history": res.history},
            "energy": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)},
            "counts": counts,
        }


def toy_dataset(n: int, spec: dict[str, Any]) -> tuple[list[list[float]], list[int]]:
    """Inline ``{X, y}`` or a truth-table rule over all 2^n basis states."""
    if "X" in spec:
        return [[float(v) for v in row] for row in spec["X"]], [int(v) for v in spec["y"]]
    rule = spec.get("rule", "all_ones")
    bits = [int(b) for b in spec.get("bits", [0, 1])]
    xs: list[list[float]] = []
    ys: list[int] = []
    for i in range(2**n):
        x = [float((i >> q) & 1) for q in range(n)]  # x[q] = qubit q
        if rule == "all_ones":
            y = int(all(x[b] == 1 for b in bits))
        elif rule == "parity":
            y = int(sum(x[b] for b in bits) % 2 == 1)
        else:
            raise ValueError(f"unknown dataset rule {rule!r}; use 'all_ones' or 'parity', or give X and y")
        xs.append(x)
        ys.append(y)
    return xs, ys


class VQC(NodeImpl):
    """Variational quantum classifier: positive iff <Z_readout> < 0."""

    def table_accepts(self, params: dict[str, Any], port: str) -> tuple[int, str] | None:
        if port != "data":
            return None
        n = int(params.get("n", 4))
        return n, f"VQC (n={n}) encodes {n} features, one per qubit"

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        n = int(ctx.params["n"])
        readout = int(ctx.params.get("readout", 0))
        fm = ctx.operands.get("feature_map") or angle_encoding(n)
        ansatz = ctx.operands.get("ansatz") or real_amplitudes(n, int(ctx.params.get("reps", 3)))
        require_symbol(fm, "x", "feature_map")
        k = require_symbol(ansatz, "theta", "ansatz")
        frag = compose(n, [("feature_map", fm), ("ansatz", ansatz)])
        if ctx.inputs.get("data") is not None:
            from .qml import VQCv2, angle_map

            # Real-valued features: angle-encode x itself (scale them first, e.g. Scale to angles).
            fm = ctx.operands.get("feature_map") or angle_map(n)
            require_symbol(fm, "x", "feature_map")
            frag = compose(n, [("feature_map", fm), ("ansatz", ansatz)])
            return VQCv2.run(ctx, n, readout, fm, ansatz, frag, k)
        xs, ys = toy_dataset(n, ctx.params.get("dataset") or {})
        obs = [pauli(n, {readout: "Z"})]
        targets = np.array([-1.0 if y else 1.0 for y in ys])
        pos = max(1, sum(ys))
        neg = max(1, len(ys) - sum(ys))
        weights = np.array([0.5 / pos if y else 0.5 / neg for y in ys])  # class-balanced

        def predict(theta: np.ndarray) -> np.ndarray:
            t = [float(v) for v in theta]
            return np.array([ctx.evaluate(frag, {"x": x, "theta": t}, obs)[0] for x in xs])

        def loss(theta: np.ndarray) -> float:
            return float(np.sum(weights * (predict(theta) - targets) ** 2))

        res = optimize(loss, initial_point(k, ctx.seed), **_opt_kwargs(ctx))
        accuracy = float(np.mean((predict(np.array(res.x)) < 0) == np.array(ys, dtype=bool)))
        ctx.log(f"done: loss {res.value:.5f}, training accuracy {accuracy:.3f} on {len(ys)} samples")
        structure = {"n": n, "readout": readout, "feature_map": fm.to_json(), "ansatz": ansatz.to_json()}
        weights: dict[str, Any] = {"values": res.x, "accuracy": accuracy, "model": structure}
        model = {
            "type": "vqc",
            **structure,
            "theta": [float(v) for v in res.x],
            "thetas": [[float(v) for v in res.x]],
            "classes": [0, 1],
            "decision": "positive (1) iff <Z_readout> < 0",
            "features": [f"x{i}" for i in range(n)],
            "table": None,
        }
        return {
            "weights": weights,
            "loss": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)},
            "model": model,
        }


class ClassifierToOracle(NodeImpl):
    """Bridge: a trained classifier marks the basis states it labels positive."""

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        w = ctx.inputs.get("weights")
        if not isinstance(w, dict) or "model" not in w:
            raise ValueError("ClassifierToOracle needs trained weights from a VQC node")
        model = w["model"]
        n = int(model["n"])
        fm = Fragment.from_json(model["feature_map"])
        ansatz = Fragment.from_json(model["ansatz"])
        frag = compose(n, [("feature_map", fm), ("ansatz", ansatz)])
        obs = [pauli(n, {int(model["readout"]): "Z"})]
        theta = [float(v) for v in w["values"]]
        positives: list[str] = []
        for i in range(2**n):
            x = [float((i >> q) & 1) for q in range(n)]
            if ctx.evaluate(frag, {"x": x, "theta": theta}, obs)[0] < 0:
                positives.append(format(i, f"0{n}b"))
        ctx.log(f"classifier marks {len(positives)} of {2**n} basis states: {positives}")
        return {
            "oracle": phase_oracle(n, positives) if positives else Fragment(n),
            "positives": positives,
            "num_solutions": len(positives),
        }
