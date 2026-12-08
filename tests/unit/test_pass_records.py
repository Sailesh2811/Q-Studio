"""Per-pass records of a compile (qstudio_compile/compilers/passes.py): measured, never changing the result."""

from __future__ import annotations

import pytest
from qiskit import QuantumCircuit, qasm3

from qstudio_compile.base import CompileOptions
from qstudio_compile.compilers import compile_circuit
from qstudio_compile.metrics import circuit_metrics

LINE = [[0, 1], [1, 0], [1, 2], [2, 1], [2, 3], [3, 2]]


def ghz_far(n: int = 4) -> QuantumCircuit:
    qc = QuantumCircuit(n, n)
    qc.h(0)
    for q in range(1, n):
        qc.cx(0, q)  # on a line, qubit 0 is not next to 2 and 3: routing must add SWAPs
    qc.measure(range(n), range(n))
    return qc


def test_every_qiskit_pass_is_recorded_with_measured_counts() -> None:
    out = compile_circuit(ghz_far(), CompileOptions(optimization_level=1, coupling_map=LINE, basis_gates=["cx", "u", "measure"], seed=7))
    passes = out.passes
    assert passes and [p["index"] for p in passes] == list(range(len(passes)))
    names = {p["pass"] for p in passes}
    assert {"SabreLayout", "SabreSwap"} & names or "VF2Layout" in names, names
    assert all(p["kind"] in ("analysis", "transformation") and p["ms"] >= 0 for p in passes)
    final = passes[-1]
    assert final["gate_counts"] == {str(k): int(v) for k, v in out.circuit.count_ops().items()}
    # Some pass introduced operations the source did not have (routing or basis translation), and says so.
    assert any(p["added"] for p in passes)
    assert all("snapshot" not in p for p in passes)


def test_recording_does_not_change_the_compiled_circuit(monkeypatch: pytest.MonkeyPatch) -> None:
    import secrets

    from qstudio_compile import compilers

    monkeypatch.setattr(compilers, "_store", None)  # no stored compile either: both compile for real

    # A seed no other compile used, so neither compile can come from the cache (memory or a stored one).
    opts = dict(optimization_level=2, coupling_map=LINE, basis_gates=["cx", "u", "measure"], seed=secrets.randbelow(2**31))
    on = compile_circuit(ghz_far(), CompileOptions(**opts, record_passes=True))
    from qstudio_compile.compilers import clear_cache

    clear_cache()
    off = compile_circuit(ghz_far(), CompileOptions(**opts, record_passes=False))
    assert not on.cached and not off.cached
    assert qasm3.dumps(on.circuit) == qasm3.dumps(off.circuit)
    assert on.passes and off.passes is None


def test_snapshots_compile_afresh_and_hold_the_circuit_after_each_change() -> None:
    opts = CompileOptions(optimization_level=1, coupling_map=LINE, basis_gates=["cx", "u", "measure"], seed=3, pass_snapshots=True)
    out = compile_circuit(ghz_far(), opts)
    assert not out.cached
    snaps = [p for p in out.passes if "snapshot" in p]
    assert snaps and all(p["kind"] == "transformation" for p in snaps)
    assert "OPENQASM 3" in snaps[-1]["snapshot"]


def test_a_cache_hit_carries_the_original_record() -> None:
    opts = CompileOptions(optimization_level=1, coupling_map=LINE, basis_gates=["cx", "u", "measure"], seed=5)
    first = compile_circuit(ghz_far(), opts)
    again = compile_circuit(ghz_far(), CompileOptions(optimization_level=1, coupling_map=LINE, basis_gates=["cx", "u", "measure"], seed=5))
    assert again.cached and again.passes == [{k: v for k, v in p.items() if k != "snapshot"} for p in first.passes]


def test_tket_passes_are_timed_one_by_one() -> None:
    out = compile_circuit(ghz_far(), CompileOptions(compiler="pytket", optimization_level=3, coupling_map=LINE, basis_gates=["cx", "u", "measure"], seed=9))
    tket = [p for p in out.passes if p["stage"] == "tket"]
    assert [p["pass"] for p in tket] == ["FullPeepholeOptimise", "CliffordSimp", "RemoveRedundancies"]
    assert all(p["ops"] >= 0 and p["two_qubit"] >= 0 for p in tket)
    assert any(p["stage"] == "qiskit (map to target)" for p in out.passes)


def test_metrics_count_swaps() -> None:
    qc = QuantumCircuit(3)
    qc.swap(0, 1)
    qc.swap(1, 2)
    qc.cx(0, 2)
    assert circuit_metrics(qc)["swaps"] == 2
