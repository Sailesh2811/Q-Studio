"""Phase 1.5 M3: persistent run history, re-run exactly, diff, pre-run preview,
backend compare and the step debugger."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app
from qstudio_api.jobs import LocalJobs
from qstudio_api.runs import RunService
from qstudio_api.store import SCHEMA_VERSION, SqliteStore, uuid7
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig

client = TestClient(app)


def wait(run_id: str, timeout: float = 120) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        rec = client.get(f"/runs/{run_id}").json()
        if rec["status"] in ("succeeded", "failed"):
            return rec
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


def run(graph: dict[str, Any], backends: list[str], **extra: Any) -> dict[str, Any]:
    body = client.post("/runs", json={"graph": graph, "backends": backends, **extra})
    assert body.status_code == 200, body.text
    return wait(body.json()["run_id"])


def terminal(rec: dict[str, Any], node: str, port: str) -> Any:
    return next(t["value"] for t in rec["result"]["results"] if t["node"] == node and t["port"] == port)


# -- store ------------------------------------------------------------------------------------


def test_uuid7_is_time_ordered_and_valid() -> None:
    ids = [uuid7() for _ in range(50)]
    assert all(uuid.UUID(i).version == 7 for i in ids)
    first, later = uuid7(), (time.sleep(0.002), uuid7())[1]
    assert first < later


def test_store_round_trip_and_schema_version(tmp_path) -> None:
    store = SqliteStore(str(tmp_path / "r.db"))
    assert store._db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    store.create({"id": "a", "created": 1.0, "status": "queued", "ir_hash": "h", "graph": {"nodes": []}, "workflow_id": "w"})
    store.update("a", status="succeeded", result={"x": 1})
    assert store.get("a")["result"] == {"x": 1}
    assert [r["id"] for r in store.list(workflow_id="w")] == ["a"]
    assert "graph" not in store.list()[0]  # summaries stay light
    with pytest.raises(ValueError, match="unknown run fields"):
        store.update("a", nope=1)


def test_runs_survive_a_restart(tmp_path, graph: Any) -> None:
    path = str(tmp_path / "runs.db")
    ir = get_build_factory().build(graph("grover_builtin"))
    runs = RunService(SqliteStore(path))
    run_id = runs.start(ir, RunConfig(backends=["aer_shots"]), graph=graph("grover_builtin"), workflow={"id": "wf1", "name": "Grover"})
    runs.wait(run_id, 60)
    # A new process: a fresh store on the same file.
    rec = SqliteStore(path).get(run_id)
    assert rec["status"] == "succeeded"
    assert rec["ir"]["content_hash"] == ir.content_hash
    assert rec["graph"]["nodes"] and rec["workflow_name"] == "Grover"
    assert rec["config"]["backends"] == ["aer_shots"]
    assert rec["versions"]["qiskit"] and rec["versions"]["build_factory"] == "python"
    types = [e["type"] for e in rec["events"]]
    assert types[:3] == ["queued", "running", "run_start"]
    assert rec["events"][0]["position"] == 0
    phases = [e["phase"] for e in rec["events"] if e["type"] == "phase"]
    assert phases == ["compiling", "simulating", "measuring"]  # no coupling map: no routing phase
    assert rec["started"] >= rec["created"] and rec["finished"] >= rec["started"]
    stage = rec["result"]["stages"][0]
    assert stage["artifact"]["qasm3"].startswith("OPENQASM 3") and stage["conditions"]["seed"] == 1234


# -- history, re-run, diff ----------------------------------------------------------------------


def test_history_lists_runs_of_a_workflow(graph: Any) -> None:
    wf = {"id": f"wf-{uuid7()}", "name": "Hist", "project_id": "p1"}
    a = run(graph("grover_builtin"), ["aer_shots"], workflow=wf)
    b = run(graph("grover_builtin"), ["aer_shots"], workflow=wf)
    listed = client.get("/runs", params={"workflow_id": wf["id"]}).json()
    assert [r["id"] for r in listed] == [b["id"], a["id"]]  # newest first
    assert listed[0]["workflow_name"] == "Hist" and listed[0]["backends"] == ["aer_shots"]


def test_rerun_exactly_reproduces_seeded_results(graph: Any) -> None:
    first = run(graph("two_stage_bridge"), ["aer_shots"])
    body = client.post(f"/runs/{first['id']}/rerun").json()
    assert body["versions_changed"] == []
    again = wait(body["run_id"])
    assert again["rerun_of"] == first["id"]
    assert again["ir_hash"] == first["ir_hash"]
    assert again["result"]["results"] == first["result"]["results"]
    diff = client.get(f"/runs/{first['id']}/diff/{again['id']}").json()
    assert diff["same_ir"] and diff["config"] == []
    assert all(d["tvd"] == 0 for d in diff["distributions"])
    assert diff["values"] == []


def test_diff_shows_graph_and_result_changes(graph: Any) -> None:
    g1 = graph("grover_builtin")
    g2 = graph("grover_builtin")
    search = next(n for n in g2["nodes"] if n["type"] == "grover")
    search["params"]["marked"] = ["011"]
    a, b = run(g1, ["aer_shots"]), run(g2, ["aer_shots"])
    diff = client.get(f"/runs/{a['id']}/diff/{b['id']}").json()
    assert not diff["same_ir"]
    (changed,) = diff["graph"]["nodes_changed"]
    assert changed["id"] == search["id"] and changed["params"][0]["name"] == "marked"
    (dist,) = diff["distributions"]
    assert dist["tvd"] > 0.8  # the peak moved from 101 to 011


# -- pre-run preview (acceptance criterion 4) -----------------------------------------------------


@pytest.mark.parametrize(
    ("name", "backend"),
    [("grover_builtin", "aer_shots"), ("qft_roundtrip", "aer_statevector"), ("shor_iqft_composite", "aer_shots"), ("grover_builtin", "aer_calibrated"), ("grover_builtin", "pennylane_default")],
)
def test_preview_matches_the_executed_circuit(graph: Any, name: str, backend: str) -> None:
    g = graph(name)
    preview = client.post("/graphs/preview", json={"graph": g, "backends": [backend]}).json()
    assert preview["ok"]
    executed = run(g, [backend])
    assert executed["status"] == "succeeded", executed["error"]
    for p, s in zip(preview["stages"], executed["result"]["stages"], strict=True):
        if s["engine"] != "quantum":
            continue
        art = s["artifact"]
        assert (p["qubits"], p["depth"], p["two_qubit_gates"], p["gate_counts"]) == (art["num_qubits"], art["depth"], art["two_qubit_gates"], art["gate_counts"])
        assert p["backend"] == s["backend"]


def test_preview_runtime_only_from_history(graph: Any) -> None:
    g = graph("qft_roundtrip")
    for n in g["nodes"]:  # a variant no other test has run
        if n["type"] == "qft":
            n.setdefault("params", {})["swaps"] = False
    before = client.post("/graphs/preview", json={"graph": g, "backends": ["aer_statevector"]}).json()
    assert "runtime_ms" not in before["stages"][0]
    run(g, ["aer_statevector"])
    after = client.post("/graphs/preview", json={"graph": g, "backends": ["aer_statevector"]}).json()
    assert after["stages"][0]["runtime_ms"]["runs"] == 1


def test_preview_of_late_bound_stage(graph: Any) -> None:
    body = client.post("/graphs/preview", json={"graph": graph("two_stage_bridge"), "backends": ["aer_shots"]}).json()
    first, second = body["stages"]
    assert first["shots"] == 2048 and first["depth"] > 0
    assert second["late_bound"] is True and "earlier stage" in second["note"]


# -- compare backends -----------------------------------------------------------------------------


def test_compare_backends(graph: Any) -> None:
    body = client.post("/compare", json={"graph": graph("grover_builtin"), "backends": ["aer_shots", "pennylane_default", "aer_calibrated"]}).json()
    for r in body["runs"]:
        wait(r["run_id"])
    cmp = client.get(f"/compare/{body['compare_id']}").json()
    assert cmp["done"]
    by = {r["backend"]: r for r in cmp["runs"]}
    (key,) = by["aer_shots"]["distributions"]
    assert by["aer_shots"]["tvd_to_first"][key] == 0
    assert by["pennylane_default"]["tvd_to_first"][key] < 0.05  # same ideal circuit, sampling noise only
    assert by["aer_calibrated"]["tvd_to_first"][key] > 0.1  # device noise is visible
    meta = by["aer_calibrated"]["metadata"][0]
    assert meta["device"] == "ibm_brisbane" and meta["snapshot"].startswith("2025-")
    assert meta["source"] == "qiskit-ibm-runtime fake_brisbane"


def test_compare_needs_two_backends(graph: Any) -> None:
    assert client.post("/compare", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"]}).status_code == 400


# -- step debugger --------------------------------------------------------------------------------


def debug(graph: dict[str, Any], **extra: Any) -> Any:
    return client.post("/graphs/debug", json={"graph": graph, **extra})


def test_debugger_steps_through_grover(graph: Any) -> None:
    body = debug(graph("grover_builtin")).json()
    steps = body["steps"]
    assert steps[0]["label"] == "start" and steps[0]["probabilities"] == [{"state": "000", "p": 1.0}]
    search = next(s for s in steps if s["label"] == "grover")
    assert search["probabilities"][0]["state"] == "101" and search["probabilities"][0]["p"] > 0.9
    assert "amplitudes" in search and len(search["amplitudes"]) == 8
    assert "Measured here" in steps[-1]["note"]


def test_debugger_bell_state_amplitudes() -> None:
    g = {
        "nodes": [{"id": "b", "type": "circuit_block", "params": {"num_qubits": 2, "ops": [{"op": "h", "q": [0]}, {"op": "cx", "q": [0, 1]}]}}],
        "edges": [],
    }
    (_, step) = debug(g).json()["steps"]
    amps = {a["state"]: round(a["re"], 6) for a in step["amplitudes"]}
    assert amps == {"00": 0.707107, "01": 0.0, "10": 0.0, "11": 0.707107}


def test_debugger_runs_earlier_stages_first(graph: Any) -> None:
    body = debug(graph("two_stage_bridge"), stage="s1").json()
    assert body["ran_before"] == ["s0"] and body["stage"] == "s1"
    assert len(body["steps"]) > 1


def test_debugger_limits_and_errors() -> None:
    big = {"nodes": [{"id": "b", "type": "circuit_block", "params": {"num_qubits": 21, "ops": []}}], "edges": []}
    res = debug(big)
    assert res.status_code == 422 and "up to 20 qubits" in res.json()["detail"]["errors"][0]["message"]
    sym = {"nodes": [{"id": "b", "type": "circuit_block", "params": {"num_qubits": 1, "symbols": {"theta": 1}, "ops": [{"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0, "mul": 1.0, "add": 0.0}]}]}}], "edges": []}
    res = debug(sym)
    assert res.status_code == 422 and "theta" in res.json()["detail"]["errors"][0]["message"]


class NeverJobs(LocalJobs):
    """A queue that lost its process: nothing submitted ever runs."""

    def submit(self, run_id: str, worker_kind: str, priority: bool = False) -> None:
        pass


def test_orphaned_runs_are_reaped_at_startup_and_free_their_slots(tmp_path: Any, graph: Any) -> None:
    path = str(tmp_path / "runs.db")
    ir = get_build_factory().build(graph("grover_builtin"))
    old = RunService(SqliteStore(path), NeverJobs())
    queued = old.start(ir, RunConfig(backends=["aer_shots"]))
    running = old.start(ir, RunConfig(backends=["aer_shots"]))
    assert old.store.transition(running, ("queued",), status="running", started=time.time())

    # "A new process": the thread pool that held them is gone.
    fresh = RunService(SqliteStore(path), NeverJobs())
    assert sorted(fresh.reap_orphans()) == sorted([queued, running])
    for run_id in (queued, running):
        rec = fresh.store.get(run_id)
        assert rec is not None
        assert rec["status"] == "failed"
        assert "restarted" in rec["error"]
        assert rec["events"][-1]["status"] == "failed"
    assert fresh.reap_orphans() == []
    assert fresh.store.query("SELECT COUNT(*) AS n FROM runs WHERE status IN ('queued','running')")[0]["n"] == 0


def test_cancel_finishes_a_running_run_no_worker_holds(tmp_path: Any, graph: Any) -> None:
    runs = RunService(SqliteStore(str(tmp_path / "runs.db")), NeverJobs())
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = runs.start(ir, RunConfig(backends=["aer_shots"]))
    assert runs.store.transition(run_id, ("queued",), status="running", started=time.time())
    assert runs.cancel(run_id) == "cancelled"
    rec = runs.store.get(run_id)
    assert rec is not None and rec["status"] == "cancelled" and "restarted" in rec["error"]
