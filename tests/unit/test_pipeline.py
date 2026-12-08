"""Phase 1.9 M3: Run with checks: Build → Validate → Debug checks → Compile →
Cost gate → Execute, cached by content, with a fidelity target."""

from __future__ import annotations

import time
from typing import Any

from fastapi.testclient import TestClient

from qstudio_api.main import app, runs

client = TestClient(app)


def grover(n: int = 2, name: str = "g") -> dict[str, Any]:
    return {
        "schema": "qstudio-graph/v0.3",
        "name": name,
        "nodes": [{"id": "g", "type": "grover", "params": {"n": n, "marked": ["1" * n]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }


def checked(graph: dict[str, Any], **body: Any) -> dict[str, Any]:
    r = client.post("/runs", json={"graph": graph, "checks": True, **body})
    assert r.status_code == 200, r.text
    assert r.json()["checking"] is True
    rec = runs.wait(r.json()["run_id"], 120)
    assert rec is not None
    return rec


def stages(rec: dict[str, Any]) -> list[tuple[str, str]]:
    return [(e["stage"], e["status"]) for e in rec["events"] if e["type"] == "pipeline"]


def test_a_clean_graph_passes_every_stage_then_runs() -> None:
    rec = checked(grover(name=f"clean-{time.time_ns()}"), no_cache=True)
    assert rec["status"] == "succeeded", rec.get("error")
    seen = stages(rec)
    order = [s for s, st in seen if st == "passed"]
    assert order == ["build", "validate", "checks", "compile", "cost"]
    assert ("execute", "running") in seen
    report = rec["checks"]
    assert [s["stage"] for s in report["stages"]] == ["build", "validate", "checks", "compile", "cost"]
    tc = [i for i in next(s for s in report["stages"] if s["stage"] == "checks")["items"] if i["check"] == "transpile_equivalence"]
    assert tc and all(i["status"] == "passed" for i in tc)
    assert report["cached"] is False and report["total_ms"] > 0


def test_an_unchanged_graph_reuses_its_checks_and_says_so() -> None:
    g = grover(name=f"twice-{time.time_ns()}")
    g["nodes"][0]["params"]["iterations"] = 1  # an IR no other test checks
    first = checked(g, no_cache=True)
    second = checked(g, no_cache=False)
    assert first["checks"]["cached"] is False
    assert second["checks"]["cached"] is True
    cached = [s for s in second["checks"]["stages"] if s["cached"]]
    assert {s["stage"] for s in cached} == {"validate", "checks", "compile"}
    assert any(e.get("cached") for e in second["events"] if e["type"] == "pipeline")


def test_an_unbound_parameter_stops_the_run_at_its_node_with_a_fix() -> None:
    g = {
        "schema": "qstudio-graph/v0.3",
        "name": "unbound",
        "nodes": [
            {"id": "c", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0}]}], "symbols": {"theta": 1}}},
            {"id": "m", "type": "measure"},
        ],
        "edges": [{"id": "e", "source": "c", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    rec = checked(g)
    assert rec["status"] == "blocked"
    blocked = rec["checks"]["blocked"]
    assert blocked["stage"] == "checks"
    item = next(i for i in rec["checks"]["stages"][-1]["items"] if i["check"] == "unbound_parameter")
    assert item["node"] == "c" and item["fix"]["action"] == "bind_or_sweep" and "theta" in item["message"]
    assert not rec.get("result")  # nothing ran


def test_a_build_error_stops_at_build() -> None:
    g = grover()
    g["edges"] = [{"id": "e", "source": "g", "sourcePort": "nope", "target": "m", "targetPort": "in"}]
    rec = checked(g)
    assert rec["status"] == "blocked" and rec["checks"]["blocked"]["stage"] == "build"
    assert rec["checks"]["stages"][0]["items"][0]["status"] == "error"


def test_warnings_never_stop_a_run() -> None:
    g = grover(name=f"warn-{time.time_ns()}")
    g["nodes"].append({"id": "lonely", "type": "qft", "params": {"n": 2}})
    rec = checked(g, no_cache=True)
    items = next(s for s in rec["checks"]["stages"] if s["stage"] == "checks")["items"]
    assert any(i["check"] == "unused_node" and i["node"] == "lonely" and i["status"] == "warning" for i in items)
    assert rec["status"] in ("succeeded", "failed")  # it ran (the lonely QFT has nothing to measure)
    assert rec["checks"].get("blocked") is None


def test_a_fidelity_target_picks_the_cheapest_compiler_that_meets_it() -> None:
    rec = checked(grover(3, name=f"fid-{time.time_ns()}"), backends=["aer_noisy"], fidelity_target=0.5, no_cache=True)
    assert rec["status"] == "succeeded", rec.get("error")
    comp = rec["checks"]["compile"]
    assert comp["target"] == 0.5 and "density-matrix" in comp["method"]
    chosen = comp["chosen"]
    ok = [c for c in comp["candidates"] if c["ok"] and c["fidelity"] >= 0.5]
    assert chosen["two_qubit_gates"] == min(c["two_qubit_gates"] for c in ok)
    assert 0.5 <= chosen["fidelity"] <= 1


def test_no_compiler_meeting_the_target_stops_before_running_with_options() -> None:
    rec = checked(grover(3, name=f"fid-high-{time.time_ns()}"), backends=["aer_noisy"], fidelity_target=0.9999, no_cache=True)
    assert rec["status"] == "blocked"
    b = rec["checks"]["blocked"]
    assert b["stage"] == "compile" and b["reason"] == "fidelity_not_met" and "estimated" in b["message"]
    assert {o["action"] for o in b["options"]} >= {"change_backend", "reduce_size", "lower_target", "allow_approximate"}
    assert rec["checks"]["compile"]["closest"]["fidelity"] < 0.9999
    assert not rec.get("result")


def test_an_ideal_simulator_meets_any_target_and_says_why() -> None:
    rec = checked(grover(2, name=f"ideal-{time.time_ns()}"), backends=["menos"], fidelity_target=0.999, no_cache=True)
    assert rec["status"] == "succeeded"
    assert "ideal simulator" in rec["checks"]["compile"]["method"]


def test_the_fidelity_estimate_uses_the_runs_noise_setting() -> None:
    # aer_shots has no noise model by default; the user's noise setting is what the run will use.
    rec = checked(grover(2, name=f"noise-{time.time_ns()}"), backends=["aer_shots"], conditions={"aer_shots": {"noise": "depolarizing"}}, fidelity_target=0.5, no_cache=True)
    assert rec["status"] == "succeeded", rec.get("error")
    assert "density-matrix" in rec["checks"]["compile"]["method"]
    assert all(c["fidelity"] < 1 for c in rec["checks"]["compile"]["candidates"] if c["ok"])


def test_a_fidelity_that_cannot_be_estimated_stops_the_run_instead_of_counting_as_zero() -> None:
    wide = {
        "schema": "qstudio-graph/v0.3",
        "name": f"wide-{time.time_ns()}",
        "nodes": [{"id": "q", "type": "qft", "params": {"n": 13}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "q", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    rec = checked(wide, backends=["aer_noisy"], fidelity_target=0.5, no_cache=True)
    assert rec["status"] == "blocked"
    b = rec["checks"]["blocked"]
    assert b["reason"] == "fidelity_unknown" and "too large to estimate" in b["message"]
    assert {o["action"] for o in b["options"]} == {"change_backend", "reduce_size", "clear_target"}
    assert all(c["fidelity"] is None for c in rec["checks"]["compile"]["candidates"] if c["ok"])


def test_the_default_confirmation_threshold_is_for_qpu_runs_only() -> None:
    from qstudio_api.pipeline import Pipeline, Request

    assert Pipeline._uses_qpu(Request(graph={}, backends=["aer_shots"])) is False
    assert Pipeline._uses_qpu(Request(graph={}, backends=["menos"], stage_backends={"s1": "ibm_runtime"})) is True


def test_a_transpile_check_the_sdk_cannot_make_is_a_note_not_a_stop() -> None:
    # PennyLane's compiler keeps no pre-transpile circuit: nothing to compare, so the run goes ahead.
    rec = checked(grover(2, name=f"pl-{time.time_ns()}"), backends=["pennylane_default"], no_cache=True)
    assert rec["status"] == "succeeded", rec.get("error") or rec["checks"].get("blocked")
    tc = [i for s in rec["checks"]["stages"] for i in s["items"] if i["check"] == "transpile_equivalence"]
    assert tc and all(i["status"] == "info" for i in tc)
