"""Phase 2.3 M1: every run path passes the Studio Middleware's stages (PLAN.md §15 Q6).

Checks-off runs record their checks as "skipped by user setting"; re-runs,
comparisons, data sweeps and resumes record why checks do not run; a run on
real hardware always runs its gates; ``QSTUDIO_PIPELINE=legacy`` restores the
old code path.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app, runs
from qstudio_api.pipeline import Pipeline
from qstudio_middleware import STAGE_IDS

client = TestClient(app)


def bell(name: str) -> dict[str, Any]:
    return {
        "schema": "qstudio-graph/v0.3",
        "name": name,
        "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }


def unbound(name: str) -> dict[str, Any]:
    return {
        "schema": "qstudio-graph/v0.3",
        "name": name,
        "nodes": [
            {"id": "c", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0}]}], "symbols": {"theta": 1}}},
            {"id": "m", "type": "measure"},
        ],
        "edges": [{"id": "e", "source": "c", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }


def stages(rec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    report = rec["middleware"]
    assert [s["id"] for s in report["stages"]] == list(STAGE_IDS)
    return {s["id"]: s for s in report["stages"]}


def finished(run_id: str) -> dict[str, Any]:
    rec = runs.wait(run_id, 120)
    assert rec is not None
    return rec


def test_a_checks_off_run_records_its_checks_as_skipped_by_user_setting() -> None:
    r = client.post("/runs", json={"graph": bell(f"off-{time.time_ns()}"), "backends": ["aer_shots"], "no_cache": True})
    assert r.status_code == 200 and r.headers["X-Cache"] == "bypass"
    rec = finished(r.json()["run_id"])
    assert rec["status"] == "succeeded" and rec.get("checks") is None
    by = stages(rec)
    assert rec["middleware"]["kind"] == "unchecked" and rec["middleware"]["hardware"] is False
    assert by["s1_gates"]["status"] == "skipped" and by["s1_gates"]["skip"] == "user_setting"
    assert by["s1_gates"]["reason"].startswith("Skipped by user setting")
    assert by["s4_compile"]["skip"] == "user_setting"
    assert by["s0_spec"]["status"] == by["s6_bounds"]["status"] == by["s7_execute"]["status"] == "passed"
    assert by["s2_load"]["skip"] == by["s3_compress"]["skip"] == "not_applicable"  # no Data loader; no compression tolerance
    assert by["s5_suppress"]["skip"] == "not_applicable" and "ideal simulator" in by["s5_suppress"]["reason"]
    assert by["s8_post"]["skip"] == by["s9_provenance"]["skip"] == "not_applicable"  # they run when the run ends


def test_a_checks_off_run_that_does_not_build_is_refused_as_before() -> None:
    graph = bell("broken")
    graph["edges"][0]["target"] = "nowhere"
    r = client.post("/runs", json={"graph": graph})
    assert r.status_code == 422 and r.json()["detail"]["errors"]


def test_a_rerun_records_why_checks_are_not_repeated() -> None:
    first = finished(client.post("/runs", json={"graph": bell(f"re-{time.time_ns()}"), "backends": ["aer_shots"]}).json()["run_id"])
    r = client.post(f"/runs/{first['id']}/rerun")
    assert r.status_code == 200
    rec = finished(r.json()["run_id"])
    assert rec["rerun_of"] == first["id"] and rec["status"] == "succeeded"
    by = stages(rec)
    assert rec["middleware"]["kind"] == "rerun"
    assert by["s1_gates"]["skip"] == "not_applicable" and "re-run" in by["s1_gates"]["reason"]
    assert by["s0_spec"]["summary"].startswith("The recorded IR")


def test_a_comparison_records_its_stages_per_run() -> None:
    r = client.post("/compare", json={"graph": bell(f"cmp-{time.time_ns()}"), "backends": ["aer_shots", "menos"]})
    assert r.status_code == 200
    for row in r.json()["runs"]:
        by = stages(finished(row["run_id"]))
        assert by["s1_gates"]["skip"] == "not_applicable" and "comparison" in by["s1_gates"]["reason"]
        assert by["s7_execute"]["status"] == "passed"


def test_real_hardware_runs_always_run_their_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """A checks-off request on real hardware becomes a checked run (the QPU is simulated here)."""
    monkeypatch.setattr(Pipeline, "_uses_qpu", staticmethod(lambda req: True))
    r = client.post("/runs", json={"graph": unbound(f"qpu-{time.time_ns()}"), "backends": ["aer_shots"], "checks": False})
    assert r.status_code == 200
    body = r.json()
    assert body["checking"] is True and "always run their checks" in body["checks_forced"]
    rec = finished(body["run_id"])
    assert rec["status"] == "blocked" and rec["checks"]["blocked"]["stage"] == "checks"
    assert rec["middleware"]["hardware"] is True and rec["middleware"]["route"]["node"] == "c"
    # A good graph: the checks (S0 spec, S1 gates, which hold Tier 1 and Tier 2) run, never skipped (§0.3.3).
    good = client.post("/runs", json={"graph": bell(f"qpu-ok-{time.time_ns()}"), "backends": ["aer_shots"], "checks": False}).json()
    assert good["checking"] is True and good["checks_forced"]
    by = stages(finished(good["run_id"]))
    assert by["s1_gates"]["status"] in ("passed", "warned") and by["s0_spec"]["status"] != "skipped"


def test_a_rerun_on_real_hardware_runs_its_gates_first(monkeypatch: pytest.MonkeyPatch) -> None:
    good = finished(client.post("/runs", json={"graph": bell(f"qpu-re-{time.time_ns()}"), "backends": ["aer_shots"]}).json()["run_id"])
    bad = client.post("/runs", json={"graph": unbound(f"qpu-bad-{time.time_ns()}"), "backends": ["aer_shots"]}).json()["run_id"]
    finished(bad)
    monkeypatch.setattr(Pipeline, "_uses_qpu", staticmethod(lambda req: True))
    ok = finished(client.post(f"/runs/{good['id']}/rerun").json()["run_id"])
    by = stages(ok)
    assert by["s1_gates"]["status"] in ("passed", "warned") and any(i["check"] == "transpile_equivalence" for i in by["s1_gates"]["items"])
    r = client.post(f"/runs/{bad}/rerun")
    assert r.status_code == 422
    assert any(e["code"] == "unbound_parameter" and e["node"] == "c" for e in r.json()["detail"]["errors"])


def test_the_legacy_flag_restores_the_old_code_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_PIPELINE", "legacy")
    rec = finished(client.post("/runs", json={"graph": bell(f"legacy-{time.time_ns()}"), "backends": ["aer_shots"]}).json()["run_id"])
    assert rec["status"] == "succeeded" and rec.get("middleware") is None
    checked = finished(client.post("/runs", json={"graph": bell(f"legacy-c-{time.time_ns()}"), "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    assert checked["status"] == "succeeded" and checked.get("middleware") is None and checked["checks"]["stages"]


def test_a_mistyped_flag_fails_the_run_visibly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_PIPELINE", "midleware")
    rec = finished(client.post("/runs", json={"graph": bell(f"typo-{time.time_ns()}"), "checks": True}).json()["run_id"])
    assert rec["status"] == "failed" and "QSTUDIO_PIPELINE" in rec["error"]


def test_a_checked_run_keeps_its_stage_report() -> None:
    rec = finished(client.post("/runs", json={"graph": bell(f"chk-{time.time_ns()}"), "backends": ["aer_shots"], "checks": True, "no_cache": True}).json()["run_id"])
    by = stages(rec)
    assert rec["middleware"]["kind"] == "checked" and len(rec["middleware"]["policy"]) == 64
    assert [by[s]["status"] for s in ("s0_spec", "s1_gates", "s4_compile", "s6_bounds", "s7_execute")] == ["passed"] * 5
    assert all(by[s]["mode"] in ("observe", "warn", "enforce") for s in by)


def test_a_gate_failure_marks_the_node_and_everything_downstream_stale() -> None:
    graph = unbound(f"stale-{time.time_ns()}")
    rec = finished(client.post("/runs", json={"graph": graph, "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    assert rec["status"] == "blocked"
    marks = client.get(f"/runs/{rec['id']}/stale").json()
    assert len(marks) == 1
    mark = marks[0]
    assert mark["cause"] == "gate_failure" and mark["node"] == "c" and mark["stage"] == "s1_gates"
    assert mark["detail"]["downstream"] == ["c", "m"] and mark["detail"]["check"] == "unbound_parameter"
    ok = finished(client.post("/runs", json={"graph": bell(f"fresh-{time.time_ns()}"), "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    assert client.get(f"/runs/{ok['id']}/stale").json() == []


def test_downstream_follows_edges_breadth_first_and_survives_cycles() -> None:
    from qstudio_api.stale import downstream

    g = {"edges": [{"source": "a", "target": "b"}, {"source": "b", "target": "c"}, {"source": "a", "target": "d"}, {"source": "c", "target": "a"}]}
    assert downstream(g, "a") == ["a", "b", "d", "c"]
    assert downstream(g, "zz") == ["zz"] and downstream(None, "a") == ["a"]


def test_failure_injection_a_corrupted_cache_entry_is_dropped_and_the_checks_rerun() -> None:
    g = bell(f"corrupt-{time.time_ns()}")
    first = finished(client.post("/runs", json={"graph": g, "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    assert first["status"] == "succeeded"
    runs.store.execute("UPDATE check_results SET report = ? WHERE org_id = ?", ("{not json", "local"))
    again = finished(client.post("/runs", json={"graph": g, "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    assert again["status"] == "succeeded" and again["checks"]["cached"] is False
    third = finished(client.post("/runs", json={"graph": g, "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    assert third["checks"]["cached"] is True  # recomputed and stored again


def test_failure_injection_a_stage_that_crashes_fails_the_run_visibly(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api import run_stages

    def boom(self: Any, ctx: Any, policy: Any) -> Any:
        raise RuntimeError("injected")

    monkeypatch.setattr(run_stages.CostStage, "run", boom)
    rec = finished(client.post("/runs", json={"graph": bell(f"boom-{time.time_ns()}"), "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    assert rec["status"] == "failed" and "injected" in rec["error"]
    by = stages(rec)
    assert by["s6_bounds"]["status"] == "failed" and by["s7_execute"]["skip"] == "stopped"


def test_a_spec_never_holds_a_secret() -> None:
    from qstudio_middleware.spec import SpecError

    from qstudio_api.main import specs

    doc = {"pack": "optimization", "pack_version": "1.0", "problem": {"kind": "maxcut"}, "methods": {"note": {"api_key": "sk-" + "a" * 40}}, "locked": []}
    with pytest.raises(SpecError, match="refused"):
        specs.save("local", f"wf-secret-{time.time_ns()}", doc, actor="user", user_id="local")
