"""Did compiling change what the circuit does? Checked on every compile.

The compiled circuit must equal the circuit before transpiling, up to global
phase and the qubit layout the transpiler chose:

* up to ``EXACT_MAX_QUBITS`` qubits: the two unitaries are compared exactly
  (``Operator.from_circuit`` undoes the initial and final layout);
* above that, or when the circuit was routed onto a device's qubits: ``SAMPLES``
  random product input states are run through both, following the layout
  (inputs placed by the initial layout, outputs read by the final layout,
  routing ancillas required to return to |0⟩), on the physical qubits the
  compiled circuit touches (up to ``RANDOM_MAX_QUBITS``). This is evidence,
  not proof: two different circuits pass only if they act identically on
  every sampled state;
* otherwise, and for circuits that measure mid-way, reset or branch (no
  unitary), the check says it was not done and why. It never reports a pass
  it did not make.

Measurements: each qubit must still be measured into the same classical bit.
When every qubit is measured at the end, a compiler may also drop phases just
before measurement (diagonal gates, which measurement cannot see; TKET does
this). The two circuits are then equal *as measured* exactly when
V·U† is diagonal, and the check passes with ``"as_measured": True`` saying so.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Operator, Statevector

from .equivalence import distance

#: Exact comparison of 2ⁿ × 2ⁿ unitaries up to this width (10 qubits: 16 MiB each).
EXACT_MAX_QUBITS = 10
#: Random-input comparison up to this width (statevectors, 16·2ⁿ bytes).
RANDOM_MAX_QUBITS = 20
SAMPLES = 3
#: Largest entry difference between unitaries still counted equal. Rounding in a
#: compiled circuit of ~10³ gates reaches ~1e-8; a compile that changes the circuit
#: differs by O(1) (a dropped gate, a sign: up to 2).
TOL = 1e-6
#: A compiled circuit whose unitary is this close in process fidelity is the same
#: circuit for every purpose a run has (a dropped gate or a sign is ≥ 1e-3 away).
PROCESS_TOL = 1e-6

_NON_UNITARY = {"measure", "reset", "if_else", "while_loop", "for_loop", "switch_case", "box"}


def _unitary_part(qc: QuantumCircuit) -> QuantumCircuit | None:
    body = qc.remove_final_measurements(inplace=False)
    if any(inst.operation.name in _NON_UNITARY for inst in body.data):
        return None
    if body.parameters:
        return None
    return body


def _measure_map(qc: QuantumCircuit) -> dict[int, int]:
    """qubit index → classical bit index of the circuit's (final) measurements."""
    return {qc.find_bit(inst.qubits[0]).index: qc.find_bit(inst.clbits[0]).index for inst in qc.data if inst.operation.name == "measure"}


def _final_layout(qc: QuantumCircuit, n: int) -> list[int]:
    return list(qc.layout.final_index_layout(filter_ancillas=True)) if qc.layout is not None else list(range(n))


def _measurements_moved(source: QuantumCircuit, compiled: QuantumCircuit) -> str | None:
    """Why the compiled circuit measures differently, or None when each qubit still lands in the same bit."""
    want = _measure_map(source)
    got = _measure_map(compiled)
    final = _final_layout(compiled, source.num_qubits)
    for v, bit in sorted(want.items()):
        if got.get(final[v]) != bit:
            return f"qubit {v} is measured into bit {bit} before compiling and into {got.get(final[v])} after"
    if len(got) != len(want):
        return f"{len(want)} measurements before compiling, {len(got)} after"
    return None


def _outputs(preps: list[QuantumCircuit], circuit: QuantumCircuit) -> list[np.ndarray]:
    """Output states of a compiled (basis-gate) circuit on several inputs: Aer's simulator when it can run it."""
    try:
        from qiskit_aer import AerSimulator

        circuits = []
        for p in preps:
            c = p.compose(circuit)
            c.save_statevector()
            circuits.append(c)
        result = AerSimulator(method="statevector").run(circuits).result()
        return [np.asarray(result.get_statevector(i).data) for i in range(len(circuits))]
    except Exception:  # not runnable as-is on Aer: exact but slower
        return [Statevector(p).evolve(circuit).data for p in preps]


def _permute(state: np.ndarray, m: int, position: list[int]) -> np.ndarray:
    """Move qubit k of an m-qubit state to qubit ``position[k]`` (Qiskit's little-endian order)."""
    t = state.reshape([2] * m)  # axis j is qubit m-1-j
    src = [m - 1 - k for k in range(m)]
    dst = [m - 1 - position[k] for k in range(m)]
    return np.moveaxis(t, src, dst).reshape(-1)


def _random_states(a: QuantumCircuit, b: QuantumCircuit, seed: int, measured_all: bool = False) -> dict[str, Any]:
    """Random product inputs through both circuits, following the compiled circuit's layout.

    Only the physical qubits the compiled circuit touches are simulated; each
    virtual qubit starts where the initial layout put it and is read where the
    final layout says it ended; every other touched qubit (a routing
    ancilla) must start and end in |0⟩.
    """
    n = a.num_qubits
    if b.layout is not None:
        initial = list(b.layout.initial_index_layout(filter_ancillas=True))
        final = list(b.layout.final_index_layout(filter_ancillas=True))
    else:
        initial = final = list(range(n))
    active = sorted({b.find_bit(q).index for inst in b.data if inst.operation.name != "barrier" for q in inst.qubits} | set(initial) | set(final))
    m = len(active)
    if m > RANDOM_MAX_QUBITS:
        return {"passed": None, "method": "random_states", "qubits": n, "reason": f"the compiled circuit uses {m} physical qubits; this check simulates up to {RANDOM_MAX_QUBITS}"}
    local = {p: i for i, p in enumerate(active)}
    reduced = QuantumCircuit(m)
    for inst in b.data:
        if inst.operation.name == "barrier":
            continue
        reduced.append(inst.operation, [local[b.find_bit(q).index] for q in inst.qubits])
    rng = np.random.default_rng(seed)
    angles = [rng.uniform(0, 2 * np.pi, (n, 3)) for _ in range(SAMPLES)]
    worst = worst_tvd = 0.0
    outputs = _outputs([_prep(m, [local[initial[v]] for v in range(n)], ang) for ang in angles], reduced)
    for ang, sb in zip(angles, outputs, strict=True):
        sa = Statevector(_prep(n, list(range(n)), ang)).evolve(a).data
        # The expected output: virtual qubit v at its final position, everything else |0⟩.
        full = np.zeros(2**m, dtype=complex)
        full[: 2**n] = sa
        order = [local[final[v]] for v in range(n)] + [i for i in range(m) if i not in {local[final[v]] for v in range(n)}]
        expected = _permute(full, m, order)
        worst = max(worst, 1.0 - abs(np.vdot(expected, sb)))
        worst_tvd = max(worst_tvd, 0.5 * float(np.sum(np.abs(np.abs(expected) ** 2 - np.abs(sb) ** 2))))
    if worst > 1e-9 and measured_all and worst_tvd <= 1e-9:
        return {"passed": True, "method": "random_states", "as_measured": True, "samples": SAMPLES, "qubits": n, "physical_qubits": m, "max_tvd": worst_tvd, "confidence": f"{SAMPLES} random product input states give the same measured distribution (the circuits differ only in phases measurement cannot see): evidence, not a proof"}
    out: dict[str, Any] = {"passed": bool(worst <= 1e-9), "method": "random_states", "samples": SAMPLES, "qubits": n, "physical_qubits": m, "max_infidelity": float(worst), "confidence": f"{SAMPLES} random product input states agree: evidence, not a proof"}
    if worst > 1e-9:
        out["reason"] = f"on a random input state the compiled circuit's output differs (infidelity {worst:.3g})"
    return out


def _prep(m: int, where: list[int], angles: np.ndarray) -> QuantumCircuit:
    qc = QuantumCircuit(m)
    for v, q in enumerate(where):
        qc.u(*angles[v], q)
    return qc


def check_compiled(source: QuantumCircuit | None, compiled: QuantumCircuit | None, seed: int = 1234) -> dict[str, Any]:
    """``{"passed": True/False/None, "method", "qubits", …}``; ``passed: None`` means not checked (with the reason)."""
    if source is None or compiled is None:
        return {"passed": None, "method": None, "reason": "no circuit before transpiling to compare with (this SDK's compiler does not expose one)"}
    if source.parameters or compiled.parameters:
        return {"passed": None, "method": None, "reason": "the circuit has unbound parameters here; it is checked once they are bound"}
    a, b = _unitary_part(source), _unitary_part(compiled)
    n = source.num_qubits
    if a is None or b is None:
        return {"passed": None, "method": None, "qubits": n, "reason": "the circuit measures mid-way, resets or branches: it has no single unitary to compare"}
    moved = _measurements_moved(source, compiled)
    if moved:
        return {"passed": False, "method": "measurements", "qubits": n, "reason": f"compiling changed what is measured: {moved}"}
    measured_all = set(_measure_map(source)) == set(range(n))
    if n <= EXACT_MAX_QUBITS and compiled.num_qubits == n:
        u = Operator.from_circuit(b).data
        v = Operator(a).data
        if u.shape != v.shape:
            return {"passed": None, "method": "exact", "qubits": n, "reason": f"the compiled circuit spans {compiled.num_qubits} physical qubits with ancillas; compared on virtual qubits only up to {EXACT_MAX_QUBITS}"}
        dist, _ = distance(u, v)
        if dist > TOL and measured_all:
            d = u @ v.conj().T
            off = float(np.max(np.abs(d - np.diag(np.diag(d)))))
            if off <= TOL:
                return {"passed": True, "method": "exact", "as_measured": True, "qubits": n, "max_difference": float(dist), "note": "equal as measured: the circuits differ only in phases just before measurement, which measurement cannot see"}
        if dist > TOL:
            # Rounding, or a compiler dropping near-identity rotations (TKET does), leaves
            # the circuit physically the same: judge by process fidelity |Tr(U†V)/d|².
            infidelity = 1.0 - float(abs(np.trace(v.conj().T @ u) / u.shape[0]) ** 2)
            if infidelity <= PROCESS_TOL:
                return {"passed": True, "method": "exact", "qubits": n, "max_difference": float(dist), "process_infidelity": infidelity, "note": f"equal up to a process infidelity of {infidelity:.1e} (entries differ by up to {dist:.1e}: rounding or dropped near-identity rotations)"}
        out = {"passed": bool(dist <= TOL), "method": "exact", "qubits": n, "max_difference": float(dist)}
        if dist > TOL:
            out["reason"] = f"the compiled circuit's unitary differs from the source by up to {dist:.3g}"
        return out
    if n <= RANDOM_MAX_QUBITS:
        return _random_states(a, b, seed, measured_all)
    return {"passed": None, "method": None, "qubits": n, "reason": f"{n} qubits: wider than the {RANDOM_MAX_QUBITS}-qubit statevector limit of this check"}
