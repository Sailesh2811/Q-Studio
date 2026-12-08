"""Expectation values of Pauli observables from samples.

Shot-based backends cannot read a statevector, so each observable is measured
in its own basis: rotate X → Z with H and Y → Z with S† H, measure every
qubit, and average the parity of the bits the observable acts on. The label
uses Qiskit order (character n-1-q acts on qubit q).
"""

from __future__ import annotations

from collections.abc import Callable

from qiskit import ClassicalRegister, QuantumCircuit


def basis_circuit(circuit: QuantumCircuit, label: str, support_only: bool = False) -> QuantumCircuit:
    """The circuit rotated into the label's measurement basis, measured into an ``obs`` register.

    ``support_only``: measure only the qubits the label acts on (the other bits of ``obs`` stay 0,
    which parity_expectation ignores). On a circuit compiled for a whole device, measuring every
    physical qubit stops the simulator from dropping the idle ones and simulates the full device.
    """
    n = circuit.num_qubits
    if len(label) != n:
        raise ValueError(f"observable {label!r} has {len(label)} qubits; the circuit has {n}")
    qc = circuit.remove_final_measurements(inplace=False)
    for q in range(n):
        p = label[n - 1 - q]
        if p == "X":
            qc.h(q)
        elif p == "Y":
            qc.sdg(q)
            qc.h(q)
    creg = ClassicalRegister(n, "obs")
    qc.add_register(creg)
    measured = [q for q in range(n) if label[n - 1 - q] != "I"] if support_only else list(range(n))
    qc.measure(measured, [creg[q] for q in measured])
    return qc


def parity_expectation(counts: dict[str, int], label: str) -> float:
    n = len(label)
    support = [q for q in range(n) if label[n - 1 - q] != "I"]
    total = sum(counts.values())
    if not support:
        return 1.0
    acc = 0
    for bits, c in counts.items():
        b = bits.replace(" ", "")[-n:]  # only the observable register
        ones = sum(b[n - 1 - q] == "1" for q in support)
        acc += c if ones % 2 == 0 else -c
    return acc / total


def sampled_expectations(
    circuit: QuantumCircuit,
    labels: list[str],
    run: Callable[[QuantumCircuit], dict[str, int]],
    support_only: bool = False,
) -> list[float]:
    out: list[float] = []
    for label in labels:
        if set(label) == {"I"}:
            out.append(1.0)
            continue
        out.append(parity_expectation(run(basis_circuit(circuit, label, support_only)), label))
    return out


def physical_label(circuit: QuantumCircuit, label: str) -> str:
    """Map a logical-qubit Pauli label onto the device-width transpiled circuit.

    Transpiling for a device widens the circuit to all physical qubits and
    may permute them; the observable must follow the final layout.
    """
    n_phys = circuit.num_qubits
    if len(label) == n_phys and circuit.layout is None:
        return label
    n_virt = len(label)
    layout = circuit.layout.final_index_layout() if circuit.layout is not None else list(range(n_virt))
    out = ["I"] * n_phys
    for q in range(n_virt):
        p = label[n_virt - 1 - q]
        if p != "I":
            out[n_phys - 1 - layout[q]] = p
    return "".join(out)
