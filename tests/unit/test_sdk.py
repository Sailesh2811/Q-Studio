"""The Qaulium Extension SDK (service side), against real compiles, real MENOS runs and exact linear algebra."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from qiskit import QuantumCircuit
from qiskit.quantum_info import Statevector

import qaulium_sdk as sdk

ROOT = Path(__file__).resolve().parents[2]
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]


def test_version_and_contract() -> None:
    assert sdk.VERSION == "0.2.0" and sdk.API_VERSION == "0.2"


def test_ir_builds_round_trips_and_diffs() -> None:
    ir = sdk.ir.build(GHZ)
    assert ir["schema"] == sdk.ir.SCHEMA_ID and sdk.ir.content_hash(ir).startswith("sha256:")
    again = sdk.ir.parse(sdk.ir.emit(ir))
    assert again == ir and sdk.ir.diff(ir, again)["same"] is True
    changed = json.loads(json.dumps(GHZ))
    next(n for n in changed["nodes"] if n["id"] == "ghz")["params"]["n"] = 5
    d = sdk.ir.diff(ir, sdk.ir.build(changed))
    assert d["same"] is False and d["nodes_changed"]["ghz"]["params"] == {"from": {"n": 4}, "to": {"n": 5}}
    with pytest.raises(sdk.ir.IRError):
        sdk.ir.parse("{}")


def test_unitaries_are_qiskits_exact_matrices() -> None:
    h = np.array(sdk.qtd.unitary("h"))
    assert np.allclose(h, np.array([[1, 1], [1, -1]]) / math.sqrt(2))
    rz = np.array(sdk.qtd.unitary("rz", [math.pi]))
    assert np.allclose(rz, np.diag([np.exp(-1j * math.pi / 2), np.exp(1j * math.pi / 2)]))
    with pytest.raises(sdk.qtd.QTDError, match="parameter"):
        sdk.qtd.unitary("rz")
    with pytest.raises(sdk.qtd.QTDError, match="not a unitary"):
        sdk.qtd.unitary("measure")


def far_ghz(n: int = 4) -> QuantumCircuit:
    qc = QuantumCircuit(n, n)
    qc.h(0)
    for q in range(1, n):
        qc.cx(0, q)
    qc.measure(range(n), range(n))
    return qc


def test_compile_hands_every_pass_to_the_hook_as_it_runs() -> None:
    seen: list[dict] = []
    out = sdk.compiler.compile(far_ghz(), "sdk:fake_manila", optimization_level=2, on_pass=seen.append)
    assert not out["cached"] and seen and [p["pass"] for p in seen] == [p["pass"] for p in out["passes"]]
    assert out["metrics"]["gates"] >= out["source_metrics"]["gates"] - 1
    assert set(out["circuit"].count_ops()) <= {"cx", "rz", "sx", "x", "measure", "ecr", "id", "reset", "delay", "barrier"}


def test_menos_counts_match_the_exact_distribution() -> None:
    qc = far_ghz(3)
    out = sdk.engine.run(qc, shots=4000, seed=7)
    assert out["engine"] == "menos" and out["plan"] and sum(out["counts"].values()) == 4000
    assert set(out["counts"]) <= {"000", "111"}  # exact: GHZ has no other outcome
    assert abs(out["counts"].get("000", 0) / 4000 - 0.5) < 0.05


def test_menos_statevector_equals_exact_linear_algebra() -> None:
    qc = QuantumCircuit(3)
    qc.h(0)
    qc.ry(0.7, 1)
    qc.cx(0, 2)
    qc.rz(1.3, 2)
    out = sdk.engine.run(qc, statevector=True)
    assert np.allclose(np.array(out["statevector"]), Statevector(qc).data, atol=1e-10)


def test_menos_refuses_instead_of_falling_back() -> None:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    qc.x(0)  # a gate after a measurement
    assert sdk.engine.preflight(qc) is not None
    with pytest.raises(sdk.engine.EngineRefused, match="mid-circuit"):
        sdk.engine.run(qc, shots=10)
