"""Variational building blocks: optimizers, ansatz builders, Hamiltonians.

Symbol conventions (checked by the nodes that use them):
* trainable parameters are the symbol ``theta``;
* data features fed into a feature map are the symbol ``x``.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..fragment import Fragment, sym

# Optimizers live in .optimizers; re-exported here for the nodes that import them.
from .optimizers import Objective, OptimizeResult, optimize  # noqa: E402,F401


def initial_point(size: int, seed: int | None) -> np.ndarray:
    return np.random.default_rng(seed).uniform(-math.pi / 4, math.pi / 4, size)


# -- ansatz / feature-map builders ----------------------------------------------------------


def real_amplitudes(n: int, reps: int) -> Fragment:
    """RY layers with a linear CX entangler; ``n * (reps + 1)`` thetas."""
    f = Fragment(n)
    k = 0
    for layer in range(reps + 1):
        for q in range(n):
            f.g("ry", q, params=[sym("theta", k)])
            k += 1
        if layer < reps:
            for q in range(n - 1):
                f.g("cx", q, q + 1)
    f.symbols["theta"] = k
    return f


def angle_encoding(n: int) -> Fragment:
    """RY(pi * x_i) on qubit i: binary features become basis states."""
    f = Fragment(n)
    for q in range(n):
        f.g("ry", q, params=[sym("x", q, mul=math.pi)])
    f.symbols["x"] = n
    return f


def qaoa_maxcut(n: int, edges: list[list[float]], p: int) -> Fragment:
    """QAOA for weighted MaxCut: thetas are [gamma_1..gamma_p, beta_1..beta_p]."""
    f = Fragment(n)
    for q in range(n):
        f.g("h", q)
    for layer in range(p):
        for e in edges:
            i, j = int(e[0]), int(e[1])
            w = float(e[2]) if len(e) > 2 else 1.0
            f.g("rzz", i, j, params=[sym("theta", layer, mul=2.0 * w)])
        for q in range(n):
            f.g("rx", q, params=[sym("theta", p + layer, mul=2.0)])
    f.symbols["theta"] = 2 * p
    return f


def maxcut_hamiltonian(n: int, edges: list[list[float]]) -> list[tuple[float, str]]:
    """Cost to *minimise*: sum_w w/2 (Z_i Z_j - 1)  (= -cut value)."""
    terms: list[tuple[float, str]] = []
    for e in edges:
        i, j = int(e[0]), int(e[1])
        w = float(e[2]) if len(e) > 2 else 1.0
        terms.append((w / 2, pauli(n, {i: "Z", j: "Z"})))
        terms.append((-w / 2, "I" * n))
    return terms


def pauli(n: int, ops: dict[int, str]) -> str:
    """Qiskit-ordered Pauli label: character n-1-q acts on qubit q."""
    label = ["I"] * n
    for q, p in ops.items():
        label[n - 1 - q] = p
    return "".join(label)


def parse_hamiltonian(terms: list[Any], n: int) -> list[tuple[float, str]]:
    out: list[tuple[float, str]] = []
    for t in terms:
        coef, label = float(t[0]), str(t[1]).upper()
        if len(label) != n or set(label) - set("IXYZ"):
            raise ValueError(f"Hamiltonian term {label!r} must be {n} characters from I, X, Y, Z")
        out.append((coef, label))
    return out


def require_symbol(frag: Fragment, name: str, slot: str) -> int:
    from ..assemble import all_symbols

    size = all_symbols(frag).get(name)
    if not size:
        raise ValueError(f"the {slot} slot must use the symbol {name!r} (found {sorted(all_symbols(frag)) or 'none'})")
    return size


# -- QAOA on an Ising cost with linear terms (Phase 2.0 M7, PLAN.md §10) ------------------------------


def _rxx(f: Fragment, i: int, j: int, param: Any) -> None:
    """exp(−i θ/2 X_i X_j) as H·RZZ(θ)·H on both qubits (X = H Z H); checked against Qiskit's RXXGate in tests."""
    f.g("h", i).g("h", j)
    f.g("rzz", i, j, params=[param])
    f.g("h", i).g("h", j)


def _ryy(f: Fragment, i: int, j: int, param: Any) -> None:
    """exp(−i θ/2 Y_i Y_j) as RX(π/2)·RZZ(θ)·RX(−π/2) on both qubits; checked against Qiskit's RYYGate in tests."""
    f.g("rx", i, params=[math.pi / 2]).g("rx", j, params=[math.pi / 2])
    f.g("rzz", i, j, params=[param])
    f.g("rx", i, params=[-math.pi / 2]).g("rx", j, params=[-math.pi / 2])


def dicke_amplitudes(n: int, k: int) -> list[float]:
    """The uniform superposition of every n-bit basis state of Hamming weight k (the Dicke state |D(n, k)⟩)."""
    amp = 1.0 / math.sqrt(math.comb(n, k))
    return [amp if i.bit_count() == k else 0.0 for i in range(2**n)]


def qaoa_ising(n: int, h: list[float], couplings: list[list[float]], p: int, mixer: str = "x", init: str = "plus", k: int | None = None) -> Fragment:
    """QAOA for ``Σ h_i Z_i + Σ J_ij Z_i Z_j``: thetas are [γ_1..γ_p, β_1..β_p].

    Cost layer ``Π exp(−iγ J_ij Z_i Z_j) Π exp(−iγ h_i Z_i)`` as ``rzz(2γJ_ij)`` and ``rz(2γh_i)``.
    Mixer ``x``: ``rx(2β)`` on every qubit, from |+⟩ⁿ. Mixer ``xy``: the ring XY mixer
    ``Π_{(i, i+1 mod n)} exp(−iβ (X_iX_{i+1} + Y_iY_{i+1})/2)`` (``rxx(β)·ryy(β)``, which commute), applied
    pair by pair in ring order (chosen); it keeps the Hamming weight [Q1, Q2], so it starts from a weight-k
    state: ``init = "dicke"`` (exact state preparation of |D(n, k)⟩) or ``"basis"`` (|0…01…1⟩, sites 0…k−1).
    """
    f = Fragment(n)
    if mixer == "x":
        for q in range(n):
            f.g("h", q)
    elif mixer == "xy":
        if k is None or not 0 < k < n:
            raise ValueError("the XY mixer needs k, the Hamming weight to keep (0 < k < n)")
        if init == "dicke":
            f.ops.append({"op": "prep", "q": list(range(n)), "amps": dicke_amplitudes(n, k)})
        elif init == "basis":
            for q in range(k):
                f.g("x", q)
        else:
            raise ValueError(f"unknown init {init!r} for the XY mixer; use dicke or basis")
    else:
        raise ValueError(f"unknown mixer {mixer!r}; use x or xy")
    for layer in range(p):
        for i, j, c in couplings:
            if c:
                f.g("rzz", int(i), int(j), params=[sym("theta", layer, mul=2.0 * float(c))])
        for q in range(n):
            if h[q]:
                f.g("rz", q, params=[sym("theta", layer, mul=2.0 * float(h[q]))])
        if mixer == "x":
            for q in range(n):
                f.g("rx", q, params=[sym("theta", p + layer, mul=2.0)])
        else:
            pairs = [(q, (q + 1) % n) for q in range(n)] if n > 2 else [(0, 1)]
            for i, j in pairs:
                _rxx(f, i, j, sym("theta", p + layer))
                _ryy(f, i, j, sym("theta", p + layer))
    f.symbols["theta"] = 2 * p
    return f


def ising_hamiltonian(n: int, h: list[float], couplings: list[list[float]], const: float = 0.0) -> list[tuple[float, str]]:
    """``const + Σ h_i Z_i + Σ J_ij Z_i Z_j`` as Pauli terms (Qiskit order)."""
    terms: list[tuple[float, str]] = []
    if const:
        terms.append((float(const), "I" * n))
    for q in range(n):
        if h[q]:
            terms.append((float(h[q]), pauli(n, {q: "Z"})))
    for i, j, c in couplings:
        if c:
            terms.append((float(c), pauli(n, {int(i): "Z", int(j): "Z"})))
    return terms
