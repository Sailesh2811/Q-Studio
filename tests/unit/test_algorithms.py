"""Unit checks for the M2 library: optimizer, estimation, and each algorithm node."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from qstudio_exec import RunConfig, run_graph
from qstudio_nodes.library.variational import optimize


def E(a: str, b: str, c: str, d: str) -> dict[str, str]:
    return {"source": a, "sourcePort": b, "target": c, "targetPort": d}


def result(run: dict[str, Any], node: str, port: str) -> Any:
    return next(r["value"] for r in run["results"] if r["node"] == node and r["port"] == port)


@pytest.mark.parametrize("method", ["cobyla", "lbfgsb", "spsa", "adam"])
def test_optimizer_converges_on_quadratic(method: str) -> None:
    res = optimize(lambda x: float(np.sum((x - 0.3) ** 2)), np.zeros(3), method=method, maxiter=300, seed=1)
    assert res.value < 1e-2 and res.iterations == len(res.history) and res.evaluations >= res.iterations


def test_sampled_expectation_matches_exact() -> None:
    from qiskit import QuantumCircuit
    from qiskit.quantum_info import SparsePauliOp, Statevector
    from qiskit_aer import AerSimulator

    from qstudio_exec.estimation import sampled_expectations

    qc = QuantumCircuit(2)
    qc.ry(0.7, 0)
    qc.cx(0, 1)
    qc.rx(0.4, 1)
    labels = ["ZZ", "XI", "IY", "ZI"]
    exact = [float(Statevector(qc).expectation_value(SparsePauliOp(lab)).real) for lab in labels]
    sim = AerSimulator(seed_simulator=3)
    shots = 20000
    got = sampled_expectations(qc, labels, lambda c: sim.run(c, shots=shots).result().get_counts(0))
    for e, g in zip(exact, got, strict=True):
        assert abs(e - g) < 4 / math.sqrt(shots)


@pytest.mark.slow
def test_qpe_t_gate_phase() -> None:
    g = {
        "nodes": [
            {"id": "p", "type": "state_prep", "params": {"n": 1, "mode": "basis", "state": "1"}},
            {"id": "u", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "t", "q": [0]}]}},
            {"id": "q", "type": "qpe", "params": {"t": 3}},
        ],
        "edges": [E("p", "out", "q", "target"), E("u", "unitary", "q", "unitary")],
    }
    assert result(run_graph(g, RunConfig(backends=["aer_shots"])), "q", "phase")["phase"] == 0.125


@pytest.mark.slow
def test_amplitude_estimation() -> None:
    th = 2 * math.asin(math.sqrt(0.3))
    g = {
        "nodes": [
            {"id": "A", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "ry", "q": [0], "p": [th]}]}},
            {"id": "o", "type": "bitstrings_to_oracle", "params": {"n": 1, "marked": ["1"]}},
            {"id": "ae", "type": "amplitude_estimation", "params": {"n": 1, "t": 5}},
        ],
        "edges": [E("A", "unitary", "ae", "state_prep"), E("o", "oracle", "ae", "oracle")],
    }
    est = result(run_graph(g, RunConfig(backends=["aer_shots"])), "ae", "estimate")["estimate"]
    assert abs(est - 0.3) < 0.03


@pytest.mark.slow
@pytest.mark.parametrize(
    ("node", "params", "expected"),
    [
        ("bernstein_vazirani", {"n": 4, "secret": "1011"}, {"1011"}),
        ("deutsch_jozsa", {"n": 3, "function": "constant0"}, {"000"}),
        ("deutsch_jozsa", {"n": 3, "function": "constant1"}, {"000"}),
        ("deutsch_jozsa", {"n": 3, "function": "balanced", "mask": "110"}, {"110"}),
    ],
)
def test_oracle_algorithms(node: str, params: dict[str, Any], expected: set[str]) -> None:
    g = {"nodes": [{"id": "a", "type": node, "params": params}, {"id": "m", "type": "measure"}], "edges": [E("a", "out", "m", "in")]}
    assert set(result(run_graph(g, RunConfig(backends=["aer_shots"])), "m", "counts")) == expected


@pytest.mark.slow
def test_vqe_reaches_ground_energy() -> None:
    from qiskit.quantum_info import SparsePauliOp

    ham = [[1.0, "ZZ"], [0.5, "XI"], [0.5, "IX"]]
    exact = min(np.linalg.eigvalsh(SparsePauliOp.from_list([(lab, c) for c, lab in ham]).to_matrix()))
    run = run_graph({"nodes": [{"id": "v", "type": "vqe", "params": {"n": 2, "hamiltonian": ham, "max_iters": 200}}], "edges": []}, RunConfig(backends=["aer_statevector"]))
    assert abs(result(run, "v", "energy")["value"] - exact) < 1e-2


@pytest.mark.slow
def test_qaoa_finds_max_cut_of_square() -> None:
    run = run_graph({"nodes": [{"id": "q", "type": "qaoa", "params": {"n": 4}}], "edges": []}, RunConfig(backends=["aer_statevector"]))
    assert set(result(run, "q", "best")) <= {"0101", "1010"}


@pytest.mark.slow
def test_loop_node_minimises_body() -> None:
    body = {"num_qubits": 1, "symbols": {"theta": 1}, "ops": [{"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0, "mul": 1.0, "add": 0.0}]}]}
    g = {
        "nodes": [
            {"id": "b", "type": "circuit_block", "params": body},
            {"id": "l", "type": "loop", "params": {"n": 1, "hamiltonian": [[1.0, "Z"]], "max_iters": 100}},
        ],
        "edges": [E("b", "unitary", "l", "body")],
    }
    run = run_graph(g, RunConfig(backends=["aer_statevector"]))
    assert result(run, "l", "value")["value"] < -0.99


def test_shor_rejects_other_n() -> None:
    from qstudio_build import PythonBuildFactory

    _, errors, _ = PythonBuildFactory().check({"nodes": [{"id": "s", "type": "shor", "params": {"a": 4}}], "edges": []})
    assert errors and errors[0].code == "bad_params"


def test_loop_body_must_use_theta() -> None:
    from qstudio_exec import RunError

    g = {
        "nodes": [
            {"id": "b", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "h", "q": [0]}]}},
            {"id": "l", "type": "loop", "params": {"n": 1, "hamiltonian": [[1.0, "Z"]]}},
        ],
        "edges": [E("b", "unitary", "l", "body")],
    }
    with pytest.raises(RunError, match="symbol 'theta'"):
        run_graph(g, RunConfig(backends=["aer_statevector"]))
