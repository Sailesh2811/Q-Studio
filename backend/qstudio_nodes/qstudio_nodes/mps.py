"""Approximate state preparation with matrix product states (numpy only).

A state of ``n`` qubits is prepared, approximately, by ``L`` layers of
two-qubit unitaries in a staircase (Ran, "Encoding of matrix product states
into quantum circuits of one- and two-qubit gates", PRA 101, 032310, 2020):

1. truncate the state to a bond-dimension-2 MPS (successive SVDs);
2. that MPS is prepared exactly from |0…0⟩ by one staircase of ``n − 1``
   two-qubit gates and one single-qubit gate;
3. apply the staircase's inverse to the state (disentangling it towards
   |0…0⟩) and repeat with what remains.

The circuit is the layers in reverse order. Its fidelity to the target is
``|⟨0…0| G_L† … G_1† |ψ⟩|²``, the weight left on |0…0⟩ after disentangling,
so it is known exactly without building the circuit. More layers: more
depth, higher fidelity (the depth vs fidelity slider).

Conventions follow Qiskit: amplitude index ``Σ s_q 2^q`` (qubit 0 least
significant); a two-qubit gate on ``(a, b)`` has matrix index ``s_a + 2 s_b``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

#: Largest state these functions take (a dense vector of 2ⁿ amplitudes).
MAX_QUBITS = 20


@dataclass
class Gate:
    qubits: tuple[int, ...]
    matrix: np.ndarray


def normalised(amps: np.ndarray) -> np.ndarray:
    v = np.asarray(amps, dtype=complex).ravel()
    norm = np.linalg.norm(v)
    if norm == 0:
        raise ValueError("the state is all zeros")
    n = int(np.log2(len(v)))
    if 2**n != len(v):
        raise ValueError(f"a state needs 2ⁿ amplitudes, got {len(v)}")
    if n > MAX_QUBITS:
        raise ValueError(f"{n} qubits: at most {MAX_QUBITS} here")
    return v / norm


def _sites(psi: np.ndarray, n: int) -> np.ndarray:
    """Amplitudes as a tensor with axis k = qubit k."""
    return psi.reshape([2] * n).transpose(list(range(n - 1, -1, -1)))


def mps(psi: np.ndarray, chi: int) -> list[np.ndarray]:
    """Left-canonical MPS of ``psi`` truncated to bond dimension ``chi``: A_k[α, s, β], site k = qubit k."""
    n = int(np.log2(len(psi)))
    rest = _sites(psi, n).reshape(1, -1)
    out = []
    left = 1
    for k in range(n - 1):
        m = rest.reshape(left * 2, -1)
        u, s, vh = np.linalg.svd(m, full_matrices=False)
        keep = max(1, min(chi, int(np.sum(s > 1e-14 * s[0]))))
        u, s, vh = u[:, :keep], s[:keep], vh[:keep]
        out.append(u.reshape(left, 2, keep))
        rest = (s[:, None] * vh)
        left = keep
    last = rest.reshape(left, 2, 1)
    out.append(last / np.linalg.norm(last))  # the truncated state, normalised
    return out


def _complete(columns: dict[int, np.ndarray], dim: int) -> np.ndarray:
    """A unitary whose given columns are fixed (orthonormal) and the others complete it."""
    u = np.zeros((dim, dim), dtype=complex)
    for j, col in columns.items():
        u[:, j] = col
    fixed = list(columns)
    basis = [u[:, j] for j in fixed]
    free = [j for j in range(dim) if j not in columns]
    for j in free:
        for e in np.eye(dim, dtype=complex):
            v = e - sum(np.vdot(b, e) * b for b in basis)
            norm = np.linalg.norm(v)
            if norm > 1e-9:
                v = v / norm
                basis.append(v)
                u[:, j] = v
                break
    # Exactly unitary (the nearest unitary, by polar decomposition): the fixed
    # columns are orthonormal already, so they are unchanged up to rounding.
    w, _, vh = np.linalg.svd(u)
    return w @ vh


def staircase(tensors: list[np.ndarray]) -> list[Gate]:
    """Gates (in the order they act on |0…0⟩) that prepare a bond-dimension-≤2 MPS exactly.

    The bond index between sites k−1 and k is carried by qubit k−1: the gate on
    (k−1, k) takes |0⟩ on qubit k−1 and the bond on qubit k to the bond on qubit
    k−1 and the physical state of site k.
    """
    n = len(tensors)
    if n == 1:
        a = tensors[0][0, :, 0]
        return [Gate((0,), _complete({0: a / np.linalg.norm(a)}, 2))]
    gates = []
    for k in range(n - 1, 0, -1):
        a = tensors[k]  # (χ_{k-1}, 2, χ_k)
        cols = {}
        for beta in range(a.shape[2]):
            v = np.zeros(4, dtype=complex)
            for alpha in range(a.shape[0]):
                for s in range(2):
                    v[alpha + 2 * s] = a[alpha, s, beta]
            # input: qubit k−1 in |0⟩, qubit k holds the bond β → index 0 + 2β
            cols[2 * beta] = v
        gates.append(Gate((k - 1, k), _complete(cols, 4)))
    a = tensors[0]  # (1, 2, χ_0): bond on qubit 0 → its physical state
    cols = {beta: a[0, :, beta] for beta in range(a.shape[2])}
    gates.append(Gate((0,), _complete(cols, 2)))
    return gates


def apply(psi: np.ndarray, gate: Gate, n: int, inverse: bool = False) -> np.ndarray:
    m = gate.matrix.conj().T if inverse else gate.matrix
    t = psi.reshape([2] * n)  # axis j is qubit n-1-j
    axes = [n - 1 - q for q in gate.qubits]
    k = len(gate.qubits)
    # matrix index = Σ s_{q_i} 2^i: reshape to (s_{q_{k-1}}, …, s_{q_0}) on each side
    g = m.reshape([2] * (2 * k))
    in_axes = list(range(2 * k - 1, k - 1, -1))  # input s_{q_0} … s_{q_{k-1}}
    out = np.tensordot(g, t, axes=(in_axes, axes))
    # out axes: (s'_{q_{k-1}}, …, s'_{q_0}, remaining axes of t in order)
    rest = [j for j in range(n) if j not in axes]
    order = [axes[i] for i in range(k - 1, -1, -1)] + rest  # where each axis of `out` belongs
    return out.transpose(np.argsort(order)).reshape(-1)


def prepare(amps: np.ndarray, layers: int) -> tuple[list[list[Gate]], float]:
    """``layers`` staircases preparing ``amps`` approximately: (layers, in the order they act), fidelity."""
    psi = normalised(amps)
    n = int(np.log2(len(psi)))
    phi = psi.copy()
    found: list[list[Gate]] = []
    for _ in range(max(1, int(layers))):
        gates = staircase(mps(phi, 2))
        found.append(gates)
        for g in reversed(gates):  # G† = (U_0 … U_{n-1})† applied: U_0† first
            phi = apply(phi, g, n, inverse=True)
        if abs(phi[0]) ** 2 > 1 - 1e-12:
            break
    fidelity = float(abs(phi[0]) ** 2)
    return list(reversed(found)), fidelity


def layers_for(amps: np.ndarray, fidelity: float, max_layers: int = 12) -> tuple[list[list[Gate]], float]:
    """The fewest layers that reach ``fidelity`` (or ``max_layers``)."""
    best: tuple[list[list[Gate]], float] = ([], 0.0)
    for count in range(1, max_layers + 1):
        best = prepare(amps, count)
        if best[1] >= fidelity:
            break
    return best


def state_of(layers: list[list[Gate]], n: int) -> np.ndarray:
    """The state the layers prepare from |0…0⟩ (to check them)."""
    psi = np.zeros(2**n, dtype=complex)
    psi[0] = 1
    for gates in layers:
        for g in gates:
            psi = apply(psi, g, n)
    return psi
