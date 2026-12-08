"""Phase 1.9 M2: what the Code view's rail panels read and write on the
platform: snippets, project secrets (sealed, never returned, used by runs),
missing-secret diagnostics, Data viewer sort and filter, and storage."""

from __future__ import annotations

import base64
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app, datasets, runs
from qstudio_build import get_build_factory

client = TestClient(app)


@pytest.fixture
def users(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_SECRET_KEY", base64.urlsafe_b64encode(os.urandom(32)).decode())

    def login() -> dict[str, str]:
        token = client.post("/auth/dev/login", json={"email": f"r-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    return login


def ok(r: Any, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


# -- snippets -------------------------------------------------------------------------------------


def test_every_shipped_snippet_builds_as_real_nodes(users: Any) -> None:
    h = users()
    shipped = [s for s in ok(client.get("/v1/snippets", headers=h)) if s["shipped"]]
    assert {s["id"] for s in shipped} >= {"load-dataset", "prepare-features", "angle-encoding", "zz-feature-map", "grover-oracle", "qft-measure", "evaluate-against-baseline", "sweepable-rotation"}
    factory = get_build_factory()
    for s in shipped:
        graph = {"schema": "qstudio-graph/v0.3", "name": s["id"], "nodes": s["nodes"], "edges": [{"id": f"e{i}", **e} for i, e in enumerate(s["edges"])]}
        _, errors, _ = factory.check(graph)
        # A fragment may wait for its inputs (or a dataset to be chosen); its own wiring must be valid.
        wiring = [e for e in errors if e.code in ("unknown_port", "incompatible_ports", "edge_kind_mismatch", "width_mismatch", "cycle", "multiple_inputs")]
        assert not wiring, (s["id"], [e.message for e in wiring])


def test_users_save_and_delete_their_own_snippets(users: Any) -> None:
    a, b = users(), users()
    body = {"title": "My QFT", "tags": ["mine"], "nodes": [{"id": "q", "type": "qft", "params": {"n": 2}}], "edges": [], "attach": {"input": {"node": "q", "port": "in"}}}
    created = ok(client.post("/v1/snippets", json=body, headers=a), 201)
    assert created["title"] == "My QFT" and not created["shipped"] and created["nodes"][0]["type"] == "qft"
    assert created["id"] not in [s["id"] for s in ok(client.get("/v1/snippets", headers=b))]
    assert client.delete(f"/v1/snippets/{created['id']}", headers=b).status_code == 404
    assert client.delete("/v1/snippets/qft-measure", headers=a).status_code == 404  # shipped: read-only
    assert client.post("/v1/snippets", json={**body, "nodes": [{"id": "x", "type": "nope"}]}, headers=a).status_code == 422
    ok(client.delete(f"/v1/snippets/{created['id']}", headers=a))


# -- secrets --------------------------------------------------------------------------------------


def test_project_secrets_are_sealed_never_returned_and_used_by_runs(users: Any) -> None:
    a, b = users(), users()
    pid = ok(client.post("/v1/projects", json={"name": "S"}, headers=a), 201)["id"]
    ok(client.put(f"/v1/projects/{pid}/secrets/HUB_TOKEN", json={"value": "s3cret-value", "notebook": True}, headers=a))
    ok(client.put(f"/v1/projects/{pid}/secrets/OFF_TOKEN", json={"value": "other", "notebook": False}, headers=a))
    listed = ok(client.get(f"/v1/projects/{pid}/secrets", headers=a))
    assert [(s["name"], s["notebook"]) for s in listed] == [("HUB_TOKEN", True), ("OFF_TOKEN", False)]
    assert "s3cret-value" not in json.dumps(listed)
    row = runs.store.query("SELECT ciphertext FROM project_secrets WHERE project_id = ? AND name = 'HUB_TOKEN'", (pid,))[0]
    assert row["ciphertext"].startswith("v2:") and "s3cret" not in row["ciphertext"]
    org = ok(client.get("/me", headers=a))["org_id"]
    assert runs.project_secrets.values(org, pid) == {"HUB_TOKEN": "s3cret-value"}  # only those available to the notebook
    ok(client.patch(f"/v1/projects/{pid}/secrets/OFF_TOKEN", json={"notebook": True}, headers=a))
    assert set(runs.project_secrets.values(org, pid)) == {"HUB_TOKEN", "OFF_TOKEN"}
    # Another org: nothing, not even the names.
    assert client.get(f"/v1/projects/{pid}/secrets", headers=b).status_code == 404
    assert client.put(f"/v1/projects/{pid}/secrets/X", json={"value": "v"}, headers=b).status_code == 404
    ok(client.delete(f"/v1/projects/{pid}/secrets/OFF_TOKEN", headers=a))
    assert [s["name"] for s in ok(client.get(f"/v1/projects/{pid}/secrets", headers=a))] == ["HUB_TOKEN"]


def test_a_missing_token_is_a_diagnostic_with_an_add_secret_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QISKIT_IBM_TOKEN", raising=False)
    monkeypatch.delenv("QSTUDIO_IBM_FAKE_BACKEND", raising=False)
    graph = {
        "schema": "qstudio-graph/v0.3",
        "name": "ibm",
        "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    r = ok(client.post("/graphs/validate", json={"graph": graph, "backends": ["ibm_runtime"]}))
    diag = next(d for d in r["errors"] if d["code"] == "missing_secret")
    assert diag["fix"] == {"action": "add_secret", "name": "QISKIT_IBM_TOKEN", "backend": "ibm_runtime"} and diag["node"] == "g"


def test_a_saved_project_secret_sets_up_the_backend_it_was_missing(users: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QISKIT_IBM_TOKEN", raising=False)
    monkeypatch.delenv("QSTUDIO_IBM_FAKE_BACKEND", raising=False)
    ibm = next(b for b in ok(client.get("/backends")) if b["name"] == "ibm_runtime")
    assert ibm["available"] is False and ibm["missing_secrets"] == ["QISKIT_IBM_TOKEN"]
    a = users()
    pid = ok(client.post("/v1/projects", json={"name": f"ibm-{time.time_ns()}"}, headers=a), 201)["id"]
    graph = {
        "schema": "qstudio-graph/v0.3",
        "name": "ibm",
        "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    body = {"graph": graph, "backends": ["ibm_runtime"], "project_id": pid}
    assert any(d["code"] == "missing_secret" for d in ok(client.post("/graphs/validate", json=body, headers=a))["errors"])
    ok(client.put(f"/v1/projects/{pid}/secrets/QISKIT_IBM_TOKEN", json={"value": "not-a-real-token", "notebook": True}, headers=a))
    # Validation (the canvas, and a checked run's Validate stage) now sees the backend as set up.
    assert not ok(client.post("/graphs/validate", json=body, headers=a))["errors"]
    # Another user's request for the same project id gets nothing of it.
    assert any(d["code"] == "missing_secret" for d in ok(client.post("/graphs/validate", json=body, headers=users()))["errors"])


# -- data viewer ----------------------------------------------------------------------------------


def test_rows_sort_and_filter_over_every_row(tmp_path: Path) -> None:
    rng = np.random.default_rng(5)
    t = pa.table({"x": rng.normal(size=300), "k": rng.choice(["red", "green", "blue"], size=300)})
    path = tmp_path / "q.csv"
    pacsv.write_csv(t, path)
    ds = datasets.ingest("local", "local", path, path.name, name=f"q-{time.time_ns()}")["dataset"]["id"]
    flt = json.dumps([{"column": "k", "op": "eq", "value": "red"}, {"column": "x", "op": "gt", "value": 0}])
    page = ok(client.get(f"/v1/datasets/{ds}/versions/1/rows", params={"sort": "x", "order": "desc", "filter": flt, "limit": 500}))
    want = t.filter(pc.and_(pc.equal(t["k"], "red"), pc.greater(t["x"], 0))).sort_by([("x", "descending")])
    assert page["total"] == want.num_rows and page["unfiltered"] == 300
    assert [r["x"] for r in page["rows"]] == pytest.approx(want.column("x").to_pylist())
    assert client.get(f"/v1/datasets/{ds}/versions/1/rows", params={"sort": "nope"}).status_code == 404
    bad = json.dumps([{"column": "x", "op": "gt", "value": "abc"}])
    assert client.get(f"/v1/datasets/{ds}/versions/1/rows", params={"filter": bad}).status_code == 422


def test_storage_breaks_down_what_is_stored() -> None:
    s = ok(client.get("/v1/storage"))
    assert {"datasets", "artifacts", "results", "stored", "storage_limit", "free_quota", "metered"} <= set(s)
    assert s["stored"] >= s["datasets"] and s["datasets"] >= 0
