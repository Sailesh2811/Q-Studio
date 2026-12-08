"""QPU adapters: credentials from the environment only; fake-device path; Braket stub."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_exec import BackendUnavailable, RunConfig, RunError, get_backend, run_graph


def test_ibm_unavailable_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("QISKIT_IBM_TOKEN", "IBM_QUANTUM_API", "QSTUDIO_IBM_FAKE_BACKEND"):
        monkeypatch.delenv(var, raising=False)
    b = get_backend("ibm_runtime")
    t = b.target()
    assert not t.available and "QISKIT_IBM_TOKEN" in (t.unavailable_reason or "")
    assert b.requirements().credentials_required
    with pytest.raises(BackendUnavailable):
        b.device()


def test_ibm_reads_the_key_under_either_name(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_exec.ibm import IBMRuntime

    for var in ("QISKIT_IBM_TOKEN", "IBM_QUANTUM_API", "QSTUDIO_IBM_FAKE_BACKEND"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("IBM_QUANTUM_API", "alias-key")
    b = IBMRuntime()
    assert b.configured() and b.token() == "alias-key"
    monkeypatch.setenv("QISKIT_IBM_TOKEN", "qiskit-key")  # Qiskit's own name wins
    assert b.token() == "qiskit-key"
    b.configure({"IBM_QUANTUM_API": "org-secret"})  # an org secret wins over the environment
    assert b.token() == "org-secret"


def test_unavailable_qpu_is_not_routed(graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QISKIT_IBM_TOKEN", raising=False)
    monkeypatch.delenv("IBM_QUANTUM_API", raising=False)
    monkeypatch.delenv("QSTUDIO_IBM_FAKE_BACKEND", raising=False)
    with pytest.raises(RunError, match="QISKIT_IBM_TOKEN"):
        run_graph(graph("grover_builtin"), RunConfig(backends=["ibm_runtime"]))
    run = run_graph(graph("grover_builtin"), RunConfig(backends=["ibm_runtime", "aer_shots"]))
    assert run["routes"] == {"s0": "aer_shots"}


def test_braket_is_an_explicit_stub(graph: Any) -> None:
    b = get_backend("braket")
    assert not b.target().available and "stub" in (b.target().unavailable_reason or "")
    with pytest.raises(BackendUnavailable):
        b.compile_options(b.requirements())
    with pytest.raises(RunError, match="stub"):
        run_graph(graph("grover_builtin"), RunConfig(backends=["braket"]))


@pytest.mark.slow
def test_ibm_adapter_on_a_fake_device(graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    t = get_backend("ibm_runtime").target()
    assert t.available and t.max_qubits == 5 and t.coupling_map
    run = run_graph(graph("grover_builtin"), RunConfig(backends=["ibm_runtime"]))
    stage = run["stages"][0]
    assert stage["metadata"]["device"] == "fake_manila" and stage["metadata"].get("job_id")
    assert set(stage["artifact"]["gate_counts"]) <= {"cx", "rz", "sx", "x", "measure", "barrier"}  # native gates
    counts = run["results"][0]["value"]
    assert max(counts, key=counts.get) == "101"  # noisy, but still amplified


def test_ibm_rejects_unmeasured_and_noise(monkeypatch: pytest.MonkeyPatch, graph: Any) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    g = graph("grover_builtin")
    g["nodes"] = g["nodes"][:1]
    g["edges"] = []
    with pytest.raises(RunError, match="cannot return a statevector"):
        run_graph(g, RunConfig(backends=["ibm_runtime"]))


def test_physical_label_follows_the_transpiled_layout() -> None:
    """<P> on the device-width transpiled circuit equals <P> on the logical one."""
    from qiskit import QuantumCircuit, transpile
    from qiskit.quantum_info import SparsePauliOp, Statevector
    from qiskit.transpiler import CouplingMap

    from qstudio_exec.ibm import physical_label

    qc = QuantumCircuit(2)
    qc.ry(0.7, 0)
    qc.cx(0, 1)
    qc.rx(0.4, 1)
    tqc = transpile(qc, coupling_map=CouplingMap.from_line(5), initial_layout=[3, 1], optimization_level=0, basis_gates=["u", "cx"])
    for label in ["ZZ", "ZI", "IZ", "XY"]:
        exact = Statevector(qc).expectation_value(SparsePauliOp(label)).real
        phys = physical_label(tqc, label)
        assert len(phys) == 5
        assert abs(Statevector(tqc).expectation_value(SparsePauliOp(phys)).real - exact) < 1e-9


@pytest.mark.slow
def test_hybrid_stage_runs_on_the_fake_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    run = run_graph(
        {"nodes": [{"id": "v", "type": "vqe", "params": {"n": 2, "max_iters": 15}}], "edges": []},
        RunConfig(backends=["ibm_runtime"], conditions={"ibm_runtime": {"shots": 1000}}),
    )
    assert run["results"][0]["value"]["value"] < -0.5  # noisy device, but the loop optimises


def test_an_open_plan_loop_falls_back_from_session_to_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    """IBM's Open plan refuses sessions: a variational loop then runs in a batch, and says so."""
    import qiskit_ibm_runtime

    from qstudio_exec.ibm import IBMRuntime

    made: list[str] = []

    class Refused:
        def __init__(self, backend: Any) -> None:
            raise RuntimeError("You are not authorized to run a session when using the open plan.")

    class FakeBatch:
        def __init__(self, backend: Any) -> None:
            made.append("batch")

        def close(self) -> None:
            made.append("closed")

    monkeypatch.setattr(qiskit_ibm_runtime, "Session", Refused)
    monkeypatch.setattr(qiskit_ibm_runtime, "Batch", FakeBatch)
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    b = IBMRuntime()
    with b.loop_session():
        assert isinstance(b._mode, FakeBatch)
    assert made == ["batch", "closed"] and b._mode is None
    assert "batch mode" in (b._mode_note or "")
