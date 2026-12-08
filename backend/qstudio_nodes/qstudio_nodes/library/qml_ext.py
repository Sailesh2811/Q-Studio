"""Phase 2.2 Part C, Tier 1: trainable quantum kernels, Pegasos QSVC and estimator/sampler QNN classifiers.

* ``TrainableKernel``: a feature map with trainable angles ``theta`` (next to the features ``x``), trained to maximise
  kernel-target alignment on the training rows; the trained map is then an ordinary fidelity kernel, and the node
  outputs a QSVM model (``type: qsvm``) that Evaluate and Predict already read.
* ``PegasosQSVC`` (Gentinetta, Thomsen, Sutter, Woerner; Pegasos by Shalev-Shwartz et al.): a kernelised
  sub-gradient SVM on the fidelity kernel, without a quadratic-programming solver.
* ``QNNClassifier``: an estimator-style QNN (class scores are expectation values <Z_c>) or a sampler-style QNN (class
  probabilities from the measured distribution, bitstring b in class int(b) mod C), trained by cross-entropy; it
  reports a parameter-shift versus finite-difference check of its output Jacobian.

Exact fidelities and probabilities use expectation values of Z-strings (``evaluate``): exact on statevector
backends, estimated from shots on the others.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..base import HybridContext, NodeImpl
from ..data import encode_labels
from ..fragment import Fragment, sym
from .core import bind_symbols
from .optimizers import gradient
from .qml import (
    _cap,
    _loop,
    _opt,
    angle_map,
    compose,
    feature_bindings,
    kernel_matrix,
    real_amplitudes_ansatz,
    split_xy,
    table_summary,
    uses_symbol,
    zz_map,
)
from .variational import optimize, pauli, require_symbol


def z_strings(n: int) -> list[tuple[int, ...]]:
    """Every subset S of the qubits, as a tuple (the empty one is the identity)."""
    return [tuple(q for q in range(n) if (mask >> q) & 1) for mask in range(2**n)]


def z_label(n: int, s: tuple[int, ...]) -> str:
    return pauli(n, {q: "Z" for q in s}) if s else "I" * n


def probabilities_from_z(n: int, values: list[float]) -> np.ndarray:
    """p(b) = 2^-n sum_S (-1)^(b . S) <Z_S>, b and S as integers over the qubits (qubit q is bit q)."""
    z = np.asarray(values, dtype=float)
    p = np.zeros(2**n)
    for b in range(2**n):
        signs = np.array([(-1) ** bin(b & mask).count("1") for mask in range(2**n)])
        p[b] = float(signs @ z) / 2**n
    return np.clip(p, 0.0, 1.0)


def _zero_projector_value(values: list[float], n: int) -> float:
    return float(sum(values)) / 2**n


def fidelity_circuit(fm: Fragment) -> Fragment:
    """U(x) then U(y)^dagger (unmeasured): <0|...|0> squared is the fidelity kernel."""
    from .qml import _inverse, _renamed

    right = _renamed(_renamed(_renamed(fm, "x", "y"), "xx", "yy"), "xp", "yp")
    return compose(fm.num_qubits, [("left", fm), ("right_dagger", _inverse(right))])


def exact_kernel(ctx_evaluate: Any, fm: Fragment, A: np.ndarray, B: np.ndarray | None, theta: list[float] | None = None) -> np.ndarray:
    """K[i, j] = |<phi(B_j)|phi(A_i)>|^2 as the expectation of the |0...0> projector (2^n Z-strings)."""
    n = fm.num_qubits
    circ = fidelity_circuit(fm)
    labels = [z_label(n, s) for s in z_strings(n)]
    symmetric = B is None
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
            bind = dict(feature_bindings(fm, a))
            right = feature_bindings(fm, b)
            bind["y"] = right["x"]
            for k_, v in (("xx", "yy"), ("xp", "yp")):
                if k_ in right:
                    bind[v] = right[k_]
            if theta is not None:
                bind["theta"] = theta
            K[i, j] = min(1.0, max(0.0, _zero_projector_value(ctx_evaluate(circ, bind, labels), n)))
    return K


def alignment(K: np.ndarray, y: np.ndarray) -> float:
    """Kernel-target alignment <K, y y^T>_F / (||K||_F ||y y^T||_F), y in {-1, +1}."""
    yy = np.outer(y, y)
    return float(np.sum(K * yy) / (np.linalg.norm(K) * np.linalg.norm(yy)))


def default_trainable_map(n: int, layers: int = 2) -> Fragment:
    """Data re-uploading with trainable rotations: per layer, RY(x_q) on every qubit, then trainable RZ and RY on every
    qubit and a CZ chain. With every theta at 0 it is already a usable (angle-encoding-like) kernel; training then
    reshapes it."""
    f = Fragment(n)
    k = 0
    for _ in range(layers):
        for q in range(n):
            f.g("ry", q, params=[sym("x", q)])
        for q in range(n):
            f.g("rz", q, params=[sym("theta", k)]).g("ry", q, params=[sym("theta", k + 1)])
            k += 2
        for q in range(n - 1):
            f.g("cz", q, q + 1)
    f.symbols = {"x": n, "theta": k}
    return f


def _binary_labels(raw: list[Any], classes: list[Any], what: str) -> np.ndarray:
    if len(classes) != 2:
        raise ValueError(f"{what} is a binary classifier; the label has {len(classes)} classes (filter the rows to two)")
    return np.where(encode_labels(raw, classes) == 1, 1.0, -1.0)


class TrainableKernel(NodeImpl):
    """Train a feature map's angles to align the fidelity kernel with the labels, then fit an SVM on it."""

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        from sklearn.svm import SVC

        p = ctx.params
        n = int(p.get("n", 2))
        fm = ctx.operands.get("feature_map") or default_trainable_map(n)
        require_symbol(fm, "x", "feature_map")
        k = require_symbol(fm, "theta", "feature_map")
        table, splits = split_xy(ctx, n, "Trainable kernel")
        classes = table.classes or []
        X, raw = splits["train"]
        y = _binary_labels(raw, classes, "the trainable kernel")
        _cap(len(X), int(p.get("max_train", 80)), "the trainable kernel")
        rows = min(len(X), int(p.get("align_rows", 16)))
        pick = np.random.default_rng(ctx.seed).choice(len(X), rows, replace=False)
        Xa, ya = X[pick], y[pick]

        def loss(theta: np.ndarray) -> float:
            return -alignment(exact_kernel(ctx.evaluate, fm, Xa, None, [float(t) for t in theta]), ya)

        x0 = np.zeros(k)
        before = -loss(x0)
        res = optimize(loss, x0, **_opt(ctx))
        theta = [float(t) for t in res.x]
        trained = _bind_deep(fm, theta)
        shots = int(p.get("shots", 2048))
        K = kernel_matrix(ctx.sample, trained, X, None, shots, symmetric=True)
        C = float(p.get("C", 1.0))
        yi = encode_labels(raw, classes)
        svc = SVC(kernel="precomputed", C=C).fit(K, yi)
        model = {
            "type": "qsvm",
            "n": n,
            "feature_map": trained.to_json(),
            "classes": classes,
            "C": C,
            "shots": shots,
            "train_x": X.tolist(),
            "train_y": yi.tolist(),
            "train_kernel": K.tolist(),
            "decision": "scikit-learn SVC on the trained fidelity kernel (precomputed)",
            "features": table.features,
            "table": table_summary(table),
        }
        out = {"alignment_before": before, "alignment_after": -res.value, "theta": theta, "accuracy": float(np.mean(svc.predict(K) == yi)), "rows_aligned": rows}
        ctx.log(f"kernel-target alignment {before:.4f} -> {-res.value:.4f} on {rows} rows; training accuracy {out['accuracy']:.3f}")
        return {"weights": out, "kernel": {"matrix": K.tolist(), "labels": [str(v) for v in raw], "rows": len(X), "shots": shots}, "model": model, "loss": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)}}


def _bind_deep(frag: Fragment, theta: list[float]) -> Fragment:
    out = bind_symbols(frag, {"theta": theta})
    out.subs = {k: _bind_deep(v, theta) for k, v in frag.subs.items()}
    return out


# -- Pegasos QSVC -------------------------------------------------------------------------------------------


def pegasos(K: np.ndarray, y: np.ndarray, C: float, steps: int, seed: int | None) -> np.ndarray:
    """Kernelised Pegasos: at step t pick row i at random; if y_i (C / t) sum_j alpha_j y_j K_ij < 1, alpha_i += 1.
    The decision function is sum_j alpha_j y_j K(x_j, x) (no bias), as in Gentinetta et al.'s PegasosQSVC."""
    rng = np.random.default_rng(seed)
    alpha = np.zeros(len(y))
    for t in range(1, steps + 1):
        i = int(rng.integers(len(y)))
        if y[i] * C / t * float(np.sum(alpha * y * K[:, i])) < 1:
            alpha[i] += 1
    return alpha


class PegasosQSVC(NodeImpl):
    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        p = ctx.params
        n = int(p.get("n", 2))
        fm = ctx.operands.get("feature_map") or zz_map(n)
        require_symbol(fm, "x", "feature_map")
        table, splits = split_xy(ctx, n, "Pegasos QSVC")
        classes = table.classes or []
        X, raw = splits["train"]
        y = _binary_labels(raw, classes, "Pegasos QSVC")
        _cap(len(X), int(p.get("max_train", 120)), "Pegasos QSVC")
        shots = int(p.get("shots", 2048))
        K = kernel_matrix(ctx.sample, fm, X, None, shots, symmetric=True)
        C, steps = float(p.get("C", 1000.0)), int(p.get("steps", 500))
        alpha = pegasos(K, y, C, steps, ctx.seed)
        model = {
            "type": "pegasos_qsvc",
            "n": n,
            "feature_map": fm.to_json(),
            "classes": classes,
            "C": C,
            "steps": steps,
            "shots": shots,
            "alpha": alpha.tolist(),
            "train_x": X.tolist(),
            "train_y": y.tolist(),
            "decision": "sign(sum_j alpha_j y_j K(x_j, x)): class 1 when positive",
            "features": table.features,
            "table": table_summary(table),
        }
        scores = (alpha * y) @ K
        acc = float(np.mean(np.where(scores > 0, 1.0, -1.0) == y))
        sv = int(np.count_nonzero(alpha))
        ctx.log(f"Pegasos: {steps} steps, {sv} support vectors, training accuracy {acc:.3f}")
        return {"weights": {"accuracy": acc, "support_vectors": sv, "steps": steps}, "kernel": {"matrix": K.tolist(), "labels": [str(v) for v in raw], "rows": len(X), "shots": shots}, "model": model}


def pegasos_predict(ctx_sample: Any, model: dict[str, Any], X: np.ndarray) -> tuple[list[Any], np.ndarray]:
    fm = Fragment.from_json(model["feature_map"])
    Kx = kernel_matrix(ctx_sample, fm, X, np.array(model["train_x"]), int(model["shots"]), symmetric=False)
    scores = Kx @ (np.array(model["alpha"]) * np.array(model["train_y"]))
    p1 = 1.0 / (1.0 + np.exp(-np.clip(scores, -50, 50)))
    classes = model["classes"]
    return [classes[1] if s > 0 else classes[0] for s in scores], np.stack([1 - p1, p1], axis=1)


# -- QNN classifiers ----------------------------------------------------------------------------------------


def qnn_outputs(ctx_evaluate: Any, frag: Fragment, fm: Fragment, x: list[float], theta: list[float], kind: str, n: int, classes: int) -> np.ndarray:
    """Estimator: [<Z_c>] for c < classes. Sampler: the class probabilities sum_{b mod C = c} p(b)."""
    bind = {**feature_bindings(fm, x), "theta": theta}
    if kind == "expectation":
        return np.array(ctx_evaluate(frag, bind, [pauli(n, {c: "Z"}) for c in range(classes)]))
    subsets = z_strings(n)
    probs = probabilities_from_z(n, ctx_evaluate(frag, bind, [z_label(n, s) for s in subsets]))
    out = np.zeros(classes)
    for b, pb in enumerate(probs):
        out[b % classes] += pb
    return out


def class_probabilities(outputs: np.ndarray, kind: str, scale: float) -> np.ndarray:
    if kind == "expectation":
        z = -scale * outputs  # <Z_c> = -1 (qubit c in |1>) is a confident vote for class c
        e = np.exp(z - z.max())
        return e / e.sum()
    return np.clip(outputs, 1e-12, 1.0) / max(float(np.clip(outputs, 1e-12, 1.0).sum()), 1e-12)


def shift_rule_applies(frag: Fragment) -> bool:
    """Every theta enters exactly one rx/ry/rz/p rotation with coefficient 1 and no offset."""
    seen: dict[int, int] = {}

    def walk(f: Fragment) -> bool:
        for op in f.ops:
            for prm in op.get("p", []):
                if isinstance(prm, dict) and prm.get("sym") == "theta":
                    if op["op"] not in ("rx", "ry", "rz", "p") or float(prm.get("mul", 1.0)) != 1.0:
                        return False
                    seen[int(prm["i"])] = seen.get(int(prm["i"]), 0) + 1
        return all(walk(s) for s in f.subs.values())

    return walk(frag) and all(v == 1 for v in seen.values())


class QNNClassifier(NodeImpl):
    def table_accepts(self, params: dict[str, Any], port: str) -> tuple[int, str] | None:
        n = int(params.get("n", 2))
        return (n, f"QNN classifier (n={n}) encodes {n} features") if port == "data" else None

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        p = ctx.params
        n = int(p.get("n", 2))
        kind = str(p.get("output", "expectation"))
        if kind not in ("expectation", "probabilities"):
            raise ValueError("output must be expectation or probabilities")
        scale = float(p.get("scale", 3.0))
        fm = ctx.operands.get("feature_map") or angle_map(n)
        ansatz = ctx.operands.get("ansatz") or real_amplitudes_ansatz(n, int(p.get("reps", 2)))
        require_symbol(fm, "x", "feature_map")
        k = require_symbol(ansatz, "theta", "ansatz")
        if uses_symbol(fm, "theta"):
            raise ValueError("the feature map must not use theta (the ansatz's trainable symbol)")
        frag = compose(n, [("feature_map", fm), ("ansatz", ansatz)])
        table, splits = split_xy(ctx, n, "QNN classifier")
        classes = table.classes or []
        if len(classes) < 2:
            raise ValueError("a classifier needs a label with at least two classes")
        if kind == "expectation" and len(classes) > n:
            raise ValueError(f"the estimator QNN reads one qubit per class: {len(classes)} classes need n >= {len(classes)}")
        X, raw = splits["train"]
        y = encode_labels(raw, classes)
        rows = X.tolist()

        def loss(theta: np.ndarray) -> float:
            t = [float(v) for v in theta]
            ce = 0.0
            for x, c in zip(rows, y, strict=True):
                probs = class_probabilities(qnn_outputs(ctx.evaluate, frag, fm, x, t, kind, n, len(classes)), kind, scale)
                ce -= math.log(max(float(probs[int(c)]), 1e-12))
            return ce / len(rows)

        x0 = np.random.default_rng(ctx.seed).uniform(-math.pi / 4, math.pi / 4, k)
        # The QNN's outputs are expectation values, so the parameter-shift rule gives their exact Jacobian (when each
        # theta enters one rotation with coefficient 1); it is compared here with central finite differences.
        check: dict[str, Any] = {"rule_applies": shift_rule_applies(ansatz)}
        if check["rule_applies"]:
            jac_ps = np.stack([gradient(lambda t, i=i: float(qnn_outputs(ctx.evaluate, frag, fm, rows[0], [float(v) for v in t], kind, n, len(classes))[i]), x0, "parameter_shift") for i in range(len(classes))])
            jac_fd = np.stack([gradient(lambda t, i=i: float(qnn_outputs(ctx.evaluate, frag, fm, rows[0], [float(v) for v in t], kind, n, len(classes))[i]), x0, "finite_difference", h=1e-4) for i in range(len(classes))])
            check.update(max_abs_difference=float(np.max(np.abs(jac_ps - jac_fd))), parameters=k, outputs=len(classes))
        res = optimize(loss, x0, **_opt(ctx))
        model = {
            "type": "qnn_classifier",
            "n": n,
            "output": kind,
            "scale": scale,
            "feature_map": fm.to_json(),
            "ansatz": ansatz.to_json(),
            "theta": [float(v) for v in res.x],
            "classes": classes,
            "decision": "argmax of the class probabilities: softmax(-scale <Z_c>) (expectation) or the measured distribution folded by int(b) mod C (probabilities)",
            "features": table.features,
            "table": table_summary(table),
        }
        labels_, _ = qnn_classifier_predict(ctx.evaluate, model, X)
        acc = float(np.mean([a == b for a, b in zip(labels_, raw, strict=True)]))
        ctx.log(f"QNN ({kind}): cross-entropy {res.value:.4f}, training accuracy {acc:.3f}" + (f"; parameter shift vs finite differences: {check.get('max_abs_difference', 0):.2e}" if check["rule_applies"] else ""))
        return {
            "weights": {"values": model["theta"], "accuracy": acc, "gradient_check": check},
            "loss": {"value": res.value, "history": res.history, "evaluations": res.evaluations, **_loop(res)},
            "model": model,
        }


def qnn_classifier_predict(ctx_evaluate: Any, model: dict[str, Any], X: np.ndarray) -> tuple[list[Any], np.ndarray]:
    n = int(model["n"])
    fm = Fragment.from_json(model["feature_map"])
    ansatz = Fragment.from_json(model["ansatz"])
    frag = compose(n, [("feature_map", fm), ("ansatz", ansatz)])
    classes = model["classes"]
    probs = np.array([class_probabilities(qnn_outputs(ctx_evaluate, frag, fm, x, model["theta"], model["output"], n, len(classes)), model["output"], float(model["scale"])) for x in X.tolist()])
    return [classes[int(i)] for i in probs.argmax(axis=1)], probs

