"""A loop (VQE, QAOA) on aer_calibrated: its observables follow the compiled layout (Phase 2.1 M7 finding).

The circuit is compiled for the calibration device, which widens it to every physical qubit and may permute them;
the Hamiltonian's Pauli labels are on the logical qubits. Before this fix every loop on aer_calibrated failed with
"observable 'IZ' has 2 qubits; the circuit has 127" (found by the offline savings evaluation). ibm_runtime already
mapped them (``physical_label``); the calibrated simulator now does the same.
"""

from __future__ import annotations

import json

import pytest

from qstudio_exec import RunConfig, run_graph


@pytest.mark.parametrize("device", ["FakeManilaV2"])
def test_vqe_on_the_calibrated_simulator_reaches_the_ground_state_energy_within_noise(device: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_CALIBRATION_DEVICE", device)
    g = json.loads(open("templates/workflows/vqe-h2.qstudio.json").read())["graph"]
    g["nodes"][0]["params"]["max_iters"] = 60
    out = run_graph(g, RunConfig(backends=["aer_calibrated"], conditions={"aer_calibrated": {"shots": 2000, "seed": 7}}))
    e = next(r["value"] for r in out["results"] if r["port"] == "energy")
    # Noiseless optimum on MENOS: -1.8572750 (the run's units). Readout and gate noise raise it; a wrong
    # observable mapping would not even run.
    assert -1.9 < e["value"] < -1.3


def test_the_label_follows_the_layout() -> None:
    from qiskit import QuantumCircuit, transpile
    from qiskit_ibm_runtime.fake_provider import FakeManilaV2

    from qstudio_exec.estimation import physical_label

    qc = QuantumCircuit(2)
    qc.h(0)
    qc.cx(0, 1)
    t = transpile(qc, FakeManilaV2(), initial_layout=[3, 1], seed_transpiler=1)
    assert t.num_qubits == 5
    lab = physical_label(t, "IZ")  # Z on logical qubit 0
    assert len(lab) == 5 and lab.count("Z") == 1 and lab[5 - 1 - t.layout.final_index_layout()[0]] == "Z"
    assert physical_label(qc, "ZI") == "ZI"  # no layout, same width: unchanged
