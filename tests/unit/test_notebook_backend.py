"""Phase 1.9 M1: what the Code view's toolbar and output menu need from the
platform: real progress while a dataset loads, and "Save as artifact"."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app, datasets, runs

client = TestClient(app)

GROVER = {
    "schema": "qstudio-graph/v0.3",
    "name": "g",
    "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
    "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
}


def test_loading_a_dataset_reports_its_real_size(tmp_path: Path) -> None:
    rng = np.random.default_rng(0)
    path = tmp_path / "p.csv"
    pacsv.write_csv(pa.table({"f0": rng.normal(size=60), "f1": rng.normal(size=60), "y": rng.choice(["a", "b"], size=60)}), path)
    name = f"progress-{time.time_ns()}"
    v = datasets.ingest("local", "local", path, path.name, name=name)
    ds_id = v["dataset"]["id"]
    g = {
        "schema": "qstudio-graph/v0.3",
        "name": "load",
        "nodes": [
            {"id": "d", "type": "dataset", "params": {"dataset_id": ds_id, "version": 1, "label": "y", "features": ["f0", "f1"], "split": {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": True, "seed": 3}}},
            {"id": "s", "type": "standardize", "params": {}},
        ],
        "edges": [{"source": "d", "sourcePort": "data", "target": "s", "targetPort": "data"}],
    }
    run_id = client.post("/runs", json={"graph": g, "no_cache": True}).json()["run_id"]
    rec = runs.wait(run_id, 60)
    assert rec["status"] == "succeeded", rec.get("error")
    progress = [e for e in rec["events"] if e["type"] == "progress"]
    assert progress, "no progress events"
    table_bytes = int(datasets.store.query("SELECT table_bytes FROM dataset_versions WHERE dataset_id = ?", (ds_id,))[0]["table_bytes"])
    first, last = progress[0], progress[-1]
    assert first["name"] == f"{name} v1" and first["done"] == 0 and first["total"] == table_bytes and first["unit"] == "bytes"
    assert last["final"] and last["done"] == table_bytes and last["node"] in ("d", "s") and last["stage"]
    # Reported once per table per run, however many nodes replay it.
    assert sum(1 for e in progress if e.get("final")) == 1


@pytest.fixture
def users(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login() -> dict[str, str]:
        token = client.post("/auth/dev/login", json={"email": f"n-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    return login


def test_save_as_artifact_keeps_the_runs_lineage(users: Any) -> None:
    a, b = users(), users()
    run_id = client.post("/runs", json={"graph": GROVER, "no_cache": True}, headers=a).json()["run_id"]
    assert runs.wait(run_id, 60)["status"] == "succeeded"
    r = client.post("/v1/artifacts", json={"run_id": run_id, "node": "m", "port": "counts", "name": "My counts", "tags": ["keep"]}, headers=a)
    assert r.status_code == 201, r.text
    art = r.json()
    assert art["name"] == "My counts" and art["kind"] == "counts" and {"saved", "keep"} <= set(art["tags"])
    lineage = client.get(f"/v1/artifacts/{art['id']}/lineage", headers=a).json()
    assert lineage["lineage"]["run"] == run_id and lineage["artifact"]["run_id"] == run_id
    content = client.get(f"/v1/artifacts/{art['id']}/content", headers=a)
    assert sum(content.json().values()) > 0
    # Another org can't save from A's run, and learns nothing about it.
    assert client.post("/v1/artifacts", json={"run_id": run_id, "node": "m", "port": "counts"}, headers=b).status_code == 404
    assert client.post("/v1/artifacts", json={"run_id": run_id, "node": "m", "port": "nope"}, headers=a).status_code == 404
