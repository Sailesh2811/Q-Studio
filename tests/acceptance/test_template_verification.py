"""Every template ships a verification, run in CI (Phase 1.6 M4).

Each check states what the template must do from theory, not from a
previous run: oracle truth tables and reference circuits for its blocks
(exact unitary equivalence), and the distribution or value its output must
have (statistical tests at 99% confidence, or exact values).
"""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pytest
from qiskit import QuantumCircuit, qasm3
from qiskit.circuit.library import QFTGate
from qiskit.quantum_info import SparsePauliOp

from conftest import ROOT
from qstudio_api.verify import node_circuit
from qstudio_exec import RunConfig, run_graph
from qstudio_verify import check_distribution, check_equivalent

SHOTS = 8192
CONFIDENCE = 0.99


def graph(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "tests/fixtures/graphs" / f"{name}.json").read_text())


def run(name: str, **cond: Any) -> dict[str, Any]:
    res = run_graph(graph(name), RunConfig(backends=["menos"], conditions={"menos": {"shots": SHOTS, "seed": 11, **cond}}))
    return {k: v for s in res["stages"] for k, v in (s.get("outputs") or {}).items()}


def node(name: str, node_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    g = graph(name)
    return next(n for n in g["nodes"] if n["id"] == node_id), g.get("library") or {}


def grover(n: int, marked: list[str], k: int | None = None) -> dict[str, float]:
    """Exact Grover output distribution (k = the optimal iteration count when None)."""
    theta = math.asin(math.sqrt(len(marked) / 2**n))
    k = k if k is not None else math.floor(math.pi / (4 * theta))
    p = math.sin((2 * k + 1) * theta) ** 2
    rest = 2**n - len(marked)
    return {format(i, f"0{n}b"): (p / len(marked) if format(i, f"0{n}b") in marked else (1 - p) / rest) for i in range(2**n)}


def reference(n: int, inverse: bool = False) -> dict[str, Any]:
    qc = QuantumCircuit(n)
    qc.append(QFTGate(n).inverse() if inverse else QFTGate(n), range(n))
    return {"kind": "circuit", "qasm3": qasm3.dumps(qc.decompose(reps=3))}


def assert_counts(counts: dict[str, int], expected: dict[str, float]) -> None:
    out = check_distribution(counts, expected, CONFIDENCE)
    assert out["passed"], out


def test_grover_builtin() -> None:
    assert_counts(run("grover_builtin")["readout.counts"], grover(3, ["101"]))


def test_custom_oracle_grover() -> None:
    block, lib = node("custom_oracle_grover", "oracle")
    assert check_equivalent(node_circuit(block, lib), {"kind": "truth_table", "marked": ["1011"]})["passed"]
    assert_counts(run("custom_oracle_grover")["m.counts"], grover(4, ["1011"]))


def test_nested_composites_diffuser() -> None:
    block, lib = node("nested_composites", "diff")
    # The diffuser on 2 qubits: H·X·CZ·X·H (up to global phase).
    ref = QuantumCircuit(2)
    ref.h([0, 1])
    ref.x([0, 1])
    ref.cz(0, 1)
    ref.x([0, 1])
    ref.h([0, 1])
    assert check_equivalent(node_circuit(block, lib), {"kind": "circuit", "qasm3": qasm3.dumps(ref)})["passed"]
    assert_counts(run("nested_composites")["m.counts"], grover(2, ["10"]))  # one iteration finds it exactly


def test_qft_roundtrip() -> None:
    for node_id, inverse in (("f", False), ("fi", True)):
        block, _ = node("qft_roundtrip", node_id)
        block = {**block, "params": {"n": 4, **block.get("params", {})}}
        assert check_equivalent(node_circuit(block), reference(4, inverse))["passed"], node_id
    assert run("qft_roundtrip")["m.counts"] == {"1011": SHOTS}


def test_qpe_t_gate() -> None:
    # T = diag(1, e^{iπ/4}): phase 1/8, exact in 3 counting bits → 001.
    out = run("qpe_t_gate")
    counts = next(v for k, v in out.items() if k.endswith("counts"))
    assert counts == {"001": SHOTS}


def test_shor_finds_the_period_of_7_mod_15() -> None:
    for name in ("shor_iqft_composite", "shor_nested_composites"):
        out = run(name)
        counts = next(v for k, v in out.items() if k.endswith("counts"))
        t = len(next(iter(counts)))
        # Period 4: the counting register reads a multiple of 2^t / 4, each with probability 1/4.
        expected = {format(j * 2**t // 4, f"0{t}b"): 0.25 for j in range(4)}
        assert_counts(counts, expected)
        result = next(v for k, v in out.items() if k.endswith("factors"))
        assert sorted(result["factors"]) == [3, 5], (name, result)


def test_two_stage_bridge() -> None:
    out = run("two_stage_bridge")
    assert out["m0.counts"] == {"110": SHOTS}
    assert_counts(out["m1.counts"], grover(3, ["110"]))


def test_dynamic_feedforward() -> None:
    # |01⟩ → measure qubit 0 (reads 1) → the conditional X on qubit 1 fires → |11⟩, every shot.
    out = run("dynamic_feedforward")
    assert out["m.counts"] == {"11": SHOTS}


def test_vqe_demo_reaches_the_exact_ground_state() -> None:
    g = graph("vqe_demo")
    terms = g["nodes"][0]["params"]["hamiltonian"]
    ground = float(np.linalg.eigvalsh(SparsePauliOp.from_list([(lbl, c) for c, lbl in terms]).to_matrix()).min())
    assert run("vqe_demo")["vqe.energy"]["value"] == pytest.approx(ground, abs=1e-3)


def test_qaoa_finds_the_maximum_cut_of_the_square() -> None:
    out = run("qaoa_maxcut")
    assert sorted(out["qaoa.best"]) == ["0101", "1010"]  # the two maximum cuts (value 4)
    assert out["qaoa.energy"]["value"] == pytest.approx(-4.0, abs=1e-3)


def test_vqc_grover_learns_the_rule_then_finds_its_positives() -> None:
    out = run("vqc_grover")
    assert out["vqc.weights"]["accuracy"] == 1.0
    positives = [format(i, "04b") for i in range(16) if i & 0b11 == 0b11]  # qubits 0 and 1 set
    assert sorted(out["c2o.positives"]) == positives
    assert_counts(out["m.counts"], grover(4, positives))  # 4 of 16 marked: one iteration is exact


def test_qml_train_then_run_reaches_the_target_pattern() -> None:
    """Theory: H = Z₀ − Z₁ + Z₂ has its minimum −3 on |101⟩ (qubit 2,1,0 = 1,0,1); the trained circuit prepares it."""
    graph = json.loads((ROOT / "templates/workflows/qml-train-run.qstudio.json").read_text())["graph"]
    res = run_graph(graph, RunConfig(backends=["menos"]))
    out = {f"{t['node']}.{t['port']}": t["value"] for t in res["results"]}
    assert out["train.value"]["value"] == pytest.approx(-3, abs=1e-3)
    assert out["m.counts"] == {"101": 2048}
