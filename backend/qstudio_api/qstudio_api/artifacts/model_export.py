"""A trained model as a file that runs without the platform: Qiskit, PennyLane or OpenQASM 3.

The scripts carry everything the model needs:
* the circuit (feature map and ansatz) with the trained parameters bound and
  the features left as inputs;
* the readout and the decision rule;
* the classes;
* the preprocessing the model's training data went through, with the values
  fitted on its training split, replayed by ``preprocess(row)``.

``predict(row)`` returns the label (or value) for one row of raw features,
computing exact expectation values on a local statevector simulator. QSVM
models need their training rows at prediction time, so they are exported with
the rows included.

OpenQASM 3 holds the circuit only: the trained parameters bound, ``x`` (and
``xx``) as ``input`` angles, and the rest of the model as a header comment.
"""

from __future__ import annotations

import json
from typing import Any

from qiskit import qasm3

from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_nodes.fragment import Fragment
from qstudio_nodes.library.qml import circuit_of, kernel_circuit

FORMATS = ("qiskit", "pennylane", "qasm3")
QUANTUM_MODELS = ("vqc", "qnn_regressor", "hybrid_head", "qsvm")


class ExportError(ValueError):
    pass


# Replays the model's recorded preprocessing on one row of raw features (a dict: column -> value).
_PREPROCESS = '''
def _expand(row):
    """List-valued features (arrays, image pixels) become one value per element: name_0, name_1, …"""
    out = {}
    for k, v in row.items():
        if isinstance(v, (list, tuple)):
            for i, e in enumerate(v):
                out[f"{k}_{i}"] = float(e)
        else:
            out[k] = v
    return out


def preprocess(row):
    """The model's input features for one raw row, after every step it was trained with."""
    r = _expand(dict(row))
    for step in STEPS:
        op = step["op"]
        if op in ("standardize", "minmax_angle", "pca"):
            cols = _expand_names(r, step["columns"], step["names_in"])
            v = np.array([float(r[c]) for c in cols])
            if op == "standardize":
                out = (v - np.array(step["mean"])) / np.array(step["scale"])
            elif op == "minmax_angle":
                span = np.array(step["max"]) - np.array(step["min"])
                span[span == 0] = 1.0
                out = np.clip(step["lo"] + (v - np.array(step["min"])) / span * (step["hi"] - step["lo"]), step["lo"], step["hi"])
            else:
                out = (v - np.array(step["mean"])) @ np.array(step["components"]).T
            for c in set(cols) | set(step["columns"]):
                r.pop(c, None)
            r.update(dict(zip(step["names_out"], out.tolist())))
        elif op == "select_features":
            r = {k: r[k] for k in step["keep"] if k in r}
        elif op == "one_hot":
            for col, cats in step["categories"].items():
                value = r.pop(col, None)
                for c in cats:
                    r[f"{col}={c}"] = 1.0 if value == c else 0.0
        elif op == "impute":
            for col, fill in step.get("fill", {}).items():
                if r.get(col) is None or (isinstance(r[col], float) and math.isnan(r[col])):
                    r[col] = fill
        # balance only resamples training rows: nothing to do for a prediction
    return [float(r[f]) for f in FEATURES]


def _expand_names(r, columns, names_in):
    return [n for n in names_in if n in r] if all(n in r for n in names_in) else columns


def zz_terms(x):
    """The ZZ feature map's pairwise terms (π − x_i)(π − x_j), pairs i < j in order."""
    return [(math.pi - x[i]) * (math.pi - x[j]) for i in range(len(x)) for j in range(i + 1, len(x))]
'''


def _header(model: dict[str, Any], comment: str = "#") -> str:
    lines = [
        f"Trained {model['type']} model, exported from Qaulium Studio.",
        f"Decision: {model.get('decision', '')}",
        f"Classes: {model.get('classes')}" if model.get("classes") else f"Target range: {model.get('target_range')}",
        f"Input features (after preprocessing): {model.get('features')}",
    ]
    src = ((model.get("table") or {}).get("source") or {})
    if src:
        lines.append(f"Trained on dataset {src.get('dataset_id')}@{src.get('version')} (sha256 {str(src.get('sha256', ''))[:16]}…)")
    return "\n".join(f"{comment} {line}" for line in lines)


def _constants(model: dict[str, Any]) -> str:
    table = model.get("table") or {}
    consts = {
        "MODEL_TYPE": model["type"],
        "N": int(model["n"]),
        "READOUT": int(model.get("readout", 0)),
        "CLASSES": model.get("classes"),
        "FEATURES": model.get("features"),
        "STEPS": table.get("steps") or [],
        "THETAS": model.get("thetas") or ([model["theta"]] if model.get("theta") else []),
        "TARGET_RANGE": model.get("target_range"),
        "HEAD": model.get("head"),
    }
    if model["type"] == "qsvm":
        consts.update(TRAIN_X=model["train_x"], TRAIN_Y=model["train_y"], TRAIN_KERNEL=model["train_kernel"], C=model["C"], SHOTS=None)
    return "\n".join(f"{k} = json.loads({json.dumps(json.dumps(v))})" for k, v in consts.items())


def _circuit(model: dict[str, Any]) -> tuple[Fragment, Fragment]:
    """The model's circuit (feature map then ansatz; for QSVM the compute-uncompute kernel circuit) and its feature map."""
    fm, _, frag = circuit_of(model)
    if model["type"] == "qsvm":
        k = kernel_circuit(fm)
        return Fragment(k.num_qubits, ops=[op for op in k.ops if op["op"] != "measure"], symbols=dict(k.symbols), subs=dict(k.subs)), fm
    return frag, fm


_PREDICT_QISKIT = '''

def _bind(values):
    return qc.assign_parameters({p: values[p.vector.name][p.index] for p in qc.parameters})


def _features(x):
    values = {"x": list(x)}
    if "xx" in {p.vector.name for p in qc.parameters}:
        values["xx"] = zz_terms(list(x))
    return values


def _z(values, qubit):
    label = ["I"] * N
    label[N - 1 - qubit] = "Z"
    return float(Statevector(_bind(values)).expectation_value(SparsePauliOp("".join(label))).real)


def predict(row):
    """The label (or value) for one row of raw features: a dict of column -> value."""
    x = preprocess(row)
    if MODEL_TYPE == "vqc":
        scores = [(1 - _z({**_features(x), "theta": t}, READOUT)) / 2 for t in THETAS]
        return CLASSES[1 if scores[0] > 0.5 else 0] if len(CLASSES) == 2 and len(scores) == 1 else CLASSES[int(np.argmax(scores))]
    if MODEL_TYPE == "qnn_regressor":
        z = _z({**_features(x), "theta": THETAS[0]}, READOUT)
        return TARGET_RANGE[0] + (1 - z) / 2 * (TARGET_RANGE[1] - TARGET_RANGE[0])
    if MODEL_TYPE == "hybrid_head":
        feats = np.array([_z({**_features(x), "theta": THETAS[0]}, q) for q in range(N)])
        logits = np.array(HEAD["W"]) @ feats + np.array(HEAD["b"])
        return CLASSES[int(np.argmax(logits))]
    if MODEL_TYPE == "qsvm":
        from sklearn.svm import SVC

        def fidelity(a, b):
            values = {"x": list(a), "y": list(b)}
            names = {p.vector.name for p in qc.parameters}
            if "xx" in names:
                values["xx"], values["yy"] = zz_terms(list(a)), zz_terms(list(b))
            return float(abs(Statevector(_bind(values)).data[0]) ** 2)

        svc = SVC(kernel="precomputed", C=C).fit(np.array(TRAIN_KERNEL), np.array(TRAIN_Y))
        k = np.array([[fidelity(x, t) for t in TRAIN_X]])
        return CLASSES[int(svc.predict(k)[0])]
    raise ValueError(MODEL_TYPE)


if __name__ == "__main__":
    print("Features this model takes (raw columns):", sorted({c for s in STEPS for c in s.get("features_in", [])}) or FEATURES)
    print("Example: predict({<column>: <value>, ...})")
'''


def export_model(model: dict[str, Any], fmt: str) -> tuple[str, str, str]:
    """(filename, media type, text) of a model export."""
    if model.get("type") not in QUANTUM_MODELS:
        raise ExportError(f"a {model.get('type')} model has no circuit to export (a classical baseline is refitted from its dataset)")
    if fmt not in FORMATS:
        raise ExportError(f"format must be one of {', '.join(FORMATS)}")
    frag, _ = _circuit(model)
    stem = f"{model['type']}-model"
    if fmt == "qasm3":
        qc, _ = fragment_to_circuit(frag)
        thetas = model.get("thetas") or ([model["theta"]] if model.get("theta") else [])
        if thetas and model["type"] != "qsvm":
            qc = qc.assign_parameters({p: thetas[0][p.index] for p in qc.parameters if p.vector.name == "theta"})
        note = ""
        if len(thetas) > 1:
            note = f"\n// One-vs-rest: this file binds the first classifier's parameters ({model['classes'][0]!r}); the others are in the Qiskit or PennyLane export."
        return f"{stem}.qasm", "text/plain", _header(model, "//") + note + "\n" + qasm3.dumps(qc)
    if fmt == "qiskit":
        _, source = fragment_to_circuit(frag)
        text = "\n".join(
            [
                _header(model),
                "# Run: pip install qiskit numpy scikit-learn  (scikit-learn for QSVM models only)",
                "import json",
                "import math",
                "",
                "import numpy as np",
                "from qiskit.quantum_info import SparsePauliOp, Statevector",
                "",
                source.split("\n", 1)[1] if source.startswith("#") else source,
                "",
                _constants(model),
                _PREPROCESS,
                _PREDICT_QISKIT,
            ]
        )
        return f"{stem}.py", "text/x-python", text
    return f"{stem}-pennylane.py", "text/x-python", _pennylane(model, frag)


def _pennylane(model: dict[str, Any], frag: Fragment) -> str:
    from qstudio_compile.pennylane_adapter import _Walker, check_supported

    check_supported(frag)
    n = frag.num_qubits
    walker = _Walker()
    walker.body(frag, list(range(n)), [str(w) for w in range(n)], None, "    ", emit=True)
    kind = model["type"]
    if kind == "qsvm":
        qnode = ["@qml.qnode(dev)", "def circuit(params):", *walker.lines, f"    return qml.probs(wires={list(range(n))})"]
    else:
        qnode = ["@qml.qnode(dev)", "def circuit(params, qubit):", *walker.lines, "    return qml.expval(qml.PauliZ(qubit))"]
    predict = '''

def _params(x, extra):
    p = {"x": list(x), **extra}
    p["xx"] = zz_terms(list(x))
    return p


def predict(row):
    """The label (or value) for one row of raw features: a dict of column -> value."""
    x = preprocess(row)
    if MODEL_TYPE == "vqc":
        scores = [(1 - float(circuit(_params(x, {"theta": t}), READOUT))) / 2 for t in THETAS]
        return CLASSES[1 if scores[0] > 0.5 else 0] if len(CLASSES) == 2 and len(scores) == 1 else CLASSES[int(np.argmax(scores))]
    if MODEL_TYPE == "qnn_regressor":
        z = float(circuit(_params(x, {"theta": THETAS[0]}), READOUT))
        return TARGET_RANGE[0] + (1 - z) / 2 * (TARGET_RANGE[1] - TARGET_RANGE[0])
    if MODEL_TYPE == "hybrid_head":
        feats = np.array([float(circuit(_params(x, {"theta": THETAS[0]}), q)) for q in range(N)])
        return CLASSES[int(np.argmax(np.array(HEAD["W"]) @ feats + np.array(HEAD["b"])))]
    if MODEL_TYPE == "qsvm":
        from sklearn.svm import SVC

        def fidelity(a, b):
            p = {"x": list(a), "y": list(b), "xx": zz_terms(list(a)), "yy": zz_terms(list(b))}
            return float(circuit(p)[0])

        svc = SVC(kernel="precomputed", C=C).fit(np.array(TRAIN_KERNEL), np.array(TRAIN_Y))
        return CLASSES[int(svc.predict(np.array([[fidelity(x, t) for t in TRAIN_X]]))[0])]
    raise ValueError(MODEL_TYPE)
'''
    return "\n".join(
        [
            _header(model),
            "# Run: pip install pennylane numpy scikit-learn  (scikit-learn for QSVM models only)",
            "# Wires follow Qiskit's numbering: wire 0 is qubit 0.",
            "import json",
            "import math",
            "",
            "import numpy as np",
            "import pennylane as qml",
            "",
            *walker.subs,
            f'dev = qml.device("default.qubit", wires={n})',
            "",
            "",
            *qnode,
            "",
            _constants(model),
            _PREPROCESS,
            predict,
        ]
    )

