"""The QML module: feature maps, ansätze, models, baselines and evaluation.

Feature maps (encoders) and ansätze are **subroutine** nodes: unitary
fragments with free symbols, plugged into a model's ``feature_map`` and
``ansatz`` slots. Features are the symbol ``x``; trainable parameters are
``theta``. A feature map may also use ``xx``: the pairwise terms
``xx[k] = (π − x_i)(π − x_j)`` for the k-th pair ``i < j`` in lexicographic
order (the ZZ feature map's φ), which every model binds next to ``x``
(``feature_bindings``) because a gate angle is affine in one symbol.

Models are **hybrid** nodes. They train on a Table's training split through
the variational-loop executor (live iterations, checkpoints, pause, resume,
caps) on the stage's backend, and output a ``Model``: everything needed to
predict new data, with no pickled objects. That covers:
* parameters and circuit structure;
* the class labels;
* the preprocessing steps the model's input went through (replayed by
  Predict and by a deployed predictor).

Evaluate computes real metrics from real predictions on a held-out split.
The classical baseline trains a scikit-learn model on the same split, so the
comparison is fair whichever side wins.
"""

from __future__ import annotations

import json
import math
from itertools import combinations
from typing import Any

import numpy as np

from ..base import ClassicalContext, ExpandContext, HybridContext, NodeImpl
from ..data import DataError, TableData, encode_labels, labels, matrix
from ..fragment import Fragment, sym
from .variational import initial_point, optimize, pauli, require_symbol

# -- feature symbols ----------------------------------------------------------------------------------


def pairs(n: int) -> list[tuple[int, int]]:
    return list(combinations(range(n), 2))


def zz_terms(x: list[float] | np.ndarray) -> list[float]:
    """The ZZ map's pairwise φ for every pair i < j (lexicographic)."""
    v = [float(t) for t in x]
    return [(math.pi - v[i]) * (math.pi - v[j]) for i, j in pairs(len(v))]


def uses_symbol(frag: Fragment, name: str) -> bool:
    if name in frag.symbols:
        return True
    return any(uses_symbol(s, name) for s in frag.subs.values())


def feature_bindings(frag: Fragment, x: list[float] | np.ndarray) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {"x": [float(v) for v in x]}
    if uses_symbol(frag, "xx"):
        out["xx"] = zz_terms(x)
    if uses_symbol(frag, "xp"):  # the IQP embedding's pairwise products x_i x_j (library/encodings.py)
        v = [float(t) for t in x]
        out["xp"] = [v[i] * v[j] for i, j in pairs(len(v))]
    return out


# -- feature maps ----------------------------------------------------------------------------------------


def _entangled_pairs(n: int, entanglement: str) -> list[tuple[int, int]]:
    if n < 2:
        return []
    if entanglement == "full":
        return pairs(n)
    if entanglement == "linear":
        return [(i, i + 1) for i in range(n - 1)]
    if entanglement == "reverse_linear":
        return [(i, i + 1) for i in reversed(range(n - 1))]
    if entanglement == "circular":
        return ([(n - 1, 0)] if n > 2 else []) + [(i, i + 1) for i in range(n - 1)]
    raise ValueError(f"entanglement must be full, linear, reverse_linear or circular (got {entanglement!r})")


def angle_map(n: int, rotation: str = "ry", scale: float = 1.0) -> Fragment:
    """One rotation per feature: R(scale · x_i) on qubit i."""
    if rotation not in ("rx", "ry", "rz"):
        raise ValueError("rotation must be rx, ry or rz")
    f = Fragment(n)
    for q in range(n):
        if rotation == "rz":
            f.g("h", q)  # rz alone only adds a phase to |0⟩
        f.g(rotation, q, params=[sym("x", q, mul=float(scale))])
    f.symbols["x"] = n
    return f


def basis_map(n: int) -> Fragment:
    """Binary features as basis states: RX(π·x_i) is X when x_i = 1 (up to a global phase)."""
    f = Fragment(n)
    for q in range(n):
        f.g("rx", q, params=[sym("x", q, mul=math.pi)])
    f.symbols["x"] = n
    return f


def zz_map(n: int, reps: int = 2, entanglement: str = "full", alpha: float = 2.0) -> Fragment:
    """The ZZ feature map: H, P(α·x_i), and CX·P(α·(π−x_i)(π−x_j))·CX per pair, ``reps`` times."""
    index = {p: k for k, p in enumerate(pairs(n))}
    f = Fragment(n)
    for _ in range(reps):
        for q in range(n):
            f.g("h", q)
        for q in range(n):
            f.g("p", q, params=[sym("x", q, mul=float(alpha))])
        for i, j in _entangled_pairs(n, entanglement):
            k = index[(min(i, j), max(i, j))]
            f.g("cx", i, j)
            f.g("p", j, params=[sym("xx", k, mul=float(alpha))])
            f.g("cx", i, j)
    f.symbols["x"] = n
    if n > 1:
        f.symbols["xx"] = len(index)
    return f


# -- ansätze ------------------------------------------------------------------------------------------------


def real_amplitudes_ansatz(n: int, reps: int = 3, entanglement: str = "reverse_linear") -> Fragment:
    """RY layers with CX entanglers; ``n·(reps+1)`` parameters."""
    f = Fragment(n)
    k = 0
    for layer in range(reps + 1):
        for q in range(n):
            f.g("ry", q, params=[sym("theta", k)])
            k += 1
        if layer < reps:
            for i, j in _entangled_pairs(n, entanglement):
                f.g("cx", i, j)
    f.symbols["theta"] = k
    return f


def efficient_su2_ansatz(n: int, reps: int = 3, entanglement: str = "reverse_linear") -> Fragment:
    """RY then RZ layers with CX entanglers; ``2n·(reps+1)`` parameters."""
    f = Fragment(n)
    k = 0
    for layer in range(reps + 1):
        for gate in ("ry", "rz"):
            for q in range(n):
                f.g(gate, q, params=[sym("theta", k)])
                k += 1
        if layer < reps:
            for i, j in _entangled_pairs(n, entanglement):
                f.g("cx", i, j)
    f.symbols["theta"] = k
    return f


def strongly_entangling_ansatz(n: int, layers: int = 2) -> Fragment:
    """Per layer: Rot(φ,θ,ω) = RZ(ω)·RY(θ)·RZ(φ) on every qubit, then CNOT(i, i+r mod n), r = layer mod (n−1) + 1."""
    f = Fragment(n)
    k = 0
    for layer in range(layers):
        for q in range(n):
            f.g("rz", q, params=[sym("theta", k)])
            f.g("ry", q, params=[sym("theta", k + 1)])
            f.g("rz", q, params=[sym("theta", k + 2)])
            k += 3
        if n > 1:
            r = layer % (n - 1) + 1
            for q in range(n):
                f.g("cx", q, (q + r) % n)
    f.symbols["theta"] = k
    return f


class _Subroutine(NodeImpl):
    """A parameterised unitary (feature map or ansatz) for a model's slot."""

    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        raise NotImplementedError

    def expand(self, ctx: ExpandContext) -> Fragment:
        return self.build(int(ctx.params.get("n", 2)), ctx.params)


class AngleEncoder(_Subroutine):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return angle_map(n, str(params.get("rotation", "ry")), float(params.get("scale", 1.0)))


class BasisEncoder(_Subroutine):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return basis_map(n)


class ZZFeatureMap(_Subroutine):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return zz_map(n, int(params.get("reps", 2)), str(params.get("entanglement", "full")), float(params.get("alpha", 2.0)))


class RealAmplitudes(_Subroutine):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return real_amplitudes_ansatz(n, int(params.get("reps", 3)), str(params.get("entanglement", "reverse_linear")))


class EfficientSU2(_Subroutine):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return efficient_su2_ansatz(n, int(params.get("reps", 3)), str(params.get("entanglement", "reverse_linear")))


class StronglyEntangling(_Subroutine):
    def build(self, n: int, params: dict[str, Any]) -> Fragment:
        return strongly_entangling_ansatz(n, int(params.get("layers", 2)))


# -- shared model machinery -------------------------------------------------------------------------------


def compose(n: int, parts: list[tuple[str, Fragment]]) -> Fragment:
    f = Fragment(n)
    for name, part in parts:
        if part.num_qubits != n:
            raise ValueError(f"{name} acts on {part.num_qubits} qubits but this model has {n}")
        f.subs[name] = part
        f.call(name, list(range(n)))
    return f


def circuit_of(model: dict[str, Any]) -> tuple[Fragment, Fragment, Fragment]:
    fm = Fragment.from_json(model["feature_map"])
    ansatz = Fragment.from_json(model["ansatz"]) if model.get("ansatz") else Fragment(int(model["n"]))
    return fm, ansatz, compose(int(model["n"]), [("feature_map", fm), ("ansatz", ansatz)] if model.get("ansatz") else [("feature_map", fm)])


def split_xy(ctx: HybridContext | ClassicalContext, n: int | None, what: str) -> tuple[TableData, dict[str, tuple[np.ndarray, list[Any]]]]:
    """A connected Table's splits as raw (X, labels), checked against n features when given."""
    if ctx.inputs.get("data") is None:
        raise ValueError(f"{what} needs a Table: connect a Dataset (or its preprocessing) to its data input")
    table = TableData.of(ctx.inputs["data"])
    frames = table.frames(ctx.load_table)
    out = {k: (matrix(f, table.features) if f.num_rows else np.zeros((0, len(table.features))), labels(f, table.label) if f.num_rows else []) for k, f in frames.items()}
    if n is not None and out["train"][0].shape[1] != n:
        width = out["train"][0].shape[1]
        raise ValueError(f"the Table has {width} features; this {what} (n={n}) encodes {n}. Add PCA (n_components={n}) or Select features, or set n to {width}.")
    if not len(out["train"][1]):
        raise ValueError("the training split is empty")
    return table, out


def table_summary(table: TableData) -> dict[str, Any]:
    """What a model keeps of its training Table: its steps, to replay on new data (not its rows)."""
    return {k: v for k, v in table.desc.items() if k not in ("counts",)}


def _opt(ctx: HybridContext) -> dict[str, Any]:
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


def _loop(res: Any) -> dict[str, Any]:
    return {"iterations": res.iterations, "converged": res.converged, "stopped": res.stopped, **({"restarted_from_checkpoint": True} if res.restarted_from_checkpoint else {})}


class Batches:
    """Mini-batches over the training rows: a seeded shuffle per epoch, one batch per optimizer iteration.

    The batch stays fixed for a whole iteration, so every objective call of
    that iteration (a gradient's ± evaluations, SPSA's two probes) sees the
    same rows; ``advance`` moves to the next batch, once per iteration.
    """

    def __init__(self, n: int, size: int, seed: int | None) -> None:
        self.n, self.size = n, (size if 0 < size < n else n)
        self.rng = np.random.default_rng(seed)
        self.order = self.rng.permutation(n)
        self.at = 0
        self.epochs = 0.0
        self.iterations = 0

    @property
    def per_epoch(self) -> int:
        return math.ceil(self.n / self.size)

    def current(self) -> np.ndarray:
        if self.size >= self.n:
            return np.arange(self.n)
        return self.order[self.at : self.at + self.size]

    def next(self) -> np.ndarray:
        return self.current()

    def state(self) -> dict[str, Any]:
        """Where the batches are, for a checkpoint (resuming continues with the same rows)."""
        return {"order": self.order.tolist(), "at": self.at, "iterations": self.iterations, "rng": self.rng.bit_generator.state}

    def load(self, state: dict[str, Any]) -> None:
        self.order = np.array(state["order"], dtype=np.int64)
        self.at, self.iterations = int(state["at"]), int(state["iterations"])
        self.epochs = round(self.iterations / self.per_epoch, 3)
        self.rng.bit_generator.state = state["rng"]

    def advance(self) -> None:
        self.iterations += 1
        self.epochs = round(self.iterations / self.per_epoch, 3)
        if self.size >= self.n:
            return
        self.at += self.size
        if self.at >= self.n:
            self.order = self.rng.permutation(self.n)
            self.at = 0


class BatchControl:
    """The runner's loop control, plus one batch step per iteration (works without a runner too)."""

    def __init__(self, inner: Any, batches: Batches) -> None:
        self.inner, self.batches = inner, batches

    def iteration(self, i: int, value: float, x: Any, best: float, state: Any, final: bool = False) -> None:
        if self.inner is not None:
            self.inner.iteration(i, value, x, best, state, final)
        self.batches.advance()

    def checkpoint(self, state: dict[str, Any]) -> None:
        if self.inner is not None:
            self.inner.checkpoint({**state, "batches": self.batches.state()})

    def restored(self) -> dict[str, Any] | None:
        state = self.inner.restored() if self.inner is not None else None
        if state and state.get("batches"):
            self.batches.load(state["batches"])
        return state

    def over_budget(self) -> str | None:
        return self.inner.over_budget() if self.inner is not None else None


def _opt_batched(ctx: HybridContext, batches: Batches) -> dict[str, Any]:
    return {**_opt(ctx), "control": BatchControl(ctx.control, batches)}


def _metrics(ctx: HybridContext, values: dict[str, float]) -> None:
    if ctx.control is not None and hasattr(ctx.control, "metrics"):
        ctx.control.metrics = {k: round(float(v), 6) for k, v in values.items()}


# -- VQC (variational classifier) --------------------------------------------------------------------------


def vqc_scores(ctx_evaluate: Any, model: dict[str, Any], X: np.ndarray) -> np.ndarray:
    """P(class) per row: one column per binary classifier (one-vs-rest), from ⟨Z_readout⟩."""
    fm, _, frag = circuit_of(model)
    n, readout = int(model["n"]), int(model.get("readout", 0))
    obs = [pauli(n, {readout: "Z"})]
    cols = []
    for theta in model.get("thetas") or [model["theta"]]:
        t = [float(v) for v in theta]
        z = np.array([ctx_evaluate(frag, {**feature_bindings(fm, x), "theta": t}, obs)[0] for x in X.tolist()])
        cols.append((1.0 - z) / 2.0)
    return np.stack(cols, axis=1) if cols else np.zeros((len(X), 0))


def class_predictions(model: dict[str, Any], scores: np.ndarray) -> tuple[list[Any], np.ndarray]:
    """Labels and per-class probabilities (rows sum to 1) from a model's raw scores."""
    classes = model["classes"]
    if len(classes) == 2 and scores.shape[1] == 1:
        p1 = scores[:, 0]
        probs = np.stack([1 - p1, p1], axis=1)
    else:
        total = scores.sum(axis=1, keepdims=True)
        probs = np.divide(scores, total, out=np.full_like(scores, 1.0 / max(1, scores.shape[1])), where=total > 0)
    return [classes[i] for i in probs.argmax(axis=1)], probs


def train_binary(ctx: HybridContext, frag: Fragment, fm: Fragment, k: int, X: np.ndarray, y: np.ndarray, n: int, readout: int, label: str) -> Any:
    """One classifier: positive iff ⟨Z_readout⟩ < 0; class-balanced squared loss over mini-batches."""
    obs = [pauli(n, {readout: "Z"})]
    targets = np.where(y == 1, -1.0, 1.0)
    pos, neg = max(1, int(y.sum())), max(1, int(len(y) - y.sum()))
    weights = np.where(y == 1, 0.5 / pos, 0.5 / neg) * len(y)
    batches = Batches(len(y), int(ctx.params.get("batch_size", 0) or 0), ctx.seed)
    bindings = [feature_bindings(fm, x) for x in X.tolist()]

    def loss(theta: np.ndarray) -> float:
        idx = batches.next()
        t = [float(v) for v in theta]
        z = np.array([ctx.evaluate(frag, {**bindings[i], "theta": t}, obs)[0] for i in idx])
        w = weights[idx] / weights[idx].sum()
        _metrics(ctx, {f"batch_accuracy{label}": float(np.mean((z < 0) == (y[idx] == 1))), f"epoch{label}": batches.epochs})
        return float(np.sum(w * (z - targets[idx]) ** 2))

    res = optimize(loss, initial_point(k, ctx.seed), **_opt_batched(ctx, batches))
    return res, batches


class VQCv2:
    """Training with a Table: binary or one-vs-rest; the VQC node delegates here."""

    @staticmethod
    def run(ctx: HybridContext, n: int, readout: int, fm: Fragment, ansatz: Fragment, frag: Fragment, k: int) -> dict[str, Any]:
        table, splits = split_xy(ctx, n, "VQC")
        classes = table.classes or []
        if len(classes) < 2:
            raise ValueError("a classifier needs a label with at least two classes")
        if len(classes) > 8:
            raise ValueError(f"the label has {len(classes)} classes; the VQC trains one classifier per class (one-vs-rest) and allows up to 8")
        X, raw = splits["train"]
        y_all = encode_labels(raw, classes)
        ovr = [1] if len(classes) == 2 else list(range(len(classes)))
        thetas, losses, last = [], [], None
        for c in ovr:
            y = (y_all == c).astype(int)
            res, batches = train_binary(ctx, frag, fm, k, X, y, n, readout, "" if len(ovr) == 1 else f"[{classes[c]}]")
            thetas.append([float(v) for v in res.x])
            losses.append(res)
            last = batches
            ctx.log(f"class {classes[c]!r}: loss {res.value:.5f} after {res.iterations} iterations")
        model = {
            "type": "vqc",
            "n": n,
            "readout": readout,
            "feature_map": fm.to_json(),
            "ansatz": ansatz.to_json(),
            "thetas": thetas,
            "theta": thetas[0],
            "classes": classes,
            "strategy": "binary" if len(ovr) == 1 else "one_vs_rest",
            "decision": "binary: positive (classes[1]) iff <Z_readout> < 0; one-vs-rest: the class whose classifier gives the highest P",
            "features": table.features,
            "table": table_summary(table),
        }
        train_labels, _ = class_predictions(model, vqc_scores(ctx.evaluate, model, X))
        out = {"values": thetas[0] if len(thetas) == 1 else [v for t in thetas for v in t], "accuracy": float(np.mean([a == b for a, b in zip(train_labels, raw, strict=True)])), "model": {"n": n, "readout": readout, "feature_map": fm.to_json(), "ansatz": ansatz.to_json()}}
        vx, vraw = splits["val"]
        if len(vraw):
            val_labels, _ = class_predictions(model, vqc_scores(ctx.evaluate, model, vx))
            out["val_accuracy"] = float(np.mean([a == b for a, b in zip(val_labels, vraw, strict=True)]))
        if last is not None and last.size < last.n:
            out["batch_size"] = last.size
            out["epochs"] = last.epochs
        history = losses[0].history if len(losses) == 1 else [float(np.mean(v)) for v in zip(*[r.history for r in losses], strict=False)]
        ctx.log(f"training accuracy {out['accuracy']:.3f}" + (f", validation accuracy {out['val_accuracy']:.3f}" if "val_accuracy" in out else ""))
        return {
            "weights": out,
            "loss": {"value": float(np.mean([r.value for r in losses])), "history": history, "evaluations": int(sum(r.evaluations for r in losses)), **_loop(losses[-1])},
            "model": model,
        }


# -- QNN regressor --------------------------------------------------------------------------------------------


def qnn_values(ctx_evaluate: Any, model: dict[str, Any], X: np.ndarray) -> np.ndarray:
    fm, _, frag = circuit_of(model)
    n, readout = int(model["n"]), int(model.get("readout", 0))
    obs = [pauli(n, {readout: "Z"})]
    t = [float(v) for v in model["theta"]]
    z = np.array([ctx_evaluate(frag, {**feature_bindings(fm, x), "theta": t}, obs)[0] for x in X.tolist()])
    lo, hi = model["target_range"]
    return lo + (1.0 - z) / 2.0 * (hi - lo)


class QNNRegressor(NodeImpl):
    """Regression: the target, scaled to [−1, 1] on the training range, is read from ⟨Z_readout⟩."""

    def table_accepts(self, params: dict[str, Any], port: str) -> tuple[int, str] | None:
        n = int(params.get("n", 2))
        return (n, f"QNN regressor (n={n}) encodes {n} features, one per qubit") if port == "data" else None

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        n = int(ctx.params.get("n", 2))
        readout = int(ctx.params.get("readout", 0))
        fm = ctx.operands.get("feature_map") or angle_map(n)
        ansatz = ctx.operands.get("ansatz") or real_amplitudes_ansatz(n, int(ctx.params.get("reps", 2)))
        require_symbol(fm, "x", "feature_map")
        k = require_symbol(ansatz, "theta", "ansatz")
        frag = compose(n, [("feature_map", fm), ("ansatz", ansatz)])
        table, splits = split_xy(ctx, n, "QNN regressor")
        X, raw = splits["train"]
        try:
            y = np.array([float(v) for v in raw])
        except (TypeError, ValueError) as exc:
            raise ValueError("a regressor needs a numeric label column") from exc
        lo, hi = float(y.min()), float(y.max())
        if hi == lo:
            raise ValueError("the target is constant on the training split; there is nothing to regress")
        target = 1.0 - 2.0 * (y - lo) / (hi - lo)  # ⟨Z⟩ for each target
        obs = [pauli(n, {readout: "Z"})]
        bindings = [feature_bindings(fm, x) for x in X.tolist()]
        batches = Batches(len(y), int(ctx.params.get("batch_size", 0) or 0), ctx.seed)

        def loss(theta: np.ndarray) -> float:
            idx = batches.next()
            t = [float(v) for v in theta]
            z = np.array([ctx.evaluate(frag, {**bindings[i], "theta": t}, obs)[0] for i in idx])
            mse = float(np.mean((z - target[idx]) ** 2))
            _metrics(ctx, {"batch_mse_scaled": mse, "epoch": batches.epochs})
            return mse

        res = optimize(loss, initial_point(k, ctx.seed), **_opt_batched(ctx, batches))
        model = {
            "type": "qnn_regressor",
            "n": n,
            "readout": readout,
            "feature_map": fm.to_json(),
            "ansatz": ansatz.to_json(),
            "theta": [float(v) for v in res.x],
            "target_range": [lo, hi],
            "target": table.label,
            "decision": "y = lo + (1 − <Z_readout>)/2 · (hi − lo), with [lo, hi] the training range",
            "features": table.features,
            "table": table_summary(table),
        }
        pred = qnn_values(ctx.evaluate, model, X)
        out = {"values": model["theta"], "train_mse": float(np.mean((pred - y) ** 2))}
        vx, vraw = splits["val"]
        if len(vraw):
            out["val_mse"] = float(np.mean((qnn_values(ctx.evaluate, model, vx) - np.array([float(v) for v in vraw])) ** 2))
        ctx.log(f"training MSE {out['train_mse']:.5f}" + (f", validation MSE {out['val_mse']:.5f}" if "val_mse" in out else ""))
        return {"weights": out, "loss": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)}, "model": model}


# -- quantum kernels and QSVM ---------------------------------------------------------------------------------


def _inverse(frag: Fragment) -> Fragment:
    """U† of a gate-only fragment: ops reversed, each rotation's angle negated (s, t, sx by their daggers)."""
    inv = Fragment(frag.num_qubits, symbols=dict(frag.symbols), subs=dict(frag.subs))
    dag = {"s": "sdg", "sdg": "s", "t": "tdg", "tdg": "t"}
    for op in reversed(frag.ops):
        name = op["op"]
        if name == "call":
            inv.ops.append({**op, "inv": not op.get("inv", False)})
            continue
        if name in ("h", "x", "y", "z", "cx", "cy", "cz", "swap", "ccx", "id"):
            inv.ops.append(dict(op))
        elif name in dag:
            inv.ops.append({**op, "op": dag[name]})
        elif name in ("rx", "ry", "rz", "p", "cp", "crx", "cry", "crz", "rzz"):
            inv.ops.append({**op, "p": [_neg(p) for p in op.get("p", [])]})
        else:
            raise ValueError(f"the feature map uses {name!r}, which the kernel cannot invert")
    return inv


def _neg(p: Any) -> Any:
    if isinstance(p, dict):
        return {**p, "mul": -float(p.get("mul", 1.0)), "add": -float(p.get("add", 0.0))}
    return -float(p)


def _renamed(frag: Fragment, old: str, new: str) -> Fragment:
    """The same fragment reading symbol ``new`` where it read ``old``."""
    def ren(p: Any) -> Any:
        return {**p, "sym": new} if isinstance(p, dict) and p.get("sym") == old else p

    out = Fragment(frag.num_qubits, symbols={(new if k == old else k): v for k, v in frag.symbols.items()}, subs={k: _renamed(v, old, new) for k, v in frag.subs.items()})
    out.ops = [{**op, "p": [ren(p) for p in op["p"]]} if "p" in op else dict(op) for op in frag.ops]
    return out


def kernel_circuit(fm: Fragment) -> Fragment:
    """Compute-uncompute: U(x) then U(y)† on |0…0⟩; P(0…0) is the fidelity |⟨φ(y)|φ(x)⟩|²."""
    n = fm.num_qubits
    right = _renamed(_renamed(_renamed(fm, "x", "y"), "xx", "yy"), "xp", "yp")
    f = compose(n, [("left", fm), ("right_dagger", _inverse(right))])
    return Fragment(n, ops=list(f.ops), symbols=dict(f.symbols), subs=dict(f.subs)).measure(list(range(n)), "k")


def kernel_matrix(ctx_sample: Any, fm: Fragment, A: np.ndarray, B: np.ndarray | None, shots: int, symmetric: bool) -> np.ndarray:
    """K[i, j] = |⟨φ(B_j)|φ(A_i)⟩|², each estimated from ``shots`` shots (1 on the diagonal of a Gram matrix)."""
    circ = kernel_circuit(fm)
    n = fm.num_qubits
    zeros = "0" * n
    B = A if B is None else B
    K = np.zeros((len(A), len(B)))
    for i, a in enumerate(A.tolist()):
        for j, b in enumerate(B.tolist()):
            if symmetric and j < i:
                K[i, j] = K[j, i]
                continue
            if symmetric and i == j:
                K[i, j] = 1.0
                continue
            bind = {**feature_bindings(fm, a)}
            right = feature_bindings(fm, b)
            bind["y"] = right["x"]
            if "xx" in right:
                bind["yy"] = right["xx"]
            if "xp" in right:
                bind["yp"] = right["xp"]
            counts = ctx_sample(circ, bind, shots)
            K[i, j] = counts.get(zeros, 0) / max(1, sum(counts.values()))
    return K


def _cap(rows: int, limit: int, what: str) -> None:
    if rows > limit:
        raise ValueError(f"{what} uses {rows} training rows; a quantum kernel needs one circuit per pair of rows (~{rows * (rows - 1) // 2} here), so it is limited to {limit}. Subsample the Dataset node or raise max_train.")


class QuantumKernel(NodeImpl):
    """The fidelity kernel matrix of the training split (for inspection; QSVM trains on it)."""

    def table_accepts(self, params: dict[str, Any], port: str) -> tuple[int, str] | None:
        n = int(params.get("n", 2))
        return (n, f"Quantum kernel (n={n}) encodes {n} features") if port == "data" else None

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        n = int(ctx.params.get("n", 2))
        fm = ctx.operands.get("feature_map") or zz_map(n)
        require_symbol(fm, "x", "feature_map")
        table, splits = split_xy(ctx, n, "Quantum kernel")
        X, raw = splits["train"]
        _cap(len(X), int(ctx.params.get("max_train", 120)), "the kernel")
        shots = int(ctx.params.get("shots", 2048))
        K = kernel_matrix(ctx.sample, fm, X, None, shots, symmetric=True)
        ctx.log(f"kernel of {len(X)} training rows: {len(X) * (len(X) - 1) // 2} circuits × {shots} shots")
        out = {"matrix": K.tolist(), "labels": [str(v) for v in raw], "rows": len(X), "shots": shots, "estimate": "each off-diagonal entry is P(0…0) of a compute-uncompute circuit, from the shots above"}
        eig = np.linalg.eigvalsh(K)
        out["min_eigenvalue"] = float(eig[0])
        if ctx.params.get("enforce_psd"):
            # Shot noise can leave small negative eigenvalues; the nearest PSD matrix (Frobenius norm) clips them to 0.
            w, v = np.linalg.eigh(K)
            K = (v * np.clip(w, 0.0, None)) @ v.T
            out.update(matrix=K.tolist(), psd_projected=True, min_eigenvalue_before=float(eig[0]), min_eigenvalue=float(np.linalg.eigvalsh(K)[0]))
        return {"kernel": out}


class QSVM(NodeImpl):
    """A support-vector classifier on the quantum fidelity kernel (scikit-learn SVC, precomputed kernel)."""

    def table_accepts(self, params: dict[str, Any], port: str) -> tuple[int, str] | None:
        n = int(params.get("n", 2))
        return (n, f"QSVM (n={n}) encodes {n} features") if port == "data" else None

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        from sklearn.svm import SVC

        n = int(ctx.params.get("n", 2))
        fm = ctx.operands.get("feature_map") or zz_map(n)
        require_symbol(fm, "x", "feature_map")
        table, splits = split_xy(ctx, n, "QSVM")
        classes = table.classes or []
        if len(classes) < 2:
            raise ValueError("a classifier needs a label with at least two classes")
        X, raw = splits["train"]
        _cap(len(X), int(ctx.params.get("max_train", 120)), "QSVM")
        shots = int(ctx.params.get("shots", 2048))
        y = encode_labels(raw, classes)
        K = kernel_matrix(ctx.sample, fm, X, None, shots, symmetric=True)
        C = float(ctx.params.get("C", 1.0))
        svc = SVC(kernel="precomputed", C=C, probability=False).fit(K, y)
        train_acc = float(np.mean(svc.predict(K) == y))
        model = {
            "type": "qsvm",
            "n": n,
            "feature_map": fm.to_json(),
            "classes": classes,
            "C": C,
            "shots": shots,
            "train_x": X.tolist(),
            "train_y": y.tolist(),
            "train_kernel": K.tolist(),
            "decision": "scikit-learn SVC on the fidelity kernel, refitted on the stored training kernel (deterministic); new rows need K(x, train) from the circuit",
            "features": table.features,
            "table": table_summary(table),
        }
        out: dict[str, Any] = {"accuracy": train_acc, "support_vectors": int(svc.support_.size), "shots": shots}
        vx, vraw = splits["val"]
        if len(vraw):
            labels_, _ = qsvm_predict(ctx.sample, model, vx)
            out["val_accuracy"] = float(np.mean([a == b for a, b in zip(labels_, vraw, strict=True)]))
        ctx.log(f"QSVM: {out['support_vectors']} support vectors, training accuracy {train_acc:.3f}" + (f", validation {out['val_accuracy']:.3f}" if "val_accuracy" in out else ""))
        return {"weights": out, "kernel": {"matrix": K.tolist(), "labels": [str(v) for v in raw], "rows": len(X), "shots": shots}, "model": model}


def qsvm_predict(ctx_sample: Any, model: dict[str, Any], X: np.ndarray) -> tuple[list[Any], np.ndarray]:
    from sklearn.svm import SVC

    fm = Fragment.from_json(model["feature_map"])
    Ktrain = np.array(model["train_kernel"])
    svc = SVC(kernel="precomputed", C=float(model["C"])).fit(Ktrain, np.array(model["train_y"]))
    Kx = kernel_matrix(ctx_sample, fm, X, np.array(model["train_x"]), int(model["shots"]), symmetric=False)
    dec = svc.decision_function(Kx)
    classes = model["classes"]
    if dec.ndim == 1:
        p1 = 1.0 / (1.0 + np.exp(-dec))
        probs = np.stack([1 - p1, p1], axis=1)
    else:
        e = np.exp(dec - dec.max(axis=1, keepdims=True))
        probs = e / e.sum(axis=1, keepdims=True)
    pred = svc.predict(Kx)
    return [classes[int(i)] for i in pred], probs


# -- hybrid head ------------------------------------------------------------------------------------------------


def hybrid_features(ctx_evaluate: Any, model: dict[str, Any], X: np.ndarray, theta: list[float]) -> np.ndarray:
    fm, _, frag = circuit_of(model)
    n = int(model["n"])
    obs = [pauli(n, {q: "Z"}) for q in range(n)]
    return np.array([ctx_evaluate(frag, {**feature_bindings(fm, x), "theta": theta}, obs) for x in X.tolist()])


def _softmax(z: np.ndarray) -> np.ndarray:
    e = np.exp(z - z.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


class HybridHead(NodeImpl):
    """Quantum features (⟨Z_q⟩ of every qubit) into a classical softmax head, trained together."""

    def table_accepts(self, params: dict[str, Any], port: str) -> tuple[int, str] | None:
        n = int(params.get("n", 2))
        return (n, f"Hybrid head (n={n}) encodes {n} features") if port == "data" else None

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        n = int(ctx.params.get("n", 2))
        fm = ctx.operands.get("feature_map") or angle_map(n)
        ansatz = ctx.operands.get("ansatz") or real_amplitudes_ansatz(n, int(ctx.params.get("reps", 2)))
        require_symbol(fm, "x", "feature_map")
        k = require_symbol(ansatz, "theta", "ansatz")
        frag = compose(n, [("feature_map", fm), ("ansatz", ansatz)])
        table, splits = split_xy(ctx, n, "Hybrid head")
        classes = table.classes or []
        if len(classes) < 2:
            raise ValueError("a classifier needs a label with at least two classes")
        X, raw = splits["train"]
        y = encode_labels(raw, classes)
        c = len(classes)
        obs = [pauli(n, {q: "Z"}) for q in range(n)]
        bindings = [feature_bindings(fm, x) for x in X.tolist()]
        batches = Batches(len(y), int(ctx.params.get("batch_size", 0) or 0), ctx.seed)
        size = k + c * n + c

        def unpack(v: np.ndarray) -> tuple[list[float], np.ndarray, np.ndarray]:
            return [float(t) for t in v[:k]], v[k : k + c * n].reshape(c, n), v[k + c * n :]

        def loss(v: np.ndarray) -> float:
            idx = batches.next()
            theta, W, b = unpack(v)
            feats = np.array([ctx.evaluate(frag, {**bindings[i], "theta": theta}, obs) for i in idx])
            p = _softmax(feats @ W.T + b)
            ce = float(-np.mean(np.log(np.clip(p[np.arange(len(idx)), y[idx]], 1e-12, 1.0))))
            _metrics(ctx, {"batch_accuracy": float(np.mean(p.argmax(axis=1) == y[idx])), "epoch": batches.epochs})
            return ce

        res = optimize(loss, initial_point(size, ctx.seed), **_opt_batched(ctx, batches))
        theta, W, b = unpack(np.array(res.x))
        model = {
            "type": "hybrid_head",
            "n": n,
            "feature_map": fm.to_json(),
            "ansatz": ansatz.to_json(),
            "theta": theta,
            "head": {"W": W.tolist(), "b": b.tolist()},
            "classes": classes,
            "decision": "softmax(W · [<Z_0>, …, <Z_{n-1}>] + b)",
            "features": table.features,
            "table": table_summary(table),
        }
        labels_, _ = hybrid_predict(ctx.evaluate, model, X)
        out = {"values": [float(v) for v in res.x], "accuracy": float(np.mean([a == b_ for a, b_ in zip(labels_, raw, strict=True)]))}
        vx, vraw = splits["val"]
        if len(vraw):
            vl, _ = hybrid_predict(ctx.evaluate, model, vx)
            out["val_accuracy"] = float(np.mean([a == b_ for a, b_ in zip(vl, vraw, strict=True)]))
        return {"weights": out, "loss": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)}, "model": model}


def hybrid_predict(ctx_evaluate: Any, model: dict[str, Any], X: np.ndarray) -> tuple[list[Any], np.ndarray]:
    feats = hybrid_features(ctx_evaluate, model, X, [float(t) for t in model["theta"]])
    p = _softmax(feats @ np.array(model["head"]["W"]).T + np.array(model["head"]["b"]))
    return [model["classes"][i] for i in p.argmax(axis=1)], p


# -- classical baselines ---------------------------------------------------------------------------------------

BASELINES = {
    "classification": ("logistic_regression", "svm_rbf", "mlp"),
    "regression": ("ridge", "svr_rbf", "mlp"),
}


def _estimator(name: str, task: str, seed: int) -> Any:
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.neural_network import MLPClassifier, MLPRegressor
    from sklearn.svm import SVC, SVR

    if task == "classification":
        return {"logistic_regression": lambda: LogisticRegression(max_iter=2000), "svm_rbf": lambda: SVC(kernel="rbf", probability=True, random_state=seed), "mlp": lambda: MLPClassifier(hidden_layer_sizes=(16,), max_iter=2000, random_state=seed)}[name]()
    return {"ridge": lambda: Ridge(alpha=1.0), "svr_rbf": lambda: SVR(kernel="rbf"), "mlp": lambda: MLPRegressor(hidden_layer_sizes=(16,), max_iter=4000, random_state=seed)}[name]()


def _task(table: TableData, raw: list[Any], requested: str) -> str:
    if requested in ("classification", "regression"):
        return requested
    if table.classes is not None and len(table.classes) <= 20 and not all(isinstance(v, float) and not float(v).is_integer() for v in raw[:50]):
        return "classification"
    return "regression"


def baseline_fit(model: dict[str, Any], X: np.ndarray, raw: list[Any]) -> Any:
    est = _estimator(model["estimator"], model["task"], int(model["seed"]))
    y = encode_labels(raw, model["classes"]) if model["task"] == "classification" else np.array([float(v) for v in raw])
    return est.fit(X, y)


class ClassicalBaseline(NodeImpl):
    """A scikit-learn model on the same Table and split, for an honest comparison."""

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        table, splits = split_xy(ctx, None, "Classical baseline")
        X, raw = splits["train"]
        task = _task(table, raw, str(ctx.params.get("task", "auto")))
        name = str(ctx.params.get("model") or BASELINES[task][0])
        if name not in BASELINES[task]:
            raise ValueError(f"{name!r} is not a {task} baseline; use one of {', '.join(BASELINES[task])}")
        seed = int(ctx.params.get("seed", 0))
        model = {
            "type": "classical_baseline",
            "estimator": name,
            "task": task,
            "seed": seed,
            "classes": table.classes if task == "classification" else None,
            "decision": "scikit-learn, refitted deterministically on the training split it names (no pickled objects)",
            "features": table.features,
            "table": table_summary(table),
            "library": "scikit-learn",
        }
        est = baseline_fit(model, X, raw)
        out: dict[str, Any] = {"estimator": name, "task": task, "train_rows": len(raw)}
        if task == "classification":
            out["accuracy"] = float(np.mean([model["classes"][i] == r for i, r in zip(est.predict(X), raw, strict=True)]))
        else:
            out["train_mse"] = float(np.mean((est.predict(X) - np.array([float(v) for v in raw])) ** 2))
        return {"model": model, "metrics": out}


# -- predict and evaluate ----------------------------------------------------------------------------------------


def baseline_training(ctx: HybridContext | ClassicalContext, model: dict[str, Any]) -> tuple[np.ndarray, list[Any]]:
    """The training split a classical baseline was fitted on, rebuilt from the descriptor it recorded."""
    table = TableData(dict(model["table"]))
    train = table.frames(ctx.load_table)["train"]
    return matrix(train, table.features), labels(train, table.label)


def predict_rows(ctx: HybridContext, model: dict[str, Any], X: np.ndarray) -> dict[str, Any]:
    """Labels (or values) and scores of any model for the rows of X."""
    kind = model.get("type")
    if kind == "vqc":
        labels_, probs = class_predictions(model, vqc_scores(ctx.evaluate, model, X))
        return {"labels": labels_, "probs": probs}
    if kind == "qsvm":
        labels_, probs = qsvm_predict(ctx.sample, model, X)
        return {"labels": labels_, "probs": probs}
    if kind == "hybrid_head":
        labels_, probs = hybrid_predict(ctx.evaluate, model, X)
        return {"labels": labels_, "probs": probs}
    if kind == "qnn_regressor":
        return {"values": qnn_values(ctx.evaluate, model, X)}
    if kind == "pegasos_qsvc":  # Phase 2.2 Part C (library/qml_ext.py)
        from .qml_ext import pegasos_predict

        labels_, probs = pegasos_predict(ctx.sample, model, X)
        return {"labels": labels_, "probs": probs}
    if kind == "qnn_classifier":
        from .qml_ext import qnn_classifier_predict

        labels_, probs = qnn_classifier_predict(ctx.evaluate, model, X)
        return {"labels": labels_, "probs": probs}
    if kind == "classical_baseline":
        est = baseline_fit(model, *baseline_training(ctx, model))
        if model["task"] == "classification":
            probs = est.predict_proba(X) if hasattr(est, "predict_proba") else None
            pred = est.predict(X)
            return {"labels": [model["classes"][int(i)] for i in pred], "probs": probs if probs is not None else np.eye(len(model["classes"]))[pred]}
        return {"values": est.predict(X)}
    raise ValueError(f"unknown model type {kind!r}")


def classification_metrics(truth: list[Any], pred: list[Any], probs: np.ndarray | None, classes: list[Any]) -> dict[str, Any]:
    keys = [json.dumps(c, sort_keys=True, default=str) for c in classes]
    t = np.array([keys.index(json.dumps(v, sort_keys=True, default=str)) for v in truth])
    p = np.array([keys.index(json.dumps(v, sort_keys=True, default=str)) for v in pred])
    k = len(classes)
    cm = np.zeros((k, k), dtype=int)
    for a, b in zip(t, p, strict=True):
        cm[a, b] += 1
    per = []
    for c in range(k):
        tp = cm[c, c]
        fp = cm[:, c].sum() - tp
        fn = cm[c, :].sum() - tp
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per.append({"class": classes[c], "precision": float(precision), "recall": float(recall), "f1": float(f1), "support": int(cm[c, :].sum())})
    out: dict[str, Any] = {
        "task": "classification",
        "rows": int(len(t)),
        "accuracy": float((t == p).mean()) if len(t) else 0.0,
        "precision_macro": float(np.mean([r["precision"] for r in per])),
        "recall_macro": float(np.mean([r["recall"] for r in per])),
        "f1_macro": float(np.mean([r["f1"] for r in per])),
        "per_class": per,
        "confusion_matrix": {"labels": [str(c) for c in classes], "matrix": cm.tolist(), "rows": "true class", "cols": "predicted class"},
    }
    if probs is not None and len(t) and k >= 2:
        curves = []
        for c in (range(1, 2) if k == 2 else range(k)):
            fpr, tpr, auc = roc(t == c, np.asarray(probs)[:, c])
            curves.append({"class": classes[c], "fpr": fpr, "tpr": tpr, "auc": auc})
        out["roc"] = curves
        out["auc"] = float(np.mean([cv["auc"] for cv in curves if cv["auc"] is not None])) if any(cv["auc"] is not None for cv in curves) else None
    return out


def roc(positive: np.ndarray, score: np.ndarray) -> tuple[list[float], list[float], float | None]:
    """The ROC curve (all thresholds) and its area by the trapezoid rule; AUC is None with one class only."""
    pos, neg = int(positive.sum()), int((~positive).sum())
    if pos == 0 or neg == 0:
        return [0.0, 1.0], [0.0, 1.0], None
    order = np.argsort(-score, kind="mergesort")
    s, y = score[order], positive[order]
    fpr, tpr = [0.0], [0.0]
    tp = fp = 0
    for i in range(len(s)):
        if y[i]:
            tp += 1
        else:
            fp += 1
        if i == len(s) - 1 or s[i + 1] != s[i]:
            fpr.append(fp / neg)
            tpr.append(tp / pos)
    auc = float(np.trapezoid(tpr, fpr))
    return fpr, tpr, auc


def regression_metrics(truth: np.ndarray, pred: np.ndarray) -> dict[str, Any]:
    err = pred - truth
    ss_res = float(np.sum(err**2))
    ss_tot = float(np.sum((truth - truth.mean()) ** 2))
    return {
        "task": "regression",
        "rows": int(len(truth)),
        "mse": float(np.mean(err**2)),
        "mae": float(np.mean(np.abs(err))),
        "r2": 1.0 - ss_res / ss_tot if ss_tot > 0 else None,
        "scatter": {"truth": truth.tolist()[:500], "predicted": pred.tolist()[:500]},
    }


def _evaluate_one(ctx: HybridContext, model: dict[str, Any], splits: dict[str, Any], split: str) -> dict[str, Any]:
    X, raw = splits[split]
    if not len(raw):
        raise ValueError(f"the {split} split is empty; give the Dataset node a {split} share")
    got = predict_rows(ctx, model, X)
    if "labels" in got:
        return classification_metrics(raw, got["labels"], got.get("probs"), model.get("classes") or sorted(set(raw), key=str))
    return regression_metrics(np.array([float(v) for v in raw]), np.asarray(got["values"], dtype=float))


def decision_boundary(ctx: HybridContext, model: dict[str, Any], X: np.ndarray, raw: list[Any], grid: int) -> dict[str, Any]:
    """The model's prediction over a G×G grid spanning two features' range, with the rows it was shown."""
    if X.shape[1] != 2:
        raise ValueError(f"a decision boundary is drawn for exactly two features; this model has {X.shape[1]}")
    lo, hi = X.min(axis=0), X.max(axis=0)
    pad = (hi - lo) * 0.05 + 1e-9
    xs = np.linspace(lo[0] - pad[0], hi[0] + pad[0], grid)
    ys = np.linspace(lo[1] - pad[1], hi[1] + pad[1], grid)
    pts = np.array([[a, b] for b in ys for a in xs])
    got = predict_rows(ctx, model, pts)
    classes = model.get("classes") or []
    if "labels" in got:
        index = {json.dumps(c, sort_keys=True, default=str): i for i, c in enumerate(classes)}
        z = [index[json.dumps(v, sort_keys=True, default=str)] for v in got["labels"]]
    else:
        z = [float(v) for v in got["values"]]
    return {"x": xs.tolist(), "y": ys.tolist(), "z": np.array(z).reshape(grid, grid).tolist(), "classes": [str(c) for c in classes], "features": list(model.get("features") or [])[:2], "points": X.tolist()[:300], "labels": [str(v) for v in raw[:300]], "evaluations": grid * grid}


class Evaluate(NodeImpl):
    """Metrics of a model (and optionally a baseline) from real predictions on a held-out split."""

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        model = ctx.inputs.get("model")
        if not isinstance(model, dict) or "type" not in model:
            raise ValueError("Evaluate needs a trained Model on its model input")
        split = str(ctx.params.get("split", "test"))
        _, splits = split_xy(ctx, None, "Evaluate")
        metrics: dict[str, Any] = {"split": split, "model": model["type"], **_evaluate_one(ctx, model, splits, split)}
        base = ctx.inputs.get("baseline")
        if isinstance(base, dict) and base.get("type"):
            other = {"model": base.get("estimator", base["type"]), **_evaluate_one(ctx, base, splits, split)}
            metrics["baseline"] = other
            key = "accuracy" if metrics["task"] == "classification" else "mse"
            a, b = metrics.get(key), other.get(key)
            if a is not None and b is not None:
                better = (a > b) if key == "accuracy" else (a < b)
                tie = abs(a - b) < 1e-12
                metrics["comparison"] = {
                    "metric": key,
                    "quantum": a,
                    "classical": b,
                    "winner": "tie" if tie else ("quantum" if better else "classical"),
                    "note": f"on the same {split} split of {metrics['rows']} rows",
                }
        grid = int(ctx.params.get("boundary_grid", 0) or 0)
        if grid:
            X, raw = splits[split]
            metrics["decision_boundary"] = decision_boundary(ctx, model, X, raw, grid)
            ctx.log(f"decision boundary: {grid}×{grid} = {grid * grid} model evaluations")
        ctx.log(f"{metrics['model']} on {split}: " + (f"accuracy {metrics['accuracy']:.3f}" if metrics["task"] == "classification" else f"MSE {metrics['mse']:.5f}") + (f"; baseline {metrics['comparison']['classical']:.4g} ({metrics['comparison']['winner']} wins)" if "comparison" in metrics else ""))
        return {"metrics": metrics}


class Predict(NodeImpl):
    """A model's predictions for every row of a Table's split."""

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        model = ctx.inputs.get("model")
        if not isinstance(model, dict) or "type" not in model:
            raise ValueError("Predict needs a trained Model on its model input")
        split = str(ctx.params.get("split", "test"))
        if ctx.params.get("replay_model_steps"):
            X, raw = replayed(ctx, model, split)
        else:
            _, splits = split_xy(ctx, None, "Predict")
            X, raw = splits[split]
        got = predict_rows(ctx, model, X)
        out: dict[str, Any] = {"split": split, "rows": len(X)}
        if "labels" in got:
            out["labels"] = [v if isinstance(v, (str, int, float, bool)) else str(v) for v in got["labels"]]
            if got.get("probs") is not None:
                out["scores"] = np.round(np.asarray(got["probs"]), 6).tolist()
                out["classes"] = model.get("classes")
        else:
            out["values"] = [float(v) for v in got["values"]]
        return {"predictions": out}


def replayed(ctx: HybridContext, model: dict[str, Any], split: str) -> tuple[np.ndarray, list[Any]]:
    """Raw rows (a deployed predictor's input) through the model's own recorded preprocessing."""
    from .preprocess import apply_step

    if ctx.inputs.get("data") is None:
        raise ValueError("Predict needs a Table on its data input")
    table = TableData.of(ctx.inputs["data"])
    frame = table.frames(ctx.load_table)[split]
    steps = list((model.get("table") or {}).get("steps") or [])
    base = list((model.get("table") or {}).get("base_features") or model.get("features") or [])
    missing = [c for c in base if c not in frame.column_names]
    if missing:
        raise DataError(f"the rows lack the column(s) this model was trained on: {missing} (it takes {base})")
    for step in steps:
        frame = apply_step(frame, step, "predict")
    features = list(model.get("features") or [])
    return matrix(frame, features), [None] * frame.num_rows


class LoadModel(NodeImpl):
    """A saved Model artifact, pinned by the server when the graph is built."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        if not params.get("artifact_id"):
            return ["Pick a model artifact (from a training run's artifacts)."]
        err = (params.get("resolved") or {}).get("error")
        return [str(err)] if err else []

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        resolved = ctx.params.get("resolved") or {}
        model = resolved.get("model")
        if not isinstance(model, dict):
            raise DataError(resolved.get("error") or "this Load model node is not pinned to a stored model (the server resolves it when the graph is built)")
        return {"model": model}


class LoadParams(NodeImpl):
    """Trained parameters saved as an artifact, pinned by the server when the graph is built."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        if not params.get("artifact_id"):
            return ["Pick a parameters artifact (a training run's trained parameters)."]
        err = (params.get("resolved") or {}).get("error")
        return [str(err)] if err else []

    def run_classical(self, ctx: ClassicalContext) -> dict[str, Any]:
        resolved = ctx.params.get("resolved") or {}
        if "params" not in resolved:
            raise DataError(resolved.get("error") or "this Load parameters node is not pinned to stored parameters (the server resolves it when the graph is built)")
        return {"params": resolved["params"]}


# -- the work a training stage will do (for the pre-run preview) -------------------------------------------

TRAINERS = {"vqc", "qnn_regressor", "hybrid_head", "qsvm", "quantum_kernel"}
_BUILDERS = {
    "angle_encoder": AngleEncoder,
    "basis_encoder": BasisEncoder,
    "zz_feature_map": ZZFeatureMap,
    "real_amplitudes": RealAmplitudes,
    "efficient_su2": EfficientSU2,
    "strongly_entangling": StronglyEntangling,
}


def _theta_count(ir: dict[str, Any], path: str, params: dict[str, Any], n: int) -> int | None:
    """Trainable parameters of a model's ansatz: its slot's subroutine, or the node's default."""
    edge = next((e for e in ir.get("edges", []) if e["to"]["node"] == path and e["to"]["port"] == "ansatz"), None)
    if edge is None:
        reps = int(params.get("reps", 3 if ir["nodes"][path]["type"] == "vqc" else 2))
        return n * (reps + 1)
    sub = ir["nodes"].get(edge["from"]["node"], {})
    builder = _BUILDERS.get(sub.get("type", ""))
    if builder is None:
        return None
    frag = builder.build(builder.__new__(builder), int(sub.get("params", {}).get("n", n)), sub.get("params", {}))
    return int(frag.symbols.get("theta", 0))


def _train_rows(ir: dict[str, Any], path: str) -> tuple[int | None, bool, int | None]:
    """Training rows reaching a node's data input (by following Table edges to the Dataset), whether the
    count is exact (no row-changing step on the way), and the number of classes."""
    node, exact = path, True
    for _ in range(64):
        edge = next((e for e in ir.get("edges", []) if e["to"]["node"] == node and e["to"]["port"] == "data"), None)
        if edge is None:
            return None, False, None
        src = ir["nodes"].get(edge["from"]["node"], {})
        if src.get("type") == "dataset":
            p = src.get("params", {})
            res = p.get("resolved") or {}
            rows = res.get("rows")
            if rows is None:
                return None, False, None
            sub = p.get("subsample") or {}
            if sub.get("rows"):
                rows = min(rows, int(sub["rows"]))
            elif sub.get("fraction"):
                rows = int(round(rows * float(sub["fraction"])))
            share = float((p.get("split") or {}).get("train", 0.7))
            label = p.get("label")
            classes = next((c.get("distinct") for c in res.get("columns", []) if c.get("name") == label), None)
            return int(round(rows * share)), exact, classes
        if src.get("type") in ("balance", "impute"):
            exact = False
        node = edge["from"]["node"]
    return None, False, None


def training_work(ir: dict[str, Any], stage: dict[str, Any]) -> dict[str, Any] | None:
    """An upper bound on the circuit evaluations a QML training stage runs (exact arithmetic on the IR)."""
    path = stage["nodes"][0]
    entry = ir["nodes"][path]
    kind = entry.get("type")
    if kind not in TRAINERS:
        return None
    p = entry.get("params", {})
    n = int(p.get("n", 2))
    rows, exact, classes = _train_rows(ir, path)
    if rows is None:
        return None
    if kind in ("qsvm", "quantum_kernel"):
        m = min(rows, int(p.get("max_train", 120)))
        circuits = m * (m - 1) // 2
        return {"circuits": circuits, "shots_each": int(p.get("shots", 2048)), "exact": exact and rows <= int(p.get("max_train", 120)), "basis": f"{m} training rows → {m}·({m}−1)/2 = {circuits} kernel circuits of {int(p.get('shots', 2048))} shots (validation adds rows × {m})"}
    k = _theta_count(ir, path, p, n)
    if k is None:
        return None
    if kind == "hybrid_head":
        k += (classes or 2) * n + (classes or 2)
    batch = int(p.get("batch_size", 0) or 0)
    per_call = min(rows, batch) if batch else rows
    iters = int(p.get("max_iters", 150))
    method = str(p.get("optimizer", "cobyla"))
    calls = {"cobyla": 1, "spsa": 3}.get(method, 2 * k + 1)  # gradient methods: 2 evaluations per parameter + 1
    models = (classes if kind == "vqc" and classes and classes > 2 else 1)
    evaluations = iters * calls * per_call * models * (n if kind == "hybrid_head" else 1)
    return {
        "circuit_evaluations": evaluations,
        "exact": False,
        "basis": f"at most {iters} iterations × ~{calls} objective call(s) ({method}, {k} parameters) × {per_call} rows"
        + (f" × {models} one-vs-rest classifiers" if models > 1 else "")
        + (f" × {n} observables" if kind == "hybrid_head" else "")
        + ("" if exact else "; rows approximate (a balancing or dropping step changes them)"),
    }
