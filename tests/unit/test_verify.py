"""Proof that it's correct (Phase 1.6 M4): Verify, the compile check, statistics, assertions."""

from __future__ import annotations

import json
import math
from typing import Any

import pytest
from fastapi.testclient import TestClient
from qiskit import QuantumCircuit, qasm3
from qiskit.circuit.library import QFTGate

from conftest import ROOT
from qstudio_api.main import app
from qstudio_exec import RunConfig, RunError, run_graph
from qstudio_verify import check_compiled, check_distribution, check_equivalent

client = TestClient(app)


def graph(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "tests/fixtures/graphs" / f"{name}.json").read_text())


def qft_reference(n: int, inverse: bool = False) -> str:
    qc = QuantumCircuit(n)
    qc.append(QFTGate(n).inverse() if inverse else QFTGate(n), range(n))
    return qasm3.dumps(qc.decompose(reps=3))


ORACLE = {"id": "oracle", "type": "circuit_block", "params": {"num_qubits": 4, "ops": [{"op": "x", "q": [2]}, {"op": "mcz", "q": [0, 1, 2, 3]}, {"op": "x", "q": [2]}]}}


def verify(node: dict[str, Any], spec: dict[str, Any], extra: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    g = {"schema": "qstudio-graph/v0.2", "name": "t", "nodes": [node, *(extra or [])], "edges": []}
    r = client.post("/verify", json={"graph": g, "node": node["id"], "spec": spec})
    assert r.status_code == 200, r.text
    return r.json()


# -- Verify: exact unitary equivalence ---------------------------------------------------------
def test_a_qft_block_equals_the_reference_qft() -> None:
    out = verify({"id": "f", "type": "qft", "params": {"n": 4}}, {"kind": "circuit", "qasm3": qft_reference(4)})
    assert out["result"]["passed"] is True and out["result"]["method"] == "exact" and out["result"]["max_difference"] < 1e-9


def test_an_iqft_is_not_a_qft() -> None:
    out = verify({"id": "fi", "type": "iqft", "params": {"n": 3}}, {"kind": "circuit", "qasm3": qft_reference(3)})
    assert out["result"]["passed"] is False and "differs" in out["result"]["reason"]


def test_the_template_oracle_marks_exactly_1011() -> None:
    out = verify(ORACLE, {"kind": "truth_table", "marked": ["1011"]})
    assert out["result"]["passed"] is True


def test_a_deliberately_wrong_oracle_fails_and_says_what_it_marks() -> None:
    wrong = json.loads(json.dumps(ORACLE))
    wrong["params"]["ops"] = [{"op": "x", "q": [1]}, {"op": "mcz", "q": [0, 1, 2, 3]}, {"op": "x", "q": [1]}]  # flips the wrong qubit
    out = verify(wrong, {"kind": "truth_table", "marked": ["1011"]})
    res = out["result"]
    assert res["passed"] is False
    assert res["marked_by_block"] == ["1101"] and res["marked_by_spec"] == ["1011"]


def test_a_matrix_spec() -> None:
    h = 1 / math.sqrt(2)
    block = {"id": "h", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "h", "q": [0]}]}}
    out = verify(block, {"kind": "matrix", "matrix": [[[h, 0], [h, 0]], [[h, 0], [-h, 0]]]})
    assert out["result"]["passed"] is True
    with pytest.raises(ValueError, match="not unitary"):
        check_equivalent(QuantumCircuit(1), {"kind": "matrix", "matrix": [[[1, 0], [1, 0]], [[0, 0], [1, 0]]]})


def test_badges_follow_the_block_version_and_promotion_needs_a_pass() -> None:
    token = client.post("/auth/dev/login", json={"email": "verifier@example.com"})
    headers = {"Authorization": f"Bearer {token.json()['token']}"} if token.status_code == 200 else {}
    # A version of the oracle no other test has verified (an extra X·X pair: same behaviour).
    oracle = {**ORACLE, "params": {**ORACLE["params"], "ops": [{"op": "x", "q": [0]}, {"op": "x", "q": [0]}, *ORACLE["params"]["ops"]]}}
    g = {"schema": "qstudio-graph/v0.2", "name": "t", "nodes": [oracle], "edges": []}
    promoted = {**oracle, "params": {**oracle["params"], "promoted": {"name": "Mark 1011"}}}
    body = {"name": "mark-1011", "node": promoted, "visibility": "org"}
    assert client.post("/library", json=body, headers=headers).status_code == 409  # not verified yet
    assert client.post("/verify/status", json={"graph": g}, headers=headers).json()["oracle"]["status"] == "none"
    client.post("/verify", json={"graph": g, "node": "oracle", "spec": {"kind": "truth_table", "marked": ["1011"]}}, headers=headers)
    status = client.post("/verify/status", json={"graph": g}, headers=headers).json()["oracle"]
    assert status["status"] == "verified" and status["spec"]["marked"] == ["1011"]
    assert client.post("/library", json=body, headers=headers).status_code == 200
    # An edit is a new version: no badge until it is verified again.
    edited = {**oracle, "params": {**oracle["params"], "ops": oracle["params"]["ops"][1:]}}
    g2 = {**g, "nodes": [edited]}
    assert client.post("/verify/status", json={"graph": g2}, headers=headers).json()["oracle"]["status"] == "none"


def test_blocks_that_are_not_one_circuit_are_refused_clearly() -> None:
    g = {"schema": "qstudio-graph/v0.2", "name": "t", "nodes": [{"id": "vqe", "type": "vqe", "params": {"n": 2}}], "edges": []}
    r = client.post("/verify", json={"graph": g, "node": "vqe", "spec": {"kind": "truth_table", "marked": []}})
    assert r.status_code == 422 and "one circuit" in r.json()["detail"]


# -- the compile check, on every compile -------------------------------------------------------
CASES = [(name, backend) for name in ("grover_builtin", "qft_roundtrip", "qpe_t_gate", "custom_oracle_grover", "shor_iqft_composite", "two_stage_bridge") for backend in ("menos", "aer_shots")]
# Routed onto a 127-qubit device with its calibrated noise. The small circuits exercise the
# layout-aware check; simulating 12-qubit Shor with the device's full noise model takes ~17
# minutes here and checks nothing more, so it is left out.
CASES += [(name, "aer_calibrated") for name in ("grover_builtin", "qft_roundtrip", "qpe_t_gate", "custom_oracle_grover", "two_stage_bridge")]


@pytest.mark.parametrize(("name", "backend"), CASES)
def test_every_compile_is_checked_and_passes(name: str, backend: str) -> None:
    res = run_graph(graph(name), RunConfig(backends=[backend]))
    for st in res["stages"]:
        if st["engine"] != "quantum":
            continue
        check = st["transpile_check"]
        assert check["passed"] is True, (st["id"], check)
        # Exact for small circuits; a device-routed (calibrated) or wider one by random states on its layout.
        routed = backend == "aer_calibrated"
        assert check["method"] == ("exact" if st["artifact"]["num_qubits"] <= 10 and not routed else "random_states")


def test_a_broken_compile_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    import qstudio_compile.compilers as cc
    import qstudio_compile.compilers.qiskit as adapter

    # A fresh compile, not one served from the compile cache.
    monkeypatch.setattr(cc, "_store", None)
    cc.clear_cache()
    real = adapter.transpile

    def drops_a_gate(qc: QuantumCircuit, **kw: Any) -> QuantumCircuit:
        out = real(qc, **kw)
        broken = out.copy_empty_like()
        dropped = False
        for inst in out.data:
            if not dropped and inst.operation.name in ("cx", "cz", "h", "x") :
                dropped = True
                continue
            broken.append(inst)
        return broken

    monkeypatch.setattr(adapter, "transpile", drops_a_gate)
    try:
        with pytest.raises(RunError, match="compiling changed what the circuit does"):
            run_graph(graph("qft_roundtrip"), RunConfig(backends=["menos"]))
    finally:
        # The broken compile is in the in-memory compile cache now: a later test of the same
        # circuit would be served it (found by random test order, Phase 1.12 M1).
        cc.clear_cache()


def test_unchecked_circuits_say_why() -> None:
    res = run_graph(graph("dynamic_feedforward"), RunConfig(backends=["aer_shots"]))
    check = next(s for s in res["stages"] if s["engine"] == "quantum")["transpile_check"]
    assert check["passed"] is None and "mid-way" in check["reason"]
    wide = QuantumCircuit(24)
    assert check_compiled(wide, wide)["passed"] is None


# -- statistics ---------------------------------------------------------------------------------
def grover_distribution(n: int, marked: list[str], k: int) -> dict[str, float]:
    theta = math.asin(math.sqrt(len(marked) / 2**n))
    p_marked = math.sin((2 * k + 1) * theta) ** 2
    rest = 2**n - len(marked)
    return {format(i, f"0{n}b"): (p_marked / len(marked) if format(i, f"0{n}b") in marked else (1 - p_marked) / rest) for i in range(2**n)}


def test_measured_grover_counts_match_theory_and_a_wrong_expectation_does_not() -> None:
    res = run_graph(graph("grover_builtin"), RunConfig(backends=["menos"], conditions={"menos": {"shots": 8192, "seed": 3}}))
    counts = res["stages"][0]["outputs"]["readout.counts"]
    ok = check_distribution(counts, grover_distribution(3, ["101"], 2), confidence=0.99)
    assert ok["passed"] and ok["tvd"] < ok["tvd_noise_bound"]
    wrong = check_distribution(counts, grover_distribution(3, ["011"], 2), confidence=0.99)
    assert not wrong["passed"] and "unlikely" in wrong["reason"]
    impossible = check_distribution({"00": 10, "11": 5}, {"00": 1.0})
    assert not impossible["passed"] and "forbids" in impossible["reason"]


# -- assertion nodes ------------------------------------------------------------------------------
def with_assert(prep: dict[str, Any], check: str, **params: Any) -> dict[str, Any]:
    n = prep["n"]
    return {
        "schema": "qstudio-graph/v0.2",
        "name": "assert",
        "nodes": [
            {"id": "prep", "type": "state_prep", "params": prep},
            {"id": "check", "type": check, "params": {"n": n, **params}},
            {"id": "m", "type": "measure", "params": {"n": n}},
        ],
        "edges": [
            {"source": "prep", "sourcePort": "out", "target": "check", "targetPort": "in"},
            {"source": "check", "sourcePort": "out", "target": "m", "targetPort": "in"},
        ],
    }


@pytest.mark.parametrize(
    ("prep", "check", "params"),
    [
        ({"n": 3, "mode": "basis", "state": "101"}, "assert_classical", {"value": "101"}),
        ({"n": 3, "mode": "uniform"}, "assert_uniform", {}),
        ({"n": 2, "mode": "basis", "state": "10"}, "assert_probability", {"bitstring": "10", "op": ">", "p": 0.99}),
        ({"n": 2, "mode": "basis", "state": "01"}, "assert_expectation", {"pauli": "ZZ", "low": -1, "high": -0.99}),
        ({"n": 3, "mode": "basis", "state": "110"}, "assert_classical", {"qubits": [1, 2], "value": "11"}),
    ],
)
def test_assertions_that_hold(prep: dict[str, Any], check: str, params: dict[str, Any]) -> None:
    events: list[dict[str, Any]] = []
    res = run_graph(with_assert(prep, check, **params), RunConfig(backends=["menos"]), emit=events.append)
    assertion = res["stages"][0]["assertions"][0]
    assert assertion["passed"] and assertion["node"] == "check"
    assert any(e["type"] == "phase" and e["phase"] == "verifying" for e in events)
    # Assertions add no gates.
    plain = run_graph({**with_assert(prep, check, **params)}, RunConfig(backends=["menos"]))
    assert plain["stages"][0]["artifact"]["gate_counts"] == res["stages"][0]["artifact"]["gate_counts"]


@pytest.mark.parametrize(
    ("prep", "check", "params", "message"),
    [
        ({"n": 3, "mode": "uniform"}, "assert_classical", {}, "not in a single basis state"),
        ({"n": 2, "mode": "basis", "state": "01"}, "assert_uniform", {}, "not uniform"),
        ({"n": 2, "mode": "uniform"}, "assert_probability", {"bitstring": "11", "op": ">", "p": 0.8}, "P(11) = 0.250000"),
        ({"n": 2, "mode": "basis", "state": "00"}, "assert_expectation", {"pauli": "ZZ", "low": -1, "high": 0}, "⟨ZZ⟩ = 1.000000"),
    ],
)
def test_a_failed_assertion_fails_the_run_with_a_clear_message(prep: dict[str, Any], check: str, params: dict[str, Any], message: str) -> None:
    with pytest.raises(RunError) as err:
        run_graph(with_assert(prep, check, **params), RunConfig(backends=["menos"]))
    assert "assertion check failed" in str(err.value) and message in str(err.value)
