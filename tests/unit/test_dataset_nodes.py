"""Phase 1.8 A-M2: Dataset and preprocessing nodes, seeded splits, Tables by
reference, the build-time fit check, and IR v0.4."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app, datasets
from qstudio_build import get_build_factory
from qstudio_nodes import Kind, compat
from qstudio_nodes.base import ClassicalContext
from qstudio_nodes.data import TableData, matrix, split_indices
from qstudio_nodes.registry import default_registry

client = TestClient(app)


def make_csv(tmp_path: Path, n: int = 120, seed: int = 0, features: int = 4, name: str = "d.csv") -> Path:
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(n, features))
    y = np.where(x[:, 0] + 0.5 * x[:, 1] > 0, "pos", "neg")
    y[:10] = "neg"  # an imbalance to stratify and balance
    cols: dict[str, Any] = {f"f{i}": x[:, i] for i in range(features)}
    cols["colour"] = rng.choice(["red", "green", "blue"], size=n)
    cols["y"] = y
    path = tmp_path / name
    pacsv.write_csv(pa.table(cols), path)
    return path


def ingest(path: Path) -> dict[str, Any]:
    return datasets.ingest("local", "local", path, path.name, name=f"{path.stem}-{time.time_ns()}")


def edge(a: str, ap: str, b: str, bp: str) -> dict[str, str]:
    return {"source": a, "sourcePort": ap, "target": b, "targetPort": bp}


def graph(nodes: list[dict[str, Any]], edges: list[dict[str, str]]) -> dict[str, Any]:
    return {"schema": "qstudio-graph/v0.3", "name": "data", "nodes": nodes, "edges": edges}


def dataset_node(ds: str, **params: Any) -> dict[str, Any]:
    p = {"dataset_id": ds, "version": 1, "label": "y", "features": ["f0", "f1", "f2", "f3"], "split": {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": True, "seed": 7}}
    p.update(params)
    return {"id": "d", "type": "dataset", "params": p}


def build(g: dict[str, Any]) -> Any:
    return get_build_factory().check(datasets.resolve_graph("local", g))


def run_node(node_type: str, params: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
    impl = default_registry().get(node_type)
    return impl.run_classical(ClassicalContext(node_id=node_type, params=params, inputs=inputs, load_table=lambda sha: datasets.table_by_sha("local", sha)))


def dataset_output(ds: str, **params: Any) -> dict[str, Any]:
    g = datasets.resolve_graph("local", graph([dataset_node(ds, **params)], []))
    return run_node("dataset", g["nodes"][0]["params"], {})


# -- ports ---------------------------------------------------------------------------------------------


def test_tables_only_travel_over_classical_dataflow() -> None:
    assert compat(Kind.TABLE, Kind.TABLE).ok and compat(Kind.TABLE, Kind.ANY).ok and compat(Kind.MODEL, Kind.MODEL).ok
    for dst in (Kind.QREG, Kind.UNITARY, Kind.ORACLE, Kind.VALUES, Kind.PARAMS):
        c = compat(Kind.TABLE, dst)
        assert not c.ok and c.reason and "Table" in c.reason
    assert not compat(Kind.QREG, Kind.TABLE).ok and not compat(Kind.MODEL, Kind.QREG).ok


def test_a_table_wired_into_qubits_is_rejected_with_the_reason(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path))["dataset"]["id"]
    g = graph([dataset_node(ds), {"id": "h", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "h", "q": [0]}]}}], [edge("d", "data", "h", "in")])
    _, errors, _ = build(g)
    assert any("cannot feed live qubits" in e.message for e in errors), [e.message for e in errors]


# -- splits ---------------------------------------------------------------------------------------------


def test_splits_are_seeded_stratified_and_disjoint() -> None:
    labels = ["a"] * 70 + ["b"] * 30
    idx = split_indices(100, labels, {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": True, "seed": 3})
    every = np.concatenate(list(idx.values()))
    assert sorted(every.tolist()) == list(range(100))
    for name, want in (("train", (42, 18)), ("val", (14, 6)), ("test", (14, 6))):
        got = idx[name]
        assert (sum(labels[i] == "a" for i in got), sum(labels[i] == "b" for i in got)) == want, name
    again = split_indices(100, labels, {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": True, "seed": 3})
    assert all(np.array_equal(idx[k], again[k]) for k in idx)
    other = split_indices(100, labels, {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": True, "seed": 4})
    assert not np.array_equal(idx["train"], other["train"])


def test_the_same_graph_gives_the_same_split_and_ir_hash(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path))["dataset"]["id"]
    a, b = dataset_output(ds), dataset_output(ds)
    fa, fb = a["data"].frames(None), b["data"].frames(None)
    for k in ("train", "val", "test"):
        assert fa[k].equals(fb[k])
    assert a["info"]["splits"] == {"train": 72, "val": 24, "test": 24}
    g = graph([dataset_node(ds)], [])
    ir1, e1, _ = build(g)
    ir2, e2, _ = build(g)
    assert not e1 and not e2 and ir1.content_hash == ir2.content_hash
    reseeded = graph([dataset_node(ds, split={"train": 0.6, "val": 0.2, "test": 0.2, "stratify": True, "seed": 8})], [])
    assert build(reseeded)[0].content_hash != ir1.content_hash


def test_latest_is_resolved_to_a_concrete_version_in_the_ir(tmp_path: Path) -> None:
    first = ingest(make_csv(tmp_path, seed=1))
    ds = first["dataset"]["id"]
    g = graph([dataset_node(ds, version="latest")], [])
    ir1, _, _ = build(g)
    assert ir1.data["nodes"]["d"]["params"]["resolved"]["version"] == 1
    datasets.ingest("local", "local", make_csv(tmp_path, seed=2, name="d2.csv"), "d2.csv", dataset=ds)
    ir2, _, _ = build(g)
    assert ir2.data["nodes"]["d"]["params"]["resolved"]["version"] == 2 and ir2.content_hash != ir1.content_hash
    pinned = graph([dataset_node(ds, version=1)], [])
    assert build(pinned)[0].data["nodes"]["d"]["params"]["resolved"]["sha256"] == first["version"]["sha256"]


def test_a_missing_dataset_or_version_is_a_clear_error(tmp_path: Path) -> None:
    _, errors, _ = build(graph([dataset_node("ds_nope")], []))
    assert any("ds_nope" in e.message and "No such dataset" in e.message for e in errors)
    ds = ingest(make_csv(tmp_path))["dataset"]["id"]
    _, errors, _ = build(graph([dataset_node(ds, version=None)], []))
    assert any("Pick a version" in e.message for e in errors)
    _, errors, _ = build(graph([dataset_node(ds, label="nope")], []))
    assert any("'nope'" in e.message for e in errors)


# -- preprocessing (fit on train only) ---------------------------------------------------------------


def test_standardize_fits_on_train_only_and_replays_from_the_descriptor(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path))["dataset"]["id"]
    out = run_node("standardize", {}, {"data": dataset_output(ds)["data"]})
    t: TableData = out["data"]
    frames = t.frames(None)
    train = matrix(frames["train"], t.features)
    assert np.allclose(train.mean(axis=0), 0, atol=1e-12) and np.allclose(train.std(axis=0), 1)
    assert not np.allclose(matrix(frames["test"], t.features).mean(axis=0), 0, atol=1e-6)
    assert out["stats"]["before"]["numeric"]["columns"][0]["name"] == "f0"
    # The descriptor alone (as from the stage cache) rebuilds exactly the same rows.
    replay = TableData(t.descriptor()).frames(lambda sha: datasets.table_by_sha("local", sha))
    assert all(replay[k].equals(frames[k]) for k in frames)


def test_pca_minmax_one_hot_impute_and_balance(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path))["dataset"]["id"]
    data = dataset_output(ds, features=["f0", "f1", "f2", "f3", "colour"])["data"]
    hot = run_node("one_hot", {"columns": ["colour"]}, {"data": data})["data"]
    assert [f for f in hot.features if f.startswith("colour=")] == ["colour=blue", "colour=green", "colour=red"]
    pca = run_node("pca", {"n_components": 2, "columns": ["f0", "f1", "f2", "f3"]}, {"data": hot})
    t = pca["data"]
    assert t.features[:2] == ["pc0", "pc1"] and "keep" in pca["stats"]["note"]
    m = matrix(t.frames(None)["train"], ["pc0", "pc1"])
    assert abs(np.corrcoef(m.T)[0, 1]) < 1e-9  # principal components are uncorrelated on the data they were fitted to
    angles = run_node("minmax_angle", {"columns": ["pc0", "pc1"]}, {"data": t})["data"]
    for split, f in angles.frames(None).items():
        a = matrix(f, ["pc0", "pc1"])
        assert a.min() >= 0 and a.max() <= np.pi + 1e-12, split
    train = matrix(angles.frames(None)["train"], ["pc0", "pc1"])
    assert np.isclose(train.min(), 0) and np.isclose(train.max(), np.pi)
    bal = run_node("balance", {"method": "oversample", "seed": 1}, {"data": data})["data"].frames(None)
    ys = bal["train"].column("y").to_pylist()
    assert ys.count("pos") == ys.count("neg")
    assert bal["test"].equals(data.frames(None)["test"])  # validation and test keep their real balance

    holes = tmp_path / "holes.csv"
    pacsv.write_csv(pa.table({"a": [1.0, None, 3.0, 5.0, None, 7.0, 9.0, 11.0, 13.0, 15.0], "y": ["p", "q"] * 5}), holes)
    hds = ingest(holes)["dataset"]["id"]
    hd = dataset_output(hds, features=["a"], split={"train": 0.6, "val": 0.2, "test": 0.2, "stratify": False, "seed": 0})["data"]
    filled = run_node("impute", {"strategy": "mean"}, {"data": hd})["data"]
    train_values = [v for v in hd.frames(None)["train"].column("a").to_pylist() if v is not None]
    for f in filled.frames(None).values():
        assert f.column("a").null_count == 0
    fill = filled.descriptor()["steps"][-1]["fill"]["a"]
    assert fill == pytest.approx(np.mean(train_values))
    dropped = run_node("impute", {"strategy": "drop"}, {"data": hd})["data"].frames(None)
    assert sum(f.num_rows for f in dropped.values()) == 8


def test_text_features_must_be_encoded_before_a_numeric_step(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path))["dataset"]["id"]
    data = dataset_output(ds, features=["f0", "colour"])["data"]
    with pytest.raises(ValueError, match="not numeric|One-hot"):
        run_node("standardize", {"columns": ["colour"]}, {"data": data})


# -- the fit check -------------------------------------------------------------------------------------


def test_feature_qubit_mismatch_shows_the_exact_numbers_and_the_fixes(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path, features=6))["dataset"]["id"]
    nodes = [dataset_node(ds, features=[f"f{i}" for i in range(6)]), {"id": "v", "type": "vqc", "params": {"n": 4, "max_iters": 5}}]
    _, errors, _ = build(graph(nodes, [edge("d", "data", "v", "data")]))
    fit = [e for e in errors if e.code == "feature_width_mismatch"]
    assert len(fit) == 1, [e.message for e in errors]
    assert "gives 6 features" in fit[0].message and "n=4" in fit[0].message and "PCA" in fit[0].message
    assert fit[0].fix == {"action": "fit_features", "have": 6, "want": 4, "source": "d", "options": ["pca", "select_features", "set_n"]}
    # PCA to 4 fixes it; one-hot of three colours on top of 3 numbers makes 6 again.
    pca = {"id": "p", "type": "pca", "params": {"n_components": 4}}
    _, errors, _ = build(graph([*nodes, pca], [edge("d", "data", "p", "data"), edge("p", "data", "v", "data")]))
    assert not [e for e in errors if e.code == "feature_width_mismatch"], [e.message for e in errors]
    nodes2 = [dataset_node(ds, features=["f0", "f1", "f2", "colour"]), {"id": "v", "type": "vqc", "params": {"n": 4}}]
    _, errors, _ = build(graph(nodes2, [edge("d", "data", "v", "data")]))
    assert any(e.code == "feature_width_mismatch" and "colour" in e.message and "One-hot" in e.message for e in errors)
    hot = {"id": "o", "type": "one_hot", "params": {}}
    _, errors, _ = build(graph([*nodes2, hot], [edge("d", "data", "o", "data"), edge("o", "data", "v", "data")]))
    assert any(e.code == "feature_width_mismatch" and "gives 6 features" in e.message for e in errors)


# -- end to end ----------------------------------------------------------------------------------------


def wait(run_id: str) -> dict[str, Any]:
    for _ in range(1200):
        rec = client.get(f"/runs/{run_id}").json()
        if rec["status"] in ("succeeded", "failed"):
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_a_dataset_trains_a_vqc_through_preprocessing_by_reference(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path, n=60))["dataset"]["id"]
    nodes = [
        dataset_node(ds),
        {"id": "p", "type": "pca", "params": {"n_components": 2}},
        {"id": "a", "type": "minmax_angle", "params": {}},
        {"id": "v", "type": "vqc", "params": {"n": 2, "reps": 1, "max_iters": 15, "optimizer": "cobyla"}},
    ]
    g = graph(nodes, [edge("d", "data", "p", "data"), edge("p", "data", "a", "data"), edge("a", "data", "v", "data")])
    body = {"graph": g, "backends": ["menos"], "conditions": {"menos": {"seed": 11}}}
    r = client.post("/runs", json=body)
    assert r.status_code == 200, r.text
    rec = wait(r.json()["run_id"])
    assert rec["status"] == "succeeded", rec.get("error")
    stages = rec["result"]["stages"]
    ir = client.get(f"/runs/{rec['id']}", params={"ir": True}).json()["ir"]
    ref = next(b for b in ir["bindings"] if b["kind"] == "Table")
    assert ref["boundary"]["format"] == "ref"
    model = next(t["value"] for t in rec["result"]["results"] if t["port"] == "model")
    assert model["type"] == "vqc" and model["classes"] == ["neg", "pos"] and model["features"] == ["pc0", "pc1"]
    assert [s["op"] for s in model["table"]["steps"]] == ["pca", "minmax_angle"]
    data_out = next(s for s in stages if s.get("node") == "d")["outputs"]["d.data"]
    assert data_out["$table"] == 1 and data_out["source"]["dataset_id"] == ds and "rows" not in data_out
    # The second run reuses the dataset and preprocessing stages from the stage cache, by descriptor.
    again = wait(client.post("/runs", json=body).json()["run_id"])
    assert again["status"] == "succeeded" and again["ir_hash"] == rec["ir_hash"]


def test_a_cached_table_reaches_the_model_as_a_descriptor_and_is_rebuilt(tmp_path: Path) -> None:
    ds = ingest(make_csv(tmp_path, n=50, seed=5))["dataset"]["id"]

    def body(iters: int, **extra: Any) -> dict[str, Any]:
        nodes = [dataset_node(ds), {"id": "p", "type": "pca", "params": {"n_components": 2}}, {"id": "v", "type": "vqc", "params": {"n": 2, "reps": 1, "max_iters": iters}}]
        return {"graph": graph(nodes, [edge("d", "data", "p", "data"), edge("p", "data", "v", "data")]), "backends": ["menos"], "conditions": {"menos": {"seed": 3}}, **extra}

    first = wait(client.post("/runs", json=body(5, stop_after="p")).json()["run_id"])
    assert first["status"] == "succeeded", first.get("error")
    full = wait(client.post("/runs", json=body(6)).json()["run_id"])
    assert full["status"] == "succeeded", full.get("error")
    hits = [e for e in full["events"] if e["type"] == "cache_hit"]
    assert len(hits) == 2, [e["message"] for e in full["events"]]  # the Dataset and PCA stages
    assert any("training accuracy" in e.get("message", "") for e in full["events"])


def test_a_data_sweep_runs_the_graph_per_version_and_split_seed(tmp_path: Path) -> None:
    first = ingest(make_csv(tmp_path, n=40, seed=7))
    ds = first["dataset"]["id"]
    datasets.ingest("local", "local", make_csv(tmp_path, n=50, seed=8, name="v2.csv"), "v2.csv", dataset=ds)
    nodes = [dataset_node(ds), {"id": "p", "type": "pca", "params": {"n_components": 2}}, {"id": "v", "type": "vqc", "params": {"n": 2, "reps": 1, "max_iters": 3}}]
    g = graph(nodes, [edge("d", "data", "p", "data"), edge("p", "data", "v", "data")])
    r = client.post("/runs/data-sweep", json={"graph": g, "node": "d", "versions": [1, 2], "seeds": [0, 1], "conditions": {"menos": {"seed": 1}}})
    assert r.status_code == 200, r.text
    sweep = r.json()
    assert [(p["version"], p["seed"]) for p in sweep["points"]] == [(1, 0), (1, 1), (2, 0), (2, 1)]
    for p in sweep["points"]:
        assert wait(p["run_id"])["status"] == "succeeded"
    table = client.get(f"/runs/data-sweep/{sweep['sweep_id']}", params={"node": "d"}).json()
    assert table["done"] and {(p["version"], p["seed"]) for p in table["points"]} == {(1, 0), (1, 1), (2, 0), (2, 1)}
    rows = {p["version"]: p for p in table["points"] if p["seed"] == 0}
    assert "v.weights.accuracy" in rows[1]["results"]
    info = [client.get(f"/runs/{p['run_id']}").json()["result"] for p in table["points"]]
    sizes = {next(s for s in res["stages"] if s.get("node") == "d")["outputs"]["d.info"]["rows"] for res in info}
    assert sizes == {40, 50}  # each version's own data
    too_many = client.post("/runs/data-sweep", json={"graph": g, "node": "d", "versions": list(range(1, 60))})
    assert too_many.status_code == 422 and "at most" in too_many.text
