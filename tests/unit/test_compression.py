"""Compression and data loading (Phase 1.6 M10): MPS layers, the Data Loader, approximate compiles."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from qiskit import QuantumCircuit
from qiskit.circuit.library import UnitaryGate
from qiskit.quantum_info import Statevector, random_statevector, random_unitary

from qstudio import DataLoader, Graph, Measure
from qstudio_api.main import app
from qstudio_build import get_build_factory
from qstudio_compile import CompileError, CompileOptions, compile_circuit
from qstudio_exec import RunConfig, RunError, Runner
from qstudio_nodes import mps

client = TestClient(app)
GAUSS = list(np.exp(-((np.arange(256) - 128) / 40.0) ** 2))


def circuit_of(layers: list[list[mps.Gate]], n: int) -> QuantumCircuit:
    qc = QuantumCircuit(n)
    for gates in layers:
        for g in gates:
            qc.append(UnitaryGate(g.matrix), list(g.qubits))
    return qc


def test_gates_apply_in_qiskits_qubit_order() -> None:
    psi = random_statevector(16, seed=3).data
    u = random_unitary(4, seed=5).data
    qc = QuantumCircuit(4)
    qc.append(UnitaryGate(u), [2, 0])
    assert np.allclose(mps.apply(psi, mps.Gate((2, 0), u), 4), Statevector(psi).evolve(qc).data)


def test_a_bond_dimension_2_state_needs_one_layer() -> None:
    ghz = np.zeros(2**7)
    ghz[0] = ghz[-1] = 1
    layers, fidelity = mps.prepare(ghz, 1)
    assert fidelity == pytest.approx(1, abs=1e-12)
    assert abs(np.vdot(ghz / np.linalg.norm(ghz), Statevector(circuit_of(layers, 7)).data)) ** 2 == pytest.approx(1, abs=1e-12)


def test_reported_fidelity_is_the_circuits_and_rises_with_layers() -> None:
    target = random_statevector(2**7, seed=11).data
    seen = []
    for count in (1, 2, 4):
        layers, fidelity = mps.prepare(target, count)
        assert abs(np.vdot(target, Statevector(circuit_of(layers, 7)).data)) ** 2 == pytest.approx(fidelity, abs=1e-9)
        seen.append(fidelity)
    assert seen == sorted(seen)


def loader(**params: Any) -> Graph:
    g = Graph("load")
    d = g.add(DataLoader(**params), "load")
    m = g.add(Measure(), "m")
    g.connect(d.out, m["in"])
    return g


def test_the_data_loader_loads_each_kind() -> None:
    angle = loader(n=3, kind="angle", data=[0.0, np.pi, np.pi / 2]).run(shots=2000)["stages"][0]["outputs"]["m.counts"]
    assert set(angle) == {"010", "110"}  # q1 = |1⟩, q2 = |+⟩, q0 = |0⟩
    smooth = loader(n=6, kind="mps", data=GAUSS[::4], layers=2).run(shots=4000)["stages"][0]["outputs"]["m.counts"]
    peak = max(smooth, key=smooth.get)
    assert 28 <= int(peak, 2) <= 36  # the Gaussian's centre (32)


def test_the_loader_preview_measures_depth_and_fidelity() -> None:
    r = client.post("/nodes/data-loader/preview", json={"params": {"n": 8, "kind": "mps", "data": GAUSS, "layers": 1}})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["engine"] == "menos" and 0.99 < p["fidelity"] < 1
    assert p["two_qubit_gates"] < p["exact"]["two_qubit_gates"] / 5  # far fewer than exact loading
    more = client.post("/nodes/data-loader/preview", json={"params": {"n": 8, "kind": "mps", "data": GAUSS, "layers": 4}}).json()
    assert more["fidelity"] > p["fidelity"] and more["depth"] > p["depth"]
    exact = client.post("/nodes/data-loader/preview", json={"params": {"n": 8, "kind": "amplitude", "data": GAUSS}}).json()
    assert exact["fidelity"] == pytest.approx(1, abs=1e-9)
    assert client.post("/nodes/data-loader/preview", json={"params": {"n": 2, "kind": "mps", "data": [1, 2, 3, 4, 5]}}).status_code == 422


def run_with(options: dict[str, Any], backend: str = "menos") -> dict[str, Any]:
    g = loader(n=8, kind="amplitude", data=GAUSS).to_json()
    g["compile"] = {"compiler": "qiskit", "optimization_level": 1, "options": options}
    return Runner(get_build_factory().build(g), RunConfig(backends=[backend])).run()["stages"][0]


@pytest.mark.parametrize("backend", ["menos", "aer_calibrated"])
def test_mps_resynthesis_saves_gates_for_a_measured_fidelity(backend: str) -> None:
    exact = run_with({}, backend)
    approx = run_with({"approximate": {"method": "mps", "fidelity": 0.99}}, backend)
    check = approx["transpile_check"]
    assert check["method"] == "state_fidelity" and check["engine"] == "menos" and check["passed"]
    assert 0.99 <= check["fidelity"] < 1
    assert check["mapping"]["passed"] is True  # mapping the approximate circuit to the target is exact
    assert approx["artifact"]["two_qubit_gates"] * 5 < exact["artifact"]["two_qubit_gates"]
    assert "MPS resynthesis" in approx["artifact"]["compile"]["recipe"]


def test_qiskit_approximate_synthesis_is_measured_too() -> None:
    """Its cost depends on the circuit (here 0.86 at degree 0.9): measured and reported, never assumed."""
    rough = run_with({"approximate": {"method": "qiskit", "degree": 0.9}})["transpile_check"]
    exact = run_with({"approximate": {"method": "qiskit", "degree": 1.0}})["transpile_check"]
    assert rough["method"] == exact["method"] == "state_fidelity" and rough["engine"] == "menos"
    assert 0 < rough["fidelity"] < exact["fidelity"] and exact["fidelity"] == pytest.approx(1, abs=1e-9)


def test_an_unreached_fidelity_fails_the_run() -> None:
    with pytest.raises(RunError, match="below the target"):
        run_with({"approximate": {"method": "mps", "fidelity": 0.999999999, "max_layers": 1}})


def test_approximate_compiles_refuse_what_they_cannot_take() -> None:
    from qiskit.circuit import Parameter

    qc = QuantumCircuit(1)
    qc.ry(Parameter("t"), 0)
    with pytest.raises(CompileError, match="parameter bound"):
        compile_circuit(qc, CompileOptions(extra={"approximate": {"method": "mps"}}))
    with pytest.raises(CompileError, match="approximate: give"):
        compile_circuit(QuantumCircuit(1), CompileOptions(extra={"approximate": {"method": "magic"}}))
    with pytest.raises(CompileError, match="unknown option 'approximation_degree'"):
        compile_circuit(QuantumCircuit(1), CompileOptions(extra={"approximation_degree": 0.9}))


def test_compare_shows_saving_and_fidelity() -> None:
    graph = loader(n=8, kind="amplitude", data=GAUSS).to_json()
    picks = [{"compiler": "qiskit", "optimization_level": 1}, {"compiler": "qiskit", "optimization_level": 1, "options": {"approximate": {"method": "mps", "fidelity": 0.99}}}]
    r = client.post("/graphs/compile/compare", json={"graph": graph, "backend": "menos", "candidates": picks})
    assert r.status_code == 200, r.text
    exact, approx = r.json()["stages"][0]["candidates"]
    assert exact["current"] and not approx["current"]
    assert approx["saved_two_qubit_gates"] == exact["two_qubit_gates"] - approx["two_qubit_gates"] > 0
    assert 0.99 <= approx["check"]["fidelity"] < 1


def test_exact_state_preparation_where_qiskits_fails() -> None:
    """On some machines Qiskit 2.5.2's StatePreparation refuses this vector ("not unitary"; it
    depends on the numerics); state_preparation is exact either way, and so is the fallback."""
    from qstudio_compile.qiskit_adapter import rotations_prep, state_preparation

    v = np.asarray(GAUSS) / np.linalg.norm(GAUSS)
    qc = QuantumCircuit(8)
    qc.append(state_preparation(list(v)), range(8))
    assert abs(np.vdot(v, Statevector(qc).data)) ** 2 == pytest.approx(1, abs=1e-9)
    qc = QuantumCircuit(8)
    qc.append(rotations_prep(list(v)), range(8))
    assert abs(np.vdot(v, Statevector(qc).data)) ** 2 == pytest.approx(1, abs=1e-9)
    rng = np.random.default_rng(4)
    for w in (rng.normal(size=32), rng.normal(size=32) + 1j * rng.normal(size=32)):
        w = w / np.linalg.norm(w)
        qc = QuantumCircuit(5)
        qc.append(rotations_prep(list(w)), range(5))
        assert abs(np.vdot(w, Statevector(qc).data)) ** 2 == pytest.approx(1, abs=1e-9)
