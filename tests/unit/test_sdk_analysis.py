"""SDK 0.2 analysis modules against exact linear algebra and real MENOS runs (spec §7, §9: no mocked results)."""

from __future__ import annotations

import numpy as np
import pytest
from qiskit import QuantumCircuit
from qiskit.quantum_info import DensityMatrix, Kraus, Statevector, partial_trace

import qaulium_sdk as sdk
from qaulium_sdk import circuit as C
from qaulium_sdk import noise as N
from qaulium_sdk import verify as V


def bell() -> QuantumCircuit:
    qc = QuantumCircuit(2)
    qc.h(0)
    qc.cx(0, 1)
    return qc


def test_metrics_count_what_is_there() -> None:
    qc = QuantumCircuit(3, 3)
    qc.h(0)
    qc.cx(0, 1)
    qc.swap(1, 2)
    qc.ccx(0, 1, 2)
    qc.barrier()
    qc.measure(range(3), range(3))
    m = C.metrics(qc, basis=["cx", "h", "measure"])
    assert (m["single_qubit"], m["two_qubit"], m["multi_qubit"], m["swaps"], m["measurements"]) == (1, 2, 1, 1, 3)
    assert m["not_native"] == ["ccx", "swap"] and 0 < m["native_ratio"] < 1
    assert [qc.data[i].operation.name for i in m["critical_path"]][:4] == ["h", "cx", "swap", "ccx"]


def test_schedule_uses_only_target_durations() -> None:
    qtd = {"instructions": [{"name": "x", "per_qubits": [{"qubits": [0], "duration_s": 3e-8}, {"qubits": [1], "duration_s": 3e-8}]},
                            {"name": "cx", "per_qubits": [{"qubits": [0, 1], "duration_s": 3e-7}]}]}
    qc = QuantumCircuit(2)
    qc.x(0)
    qc.cx(0, 1)
    qc.x(1)
    s = C.schedule(qc, qtd)
    assert s["unit"] == "seconds" and s["total"] == pytest.approx(3e-8 + 3e-7 + 3e-8)
    assert s["per_qubit"][1]["idle"] == pytest.approx(0.0) and s["per_qubit"][0]["first"] == 0
    assert C.schedule(qc)["unit"] == "layers" and C.schedule(qc)["total"] == 3
    qc.h(0)
    assert C.schedule(qc, qtd)["durations_missing"] == {"h": 1}


def test_state_analysis_matches_exact_linear_algebra() -> None:
    qc = QuantumCircuit(3)
    qc.ry(0.9, 0)
    qc.cx(0, 1)
    qc.rz(0.4, 2)
    qc.h(2)
    psi = C.statevector(qc)  # MENOS
    exact = Statevector(qc).data
    assert np.allclose(psi, exact, atol=1e-10)
    rho01 = C.reduced_density(psi, [0, 1])
    assert np.allclose(rho01, partial_trace(DensityMatrix(exact), [2]).data, atol=1e-10)
    # Qubit 2 alone: H·RZ(0.4)|0⟩ has Bloch vector (cos 0.4, 0, ... ) — compared with the exact state's.
    assert np.allclose(C.bloch(psi, 2), C.bloch(exact, 2), atol=1e-10)
    assert np.linalg.norm(C.bloch(psi, 2)) == pytest.approx(1.0)  # a pure single-qubit state
    ent = C.entanglement(psi)["per_qubit_entropy"]
    assert ent[2] == pytest.approx(0.0, abs=1e-9) and ent[0] == pytest.approx(ent[1]) and ent[0] > 0.1


def test_equivalence_and_distribution_checks() -> None:
    a = bell()
    b = QuantumCircuit(2)
    b.h(0)
    b.h(1)
    b.cz(0, 1)
    b.h(1)  # h·cz·h on the target is cx
    assert V.equivalent(a, b)["equivalent"] is True
    c = QuantumCircuit(2)
    c.h(0)
    assert V.equivalent(a, c)["equivalent"] is False
    res = V.compare_counts({"00": 510, "11": 490}, {"00": 0.5, "11": 0.5})
    assert res["passed"] and res["tvd"] == pytest.approx(0.01)
    lo, hi = V.wilson(510, 1000, 0.95)
    assert lo < 0.51 < hi and hi - lo < 0.07
    assert V.shots_for(0.05, 4, 0.95) > 0


@pytest.mark.parametrize(
    ("channel", "params"),
    [("depolarizing", {"p": 0.2}), ("bit_flip", {"p": 0.15}), ("phase_flip", {"p": 0.3}), ("amplitude_damping", {"gamma": 0.25}),
     ("phase_damping", {"lambda": 0.4}), ("thermal_relaxation", {"t1": 50e-6, "t2": 70e-6, "time": 20e-6})],
)
def test_noisy_menos_matches_the_exact_density_matrix(channel: str, params: dict) -> None:
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.cx(0, 1)
    qc.ry(0.7, 1)
    qc.measure([0, 1], [0, 1])
    model = [{"channel": channel, "params": params}]
    out = N.run(qc, model, shots=40_000, seed=11)
    # Exact: the same channel after every gate on every qubit it acts on.
    ops = N.kraus(channel, params)
    rho = DensityMatrix.from_label("00")
    for inst in qc.remove_final_measurements(inplace=False).data:
        qs = [qc.find_bit(q).index for q in inst.qubits]
        rho = rho.evolve(inst.operation, qs)
        for q in qs:
            rho = rho.evolve(Kraus(ops), [q])
    exact = {format(i, "02b"): float(p) for i, p in enumerate(np.real(np.diag(rho.data)))}
    got = V.normalise(out["counts"])
    assert V.tvd(got, exact) < 0.015, (got, exact)
    assert out["engine"] == "menos" and out["applied"]


def test_readout_error_flips_the_reported_bit() -> None:
    qc = QuantumCircuit(1, 1)
    qc.measure(0, 0)
    got = V.normalise(N.run(qc, [{"channel": "readout", "p01": 0.2, "p10": 0.0}], shots=20_000, seed=5)["counts"])
    assert got.get("1", 0) == pytest.approx(0.2, abs=0.015)


def test_unrepresentable_noise_is_refused() -> None:
    with pytest.raises(N.NoiseError, match="leakage"):
        N.kraus("leakage", {})
    with pytest.raises(N.NoiseError, match="T2"):
        N.kraus("thermal_relaxation", {"t1": 1e-6, "t2": 5e-6, "time": 1e-7})
    assert sdk.VERSION == "0.2.0"
