"""Phase 1.5 M5: result cache, encrypted org secrets, cancel, large-result
offload and the job interfaces (local mode; the Postgres/Redis/S3 variants
are exercised by tests/integration)."""

from __future__ import annotations

import base64
import json
import secrets
import time
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient

from qstudio_api import vault
from qstudio_api.cache import ResultCache, cache_key
from qstudio_api.jobs import LocalJobs
from qstudio_api.main import app
from qstudio_api.objects import LocalObjectStore
from qstudio_api.runs import DONE, RunService
from qstudio_api.store import SqliteStore
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig

client = TestClient(app)


@pytest.fixture
def secret_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    monkeypatch.setenv("QSTUDIO_SECRET_KEY", key)
    return key


def wait(run_id: str, timeout: float = 120) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        rec = client.get(f"/runs/{run_id}").json()
        if rec["status"] in DONE:
            return rec
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


def start(graph: dict[str, Any], backends: list[str], **extra: Any) -> dict[str, Any]:
    r = client.post("/runs", json={"graph": graph, "backends": backends, **extra})
    assert r.status_code == 200, r.text
    return {**r.json(), "x_cache": r.headers["X-Cache"]}


# -- result cache ------------------------------------------------------------------------------


def test_identical_seeded_run_is_served_from_cache(graph: Any) -> None:
    g = graph("qft_roundtrip")
    first_body = start(g, ["aer_shots"], no_cache=True)
    assert first_body["x_cache"] == "bypass"
    first = wait(first_body["run_id"])
    assert first["status"] == "succeeded" and first["cached_from"] is None
    body = start(g, ["aer_shots"])
    hit = wait(body["run_id"])
    assert body["x_cache"] == "hit"
    assert hit["cached_from"] is not None and body["cached_from"] == hit["cached_from"]
    assert hit["events"][0]["type"] == "cache_hit" and "Nothing was recomputed" in hit["events"][0]["message"]
    original = client.get(f"/runs/{hit['cached_from']}").json()
    assert hit["result"] == original["result"] and hit["ir_hash"] == original["ir_hash"]
    # Listed as cached in history; preview's runtime history ignores cache hits.
    listed = next(r for r in client.get("/runs").json() if r["id"] == hit["id"])
    assert listed["cached_from"] == hit["cached_from"]


def test_no_cache_and_rerun_recompute(graph: Any) -> None:
    g = graph("qft_roundtrip")
    wait(start(g, ["aer_shots"])["run_id"])
    fresh = wait(start(g, ["aer_shots"], no_cache=True)["run_id"])
    assert fresh["cached_from"] is None and "run_start" in [e["type"] for e in fresh["events"]]
    again = client.post(f"/runs/{fresh['id']}/rerun").json()
    assert wait(again["run_id"])["cached_from"] is None


def test_cache_key_only_for_deterministic_runs(graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ir = get_build_factory().build(graph("qft_roundtrip"))
    seeded = cache_key(ir, RunConfig(backends=["aer_shots"]))
    assert seeded and seeded.startswith("sha256:")
    assert cache_key(ir, RunConfig(backends=["aer_shots"])) == seeded  # stable
    assert cache_key(ir, RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"seed": 7}})) != seeded
    assert cache_key(ir, RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"shots": 99}})) != seeded
    assert cache_key(ir, RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"seed": None}})) is None
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    assert cache_key(ir, RunConfig(backends=["ibm_runtime"])) is None  # hardware is never cached
    # A different SDK version is different work.
    import qstudio_api.cache as cache_mod

    monkeypatch.setattr(cache_mod, "environment_versions", lambda: {"qiskit": "0.0.0"})
    assert cache_key(ir, RunConfig(backends=["aer_shots"])) != seeded


def test_cache_entries_are_per_org(tmp_path: Any) -> None:
    store = SqliteStore(str(tmp_path / "c.db"))
    store.create({"id": "r1", "created": 1.0, "status": "succeeded", "ir_hash": "h", "org_id": "a", "result": {"x": 1}})
    cache = ResultCache(store)
    cache.remember("a", "k", "r1")
    assert cache.lookup("a", "k")["id"] == "r1"
    assert cache.lookup("b", "k") is None
    store.update("r1", status="failed")
    assert cache.lookup("a", "k") is None  # stale entries are dropped


# -- secrets -----------------------------------------------------------------------------------


def test_seal_binds_org_and_name(secret_key: str) -> None:
    sealed = vault.seal("org1", "QISKIT_IBM_TOKEN", "s3cret")
    assert "s3cret" not in sealed and sealed.startswith("v2:")  # v2:<key id>: (decision 7e)
    assert vault.unseal("org1", "QISKIT_IBM_TOKEN", sealed) == "s3cret"
    with pytest.raises(InvalidTag):
        vault.unseal("org2", "QISKIT_IBM_TOKEN", sealed)
    with pytest.raises(InvalidTag):
        vault.unseal("org1", "OTHER", sealed)
    assert vault.seal("org1", "QISKIT_IBM_TOKEN", "s3cret") != sealed  # fresh nonce


def test_secrets_disabled_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QSTUDIO_SECRET_KEY", raising=False)
    r = client.put("/secrets/QISKIT_IBM_TOKEN", json={"value": "x"})
    assert r.status_code == 503 and "QSTUDIO_SECRET_KEY" in r.json()["detail"]


def test_secrets_api_is_write_only(secret_key: str, tmp_path: Any) -> None:
    r = client.put("/secrets/MY_TOKEN", json={"value": "do-not-echo"})
    assert r.status_code == 200 and "do-not-echo" not in r.text
    listed = client.get("/secrets").json()
    assert [s["name"] for s in listed if s["name"] == "MY_TOKEN"] == ["MY_TOKEN"]
    assert "do-not-echo" not in json.dumps(listed)
    assert client.put("/secrets/lower_case", json={"value": "x"}).status_code == 422
    # Encrypted at rest.
    from qstudio_api.main import store

    row = store.query("SELECT ciphertext FROM secrets WHERE name = 'MY_TOKEN'")[0]
    assert "do-not-echo" not in row["ciphertext"]
    assert client.delete("/secrets/MY_TOKEN").json() == {"deleted": "MY_TOKEN"}
    assert "MY_TOKEN" not in [s["name"] for s in client.get("/secrets").json()]


def test_org_secret_configures_a_run_and_is_never_stored(secret_key: str, graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """An org's IBM settings come from its secrets at execution (here the local fake device)."""
    for var in ("QISKIT_IBM_TOKEN", "QSTUDIO_IBM_FAKE_BACKEND"):
        monkeypatch.delenv(var, raising=False)
    g = graph("grover_builtin")
    without = start(g, ["ibm_runtime"])
    # Phase 2.3 (docs/middleware/PLAN.md §15 Q6): a run on real hardware always runs its checks, so a
    # checks-off request becomes a checked run; without the device's settings it stops there.
    assert without["x_cache"] == "checking"
    assert wait(without["run_id"])["status"] in ("failed", "blocked")
    client.put("/secrets/QSTUDIO_IBM_FAKE_BACKEND", json={"value": "FakeManilaV2"})
    try:
        rec = wait(start(g, ["ibm_runtime"])["run_id"])
        assert rec["status"] == "succeeded", rec.get("error")
        assert rec["result"]["stages"][0]["backend"] == "ibm_runtime"
        assert "credentials" not in rec["config"] and "FakeManilaV2" not in json.dumps(rec["config"])
    finally:
        client.delete("/secrets/QSTUDIO_IBM_FAKE_BACKEND")


# -- cancel, offload ---------------------------------------------------------------------------


class HeldJobs(LocalJobs):
    """Queues nothing: runs stay queued until the test executes them."""

    def submit(self, run_id: str, worker_kind: str, priority: bool = False) -> None:
        self.submitted = (run_id, worker_kind)


def service(tmp_path: Any) -> RunService:
    return RunService(SqliteStore(str(tmp_path / "runs.db")), HeldJobs(), LocalObjectStore(str(tmp_path / "objects")))


def test_cancel_a_queued_run(tmp_path: Any, graph: Any) -> None:
    runs = service(tmp_path)
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = runs.start(ir, RunConfig(backends=["aer_shots"]))
    assert runs.jobs.submitted == (run_id, "sim")
    assert runs.cancel(run_id) == "cancelled"
    runs.execute(run_id)  # a worker that picks it up later does nothing
    rec = runs.get(run_id)
    assert rec["status"] == "cancelled" and rec["result"] is None and rec["started"] is None


def test_cancel_a_running_run(tmp_path: Any, graph: Any) -> None:
    runs = service(tmp_path)
    ir = get_build_factory().build(graph("vqe_demo"))
    run_id = runs.start(ir, RunConfig(backends=["aer_statevector"]))
    runs.jobs.cancel(run_id)  # as if requested while running
    runs.execute(run_id)
    rec = runs.get(run_id)
    assert rec["status"] == "cancelled" and rec["events"][-1]["type"] == "cancelled"
    assert runs.cancel(run_id) == "cancelled"  # idempotent


def test_large_results_are_offloaded(tmp_path: Any, graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_RESULT_INLINE_MAX", "200")
    runs = service(tmp_path)
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = runs.start(ir, RunConfig(backends=["aer_shots"]))
    runs.execute(run_id)
    row = runs.store.get(run_id)
    assert row["result_ref"] == f"results/local/{run_id}.json"
    assert row["result"]["offloaded"] is True and row["result"]["stages"][0]["elapsed_ms"] >= 0
    full = runs.get(run_id)["result"]
    assert full["stages"][0]["artifact"]["qasm3"].startswith("OPENQASM 3")
    assert (tmp_path / "objects" / row["result_ref"]).exists()


def test_cancel_endpoint(graph: Any) -> None:
    run_id = start(graph("grover_builtin"), ["aer_shots"], no_cache=True)["run_id"]
    r = client.post(f"/runs/{run_id}/cancel").json()
    assert r["status"] in ("cancelled", "running", "succeeded")
    assert wait(run_id)["status"] in ("cancelled", "succeeded")
    assert client.post("/runs/nope/cancel").status_code == 404


def test_health_reports_infrastructure() -> None:
    h = client.get("/health").json()
    assert h["store"] == "sqlite" and h["jobs"] == "local" and h["objects"] == "local"


def test_local_jobs_stream_blocks_until_events() -> None:
    jobs = LocalJobs()
    t0 = time.perf_counter()
    got, cursor = jobs.events("r", "", 100)
    assert got == [] and cursor == "0" and time.perf_counter() - t0 >= 0.09
    jobs.add_event("r", {"type": "a"})
    jobs.add_event("r", {"type": "b"})
    got, cursor = jobs.events("r", "", 0)
    assert [e["type"] for e in got] == ["a", "b"] and cursor == "2"
    assert jobs.events("r", cursor, 0) == ([], "2")
