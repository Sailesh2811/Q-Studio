"""Phase 2.2 Part C, Tier 1: arithmetic, overlap tests and benchmark circuits.

* Arithmetic (unitary subroutines): an integer comparator, a constant adder in the Fourier basis (PhaseAdder) and a
  QFT multiplier, each exact on basis states.
* Overlap tests (algorithms): the Hilbert–Schmidt test |Tr(V^dagger U)|^2 / d^2 of two unitaries (Khatri et al.) and the
  compute-uncompute fidelity |<b|a>|^2 of two prepared states.
* Benchmark circuits (circuit blocks): quantum volume model circuits (Cross et al.), IQP circuits, the hidden linear
  function circuit (Bravyi, Gosset, König) and Fourier checking (Aaronson).

Bit order is Qiskit's: qubit 0 is the least significant bit of a register.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment
from .primitives import phase_oracle, qft

# -- arithmetic ---------------------------------------------------------------------------------------------


def integer_comparator(n: int, value: int, geq: bool = True) -> Fragment:
    """|x>|t> -> |x>|t XOR [x >= value]> (or [x < value]) on n + 1 qubits, without ancillas.

    x >= v exactly when x == v, or when for some bit i with v_i = 0 we have x_i = 1 and x_j = v_j for every j > i.
    These conditions are mutually exclusive, so one multi-controlled X per condition (controls conjugated by X where
    the wanted bit is 0) sets the target to their OR."""
    if not 0 <= value <= 2**n:
        raise ValueError(f"value must lie in 0..{2**n} for {n} bits (got {value})")
    f = Fragment(n + 1)
    t = n
    conditions: list[dict[int, int]] = []
    if value < 2**n:
        v = [(value >> q) & 1 for q in range(n)]
        conditions.append({q: v[q] for q in range(n)})  # x == v
        for i in range(n):
            if v[i] == 0:
                conditions.append({i: 1, **{j: v[j] for j in range(i + 1, n)}})
    for cond in conditions:
        controls = sorted(cond)
        zeros = [q for q in controls if cond[q] == 0]
        for q in zeros:
            f.g("x", q)
        f.g("mcx", *controls, t) if len(controls) > 1 else f.g("cx", controls[0], t)
        for q in zeros:
            f.g("x", q)
    if not geq:
        f.g("x", t)
    return f


def phase_adder(n: int, k: int) -> Fragment:
    """|x> -> |x + k mod 2^n>: QFT, a phase exp(2 pi i k y / 2^n) on each Fourier mode y (one P gate per qubit), QFT^-1."""
    f = Fragment(n)
    f.subs["qft"] = qft(n, inverse=False, swaps=True)
    qs = list(range(n))
    f.call("qft", qs)
    for j in range(n):
        angle = 2 * math.pi * k * 2**j / 2**n
        if angle % (2 * math.pi):
            f.g("p", j, params=[angle])
    f.call("qft", qs, inv=True)
    return f


def qft_multiplier(n: int, m: int) -> Fragment:
    """|a>|b>|r> -> |a>|b>|r + a b mod 2^m> (a, b on n qubits each, r on m): QFT on r, then for each bit pair (a_i, b_j)
    a doubly controlled phase exp(2 pi i 2^(i+j) y / 2^m) on each Fourier mode of r, then QFT^-1 (Ruiz-Perez,
    Garcia-Escartin)."""
    f = Fragment(2 * n + m)
    a, b, r = list(range(n)), list(range(n, 2 * n)), list(range(2 * n, 2 * n + m))
    f.subs["qft"] = qft(m, inverse=False, swaps=True)
    f.call("qft", r)
    for i in range(n):
        for j in range(n):
            for k in range(m):
                angle = 2 * math.pi * 2 ** (i + j) * 2**k / 2**m
                if angle % (2 * math.pi):
                    f.g("mcp", a[i], b[j], r[k], params=[angle])
    f.call("qft", r, inv=True)
    return f


class IntegerComparator(NodeImpl):
    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n, v = int(params.get("n", 3)), int(params.get("value", 3))
        return [] if 0 <= v <= 2**n else [f"value must lie in 0..{2**n} for n = {n}"]

    def expand(self, ctx: ExpandContext) -> Fragment:
        return integer_comparator(int(ctx.params.get("n", 3)), int(ctx.params.get("value", 3)), bool(ctx.params.get("geq", True)))


class PhaseAdder(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        return phase_adder(int(ctx.params.get("n", 3)), int(ctx.params.get("k", 1)))


class QFTMultiplier(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params.get("n", 2))
        return qft_multiplier(n, int(ctx.params.get("m") or 2 * n))


# -- overlap tests ------------------------------------------------------------------------------------------

#: Complex conjugation of each gate (as a gate of the same family): conj(G) for G in Studio's gate set.
_CONJ_NEGATE = {"ry": False, "rx": True, "rz": True, "p": True, "cp": True, "crx": True, "cry": False, "crz": True, "rzz": True, "mcp": True}
_CONJ_SWAP = {"s": "sdg", "sdg": "s", "t": "tdg", "tdg": "t"}
_REAL = {"id", "h", "x", "z", "cx", "cz", "swap", "cswap", "ccx", "ccz", "mcx", "mcz", "ch"}


def conjugate(frag: Fragment) -> Fragment:
    """The fragment whose unitary is the complex conjugate U* (up to a global phase)."""
    out = Fragment(frag.num_qubits, symbols=dict(frag.symbols), subs={k: conjugate(v) for k, v in frag.subs.items()})
    for op in frag.ops:
        name = op["op"]
        if name == "call" or name in _REAL or name == "barrier":
            out.ops.append(dict(op))
        elif name in _CONJ_SWAP:
            out.ops.append({**op, "op": _CONJ_SWAP[name]})
        elif name in _CONJ_NEGATE:
            out.ops.append({**op, "p": [_neg(p) for p in op["p"]]} if _CONJ_NEGATE[name] else dict(op))
        elif name == "y":  # Y* = -Y: a global phase
            out.ops.append(dict(op))
        elif name == "cy":  # CY* = |0><0| I + |1><1| (-Y): CY, then Z on the control
            out.ops.append(dict(op))
            out.ops.append({"op": "z", "q": [op["q"][0]]})
        elif name == "u":
            th, ph, la = op["p"]
            out.ops.append({**op, "p": [th, _neg(ph), _neg(la)]})
        else:
            raise ValueError(f"the Hilbert–Schmidt test cannot conjugate the gate {name!r}")
    return out


def _neg(p: Any) -> Any:
    if isinstance(p, dict):
        return {**p, "mul": -float(p.get("mul", 1.0)), "add": -float(p.get("add", 0.0))}
    return -float(p)


def _need(ctx: ExpandContext, slot: str, n: int) -> Fragment:
    frag = ctx.operands.get(slot)
    if frag is None:
        raise ValueError(f"connect a block's Unitary output to the {slot} slot")
    if frag.num_qubits != n:
        raise ValueError(f"the {slot} slot acts on {frag.num_qubits} qubits but n = {n}")
    return frag


class HilbertSchmidtTest(NodeImpl):
    """|Tr(V^dagger U)|^2 / d^2 from P(0...0) of 2n qubits (Khatri et al. 2019)."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params.get("n", 1))
        u, v = _need(ctx, "u", n), _need(ctx, "v", n)
        f = Fragment(2 * n)
        a, b = list(range(n)), list(range(n, 2 * n))
        f.subs["U"] = u
        f.subs["Vc"] = conjugate(v)
        for i in range(n):
            f.g("h", a[i]).g("cx", a[i], b[i])  # maximally entangled pairs (A_i, B_i)
        f.call("U", a)
        f.call("Vc", b)
        for i in reversed(range(n)):
            f.g("cx", a[i], b[i]).g("h", a[i])  # Bell-basis measurement
        f.measure(a + b, "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        n = int(ctx.params.get("n", 1))
        shots = sum(c.values()) or 1
        p = c.get("0" * (2 * n), 0) / shots
        return {"counts": c, "overlap": {"overlap": p, "shots": shots, "stderr": math.sqrt(max(p * (1 - p), 1e-12) / shots), "quantity": "|Tr(V^dagger U)|^2 / d^2"}}


class StateFidelity(NodeImpl):
    """|<b|a>|^2 for states a = A|0> and b = B|0>: A, then B^dagger, then P(0...0) (compute-uncompute)."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params.get("n", 1))
        a_op, b_op = _need(ctx, "a", n), _need(ctx, "b", n)
        f = Fragment(n)
        f.subs["A"] = a_op
        f.subs["B"] = b_op
        qs = list(range(n))
        f.call("A", qs)
        f.call("B", qs, inv=True)
        f.measure(qs, "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        n = int(ctx.params.get("n", 1))
        shots = sum(c.values()) or 1
        p = c.get("0" * n, 0) / shots
        return {"counts": c, "fidelity": {"fidelity": p, "shots": shots, "stderr": math.sqrt(max(p * (1 - p), 1e-12) / shots)}}


# -- benchmark circuits -----------------------------------------------------------------------------------


def haar_unitary(rng: np.random.Generator, d: int) -> np.ndarray:
    """A Haar-random d x d unitary: QR of a complex Gaussian matrix with the phases of R's diagonal fixed (Mezzadri)."""
    z = (rng.standard_normal((d, d)) + 1j * rng.standard_normal((d, d))) / math.sqrt(2)
    q, r = np.linalg.qr(z)
    return q * (np.diag(r) / abs(np.diag(r)))


def qv_layers(n: int, depth: int, seed: int) -> list[list[tuple[int, int, np.ndarray]]]:
    """Quantum-volume model layers (Cross et al. 2019): per layer a random permutation of the qubits, then a Haar-random
    SU(4) on each consecutive pair of it, as (qubit_a, qubit_b, 4 x 4 matrix with qubit_a the low bit)."""
    rng = np.random.default_rng(seed)
    layers = []
    for _ in range(depth):
        perm = rng.permutation(n)
        layers.append([(int(perm[2 * k]), int(perm[2 * k + 1]), haar_unitary(rng, 4)) for k in range(n // 2)])
    return layers


def quantum_volume(n: int, depth: int, seed: int) -> Fragment:
    from .loaders import _decompose

    from qiskit.circuit.library import CXGate
    from qiskit.synthesis import OneQubitEulerDecomposer, TwoQubitBasisDecomposer

    two = TwoQubitBasisDecomposer(CXGate(), euler_basis="U")
    one = OneQubitEulerDecomposer("U")
    f = Fragment(n)
    for layer in qv_layers(n, depth, seed):
        for qa, qb, mat in layer:
            qc = _decompose(two, one, mat)
            for inst in qc.data:
                qs = [(qa, qb)[qc.find_bit(q).index] for q in inst.qubits]
                if inst.operation.name == "u":
                    f.g("u", *qs, params=[float(p) for p in inst.operation.params])
                else:
                    f.g("cx", *qs)
    return f


def iqp_circuit(interactions: list[list[int]]) -> Fragment:
    """IQP circuit H^n D H^n with D = prod_{i<j} CP(pi/2 A_ij) prod_i P(pi/4 A_ii) for an integer symmetric A (as
    Qiskit's ``iqp``)."""
    a = np.array(interactions, dtype=int)
    n = a.shape[0]
    if a.shape != (n, n) or not np.array_equal(a, a.T):
        raise ValueError("interactions must be a symmetric n x n integer matrix")
    f = Fragment(n)
    for q in range(n):
        f.g("h", q)
    for i in range(n):
        for j in range(i + 1, n):
            if a[i, j] % 4:
                f.g("cp", i, j, params=[math.pi / 2 * int(a[i, j])])
    for i in range(n):
        if a[i, i] % 8:
            f.g("p", i, params=[math.pi / 4 * int(a[i, i])])
    for q in range(n):
        f.g("h", q)
    return f


def hidden_linear_function(adjacency: list[list[int]]) -> Fragment:
    """Bravyi–Gosset–König: H^n, CZ on each edge i<j with A_ij = 1, S on each i with A_ii = 1, H^n. Every output z
    is a solution of the hidden linear function of the quadratic form q(x) = 2 sum_{i<j} A_ij x_i x_j + sum_i A_ii x_i
    (mod 4) restricted to its kernel."""
    a = np.array(adjacency, dtype=int)
    n = a.shape[0]
    if a.shape != (n, n) or not np.array_equal(a, a.T) or set(np.unique(a)) - {0, 1}:
        raise ValueError("adjacency must be a symmetric 0/1 matrix")
    f = Fragment(n)
    for q in range(n):
        f.g("h", q)
    for i in range(n):
        for j in range(i + 1, n):
            if a[i, j]:
                f.g("cz", i, j)
    for i in range(n):
        if a[i, i]:
            f.g("s", i)
    for q in range(n):
        f.g("h", q)
    return f


def fourier_checking(f_vals: list[int], g_vals: list[int]) -> Fragment:
    """Aaronson's Fourier checking circuit: H^n, the diagonal f, H^n, the diagonal g, H^n; f and g are +-1 on 2^n
    inputs. P(0...0) = (1/2^n) (sum_y g(y) fhat(y))^2 with fhat the normalised Walsh–Hadamard transform of f."""
    size = len(f_vals)
    n = int(round(math.log2(size))) if size else 0
    if size < 2 or 2**n != size or len(g_vals) != size or set(f_vals) - {1, -1} or set(g_vals) - {1, -1}:
        raise ValueError("f and g must be lists of +1/-1 of the same length 2^n (n >= 1)")
    fr = Fragment(n)
    qs = list(range(n))
    for name, vals in (("f", f_vals), ("g", g_vals)):
        marked = [format(x, f"0{n}b") for x in range(size) if vals[x] == -1]
        fr.subs[name] = phase_oracle(n, marked) if marked else Fragment(n)
    for q in qs:
        fr.g("h", q)
    fr.call("f", qs)
    for q in qs:
        fr.g("h", q)
    fr.call("g", qs)
    for q in qs:
        fr.g("h", q)
    return fr


class BenchmarkCircuit(NodeImpl):
    """One node for the four benchmark families; ``family`` picks it."""

    FAMILIES = ("quantum_volume", "iqp", "hidden_linear_function", "fourier_checking")

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        fam = params.get("family", "quantum_volume")
        if fam not in self.FAMILIES:
            return [f"family must be one of {list(self.FAMILIES)}"]
        n = int(params.get("n", 3))
        if fam in ("iqp", "hidden_linear_function"):
            key = "interactions" if fam == "iqp" else "adjacency"
            m = params.get(key)
            if m is not None and (len(m) != n or any(len(r) != n for r in m)):
                return [f"{key} must be an {n} x {n} matrix"]
        if fam == "fourier_checking":
            for key in ("f", "g"):
                v = params.get(key)
                if v is not None and len(v) != 2**n:
                    return [f"{key} must list 2^n = {2**n} values of +1/-1"]
        return []

    def expand(self, ctx: ExpandContext) -> Fragment:
        p = ctx.params
        n = int(p.get("n", 3))
        fam = p.get("family", "quantum_volume")
        if fam == "quantum_volume":
            return quantum_volume(n, int(p.get("depth") or n), int(p.get("seed", 0)))
        if fam == "iqp":
            return iqp_circuit(p.get("interactions") or [[1 if i == j else 2 * ((i + j) % 2) + 1 for j in range(n)] for i in range(n)])
        if fam == "hidden_linear_function":
            return hidden_linear_function(p.get("adjacency") or [[1 if abs(i - j) == 1 or i == j == 0 else 0 for j in range(n)] for i in range(n)])
        if fam == "fourier_checking":
            size = 2**n
            return fourier_checking(p.get("f") or [1 if bin(x).count("1") % 2 == 0 else -1 for x in range(size)], p.get("g") or [1] * size)
        raise ValueError(f"unknown family {fam!r}")
