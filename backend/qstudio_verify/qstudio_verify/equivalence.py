"""Exact unitary equivalence of a circuit against what it should do.

A spec is one of:

* ``{"kind": "truth_table", "marked": ["101", …]}`` — an oracle: −1 on the
  marked basis states, +1 elsewhere (bitstrings are qubit n−1 … qubit 0);
* ``{"kind": "circuit", "qasm3": "OPENQASM 3.0; …"}`` — a reference circuit;
* ``{"kind": "matrix", "matrix": [[[re, im], …], …]}`` — the unitary itself
  (row-major, little-endian like Qiskit).

Equivalence is ``U = e^{iφ} V`` for some global phase φ, checked on the full
2ⁿ × 2ⁿ operators (so up to ``EXACT_MAX_QUBITS`` qubits: 12 qubits is a
4096 × 4096 complex matrix, 256 MiB). The result reports how far apart they
are, so a failure says by how much.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, TypedDict

import numpy as np
from qiskit import QuantumCircuit, qasm3
from qiskit.quantum_info import Operator

EXACT_MAX_QUBITS = 12
#: Largest allowed ‖U − e^{iφ}V‖_max for "equal" (numerical noise of the simulators).
ATOL = 1e-8


class Spec(TypedDict, total=False):
    kind: str
    marked: list[str]
    qasm3: str
    matrix: list[list[list[float]]]


def spec_hash(spec: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def spec_operator(spec: dict[str, Any], num_qubits: int) -> Operator:
    kind = spec.get("kind")
    dim = 2**num_qubits
    if kind == "truth_table":
        marked = [str(b) for b in spec.get("marked", [])]
        bad = [b for b in marked if len(b) != num_qubits or set(b) - {"0", "1"}]
        if bad:
            raise ValueError(f"truth-table entries must be {num_qubits}-bit strings; got {bad}")
        diag = np.ones(dim, dtype=complex)
        for b in marked:
            diag[int(b, 2)] = -1
        return Operator(np.diag(diag))
    if kind == "circuit":
        ref = qasm3.loads(str(spec["qasm3"]))
        ref = ref.remove_final_measurements(inplace=False)
        if ref.num_qubits != num_qubits:
            raise ValueError(f"the reference circuit has {ref.num_qubits} qubits; the block has {num_qubits}")
        return Operator(ref)
    if kind == "matrix":
        m = np.array([[complex(re, im) for re, im in row] for row in spec["matrix"]], dtype=complex)
        if m.shape != (dim, dim):
            raise ValueError(f"the matrix must be {dim}×{dim} for {num_qubits} qubits; got {m.shape[0]}×{m.shape[1]}")
        if not np.allclose(m.conj().T @ m, np.eye(dim), atol=1e-8):
            raise ValueError("the declared matrix is not unitary")
        return Operator(m)
    raise ValueError(f"unknown spec kind {kind!r}; use truth_table, circuit or matrix")


def distance(u: np.ndarray, v: np.ndarray) -> tuple[float, float]:
    """(max |U − e^{iφ}V| over entries, the φ that minimises it): equivalence up to global phase."""
    # φ from the largest entry of V (a stable reference), then compare everything.
    k = np.unravel_index(np.argmax(np.abs(v)), v.shape)
    phase = 0.0 if abs(v[k]) < 1e-12 else float(np.angle(u[k] / v[k]))
    return float(np.max(np.abs(u - np.exp(1j * phase) * v))), phase


def check_equivalent(circuit: QuantumCircuit, spec: dict[str, Any]) -> dict[str, Any]:
    """Is the circuit's unitary the spec's, up to global phase? Exact, ≤ EXACT_MAX_QUBITS."""
    qc = circuit.remove_final_measurements(inplace=False)
    n = qc.num_qubits
    if n > EXACT_MAX_QUBITS:
        return {"passed": None, "method": "exact", "qubits": n, "reason": f"{n} qubits: exact equivalence is checked up to {EXACT_MAX_QUBITS} (a 2ⁿ × 2ⁿ matrix)."}
    if any(inst.operation.name in ("measure", "reset") or inst.operation.name in ("if_else", "while_loop", "for_loop", "switch_case") for inst in qc.data):
        return {"passed": False, "method": "exact", "qubits": n, "reason": "the block measures, resets or branches inside: it has no unitary to compare."}
    u = Operator(qc).data
    v = spec_operator(spec, n).data
    dist, phase = distance(u, v)
    passed = bool(dist <= ATOL)
    out: dict[str, Any] = {"passed": passed, "method": "exact", "qubits": n, "max_difference": dist, "global_phase": phase, "spec_kind": spec.get("kind")}
    if not passed:
        # Point at the first basis state where they differ (column = input state).
        diff = np.abs(u - np.exp(1j * phase) * v)
        col = int(np.argmax(diff.max(axis=0)))
        out["reason"] = f"differs from the spec by up to {dist:.3g} (input state |{col:0{n}b}⟩ differs most)"
        if spec.get("kind") == "truth_table" and np.allclose(u, np.diag(np.diag(u)), atol=1e-6):
            # A phase oracle: say which states the block marks and which it should.
            signs = np.diag(u) * np.exp(-1j * phase)
            out["marked_by_block"] = [f"{i:0{n}b}" for i in range(2**n) if signs[i].real < 0]
            out["marked_by_spec"] = sorted(spec.get("marked", []))
    return out
