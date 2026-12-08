"""Reusable circuit primitives shared by library nodes."""

from __future__ import annotations

import math

from ..fragment import Fragment, Param


def zero_controlled_z(f: Fragment, qubits: list[int]) -> None:
    """Multi-controlled Z across ``qubits`` (phase -1 on |11..1>)."""
    if len(qubits) == 1:
        f.g("z", qubits[0])
    elif len(qubits) == 2:
        f.g("cz", *qubits)
    else:
        f.g("mcz", *qubits)


def phase_oracle(n: int, marked: list[str]) -> Fragment:
    """Flip the phase of each marked basis state (Qiskit bit order)."""
    f = Fragment(n)
    qubits = list(range(n))
    for bits in sorted(set(marked)):
        if len(bits) != n or set(bits) - {"0", "1"}:
            raise ValueError(f"marked state {bits!r} is not a {n}-bit string")
        zeros = [q for q in qubits if bits[n - 1 - q] == "0"]
        for q in zeros:
            f.g("x", q)
        zero_controlled_z(f, qubits)
        for q in zeros:
            f.g("x", q)
    return f


def diffuser(n: int) -> Fragment:
    """Grover diffusion operator 2|s><s| - I (up to global phase)."""
    f = Fragment(n)
    qubits = list(range(n))
    for q in qubits:
        f.g("h", q)
    for q in qubits:
        f.g("x", q)
    zero_controlled_z(f, qubits)
    for q in qubits:
        f.g("x", q)
    for q in qubits:
        f.g("h", q)
    return f


def qft(n: int, *, inverse: bool = False, swaps: bool = True) -> Fragment:
    """Quantum Fourier transform on n qubits (qubit 0 least significant)."""
    f = Fragment(n)
    ops: list[tuple[str, list[int], list[float]]] = []
    for j in reversed(range(n)):
        ops.append(("h", [j], []))
        for k in reversed(range(j)):
            ops.append(("cp", [k, j], [math.pi / 2 ** (j - k)]))
    if swaps:
        for i in range(n // 2):
            ops.append(("swap", [i, n - 1 - i], []))
    if inverse:
        ops = [(name, qs, [-p for p in ps]) for name, qs, ps in reversed(ops)]
    for name, qs, ps in ops:
        f.g(name, *qs, params=list[Param](ps) or None)
    return f


def grover_iterations(n: int, num_marked: int) -> int:
    if num_marked <= 0:
        return 0
    return max(1, math.floor(math.pi / 4 * math.sqrt(2**n / num_marked)))
