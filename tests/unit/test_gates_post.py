"""Phase 2.3 M3: verification tiers 1–3 before a run (gates.py) and Tier 4 after it (post.py)."""

from __future__ import annotations

import copy
import json
import time
from typing import Any

from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api.gates import EXACT_LIMIT_QUBITS, exact_ground, tier_checks
from qstudio_api.main import app, runs
from qstudio_api.post import tier4, wilson
from qstudio_middleware.spec import derive, pauli_terms

client = TestClient(app)
UCCSD = json.loads((ROOT / "templates" / "workflows" / "vqe-h2-uccsd.qstudio.json").read_text())["graph"]


def by_check(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {i["check"]: i for i in items}


def test_a_clean_chemistry_workflow_passes_every_tier_and_gets_its_reference() -> None:
    items, refs = tier_checks(UCCSD, derive(UCCSD))
    assert all(i["status"] in ("passed", "info") for i in items), items
    assert {i["tier"] for i in items} == {1, 2, 3}
    assert refs["vqe"]["method"] == "exact diagonalization in the 2-electron sector"
    vqe = next(n for n in UCCSD["nodes"] if n["id"] == "vqe")
    full = exact_ground(pauli_terms(vqe["params"]["hamiltonian"]), 4)
    assert full <= refs["vqe"]["energy"] + 1e-12  # the sector's minimum is never below the full minimum


def test_broken_symmetry_is_caught_with_the_node_and_field() -> None:
    g = copy.deepcopy(UCCSD)
    g["nodes"].insert(1, {"id": "x", "type": "circuit_block", "params": {"num_qubits": 4, "ops": [{"op": "x", "q": [3]}]}})
    g["edges"] = [
        {"id": "a", "source": "ans", "sourcePort": "out", "target": "x", "targetPort": "in"},
        {"id": "b", "source": "x", "sourcePort": "unitary", "target": "vqe", "targetPort": "ansatz"},
    ]
    found = by_check(tier_checks(g, derive(UCCSD))[0])
    assert found["particle_number"]["status"] == "error" and found["particle_number"]["field"] == "system.electrons"
    assert found["spin_z"]["status"] == "error"


def test_structural_and_invariant_faults() -> None:
    g = copy.deepcopy(UCCSD)
    vqe = next(n for n in g["nodes"] if n["id"] == "vqe")
    vqe["params"]["initial_params"] = [0.0, 0.0]
    assert by_check(tier_checks(g)[0])["parameter_count"]["status"] == "error"
    vqe["params"]["initial_params"] = [0.0] * 3
    vqe["params"]["hamiltonian"] = [*vqe["params"]["hamiltonian"], [[0.0, 0.3], "XXXX"]]
    assert by_check(tier_checks(g)[0])["hermitian"]["status"] == "error"
    vqe["params"]["hamiltonian"] = [[1.0, "ZZZ"]]
    assert by_check(tier_checks(g)[0])["hamiltonian_width"]["status"] == "error"


def test_too_large_says_so() -> None:
    n = EXACT_LIMIT_QUBITS + 1
    g = {"schema": "qstudio-graph/v0.3", "name": "big", "nodes": [{"id": "vqe", "type": "vqe", "params": {"n": n, "hamiltonian": [[1.0, "Z" * n]]}}], "edges": []}
    item = by_check(tier_checks(g)[0])["exact_reference"]
    assert item["status"] == "info" and f"skipped: system too large (limit {EXACT_LIMIT_QUBITS} qubits)" in item["message"]


def test_tier4_judges_against_the_tolerance_only_when_the_spec_states_one() -> None:
    result = {"results": [{"node": "vqe", "port": "energy", "value": {"value": -1.13}}, {"node": "m", "port": "counts", "value": {"00": 900, "11": 124}}]}
    refs = {"vqe": {"energy": -1.1362, "method": "exact diagonalization"}}
    free = by_check(tier4(result, {"references": refs})["items"])
    assert free["reference"]["status"] == "info" and "not judged" in free["reference"]["message"]
    assert free["shot_noise"]["shots"] == 1024
    tight = tier4(result, {"references": refs, "energy_abs": 1e-3})
    assert tight["status"] == "failed" and by_check(tight["items"])["reference"]["status"] == "error"
    assert tier4(result, {"references": refs, "energy_abs": 0.01})["status"] == "passed"
    lo, hi = wilson(900, 1024)
    assert lo < 900 / 1024 < hi


def test_a_run_with_a_spec_gets_its_tier4_after_it_ends() -> None:
    w = f"wf-post-{time.time_ns()}"
    doc = client.post(f"/workflows/{w}/spec/draft", json={"graph": UCCSD}).json()["draft"]
    doc["tolerances"] = {"energy_abs": 0.5}
    assert client.post(f"/workflows/{w}/spec", json={"doc": doc}).status_code == 200
    r = client.post("/runs", json={"graph": UCCSD, "backends": ["menos"], "workflow": {"id": w}, "checks": True, "no_cache": True})
    rec = runs.wait(r.json()["run_id"], 300)
    assert rec and rec["status"] == "succeeded", rec and rec.get("error")
    post = None
    for _ in range(50):
        post = (runs.store.get(rec["id"]) or {}).get("middleware_post") or {}
        if post.get("status"):
            break
        time.sleep(0.1)
    assert post and post["status"] == "passed" and post["energy_abs"] == 0.5
    assert by_check(post["items"])["reference"]["status"] == "passed"


def test_a_calibrated_noisy_run_gets_its_recipe_and_a_mitigated_copy() -> None:
    g = {
        "schema": "qstudio-graph/v0.3",
        "name": f"cal-{time.time_ns()}",
        "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    r = client.post("/runs", json={"graph": g, "backends": ["aer_calibrated"], "conditions": {"aer_calibrated": {"seed": 3}}, "checks": True, "no_cache": True})
    rec = runs.wait(r.json()["run_id"], 300)
    assert rec and rec["status"] == "succeeded", rec and rec.get("error")
    s5 = next(s for s in rec["middleware"]["stages"] if s["id"] == "s5_suppress")
    assert s5["status"] == "passed" and "simulator_noisy" in s5["summary"]
    assert {i["check"] for i in s5["items"]} >= {"error_aware_layout", "readout_mitigation_distributions", "layout_cost"}
    post: dict[str, Any] = {}
    for _ in range(50):
        post = (runs.store.get(rec["id"]) or {}).get("middleware_post") or {}
        if post.get("status"):
            break
        time.sleep(0.1)
    item = by_check(post["items"])["readout_mitigation"]
    raw_counts = next(t["value"] for t in rec["result"]["results"] if t["port"] == "counts")
    assert item["status"] == "passed" and item["calibration"]["shots_per_state"] == 4096
    assert abs(sum(item["mitigated"].values()) - 1) < 1e-6 and all(v >= 0 for v in item["mitigated"].values())
    assert item["mitigated"]["11"] > item["raw"]["11"]  # closer to the ideal P(11) = 1
    assert next(t["value"] for t in rec["result"]["results"] if t["port"] == "counts") == raw_counts  # the raw result is untouched


def test_s6_predicts_with_its_band_on_the_calibrated_device() -> None:
    g = {
        "schema": "qstudio-graph/v0.3",
        "name": f"bound-{time.time_ns()}",
        "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    r = client.post("/runs", json={"graph": g, "backends": ["aer_calibrated"], "conditions": {"aer_calibrated": {"seed": 3}}, "checks": True, "no_cache": True})
    rec = runs.wait(r.json()["run_id"], 300)
    assert rec is not None
    s6 = next(s for s in rec["middleware"]["stages"] if s["id"] == "s6_bounds")
    item = next(i for i in s6["items"] if i["check"] == "predicted_fidelity")
    assert 0 < item["estimate"]["p_hat"] < 1 and item["interval"]["low"] <= item["interval"]["high"]
    assert "independent, Markovian" in item["message"] and set(item["cost_terms"]) == {"depth", "two_qubit", "est_error", "est_runtime", "est_variance"}


def test_the_bounds_library_by_hand() -> None:
    from qiskit import QuantumCircuit, transpile

    from qstudio_exec.aer import calibrated_simulator
    from qstudio_middleware.bounds import compact, estimate, exact_fidelity, interval, load_calibration
    from qstudio_middleware.profiles import from_backend

    dev, _ = calibrated_simulator("FakeBrisbane")
    prof = from_backend(dev)
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.cx(0, 1)
    qc.measure([0, 1], [0, 1])
    c = transpile(qc, backend=dev, optimization_level=1, seed_transpiler=11)
    est = estimate(c, prof)
    assert abs(est.p_hat - est.terms["gates"] * est.terms["readout"] * est.terms["idle_T1"] * est.terms["idle_T2"]) < 1e-12
    small, active = compact(c)
    assert small.num_qubits == 2 and len(active) == 2
    exact = exact_fidelity(c, prof)["success"]
    assert abs(exact - est.p_hat) < 0.05
    cal = load_calibration()
    assert cal and cal["residual_q05"] <= cal["residual_q95"] and cal["n"] >= 10
    assert interval(0.5, None)["low"] is None


def test_s2_measures_the_loadings_and_s3_needs_a_spec_tolerance() -> None:
    g = {
        "schema": "qstudio-graph/v0.3",
        "name": f"load-{time.time_ns()}",
        "nodes": [{"id": "load", "type": "data_loader", "params": {"n": 3, "kind": "mps", "layers": 2, "data": [1, 2, 3, 4, 4, 3, 2, 1]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "load", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    r = client.post("/runs", json={"graph": g, "backends": ["menos"], "checks": True, "no_cache": True})
    rec = runs.wait(r.json()["run_id"], 300)
    assert rec and rec["status"] == "succeeded", rec and rec.get("error")
    by = {s["id"]: s for s in rec["middleware"]["stages"]}
    item = by["s2_load"]["items"][0]
    kinds = [(row["kind"], row.get("layers")) for row in item["table"]]
    assert kinds[0] == ("amplitude", None) and ("mps", 1) in kinds
    exact = item["table"][0]
    assert abs(exact["fidelity"] - 1) < 1e-9  # amplitude loading is exact
    assert item["recommended"] is None or item["recommended"]["fidelity"] >= 0.99
    assert by["s3_compress"]["skip"] == "not_applicable" and "no compression tolerance" in by["s3_compress"]["reason"]
    # checks off: S2 still measures (it is not a check), from the request's graph
    off = runs.wait(client.post("/runs", json={"graph": g, "backends": ["menos"], "no_cache": True}).json()["run_id"], 300)
    assert off is not None and next(s for s in off["middleware"]["stages"] if s["id"] == "s2_load")["status"] == "passed"
