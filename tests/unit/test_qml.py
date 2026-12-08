"""Phase 1.8 B-M2: the QML module. Feature maps and ansätze equal their
reference definitions; models train on real (sample) datasets; metrics equal
scikit-learn's; baselines run on the same split; Load model and Predict."""

from __future__ import annotations

import json
import math
import subprocess
import time
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from qiskit.quantum_info import Operator, Statevector

from conftest import ROOT
from qstudio_api.main import app
from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_nodes.library import qml
from qstudio_nodes.registry import default_registry

client = TestClient(app)
rng = np.random.default_rng(0)


def bound(frag: Any, values: dict[str, Any]) -> Any:
    qc, _ = fragment_to_circuit(frag)
    return qc.assign_parameters({p: values[p.vector.name][p.index] for p in qc.parameters})


# -- feature maps and ansätze ------------------------------------------------------------------------------


@pytest.mark.parametrize(("n", "ent"), [(2, "full"), (3, "full"), (3, "linear"), (4, "circular")])
def test_zz_feature_map_equals_qiskits(n: int, ent: str) -> None:
    from qiskit.circuit.library import zz_feature_map

    x = rng.uniform(0, math.pi, n)
    ours = bound(qml.zz_map(n, 2, ent), {"x": x, "xx": qml.zz_terms(x)})
    ref = zz_feature_map(n, reps=2, entanglement=ent)
    assert Operator(ours).equiv(Operator(ref.assign_parameters(dict(zip(ref.parameters, x, strict=True)))))


@pytest.mark.parametrize(("n", "ent"), [(3, "reverse_linear"), (3, "linear"), (4, "full")])
def test_efficient_su2_and_real_amplitudes_equal_qiskits(n: int, ent: str) -> None:
    from qiskit.circuit.library import efficient_su2, real_amplitudes

    th = rng.uniform(-1, 1, 2 * n * 4)
    ref = efficient_su2(n, reps=3, entanglement=ent)
    assert Operator(bound(qml.efficient_su2_ansatz(n, 3, ent), {"theta": th})).equiv(Operator(ref.assign_parameters(dict(zip(ref.parameters, th, strict=True)))))
    th = rng.uniform(-1, 1, n * 4)
    ref = real_amplitudes(n, reps=3, entanglement=ent)
    assert Operator(bound(qml.real_amplitudes_ansatz(n, 3, ent), {"theta": th})).equiv(Operator(ref.assign_parameters(dict(zip(ref.parameters, th, strict=True)))))


@pytest.mark.parametrize(("n", "layers"), [(2, 2), (3, 3), (4, 2)])
def test_strongly_entangling_layers_equal_pennylanes(n: int, layers: int) -> None:
    import pennylane as qp

    w = rng.uniform(-1, 1, (layers, n, 3))
    ours = Operator(bound(qml.strongly_entangling_ansatz(n, layers), {"theta": w.ravel()})).reverse_qargs().data
    ref = qp.matrix(qp.StronglyEntanglingLayers(w, wires=range(n)), wire_order=list(range(n)))
    i = np.argmax(np.abs(ref))
    assert np.allclose(ours * (ref.flat[i] / ours.flat[i]), ref, atol=1e-8)  # equal up to a global phase


def test_angle_and_basis_encoders() -> None:
    x = [0.3, 1.1, 2.0]
    sv = Statevector(bound(qml.angle_map(3, "ry"), {"x": x}))
    assert np.allclose(sv.probabilities_dict()["000"], np.prod([math.cos(v / 2) ** 2 for v in x]))
    basis = Statevector(bound(qml.basis_map(3), {"x": [1, 0, 1]}))
    assert basis.probabilities_dict(decimals=8) == pytest.approx({"101": 1.0})
    for node in ("angle_encoder", "basis_encoder", "zz_feature_map", "real_amplitudes", "efficient_su2", "strongly_entangling"):
        impl = default_registry().get(node)
        assert impl.manifest.unitary and impl.manifest.node_type.value == "subroutine"


def test_the_kernel_circuit_measures_the_exact_fidelity() -> None:
    n = 3
    fm = qml.zz_map(n, 2, "full")
    x, y = rng.uniform(0, math.pi, n), rng.uniform(0, math.pi, n)
    qc, _ = fragment_to_circuit(qml.kernel_circuit(fm))
    vals = {"x": x, "xx": qml.zz_terms(x), "y": y, "yy": qml.zz_terms(y)}
    qc = qc.assign_parameters({p: vals[p.vector.name][p.index] for p in qc.parameters}).remove_final_measurements(inplace=False)
    sx = Statevector(bound(fm, {"x": x, "xx": qml.zz_terms(x)}))
    sy = Statevector(bound(fm, {"x": y, "xx": qml.zz_terms(y)}))
    assert abs(Statevector(qc).data[0]) ** 2 == pytest.approx(abs(sy.inner(sx)) ** 2, abs=1e-12)


# -- metrics -------------------------------------------------------------------------------------------------


def test_classification_metrics_equal_scikit_learns() -> None:
    from sklearn import metrics as skm

    classes = ["a", "b", "c"]
    truth = list(rng.choice(classes, 80))
    probs = rng.dirichlet([1, 1, 1], 80)
    pred = [classes[i] for i in probs.argmax(axis=1)]
    got = qml.classification_metrics(truth, pred, probs, classes)
    assert got["accuracy"] == pytest.approx(skm.accuracy_score(truth, pred))
    assert got["precision_macro"] == pytest.approx(skm.precision_score(truth, pred, average="macro", zero_division=0))
    assert got["recall_macro"] == pytest.approx(skm.recall_score(truth, pred, average="macro", zero_division=0))
    assert got["f1_macro"] == pytest.approx(skm.f1_score(truth, pred, average="macro", zero_division=0))
    assert got["confusion_matrix"]["matrix"] == skm.confusion_matrix(truth, pred, labels=classes).tolist()
    y = np.array([classes.index(t) for t in truth])
    for curve in got["roc"]:
        c = classes.index(curve["class"])
        assert curve["auc"] == pytest.approx(skm.roc_auc_score(y == c, probs[:, c]))
    binary = qml.classification_metrics(["n", "p", "p", "n", "p"], ["n", "p", "n", "n", "p"], np.array([[0.9, 0.1], [0.2, 0.8], [0.6, 0.4], [0.7, 0.3], [0.1, 0.9]]), ["n", "p"])
    assert binary["auc"] == pytest.approx(skm.roc_auc_score([0, 1, 1, 0, 1], [0.1, 0.8, 0.4, 0.3, 0.9]))


def test_regression_metrics_equal_scikit_learns() -> None:
    from sklearn import metrics as skm

    t, p = rng.normal(size=50), rng.normal(size=50)
    got = qml.regression_metrics(t, p)
    assert got["mse"] == pytest.approx(skm.mean_squared_error(t, p))
    assert got["mae"] == pytest.approx(skm.mean_absolute_error(t, p))
    assert got["r2"] == pytest.approx(skm.r2_score(t, p))


# -- models, end to end -----------------------------------------------------------------------------------------


def e(a: str, ap: str, b: str, bp: str) -> dict[str, str]:
    return {"source": a, "sourcePort": ap, "target": b, "targetPort": bp}


def sample(name: str, label: str, **params: Any) -> dict[str, Any]:
    return {"id": "d", "type": "dataset", "params": {"sample": name, "label": label, "split": {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": params.pop("stratify", True), "seed": 3}, **params}}


def run(nodes: list[dict[str, Any]], edges: list[dict[str, str]], seed: int = 7) -> dict[str, Any]:
    g = {"schema": "qstudio-graph/v0.3", "name": "qml", "nodes": nodes, "edges": edges}
    r = client.post("/runs", json={"graph": g, "backends": ["menos"], "conditions": {"menos": {"seed": seed}}})
    assert r.status_code == 200, r.text
    for _ in range(2400):
        rec = client.get(f"/runs/{r.json()['run_id']}").json()
        if rec["status"] in ("succeeded", "failed"):
            assert rec["status"] == "succeeded", rec.get("error")
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def out(rec: dict[str, Any], node: str, port: str) -> Any:
    """A node's output, consumed downstream or not (stage outputs hold every one)."""
    return next(s["outputs"][f"{node}.{port}"] for s in rec["result"]["stages"] if f"{node}.{port}" in (s.get("outputs") or {}))


def test_vqc_one_vs_rest_on_iris_with_a_baseline_on_the_same_split() -> None:
    rec = run(
        [sample("iris", "species"), {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "v", "type": "vqc", "params": {"n": 4, "reps": 1, "max_iters": 12}}, {"id": "b", "type": "classical_baseline", "params": {}}, {"id": "ev", "type": "evaluate", "params": {}}],
        [e("d", "data", "s", "data"), e("s", "data", "v", "data"), e("s", "data", "b", "data"), e("v", "model", "ev", "model"), e("b", "model", "ev", "baseline"), e("s", "data", "ev", "data")],
    )
    model = out(rec, "v", "model")
    assert model["strategy"] == "one_vs_rest" and len(model["thetas"]) == 3 and model["classes"] == ["setosa", "versicolor", "virginica"]
    json.dumps(model)  # plain JSON: no pickled objects
    metrics = out(rec, "ev", "metrics")
    assert metrics["split"] == "test" and metrics["rows"] == 30 and len(metrics["confusion_matrix"]["matrix"]) == 3
    assert sum(map(sum, metrics["confusion_matrix"]["matrix"])) == 30
    comp = metrics["comparison"]
    assert comp["winner"] in ("quantum", "classical", "tie") and comp["classical"] == metrics["baseline"]["accuracy"]
    iterations = [ev for ev in rec["events"] if ev["type"] == "iteration"]
    assert any("batch_accuracy[setosa]" in (ev.get("metrics") or {}) for ev in iterations)


def test_qsvm_and_kernel_on_breast_cancer_with_a_decision_boundary() -> None:
    rec = run(
        [
            sample("breast_cancer", "diagnosis", subsample={"rows": 60, "seed": 1}),
            {"id": "p", "type": "pca", "params": {"n_components": 2}},
            {"id": "s", "type": "minmax_angle", "params": {}},
            {"id": "q", "type": "qsvm", "params": {"n": 2, "shots": 256}},
            {"id": "ev", "type": "evaluate", "params": {"boundary_grid": 5}},
        ],
        [e("d", "data", "p", "data"), e("p", "data", "s", "data"), e("s", "data", "q", "data"), e("q", "model", "ev", "model"), e("s", "data", "ev", "data")],
    )
    kernel = np.array(out(rec, "q", "kernel")["matrix"])
    assert np.allclose(kernel, kernel.T) and np.allclose(np.diag(kernel), 1) and kernel.min() >= 0 and kernel.max() <= 1
    metrics = out(rec, "ev", "metrics")
    boundary = metrics["decision_boundary"]
    assert len(boundary["z"]) == 5 and len(boundary["z"][0]) == 5 and boundary["evaluations"] == 25
    assert out(rec, "q", "model")["type"] == "qsvm" and metrics["auc"] is not None


def test_qnn_regression_on_diabetes_and_hybrid_head_on_wine() -> None:
    rec = run(
        [sample("diabetes", "progression", stratify=False), {"id": "p", "type": "pca", "params": {"n_components": 2}}, {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "r", "type": "qnn_regressor", "params": {"n": 2, "reps": 1, "max_iters": 10}}, {"id": "b", "type": "classical_baseline", "params": {"model": "ridge"}}, {"id": "ev", "type": "evaluate", "params": {}}],
        [e("d", "data", "p", "data"), e("p", "data", "s", "data"), e("s", "data", "r", "data"), e("s", "data", "b", "data"), e("r", "model", "ev", "model"), e("b", "model", "ev", "baseline"), e("s", "data", "ev", "data")],
    )
    m = out(rec, "ev", "metrics")
    assert m["task"] == "regression" and m["mse"] > 0 and m["comparison"]["metric"] == "mse"
    rec = run(
        [sample("wine", "cultivar"), {"id": "p", "type": "pca", "params": {"n_components": 3}}, {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "h", "type": "hybrid_head", "params": {"n": 3, "reps": 1, "max_iters": 10, "optimizer": "spsa", "batch_size": 32}}, {"id": "ev", "type": "evaluate", "params": {}}],
        [e("d", "data", "p", "data"), e("p", "data", "s", "data"), e("s", "data", "h", "data"), e("h", "model", "ev", "model"), e("s", "data", "ev", "data")],
    )
    wine = out(rec, "ev", "metrics")
    assert out(rec, "h", "weights")["accuracy"] >= 0 and wine["rows"] == sum(map(sum, wine["confusion_matrix"]["matrix"])) == out(rec, "d", "info")["splits"]["test"]


def test_a_saved_model_loads_and_predicts_exactly_as_it_evaluated() -> None:
    nodes = [sample("iris", "species"), {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "v", "type": "vqc", "params": {"n": 4, "reps": 1, "max_iters": 6}}, {"id": "pr", "type": "predict", "params": {}}]
    rec = run(nodes, [e("d", "data", "s", "data"), e("s", "data", "v", "data"), e("v", "model", "pr", "model"), e("s", "data", "pr", "data")])
    model_art = next(a for a in client.get("/v1/artifacts", params={"run_id": rec["id"], "kind": "model"}).json()["items"])
    first = out(rec, "pr", "predictions")
    loaded = run(
        [sample("iris", "species"), {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "m", "type": "load_model", "params": {"artifact_id": model_art["id"]}}, {"id": "pr", "type": "predict", "params": {}}],
        [e("d", "data", "s", "data"), e("m", "model", "pr", "model"), e("s", "data", "pr", "data")],
    )
    assert out(loaded, "pr", "predictions")["labels"] == first["labels"]
    bad = client.post("/graphs/validate", json={"graph": {"schema": "qstudio-graph/v0.3", "nodes": [{"id": "m", "type": "load_model", "params": {"artifact_id": "art_missing"}}], "edges": []}})
    assert "No such artifact" in json.dumps(bad.json())


def test_limits_are_explained() -> None:
    from qstudio_nodes.base import HybridContext

    class Fake:
        def frames(self, load: Any) -> Any:
            return {}

    with pytest.raises(ValueError, match="limited to 10"):
        qml._cap(30, 10, "QSVM")
    ctx = HybridContext(node_id="v", params={}, operands={}, inputs={}, evaluate=lambda *a: [0.0], sample=lambda *a: {}, log=print)
    with pytest.raises(ValueError, match="needs a Table"):
        qml.split_xy(ctx, 2, "VQC")


def test_sample_datasets_are_real_and_named_with_their_source() -> None:
    samples = client.get("/v1/datasets/samples").json()
    assert {s["key"] for s in samples} == {"iris", "breast_cancer", "wine", "penguins", "diabetes"}
    ds = client.post("/v1/datasets/samples/iris").json()
    assert ds["name"] == "Iris (sample)" and "Fisher" in ds["description"] and "sample" in ds["tags"]
    meta = client.get(f"/v1/datasets/{ds['id']}/versions/latest").json()["metadata"]
    assert meta["rows"] == 150 and len(meta["columns"]) == 5
    assert client.post("/v1/datasets/samples/iris").json()["id"] == ds["id"]  # imported once
    # A curated seed: the repo's checksummed CC0 copy, missing values and all.
    pg = client.post("/v1/datasets/samples/penguins").json()
    assert pg["name"] == "Palmer Penguins (sample)" and "CC0" in pg["description"]
    meta = client.get(f"/v1/datasets/{pg['id']}/versions/latest").json()["metadata"]
    assert meta["rows"] == 344 and "body_mass_g" in {c["name"] for c in meta["columns"]}


def test_no_reference_site_material() -> None:
    """Clean room: the reference site is named only in the internal QML reference docs and the plan."""
    name = "q" + "vertex"  # assembled here, so this test does not name the site itself
    found = subprocess.run(["git", "grep", "-il", name], cwd=ROOT, capture_output=True, text=True).stdout.split()
    allowed = {"docs/PLAN_1_8.md", "docs/qml_reference/FEATURE_MATRIX.md", "docs/qml_reference/PROVENANCE.md", "docs/qml_reference/PARITY_REPORT.md",
               # Phase 2.3: the list of names banned from anything users see, and the fixture proving the check catches each.
               "config/banned_names.yaml", "tests/fixtures/banned_names/every_name.txt"}
    assert set(found) <= allowed, set(found) - allowed


def test_evaluation_plots_are_saved_from_real_metrics() -> None:
    import xml.etree.ElementTree as ET

    rec = run(
        [sample("breast_cancer", "diagnosis", subsample={"rows": 50, "seed": 2}), {"id": "p", "type": "pca", "params": {"n_components": 2}}, {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "q", "type": "qsvm", "params": {"n": 2, "shots": 128}}, {"id": "ev", "type": "evaluate", "params": {"boundary_grid": 4}}],
        [e("d", "data", "p", "data"), e("p", "data", "s", "data"), e("s", "data", "q", "data"), e("q", "model", "ev", "model"), e("s", "data", "ev", "data")],
    )
    items = client.get("/v1/artifacts", params={"run_id": rec["id"], "kind": "plot"}).json()["items"]
    names = {a["name"] for a in items}
    for want in ("ev.metrics confusion matrix", "ev.metrics ROC", "ev.metrics decision boundary", "q.kernel kernel matrix"):
        assert want in names, names
    for a in items:
        ET.fromstring(client.get(f"/v1/artifacts/{a['id']}/content").content)  # well-formed SVG
    data = next(a for a in client.get("/v1/artifacts", params={"run_id": rec["id"], "kind": "plot_data"}).json()["items"] if a["name"] == "ev.metrics confusion matrix data")
    matrix = json.loads(client.get(f"/v1/artifacts/{data['id']}/content").content)["matrix"]
    assert matrix == out(rec, "ev", "metrics")["confusion_matrix"]["matrix"]  # the plot is the real metrics


# -- export (B-M3) ------------------------------------------------------------------------------------------------


def _trained_iris(max_iters: int = 4) -> tuple[dict[str, Any], str]:
    rec = run(
        [sample("iris", "species"), {"id": "sel", "type": "select_features", "params": {"columns": ["petal_length_cm", "petal_width_cm"]}}, {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "v", "type": "vqc", "params": {"n": 2, "reps": 1, "max_iters": max_iters}}],
        [e("d", "data", "sel", "data"), e("sel", "data", "s", "data"), e("s", "data", "v", "data")],
    )
    art = next(a for a in client.get("/v1/artifacts", params={"run_id": rec["id"], "kind": "model"}).json()["items"])
    return rec, art["id"]


def _platform_predictions(art_id: str, ds: str) -> list[Any]:
    rec = run(
        [
            {"id": "d", "type": "dataset", "params": {"dataset_id": ds, "version": 1, "features": ["sepal_length_cm", "sepal_width_cm", "petal_length_cm", "petal_width_cm"], "label": None, "split": {"train": 1.0, "val": 0.0, "test": 0.0, "stratify": False, "seed": 0}, "shuffle_seed": None}},
            {"id": "m", "type": "load_model", "params": {"artifact_id": art_id}},
            {"id": "pr", "type": "predict", "params": {"split": "train", "replay_model_steps": True}},
        ],
        [e("d", "data", "pr", "data"), e("m", "model", "pr", "model")],
    )
    return list(out(rec, "pr", "predictions")["labels"])


@pytest.mark.parametrize("fmt", ["qiskit", "pennylane"])
def test_an_exported_model_script_predicts_exactly_like_the_platform(fmt: str, tmp_path: Any) -> None:
    import sys

    _, art = _trained_iris()
    ds = client.post("/v1/datasets/samples/iris").json()["id"]
    expected = _platform_predictions(art, ds)
    r = client.get(f"/v1/artifacts/{art}/export", params={"format": fmt})
    assert r.status_code == 200, r.text
    script = tmp_path / "model.py"
    script.write_text(r.text)
    rows = client.get(f"/v1/datasets/{ds}/versions/1/rows", params={"offset": 0, "limit": 12}).json()["rows"]
    probe = tmp_path / "probe.py"
    probe.write_text("import json, runpy, sys\nns = runpy.run_path(sys.argv[1])\nrows = json.loads(open(sys.argv[2]).read())\nprint(json.dumps([ns['predict'](r) for r in rows]))\n")
    (tmp_path / "rows.json").write_text(json.dumps(rows))
    done = subprocess.run([sys.executable, str(probe), str(script), str(tmp_path / "rows.json")], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    assert json.loads(done.stdout.strip().splitlines()[-1]) == expected[:12]


def test_qasm3_export_parses_and_binds_the_trained_parameters() -> None:
    from qiskit import qasm3

    _, art = _trained_iris(3)
    text = client.get(f"/v1/artifacts/{art}/export", params={"format": "qasm3"}).text
    assert text.startswith("// Trained vqc model") and "one-vs-rest" in text.lower()
    qc = qasm3.loads(text)
    names = [p.name for p in qc.parameters]
    assert names and all("theta" not in n and "x" in n for n in names)  # theta is bound; only the features stay inputs
    assert client.get(f"/v1/artifacts/{art}/export", params={"format": "docx"}).status_code == 422


def test_training_controls_batches_epochs_and_the_saved_loss_curve() -> None:
    rec = run(
        [sample("iris", "species"), {"id": "sel", "type": "select_features", "params": {"columns": ["petal_length_cm", "petal_width_cm"]}}, {"id": "s", "type": "minmax_angle", "params": {}}, {"id": "v", "type": "vqc", "params": {"n": 2, "reps": 1, "max_iters": 12, "optimizer": "adam", "learning_rate": 0.05, "batch_size": 16}}],
        [e("d", "data", "sel", "data"), e("sel", "data", "s", "data"), e("s", "data", "v", "data")],
    )
    weights = out(rec, "v", "weights")
    assert weights["batch_size"] == 16 and weights["epochs"] > 0  # 90 training rows in batches of 16
    loss = out(rec, "v", "loss")
    assert len(loss["history"]) >= 2
    plots = {a["name"] for a in client.get("/v1/artifacts", params={"run_id": rec["id"], "kind": "plot"}).json()["items"]}
    assert "v.loss curve" in plots
    # One-vs-rest: each class's classifier counts its own epochs, which only grow.
    for key in ("epoch[setosa]", "epoch[versicolor]", "epoch[virginica]"):
        epochs = [ev["metrics"][key] for ev in rec["events"] if ev["type"] == "iteration" and key in (ev.get("metrics") or {})]
        assert epochs and epochs == sorted(epochs), key


def test_a_batch_is_held_for_a_whole_iteration() -> None:
    batches = qml.Batches(10, 4, 0)
    first = batches.current().tolist()
    assert batches.next().tolist() == first == batches.current().tolist()  # every call of one iteration
    batches.advance()
    second = batches.current().tolist()
    assert second != first and len(second) == 4 and batches.epochs == pytest.approx(1 / 3, abs=1e-3)


def test_batches_resume_from_a_checkpoint_exactly() -> None:
    a, b = qml.Batches(23, 5, 9), qml.Batches(23, 5, 9)
    for _ in range(7):
        a.advance()
    saved = json.loads(json.dumps(a.state()))  # as stored in a checkpoint
    b.load(saved)
    for _ in range(9):
        assert a.current().tolist() == b.current().tolist()
        a.advance()
        b.advance()


def test_the_parity_report_cites_only_tests_that_exist() -> None:
    """Nothing is listed as implemented without a test: every test the report cites exists."""
    import re

    report = (ROOT / "docs" / "qml_reference" / "PARITY_REPORT.md").read_text()
    cited = 0
    for line in (row for row in report.splitlines() if row.startswith("| ")):
        path = None
        for full, short in re.findall(r"`(?:(tests/[\w/]+\.py)::|::)(\w+)`", line):
            path = full or path
            assert path, f"{short}: no file before it on this row"
            assert f"def {short}(" in (ROOT / path).read_text(), (path, short)
            cited += 1
        if "**implemented" in line:
            assert "tests/" in line or "frontend/src/lib/__tests__" in line, line
    assert cited >= 20
