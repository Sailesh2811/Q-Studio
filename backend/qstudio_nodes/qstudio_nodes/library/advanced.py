"""Phase 2.2 Part C, Tier 2: advanced components (docs/components/).

Each class is a node implementation; its manifest (``manifests/<id>.json``) carries the provenance (citations, tier,
status and, for an experimental component, the exact reason). The checks are in tests/acceptance/test_components.py
and compare real circuits with exact numpy/scipy references. Explanations are original; the sources are cited, not
copied.

Bit order everywhere is Qiskit's: in a bitstring, character ``i`` is qubit ``n - 1 - i``; in a vector index, qubit
``q`` is bit ``q``. Ancilla registers sit above the system register, so a block encoding's top-left block is the
first ``2^n`` rows and columns of its matrix.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np

from ..base import ExpandContext, HybridContext, NodeImpl
from ..fragment import Fragment
from .textbook import pauli_rotation, trotter

PAULI = {
    "I": np.eye(2, dtype=complex),
    "X": np.array([[0, 1], [1, 0]], dtype=complex),
    "Y": np.array([[0, -1j], [1j, 0]], dtype=complex),
    "Z": np.array([[1, 0], [0, -1]], dtype=complex),
}


# -- small linear-algebra helpers (classical; used to build circuits, never to replace them) ----------------


def pauli_matrix(label: str) -> np.ndarray:
    """The matrix of a Pauli string in Qiskit order (character 0 acts on the highest qubit)."""
    m = np.array([[1.0 + 0j]])
    for ch in label:
        m = np.kron(m, PAULI[ch])
    return m


def hamiltonian_matrix(terms: list[tuple[float, str]]) -> np.ndarray:
    n = len(terms[0][1])
    h = np.zeros((2**n, 2**n), dtype=complex)
    for c, p in terms:
        h += c * pauli_matrix(p)
    return h


def pauli_decompose(mat: Any, tol: float = 1e-12) -> list[tuple[float, str]]:
    """A Hermitian 2^n x 2^n matrix as sum_k c_k P_k (c_k = Tr(P_k A) / 2^n, real)."""
    a = np.asarray(mat, dtype=complex)
    dim = a.shape[0]
    n = int(round(math.log2(dim)))
    if a.shape != (dim, dim) or 2**n != dim:
        raise ValueError(f"the matrix must be square with a power-of-two size (got {a.shape})")
    if not np.allclose(a, a.conj().T, atol=1e-9):
        raise ValueError("the matrix must be Hermitian")
    out = []
    for label in ("".join(t) for t in itertools.product("IXYZ", repeat=n)):
        c = float(np.real(np.trace(pauli_matrix(label) @ a)) / dim)
        if abs(c) > tol:
            out.append((c, label))
    return out


def parse_terms(raw: Any, n: int | None = None) -> list[tuple[float, str]]:
    terms = [(float(c), str(p).upper()) for c, p in raw or []]
    if not terms:
        raise ValueError("the Hamiltonian needs at least one [coefficient, Pauli string] term")
    width = len(terms[0][1])
    for _, p in terms:
        if len(p) != width or set(p) - set("IXYZ"):
            raise ValueError(f"each term is [coefficient, Pauli string]; {p!r} does not match the width {width}")
    if n is not None and width != n:
        raise ValueError(f"the Pauli strings have {width} characters but n = {n}")
    return terms


def terms_problems(raw: Any, n: int | None = None) -> list[str]:
    try:
        parse_terms(raw, n)
    except (TypeError, ValueError) as e:
        return [str(e)]
    return []


def commute(p: str, q: str) -> bool:
    """Two Pauli strings commute when they differ (both non-identity) on an even number of qubits."""
    return sum(1 for a, b in zip(p, q, strict=True) if a != "I" and b != "I" and a != b) % 2 == 0


def gray(i: int) -> int:
    return i ^ (i >> 1)


# -- gate-level building blocks ------------------------------------------------------------------------------


def global_phase(f: Fragment, q: int, phi: float) -> None:
    """e^{i phi} times the identity, as gates: P(phi) X P(phi) X on one qubit.

    A global phase is invisible on its own but becomes a relative phase once the circuit is controlled (phase
    estimation, Hamiltonian simulation of an identity term), so it is kept explicitly."""
    if abs(phi) < 1e-15:
        return
    f.g("p", q, params=[phi]).g("x", q).g("p", q, params=[phi]).g("x", q)


def ucr_angles(angles: Any) -> np.ndarray:
    """The Walsh–Gray transform of a uniformly controlled rotation's angles: the angles of its 2^k plain rotations."""
    a = np.asarray(angles, dtype=float)
    size = len(a)
    return np.array([sum(a[j] * (-1) ** bin(j & gray(i)).count("1") for j in range(size)) / size for i in range(size)])


def uniformly_controlled(f: Fragment, axis: str, controls: list[int], target: int, angles: list[float], tol: float = 0.0) -> None:
    """R_axis(angles[j]) on ``target`` when the controls hold the value j (controls[0] is the least significant bit).

    Möttönen et al. (2004): 2^k rotations and 2^k CNOTs, with angles from a Walsh–Gray transform. With ``tol`` > 0,
    transformed angles below it are dropped (the compression FABLE uses); with 0, the gate is exact."""
    k = len(controls)
    if len(angles) != 2**k:
        raise ValueError(f"{2**k} angles needed for {k} controls (got {len(angles)})")
    gate = {"y": "ry", "z": "rz"}[axis]
    if k == 0:
        if abs(angles[0]) > tol:
            f.g(gate, target, params=[float(angles[0])])
        return
    size = 2**k
    theta = ucr_angles(angles)
    for i in range(size):
        if abs(theta[i]) > tol:
            f.g(gate, target, params=[float(theta[i])])
        nxt = gray((i + 1) % size)
        bit = (gray(i) ^ nxt).bit_length() - 1
        f.g("cx", controls[bit], target)


def rotation_state_prep(amps: Any, num_qubits: int | None = None) -> Fragment:
    """|0...0> -> sum_i a_i |i> exactly, as uniformly controlled RY and RZ rotations (Möttönen et al. 2004).

    Unlike the ``prep`` op (an SDK state-preparation instruction that Studio treats as a reset), this fragment is a
    pure gate sequence, so it can be inverted and controlled: amplitude estimation and LCU need A and A^dagger."""
    a = np.asarray(amps, dtype=complex).ravel()
    n = int(round(math.log2(len(a)))) if num_qubits is None else num_qubits
    if len(a) == 1 or 2**n != len(a):
        raise ValueError(f"{len(a)} amplitudes: the length must be a power of two, at least 2")
    norm = float(np.linalg.norm(a))
    if norm < 1e-12:
        raise ValueError("the amplitudes are all zero")
    a = a / norm
    mag, ph = np.abs(a), np.angle(a)
    f = Fragment(n)
    # magnitudes: top qubit first, each next qubit rotated conditioned on the qubits above it
    for t in range(n - 1, -1, -1):
        w = (mag**2).reshape(-1, 2, 2**t).sum(axis=2)  # [high, bit_t]
        angles = 2 * np.arctan2(np.sqrt(w[:, 1]), np.sqrt(w[:, 0]))
        uniformly_controlled(f, "y", list(range(t + 1, n)), t, list(angles))
    # phases: a diagonal, peeled one qubit at a time (diag(a, b) = e^{i(a+b)/2} RZ(b - a))
    phases = np.where(mag > 1e-14, ph, 0.0)
    for t in range(n):
        pairs = phases.reshape(-1, 2)  # qubit t is now the lowest remaining bit
        uniformly_controlled(f, "z", list(range(t + 1, n)), t, list(pairs[:, 1] - pairs[:, 0]), tol=1e-14)
        phases = pairs.mean(axis=1)
    global_phase(f, 0, float(phases[0]))
    return f


def all_zero_flip(f: Fragment, register: list[int], target: int) -> None:
    """X on ``target`` exactly when ``register`` is all zeros."""
    for q in register:
        f.g("x", q)
    if len(register) == 1:
        f.g("cx", register[0], target)
    else:
        f.g("mcx", *register, target)
    for q in register:
        f.g("x", q)


def zero_reflection(f: Fragment, register: list[int]) -> None:
    """2|0><0| - I on ``register`` (exactly, including the sign)."""
    for q in register:
        f.g("x", q)
    if len(register) == 1:
        f.g("z", register[0])
    else:
        f.g("mcz", *register)
    for q in register:
        f.g("x", q)
    global_phase(f, register[0], math.pi)  # X..MCZ..X is I - 2|0><0|


def evolution(n: int, terms: list[tuple[float, str]], time: float, steps: int, order: int = 2) -> Fragment:
    """exp(-i H time) by a Trotter–Suzuki product formula, identity terms included as an exact phase."""
    f = trotter(n, [(c, p) for c, p in terms if set(p) != {"I"}], time, steps, order)
    shift = sum(c for c, p in terms if set(p) == {"I"})
    global_phase(f, 0, -shift * time)
    return f


def qpe_unitary(f: Fragment, counting: list[int], target: list[int], sub: str, iqft: str) -> None:
    """Phase estimation without measurement (so it can be uncomputed): H, controlled sub^(2^j), inverse QFT."""
    for q in counting:
        f.g("h", q)
    for j, q in enumerate(counting):
        f.call(sub, [q, *target], ctrl=1, pow=2**j)
    f.call(iqft, counting)


def signed_phase(k: int, t: int) -> float:
    """A t-bit phase register value read as a phase in [-1/2, 1/2) (two's complement)."""
    return (k - 2**t if k >= 2 ** (t - 1) else k) / 2**t


# -- block encodings (row 19) ------------------------------------------------------------------------------


def lcu_select(n: int, terms: list[tuple[float, str]], m: int) -> Fragment:
    """SELECT = sum_k |k><k| (x) sign(c_k) P_k: the system is qubits 0..n-1, the index register n..n+m-1."""
    f = Fragment(n + m)
    anc = list(range(n, n + m))
    for k, (c, p) in enumerate(terms):
        sub = Fragment(n)
        for q in range(n):
            ch = p[n - 1 - q]
            if ch != "I":
                sub.g(ch.lower(), q)
        if c < 0:
            global_phase(sub, 0, math.pi)
        if not sub.ops:
            continue  # +identity: nothing to do on any index
        name = f"P{k}"
        f.subs[name] = sub
        zeros = [anc[b] for b in range(m) if not (k >> b) & 1]
        for q in zeros:
            f.g("x", q)
        f.call(name, [*anc, *range(n)], ctrl=m)
        for q in zeros:
            f.g("x", q)
    return f


def lcu_ancillas(terms: list[tuple[float, str]]) -> int:
    return max(1, math.ceil(math.log2(len(terms))))


def lcu_block_encoding(terms: list[tuple[float, str]]) -> tuple[Fragment, float]:
    """PREP^dagger SELECT PREP: a block encoding of A = sum_k c_k P_k with normalisation alpha = sum_k |c_k|.

    PREP maps |0> to sum_k sqrt(|c_k| / alpha)|k> on the index register; the signs go into SELECT."""
    n = len(terms[0][1])
    m = lcu_ancillas(terms)
    alpha = float(sum(abs(c) for c, _ in terms))
    amps = np.zeros(2**m)
    amps[: len(terms)] = [math.sqrt(abs(c) / alpha) for c, _ in terms]
    f = Fragment(n + m)
    anc = list(range(n, n + m))
    f.subs["prep"] = rotation_state_prep(amps, m)
    f.subs["select"] = lcu_select(n, terms, m)
    f.call("prep", anc)
    f.call("select", list(range(n + m)))
    f.call("prep", anc, inv=True)
    return f, alpha


def fable_block_encoding(a: Any, tol: float = 0.0) -> tuple[Fragment, float]:
    """FABLE (Camps & Van Beeumen 2022) for a real 2^n x 2^n matrix: block = A / (2^n s), s = max |a_ij|.

    Qubits: system 0..n-1, row register n..2n-1, rotation qubit 2n. H on the row register, the oracle
    |0>|i>|j> -> (a_ij/s |0> + ...)|i>|j> as one uniformly controlled RY over all 4^n entries, SWAP the row and
    system registers, H again. With ``tol`` > 0, rotation angles below it are dropped after the Walsh–Gray
    transform (the paper's compression); 0 keeps the encoding exact."""
    mat = np.asarray(a, dtype=complex)
    if np.abs(mat.imag).max(initial=0) > 1e-12:
        raise ValueError("this FABLE build takes real matrices only (complex entries need an extra RZ layer)")
    mat = mat.real
    dim = mat.shape[0]
    n = int(round(math.log2(dim)))
    if mat.shape != (dim, dim) or 2**n != dim or n < 1:
        raise ValueError(f"FABLE needs a square matrix with a power-of-two size, at least 2 x 2 (got {mat.shape})")
    s = float(np.abs(mat).max())
    if s == 0:
        raise ValueError("the matrix is zero")
    f = Fragment(2 * n + 1)
    sys_q, row, rot = list(range(n)), list(range(n, 2 * n)), 2 * n
    for q in row:
        f.g("h", q)
    # control value v = j + 2^n i  (system bits low, row bits high)
    angles = [2 * math.acos(max(-1.0, min(1.0, mat[i, j] / s))) for i in range(dim) for j in range(dim)]
    uniformly_controlled(f, "y", [*sys_q, *row], rot, angles, tol=tol)
    for a_q, b_q in zip(row, sys_q, strict=True):
        f.g("swap", a_q, b_q)
    for q in row:
        f.g("h", q)
    return f, dim * s


# -- QSVT (row 20) -----------------------------------------------------------------------------------------


def qsp_matrix(phases: Any, x: float) -> np.ndarray:
    """The 2x2 QSP product in the reflection convention that ``qsvt_fragment`` builds, for one singular value x:
    e^{i phi_d Z} R(x) ... R(x) e^{i phi_0 Z}, R(x) = [[x, sqrt(1 - x^2)], [sqrt(1 - x^2), -x]]."""
    r = math.sqrt(max(0.0, 1 - x * x))
    refl = np.array([[x, r], [r, -x]], dtype=complex)
    w = np.diag([np.exp(1j * phases[0]), np.exp(-1j * phases[0])])
    for ph in phases[1:]:
        w = np.diag([np.exp(1j * ph), np.exp(-1j * ph)]) @ refl @ w
    return w


def qsp_real_polynomial(phases: Any, x: Any) -> np.ndarray:
    """Re <0| W(x) |0>: the polynomial the circuit applies to each singular value (the signal qubit keeps the real part)."""
    return np.array([qsp_matrix(phases, float(v))[0, 0].real for v in np.atleast_1d(x)])


def chebyshev_eval(coeffs: Any, x: Any) -> np.ndarray:
    return np.polynomial.chebyshev.chebval(np.asarray(x, dtype=float), np.asarray(coeffs, dtype=float))


def polynomial_problems(coeffs: Any) -> list[str]:
    c = np.asarray(coeffs, dtype=float)
    if c.ndim != 1 or len(c) < 2:
        return ["the polynomial needs Chebyshev coefficients c_0..c_d with d >= 1"]
    d = len(c) - 1
    if np.abs(c[(d + 1) % 2 :: 2]).max(initial=0) > 1e-12:
        return [f"the polynomial must have definite parity: degree {d} allows only the {'odd' if d % 2 else 'even'} Chebyshev terms"]
    grid = np.cos(np.linspace(0, math.pi, 2001))
    peak = float(np.abs(chebyshev_eval(c, grid)).max())
    if peak > 1 + 1e-9:
        return [f"|f(x)| must stay at most 1 on [-1, 1] (it reaches {peak:.4g}); scale the coefficients down"]
    return []


def qsp_angles(coeffs: Any, seed: int = 0, restarts: int = 8) -> tuple[list[float], float]:
    """Phase angles whose real QSP polynomial equals f = sum_k c_k T_k, by least squares at Chebyshev nodes
    (the optimisation approach of Dong, Meng, Whaley and Lin, Phys. Rev. A 103, 042419 (2021)).

    Returns the d + 1 phases and the largest error on a fine grid of [0, 1] (parity covers [-1, 0])."""
    from scipy.optimize import least_squares

    c = np.asarray(coeffs, dtype=float)
    d = len(c) - 1
    nodes = np.cos(np.pi * (2 * np.arange(1, 2 * d + 3) - 1) / (4 * d + 8))  # in (0, 1)
    target = chebyshev_eval(c, nodes)
    grid = np.linspace(0, 1, 401)
    rng = np.random.default_rng(seed)
    best: tuple[list[float], float] = ([], math.inf)
    for attempt in range(restarts):
        x0 = np.zeros(d + 1)
        x0[0] = x0[-1] = math.pi / 4
        if attempt:
            x0 = x0 + rng.normal(0, 0.3, d + 1)
        res = least_squares(lambda ph: qsp_real_polynomial(ph, nodes) - target, x0, xtol=1e-15, ftol=1e-15, gtol=1e-15)
        err = float(np.abs(qsp_real_polynomial(res.x, grid) - chebyshev_eval(c, grid)).max())
        if err < best[1]:
            best = ([float(v) for v in res.x], err)
        if err < 1e-10:
            break
    return best


def projector_phase(f: Fragment, anc: list[int], signal: int, phi: float) -> None:
    """e^{i phi (2 Pi - I)} (Pi = ancillas all zero) with the sign of phi set by the signal qubit."""
    all_zero_flip(f, anc, signal)
    f.g("rz", signal, params=[2 * phi])
    all_zero_flip(f, anc, signal)


def qsvt_fragment(block: Fragment, n: int, phases: list[float]) -> Fragment:
    """QSVT of a block encoding (system 0..n-1, its ancillas above), plus one signal qubit on top.

    H on the signal qubit, then projector phases phi_0..phi_d alternating with U and U^dagger, then H: the block
    with every ancilla and the signal qubit at 0 is f(A / alpha), f the real QSP polynomial of the phases."""
    w = block.num_qubits
    f = Fragment(w + 1)
    anc, signal = list(range(n, w)), w
    f.subs["U"] = block
    f.g("h", signal)
    for k, ph in enumerate(phases):
        if k:
            f.call("U", list(range(w)), inv=(k % 2 == 0))
        projector_phase(f, anc, signal, -ph)
    f.g("h", signal)
    return f


# -- HHL (row 18) and Hamiltonian phase estimation (row 25) --------------------------------------------------


def spectral_bound(terms: list[tuple[float, str]]) -> float:
    """sum_k |c_k| >= ||H||: a classical bound from the Pauli coefficients alone (no diagonalisation)."""
    return float(sum(abs(c) for c, _ in terms))


def auto_time(bound: float, t: int) -> float:
    """The evolution time that maps |lambda| <= bound into the signed t-bit phase range [-1/2, 1/2)."""
    return 2 * math.pi * (2 ** (t - 1) - 1) / (2**t * bound) if t > 1 else math.pi / bound


def hhl_fragment(a: Any, b: Any, t: int, time: float, c_const: float, steps: int, order: int = 2) -> Fragment:
    """HHL (Harrow, Hassidim, Lloyd 2009) without measurement: system 0..n-1 (|b>), clock n..n+t-1, flag n+t.

    Phase estimation of exp(i A time) writes each eigenvalue lambda into the clock as a signed phase; a uniformly
    controlled RY on the flag puts amplitude C / lambda on |1>; the phase estimation is undone. Post-selecting the flag
    on 1 leaves the system in A^{-1}|b> / ||A^{-1}|b>||."""
    from .primitives import qft

    terms = pauli_decompose(a)
    n = int(round(math.log2(np.asarray(a).shape[0])))
    f = Fragment(n + t + 1)
    system, clock, flag = list(range(n)), list(range(n, n + t)), n + t
    qpe = Fragment(n + t)
    qpe.subs["U"] = evolution(n, [(-c, p) for c, p in terms], time, steps, order)  # exp(+i A time)
    qpe.subs["iqft"] = qft(t, inverse=True)
    qpe_unitary(qpe, clock, system, "U", "iqft")
    f.subs["b"] = rotation_state_prep(b, n)
    f.subs["qpe"] = qpe
    f.call("b", system)
    f.call("qpe", system + clock)
    angles = []
    for k in range(2**t):
        lam = 2 * math.pi * signed_phase(k, t) / time
        angles.append(0.0 if k == 0 else 2 * math.asin(max(-1.0, min(1.0, c_const / lam))))
    uniformly_controlled(f, "y", clock, flag, angles)
    f.call("qpe", system + clock, inv=True)
    return f


def hpe_fragment(terms: list[tuple[float, str]], state: Any, t: int, time: float, steps: int, order: int = 2) -> Fragment:
    """Phase estimation of exp(-i H time) on a prepared state (system 0..n-1, counting n..n+t-1), unmeasured."""
    from .primitives import qft

    n = len(terms[0][1])
    f = Fragment(n + t)
    system, counting = list(range(n)), list(range(n, n + t))
    f.subs["U"] = evolution(n, terms, time, steps, order)
    f.subs["iqft"] = qft(t, inverse=True)
    if state is not None:
        f.subs["psi"] = rotation_state_prep(state, n)
        f.call("psi", system)
    qpe_unitary(f, counting, system, "U", "iqft")
    return f


# -- node classes: rows 18, 19, 20, 25 -----------------------------------------------------------------------


def matrix_param(params: dict[str, Any], key: str = "matrix") -> np.ndarray:
    """A matrix parameter: real entries in ``matrix``, optional imaginary parts in ``matrix_imag``."""
    re = np.asarray(params.get(key), dtype=float)
    im = params.get(f"{key}_imag")
    return re + 1j * np.asarray(im, dtype=float) if im is not None else re.astype(complex)


def matrix_problems(params: dict[str, Any], hermitian: bool, key: str = "matrix") -> list[str]:
    try:
        a = matrix_param(params, key)
    except (TypeError, ValueError):
        return [f"{key} must be a square array of numbers (and {key}_imag the same shape, if given)"]
    dim = a.shape[0] if a.ndim == 2 else 0
    if a.ndim != 2 or a.shape != (dim, dim) or dim < 2 or dim & (dim - 1):
        return [f"{key} must be square with a power-of-two size, at least 2 x 2 (got shape {list(a.shape)})"]
    if hermitian and not np.allclose(a, a.conj().T, atol=1e-9):
        return [f"{key} must be Hermitian (equal to its conjugate transpose)"]
    return []


def unitary_width_problem(params: dict[str, Any], needed: int) -> list[str]:
    width = int(params.get("width", needed))
    return [] if width == needed else [f"width must be {needed} for this input (system qubits plus ancillas); got {width}"]


class HHL(NodeImpl):
    """HHL linear-system solver for a small Hermitian A: post-selected state proportional to A^{-1}|b>."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        errs = matrix_problems(params, hermitian=True)
        if errs:
            return errs
        a = matrix_param(params)
        n = int(params.get("n", 1))
        if a.shape[0] != 2**n:
            errs.append(f"the matrix is {a.shape[0]} x {a.shape[0]}, so n must be {int(math.log2(a.shape[0]))}")
        b = np.asarray(params.get("b") or [], dtype=float)
        if len(b) != a.shape[0] or not np.any(b):
            errs.append(f"b must be a non-zero vector of length {a.shape[0]}")
        return errs

    def settings(self, params: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, int, float, float]:
        a = matrix_param(params)
        b = np.asarray(params["b"], dtype=float)
        t = int(params.get("t", 3))
        time = float(params.get("time") or 0) or auto_time(spectral_bound(pauli_decompose(a)), t)
        resolution = 2 * math.pi / (2**t * time)
        c_const = float(params.get("c") or 0) or resolution
        return a, b, t, time, c_const

    def expand(self, ctx: ExpandContext) -> Fragment:
        a, b, t, time, c_const = self.settings(ctx.params)
        n = int(round(math.log2(a.shape[0])))
        f = hhl_fragment(a, b, t, time, c_const, int(ctx.params.get("steps", 8)), int(ctx.params.get("order", 2)))
        f.measure([*range(n), n + t], "c")  # one register: flag is the leftmost bit
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        a, _, t, time, c_const = self.settings(ctx.params)
        n = int(round(math.log2(a.shape[0])))
        shots = sum(c.values()) or 1
        kept = {k[1:]: v for k, v in c.items() if k[0] == "1"}
        good = sum(kept.values())
        probs = [kept.get(format(i, f"0{n}b"), 0) / good if good else 0.0 for i in range(2**n)]
        return {
            "counts": c,
            "solution": {
                "probabilities": probs,
                "success_probability": good / shots,
                "accepted_shots": good,
                "clock_resolution": 2 * math.pi / (2**t * time),
                "time": time,
                "c": c_const,
                "note": "probabilities are |x_i|^2 / ||x||^2 of x = A^-1 b; signs and phases need a further measurement",
            },
        }


def encoding_problems(params: dict[str, Any]) -> list[str]:
    method = params.get("method", "lcu")
    if method == "fable":
        errs = matrix_problems(params, hermitian=False)
        if not errs and np.abs(matrix_param(params).imag).max() > 0:
            errs.append("FABLE here takes real matrices only")
        return errs
    if method == "lcu":
        return terms_problems(params.get("hamiltonian"))
    return ["method must be lcu or fable"]


class BlockEncoding(NodeImpl):
    """A unitary whose top-left block is A / alpha: LCU (PREP, SELECT, PREP^dagger) or FABLE."""

    @staticmethod
    def build(params: dict[str, Any]) -> tuple[Fragment, float, int]:
        if params.get("method", "lcu") == "fable":
            a = matrix_param(params)
            f, alpha = fable_block_encoding(a, float(params.get("compression", 0.0)))
            return f, alpha, int(round(math.log2(a.shape[0])))
        terms = parse_terms(params.get("hamiltonian"))
        f, alpha = lcu_block_encoding(terms)
        return f, alpha, len(terms[0][1])

    @staticmethod
    def needed_width(params: dict[str, Any]) -> int:
        if params.get("method", "lcu") == "fable":
            return 2 * int(round(math.log2(len(params.get("matrix") or [[0, 0], [0, 0]])))) + 1
        terms = parse_terms(params.get("hamiltonian"))
        return len(terms[0][1]) + lcu_ancillas(terms)

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return encoding_problems(params) or unitary_width_problem(params, self.needed_width(params))

    def expand(self, ctx: ExpandContext) -> Fragment:
        return self.build(ctx.params)[0]


class QSVT(NodeImpl):
    """Quantum singular value transformation: f(A / alpha) for a real polynomial f of definite parity."""

    @staticmethod
    def phases(params: dict[str, Any]) -> tuple[list[float], float | None]:
        given = params.get("angles")
        if given:
            return [float(v) for v in given], None
        return qsp_angles(params.get("polynomial") or [0, 0.5])

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        errs = encoding_problems(params)
        if not errs and not params.get("angles"):
            errs = polynomial_problems(params.get("polynomial") or [0, 0.5])
        return errs or unitary_width_problem(params, BlockEncoding.needed_width(params) + 1)

    def expand(self, ctx: ExpandContext) -> Fragment:
        block, _, n = BlockEncoding.build(ctx.params)
        phases, err = self.phases(ctx.params)
        if err is not None and err > float(ctx.params.get("angle_tolerance", 1e-8)):
            raise ValueError(f"no phase angles found for this polynomial within {ctx.params.get('angle_tolerance', 1e-8)} (best error {err:.2e}); lower the degree or give angles")
        return qsvt_fragment(block, n, phases)


class HamiltonianPhaseEstimation(NodeImpl):
    """Energies of a Pauli Hamiltonian by phase estimation of exp(-i H time) on a prepared state."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 2))
        errs = terms_problems(params.get("hamiltonian"), n)
        state = params.get("state")
        if state is not None and len(state) != 2**n:
            errs.append(f"state must list {2**n} amplitudes (or be left out for |0...0>)")
        return errs

    @staticmethod
    def time(params: dict[str, Any]) -> float:
        t = int(params.get("t", 5))
        return float(params.get("time") or 0) or auto_time(spectral_bound(parse_terms(params["hamiltonian"])), t)

    def expand(self, ctx: ExpandContext) -> Fragment:
        p = ctx.params
        f = hpe_fragment(parse_terms(p["hamiltonian"], int(p["n"])), p.get("state"), int(p.get("t", 5)), self.time(p), int(p.get("steps", 8)), int(p.get("order", 2)))
        n = int(p["n"])
        f.measure(list(range(n, n + int(p.get("t", 5)))), "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        t, time = int(ctx.params.get("t", 5)), self.time(ctx.params)
        shots = sum(c.values()) or 1
        ranked = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))

        def energy(bits: str) -> float:
            return -2 * math.pi * signed_phase(int(bits, 2), t) / time

        return {
            "counts": c,
            "energies": {
                "energy": energy(ranked[0][0]) if ranked else None,
                "resolution": 2 * math.pi / (2**t * time),
                "time": time,
                "top": [{"outcome": b, "energy": energy(b), "probability": k / shots} for b, k in ranked[:6]],
            },
        }


# -- qDRIFT and commuting-term evolution (row 21) -----------------------------------------------------------


def qdrift_sequence(terms: list[tuple[float, str]], samples: int, seed: int) -> list[int]:
    """qDRIFT (Campbell 2019): ``samples`` term indices drawn with probability |c_k| / lambda."""
    weights = np.array([abs(c) for c, _ in terms])
    rng = np.random.default_rng(seed)
    return [int(k) for k in rng.choice(len(terms), size=samples, p=weights / weights.sum())]


def qdrift_fragment(terms: list[tuple[float, str]], time: float, samples: int, seed: int) -> Fragment:
    """One random product prod_j exp(-i sign(c_kj) tau P_kj), tau = lambda time / N. Averaged over the random draw,
    the channel is within 2 lambda^2 time^2 / N of exp(-i H time) (Campbell's bound, to leading order)."""
    n = len(terms[0][1])
    lam = float(sum(abs(c) for c, _ in terms))
    tau = lam * time / samples
    f = Fragment(n)
    for k in qdrift_sequence(terms, samples, seed):
        c, p = terms[k]
        sign = 1.0 if c >= 0 else -1.0
        if set(p) == {"I"}:
            global_phase(f, 0, -sign * tau)
        else:
            pauli_rotation(f, p, 2 * sign * tau)
    return f


def commuting_fragment(terms: list[tuple[float, str]], time: float) -> Fragment:
    """exp(-i H time) exactly, as prod_k exp(-i c_k P_k time), for terms that commute pairwise."""
    n = len(terms[0][1])
    f = Fragment(n)
    for c, p in terms:
        if set(p) == {"I"}:
            global_phase(f, 0, -c * time)
        else:
            pauli_rotation(f, p, 2 * c * time)
    return f


class QDrift(NodeImpl):
    """Randomised Hamiltonian simulation: one sampled qDRIFT product (fix the seed to fix the circuit)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return terms_problems(params.get("hamiltonian"), int(params.get("n", 2)))

    def expand(self, ctx: ExpandContext) -> Fragment:
        p = ctx.params
        return qdrift_fragment(parse_terms(p["hamiltonian"], int(p["n"])), float(p.get("time", 1.0)), int(p.get("samples", 50)), int(p.get("seed", 0)))


class CommutingEvolution(NodeImpl):
    """Exact time evolution under a Hamiltonian whose Pauli terms all commute (refused otherwise)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        errs = terms_problems(params.get("hamiltonian"), int(params.get("n", 2)))
        if errs:
            return errs
        terms = parse_terms(params["hamiltonian"])
        bad = [f"{p} and {q}" for (_, p), (_, q) in itertools.combinations(terms, 2) if not commute(p, q)]
        return [f"the terms must commute pairwise; these do not: {', '.join(bad[:4])} (use Trotter–Suzuki or qDRIFT)"] if bad else []

    def expand(self, ctx: ExpandContext) -> Fragment:
        return commuting_fragment(parse_terms(ctx.params["hamiltonian"], int(ctx.params["n"])), float(ctx.params.get("time", 1.0)))


# -- Monte Carlo amplitude estimation (row 24) and partition function (row 27) ------------------------------


def mc_operator(probabilities: Any, values01: Any) -> Fragment:
    """A|0>|0> = sum_x sqrt(p_x)|x>(sqrt(1 - f_x)|0> + sqrt(f_x)|1>), so P(objective = 1) = E_p[f] (Montanaro 2015).

    The distribution register is qubits 0..n-1, the objective qubit is n; f must lie in [0, 1]."""
    p = np.asarray(probabilities, dtype=float)
    n = int(round(math.log2(len(p))))
    f = Fragment(n + 1)
    if np.allclose(p, p[0]):
        for q in range(n):
            f.g("h", q)
    else:
        f.subs["P"] = rotation_state_prep(np.sqrt(p / p.sum()), n)
        f.call("P", list(range(n)))
    angles = [2 * math.asin(math.sqrt(min(1.0, max(0.0, float(v))))) for v in values01]
    uniformly_controlled(f, "y", list(range(n)), n, angles)
    return f


def mc_estimation_fragment(probabilities: Any, values01: Any, t: int) -> Fragment:
    """Canonical amplitude estimation (Brassard et al. 2002) of P(objective = 1), measured into ``c``.

    Q = A (2|0><0| - I) A^dagger S_chi, S_chi = Z on the objective qubit. Only the reflections need the control:
    with the control off, A A^dagger = I, so controlled-Q = A (controlled reflection) A^dagger (controlled S_chi).
    That keeps A, the expensive part, uncontrolled."""
    from .primitives import qft

    a_op = mc_operator(probabilities, values01)
    m = a_op.num_qubits
    work, counting = list(range(m)), list(range(m, m + t))
    f = Fragment(m + t)
    f.subs["A"] = a_op
    f.subs["iqft"] = qft(t, inverse=True)
    f.call("A", work)
    for q in counting:
        f.g("h", q)
    for j, c in enumerate(counting):
        for _ in range(2**j):
            f.g("cz", c, work[-1])  # controlled S_chi
            f.call("A", work, inv=True)
            for q in work:
                f.g("x", q)
            f.g("mcz", c, *work)
            for q in work:
                f.g("x", q)
            f.g("z", c)  # with the X..MCZ..X above: controlled (2|0><0| - I)
            f.call("A", work)
    f.call("iqft", counting)
    f.measure(counting, "c")
    return f


def ae_bound(a: float, t: int) -> float:
    """|a_est - a| <= 2 pi sqrt(a (1 - a)) / M + pi^2 / M^2, M = 2^t, with probability >= 8 / pi^2
    (Brassard, Høyer, Mosca, Tapp 2002, Theorem 12, k = 1)."""
    m = 2**t
    return 2 * math.pi * math.sqrt(max(0.0, a * (1 - a))) / m + math.pi**2 / m**2


def ae_readout(counts: dict[str, int], t: int) -> tuple[float, str]:
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    best = ranked[0][0] if ranked else "0" * t
    return math.sin(math.pi * int(best, 2) / 2**t) ** 2, best


class MonteCarloEstimation(NodeImpl):
    """E[f(X)] for a discrete distribution p over 2^n points, by amplitude estimation (quadratic speed-up in the
    number of samples for a given error)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 3))
        p = params.get("probabilities") or []
        v = params.get("values") or []
        errs = []
        if len(p) != 2**n or any(float(x) < 0 for x in p) or sum(float(x) for x in p) <= 0:
            errs.append(f"probabilities must be {2**n} non-negative numbers, not all zero")
        if len(v) != 2**n:
            errs.append(f"values must list f(x) for all {2**n} points")
        elif v and (float(params.get("low", min(v))) > min(v) or float(params.get("high", max(v))) < max(v)):
            errs.append("low and high must enclose every value (f is rescaled to [0, 1] with them)")
        return errs

    @staticmethod
    def scaled(params: dict[str, Any]) -> tuple[np.ndarray, list[float], float, float]:
        p = np.asarray(params["probabilities"], dtype=float)
        v = np.asarray(params["values"], dtype=float)
        lo, hi = float(params.get("low", v.min())), float(params.get("high", v.max()))
        span = hi - lo if hi > lo else 1.0
        return p / p.sum(), list((v - lo) / span), lo, span

    def expand(self, ctx: ExpandContext) -> Fragment:
        p, v01, _, _ = self.scaled(ctx.params)
        return mc_estimation_fragment(p, v01, int(ctx.params.get("t", 4)))

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        t = int(ctx.params.get("t", 4))
        _, _, lo, span = self.scaled(ctx.params)
        a, best = ae_readout(c, t)
        bound = ae_bound(a, t)
        return {
            "counts": c,
            "estimate": {
                "mean": lo + span * a,
                "interval": [lo + span * max(0.0, a - bound), lo + span * min(1.0, a + bound)],
                "confidence": 8 / math.pi**2,
                "amplitude": a,
                "outcome": best,
                "oracle_calls": 2**t - 1,
            },
        }


def ising_energies(n: int, h: list[float], couplings: list[list[float]]) -> np.ndarray:
    """E(x) = sum_i h_i s_i + sum_(i,j) J_ij s_i s_j with s_i = 1 - 2 x_i, for every basis index x."""
    e = np.zeros(2**n)
    for x in range(2**n):
        s = [1 - 2 * ((x >> q) & 1) for q in range(n)]
        e[x] = sum(h[q] * s[q] for q in range(n)) + sum(float(j) * s[int(a)] * s[int(b)] for a, b, j in couplings)
    return e


def ising_lower_bound(h: list[float], couplings: list[list[float]]) -> float:
    return -sum(abs(v) for v in h) - sum(abs(float(j)) for _, _, j in couplings)


class PartitionFunction(NodeImpl):
    """Z = sum_x exp(-beta E(x)) of a classical Ising model, as 2^n e^{-beta E_lb} times a mean estimated by
    amplitude estimation over the uniform distribution."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 3))
        errs = []
        if len(params.get("h") or []) != n:
            errs.append(f"h must list {n} local fields")
        for e in params.get("couplings") or []:
            if len(e) != 3 or not all(0 <= int(v) < n for v in e[:2]) or int(e[0]) == int(e[1]):
                errs.append(f"each coupling is [i, j, J] with distinct qubits 0..{n - 1} (got {e!r})")
        if float(params.get("beta", 1.0)) < 0:
            errs.append("beta must be non-negative")
        return errs

    @staticmethod
    def table(params: dict[str, Any]) -> tuple[np.ndarray, float, float]:
        n, h, cpl, beta = int(params["n"]), [float(v) for v in params["h"]], params.get("couplings") or [], float(params.get("beta", 1.0))
        e_lb = ising_lower_bound(h, cpl)
        return np.exp(-beta * (ising_energies(n, h, cpl) - e_lb)), e_lb, beta

    def expand(self, ctx: ExpandContext) -> Fragment:
        f01, _, _ = self.table(ctx.params)
        return mc_estimation_fragment(np.ones(len(f01)), list(f01), int(ctx.params.get("t", 4)))

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        t, n = int(ctx.params.get("t", 4)), int(ctx.params["n"])
        _, e_lb, beta = self.table(ctx.params)
        a, best = ae_readout(c, t)
        bound = ae_bound(a, t)
        scale = 2**n * math.exp(-beta * e_lb)
        return {
            "counts": c,
            "partition": {
                "Z": scale * a,
                "interval": [scale * max(0.0, a - bound), scale * min(1.0, a + bound)],
                "confidence": 8 / math.pi**2,
                "log_Z": math.log(scale * a) if a > 0 else None,
                "outcome": best,
            },
        }


# -- quantum Bayesian inference (row 26) ---------------------------------------------------------------------


def bayes_network_problems(nodes: Any) -> list[str]:
    names: list[str] = []
    for i, node in enumerate(nodes or []):
        parents = list(node.get("parents") or [])
        missing = [p for p in parents if p not in names]
        if missing:
            return [f"node {node.get('name')!r}: parents {missing} must come earlier in the list (topological order)"]
        cpt = node.get("cpt") or []
        if len(cpt) != 2 ** len(parents) or not all(0 <= float(v) <= 1 for v in cpt):
            return [f"node {node.get('name')!r}: cpt must list {2 ** len(parents)} probabilities P(node = 1 | parents) in [0, 1]"]
        names.append(str(node.get("name", f"x{i}")))
    if not names:
        return ["the network needs at least one node"]
    if len(set(names)) != len(names):
        return ["node names must be distinct"]
    return []


def bayes_prep(nodes: list[dict[str, Any]]) -> Fragment:
    """Qubit i holds node i; RY rotations controlled by the parents give amplitude sqrt(P(x)) on every assignment x
    (Low, Yoder, Chuang 2014). The parents' values index the CPT, the first parent as the lowest bit."""
    index = {str(nd["name"]): i for i, nd in enumerate(nodes)}
    f = Fragment(len(nodes))
    for i, nd in enumerate(nodes):
        parents = [index[p] for p in nd.get("parents") or []]
        angles = [2 * math.asin(math.sqrt(float(v))) for v in nd["cpt"]]
        uniformly_controlled(f, "y", parents, i, angles)
    return f


def evidence_oracle(n: int, evidence: dict[int, int]) -> Fragment:
    """Phase -1 on every basis state that agrees with the evidence."""
    f = Fragment(n)
    qs = sorted(evidence)
    flips = [q for q in qs if not evidence[q]]
    for q in flips:
        f.g("x", q)
    if len(qs) == 1:
        f.g("z", qs[0])
    else:
        f.g("mcz", *qs)
    for q in flips:
        f.g("x", q)
    return f


class QuantumBayesianInference(NodeImpl):
    """Posterior marginals of a binary Bayesian network by quantum rejection sampling, optionally with amplitude
    amplification of the evidence."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        nodes = params.get("network") or []
        errs = bayes_network_problems(nodes)
        if errs:
            return errs
        names = [str(nd["name"]) for nd in nodes]
        if int(params.get("n", len(nodes))) != len(nodes):
            errs.append(f"the network has {len(nodes)} nodes, so n must be {len(nodes)}")
        for k, v in (params.get("evidence") or {}).items():
            if k not in names or int(v) not in (0, 1):
                errs.append(f"evidence {k!r}: must name a node and be 0 or 1")
        for q in params.get("query") or []:
            if q not in names:
                errs.append(f"query {q!r} is not a node")
        return errs

    def expand(self, ctx: ExpandContext) -> Fragment:
        nodes = ctx.params["network"]
        n = len(nodes)
        index = {str(nd["name"]): i for i, nd in enumerate(nodes)}
        evidence = {index[k]: int(v) for k, v in (ctx.params.get("evidence") or {}).items()}
        f = Fragment(n)
        f.subs["A"] = bayes_prep(nodes)
        f.call("A", list(range(n)))
        rounds = int(ctx.params.get("amplification", 0))
        if rounds and evidence:
            f.subs["E"] = evidence_oracle(n, evidence)
            for _ in range(rounds):  # Q = A S0 A^dagger S_e (the global sign does not matter: Q is not controlled)
                f.call("E", list(range(n)))
                f.call("A", list(range(n)), inv=True)
                zero_reflection(f, list(range(n)))
                f.call("A", list(range(n)))
        f.measure(list(range(n)), "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        nodes = ctx.params["network"]
        n = len(nodes)
        names = [str(nd["name"]) for nd in nodes]
        evidence = {names.index(k): int(v) for k, v in (ctx.params.get("evidence") or {}).items()}
        shots = sum(c.values()) or 1
        kept = {b: k for b, k in c.items() if all(int(b[n - 1 - q]) == v for q, v in evidence.items())}
        accepted = sum(kept.values())
        posterior = {}
        for name in ctx.params.get("query") or [x for x in names if names.index(x) not in evidence]:
            q = names.index(name)
            ones = sum(k for b, k in kept.items() if b[n - 1 - q] == "1")
            p1 = ones / accepted if accepted else None
            posterior[name] = {"p1": p1, "stderr": math.sqrt(p1 * (1 - p1) / accepted) if accepted else None}
        return {"counts": c, "posterior": {"posterior": posterior, "accepted_shots": accepted, "acceptance": accepted / shots}}


# -- quantum PCA (row 27) ----------------------------------------------------------------------------------


def qpca_density(data: Any, center: bool) -> tuple[np.ndarray, np.ndarray]:
    """The trace-one covariance rho = X^T X / ||X||_F^2 and the purification amplitudes vec(X) / ||X||_F."""
    x = np.asarray(data, dtype=float)
    if center:
        x = x - x.mean(axis=0)
    norm = float(np.linalg.norm(x))
    if norm == 0:
        raise ValueError("the (centred) data are all zero")
    return x.T @ x / norm**2, x / norm


def qpca_fragment(data: Any, center: bool, t: int, steps: int) -> tuple[Fragment, int, int]:
    """Purified covariance on (features, samples), then phase estimation of exp(i rho tau) on the features.

    Features are qubits 0..n-1, samples n..n+m-1, the clock n+m..n+m+t-1. tau = 2 pi (1 - 2^-t) maps eigenvalue 1
    to the top clock value. Measuring the clock gives eigenvalue lambda_k with probability lambda_k."""
    from .primitives import qft

    rho, xs = qpca_density(data, center)
    rows, cols = xs.shape
    n, m = int(round(math.log2(cols))), max(1, math.ceil(math.log2(rows)))
    amps = np.zeros(2 ** (n + m))
    for i in range(rows):
        for j in range(cols):
            amps[j + (i << n)] = xs[i, j]
    tau = 2 * math.pi * (1 - 2.0**-t)
    f = Fragment(n + m + t)
    f.subs["psi"] = rotation_state_prep(amps, n + m)
    f.subs["U"] = evolution(n, [(-c, p) for c, p in pauli_decompose(rho)], tau, steps)
    f.subs["iqft"] = qft(t, inverse=True)
    f.call("psi", list(range(n + m)))
    qpe_unitary(f, list(range(n + m, n + m + t)), list(range(n)), "U", "iqft")
    return f, n, m


class QuantumPCA(NodeImpl):
    """Principal components of a small data matrix by phase estimation on its purified covariance."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        x = np.asarray(params.get("data") or [[0]], dtype=float)
        if x.ndim != 2 or x.shape[1] < 2 or x.shape[1] & (x.shape[1] - 1):
            return ["data must be a table (rows = samples) with a power-of-two number of columns, at least 2"]
        if x.shape[0] > 64:
            return [f"at most 64 samples in this simulation-sized build (got {x.shape[0]})"]
        n, m = int(math.log2(x.shape[1])), max(1, math.ceil(math.log2(x.shape[0])))
        errs = []
        if int(params.get("n", n)) != n:
            errs.append(f"{x.shape[1]} columns need n = {n} feature qubits")
        if int(params.get("m", m)) != m:
            errs.append(f"{x.shape[0]} rows need m = {m} sample qubits")
        return errs

    def expand(self, ctx: ExpandContext) -> Fragment:
        p = ctx.params
        t = int(p.get("t", 4))
        f, n, m = qpca_fragment(p["data"], bool(p.get("center", True)), t, int(p.get("steps", 6)))
        f.measure(list(range(n + m, n + m + t)), "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        t = int(ctx.params.get("t", 4))
        shots = sum(c.values()) or 1
        scale = 1 / (2**t - 1)  # clock value k -> eigenvalue k / (2^t - 1)
        hist = sorted(((int(b, 2) * scale, k / shots) for b, k in c.items()), key=lambda e: -e[1])
        return {
            "counts": c,
            "spectrum": {
                "eigenvalues": [{"eigenvalue": e, "weight": w} for e, w in hist[:8]],
                "resolution": scale,
                "note": "eigenvalues of the trace-one covariance; the weight of each is the variance fraction it explains",
            },
        }


# -- QROM (row 28) -----------------------------------------------------------------------------------------


def qrom_fragment(n: int, w: int, data: list[int]) -> Fragment:
    """|l>|0> -> |l>|d_l>: for each address, flip the output bits that are 1 in d_l, controlled on the address
    (address qubits 0..n-1, output n..n+w-1). Each entry costs one n-controlled X per set bit; this is the plain
    lookup, not the linear-T unary iteration of Babbush et al. (2018)."""
    f = Fragment(n + w)
    addr = list(range(n))
    for l_, d in enumerate(data):
        if not d:
            continue
        zeros = [q for q in addr if not (l_ >> q) & 1]
        for q in zeros:
            f.g("x", q)
        for b in range(w):
            if (int(d) >> b) & 1:
                f.g("mcx", *addr, n + b) if n > 1 else f.g("cx", addr[0], n + b)
        for q in zeros:
            f.g("x", q)
    return f


class QROM(NodeImpl):
    """Quantum read-only memory: loads a classical table entry d_l into a register, for every address l in superposition."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n, w = int(params.get("n", 2)), int(params.get("w", 3))
        data = params.get("data") or []
        if len(data) > 2**n:
            return [f"{len(data)} entries need at least {math.ceil(math.log2(len(data)))} address qubits"]
        bad = [d for d in data if not 0 <= int(d) < 2**w]
        return [f"entries must fit in w = {w} bits (0..{2**w - 1}); out of range: {bad[:4]}"] if bad else []

    def expand(self, ctx: ExpandContext) -> Fragment:
        p = ctx.params
        return qrom_fragment(int(p["n"]), int(p["w"]), [int(d) for d in p.get("data") or []])


# -- shared pieces of the hybrid (variational) components ---------------------------------------------------


def zero_projector_labels(n: int) -> list[str]:
    """|0...0><0...0| = 2^-n sum over all Z strings: its expectation is the probability of all zeros."""
    return ["".join(t) for t in itertools.product("IZ", repeat=n)]


def probability_all_zero(ctx: HybridContext, frag: Fragment, bindings: dict[str, list[float]], n: int) -> float:
    return float(np.mean(ctx.evaluate(frag, bindings, zero_projector_labels(n))))


def energy_of(ctx: HybridContext, frag: Fragment, bindings: dict[str, list[float]], terms: list[tuple[float, str]]) -> float:
    values = ctx.evaluate(frag, bindings, [p for _, p in terms])
    return float(sum(c * v for (c, _), v in zip(terms, values, strict=True)))


def sym_ref(name: str, i: int, mul: float = 1.0) -> dict[str, Any]:
    return {"sym": name, "i": i, "mul": mul, "add": 0.0}


def hea_gates(n: int, reps: int) -> list[tuple[str, tuple[int, ...], int | None]]:
    """A hardware-efficient ansatz: RY then RZ on every qubit, a CX chain, repeated; (gate, qubits, parameter index)."""
    gates: list[tuple[str, tuple[int, ...], int | None]] = []
    k = 0
    for layer in range(reps + 1):
        for q in range(n):
            gates.append(("ry", (q,), k))
            gates.append(("rz", (q,), k + 1))
            k += 2
        if layer < reps:
            gates.extend(("cx", (q, q + 1), None) for q in range(n - 1))
    return gates


def emit_gates(f: Fragment, gates: list[tuple[str, tuple[int, ...], int | None]], symbol: str, inverse: bool = False, insert_after: int | None = None, ancilla: int | None = None) -> None:
    """Append the ansatz (or its inverse). With ``insert_after`` = i, a Pauli Y or Z (the generator of parameter i)
    controlled by ``ancilla`` follows that gate: the Hadamard test of the derivative."""
    seq = list(reversed(gates)) if inverse else gates
    for name, qs, k in seq:
        if k is None:
            f.g(name, *qs)
            continue
        f.g(name, *qs, params=[sym_ref(symbol, k, -1.0 if inverse else 1.0)])
        if insert_after is not None and k == insert_after and ancilla is not None:
            f.g("c" + name[1], ancilla, qs[0])
    f.symbols[symbol] = max(f.symbols.get(symbol, 0), 1 + max(k for *_, k in gates if k is not None))


# -- variational time evolution (row 22) ----------------------------------------------------------------------


class VariationalTimeEvolution(NodeImpl):
    """Imaginary- or real-time evolution of a parameterised state: McLachlan's principle (VarQITE, VarQRTE) or
    projected variational dynamics (p-VQD)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        errs = terms_problems(params.get("hamiltonian"), int(params.get("n", 2)))
        if params.get("method", "varqite") not in ("varqite", "varqrte", "pvqd"):
            errs.append("method must be varqite, varqrte or pvqd")
        return errs

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        p = ctx.params
        n, method = int(p["n"]), str(p.get("method", "varqite"))
        terms = parse_terms(p["hamiltonian"], n)
        gates = hea_gates(n, int(p.get("reps", 1)))
        k = 1 + max(i for *_, i in gates if i is not None)
        theta = np.asarray(p.get("initial_params") or np.zeros(k), dtype=float)
        if len(theta) != k:
            raise ValueError(f"initial_params has {len(theta)} values; the ansatz has {k}")
        total, steps = float(p.get("time", 1.0)), int(p.get("steps", 20))
        dt = total / steps
        state = Fragment(n)
        emit_gates(state, gates, "theta")
        trajectory = [{"time": 0.0, "params": [float(v) for v in theta], "energy": energy_of(ctx, state, {"theta": list(theta)}, terms)}]
        if method == "pvqd":
            step = self._pvqd_stepper(ctx, n, gates, terms, dt, int(p.get("trotter_steps", 2)))
            previous = np.zeros(k)
            for s in range(steps):
                new = step(theta, theta + previous)
                previous, theta = new - theta, new
                trajectory.append({"time": (s + 1) * dt, "params": [float(v) for v in theta], "energy": energy_of(ctx, state, {"theta": list(theta)}, terms)})
        else:
            rhs = self._mclachlan(ctx, n, gates, terms, state, imaginary=(method == "varqite"), rcond=float(p.get("rcond", 1e-6)))
            for s in range(steps):  # Heun's method (second order) on d theta / dt = g^+ V
                k1 = rhs(theta)
                k2 = rhs(theta + dt * k1)
                theta = theta + dt * (k1 + k2) / 2
                trajectory.append({"time": (s + 1) * dt, "params": [float(v) for v in theta], "energy": energy_of(ctx, state, {"theta": list(theta)}, terms)})
            ctx.log(f"{method}: {steps} steps of {dt:g}")
        return {
            "params": {"values": [float(v) for v in theta]},
            "trajectory": {"method": method, "dt": dt, "points": trajectory, "ansatz": {"kind": "ry-rz-cx", "reps": int(p.get("reps", 1)), "parameters": k}},
        }

    @staticmethod
    def _mclachlan(ctx: HybridContext, n: int, gates: Any, terms: list[tuple[float, str]], state: Fragment, imaginary: bool, rcond: float) -> Any:
        k = 1 + max(i for *_, i in gates if i is not None)
        fid = Fragment(n)  # U(phi)^dagger U(theta): P(all zeros) = |<psi(phi)|psi(theta)>|^2
        emit_gates(fid, gates, "theta")
        emit_gates(fid, gates, "phi", inverse=True)
        hadamard: list[Fragment] = []
        if not imaginary:
            for i in range(k):
                h = Fragment(n + 1)
                h.g("h", n)
                emit_gates(h, gates, "theta", insert_after=i, ancilla=n)
                hadamard.append(h)
        labels = [p for _, p in terms]
        half = math.pi / 2

        def fidelity(theta: np.ndarray, shift: np.ndarray) -> float:
            return probability_all_zero(ctx, fid, {"theta": list(theta + shift), "phi": list(theta)}, n)

        def metric(theta: np.ndarray) -> np.ndarray:
            g = np.zeros((k, k))
            e = np.eye(k)
            for i in range(k):
                g[i, i] = (1 - fidelity(theta, math.pi * e[i])) / 4
                for j in range(i + 1, k):
                    d2 = (fidelity(theta, half * (e[i] + e[j])) - fidelity(theta, half * (e[i] - e[j])) - fidelity(theta, half * (e[j] - e[i])) + fidelity(theta, -half * (e[i] + e[j]))) / 4
                    g[i, j] = g[j, i] = -d2 / 2
            return g

        def rhs(theta: np.ndarray) -> np.ndarray:
            g = metric(theta)
            v = np.zeros(k)
            if imaginary:  # V_i = -Re <d_i psi|H|psi> = -dE/dtheta_i / 2
                for i in range(k):
                    sh = np.zeros(k)
                    sh[i] = half
                    v[i] = -(energy_of(ctx, state, {"theta": list(theta + sh)}, terms) - energy_of(ctx, state, {"theta": list(theta - sh)}, terms)) / 4
            else:  # V_i = Im <d_i psi|(H - E)|psi> = (<X_a H> - E <X_a>) / 2, from one Hadamard test
                e_now = energy_of(ctx, state, {"theta": list(theta)}, terms)
                for i in range(k):
                    vals = ctx.evaluate(hadamard[i], {"theta": list(theta)}, ["X" + lab for lab in labels] + ["X" + "I" * n])
                    v[i] = (sum(c * x for (c, _), x in zip(terms, vals[:-1], strict=True)) - e_now * vals[-1]) / 2
            return np.linalg.pinv(g, rcond=rcond, hermitian=True) @ v

        return rhs

    @staticmethod
    def _pvqd_stepper(ctx: HybridContext, n: int, gates: Any, terms: list[tuple[float, str]], dt: float, trotter_steps: int) -> Any:
        """One p-VQD step: maximise |<psi(phi)| exp(-i H dt) |psi(theta)>|^2 over phi (Barison, Vicentini, Carleo 2021)."""
        from scipy.optimize import minimize

        f = Fragment(n)
        emit_gates(f, gates, "theta")
        f.subs["step"] = evolution(n, terms, dt, trotter_steps, 2)
        f.call("step", list(range(n)))
        emit_gates(f, gates, "phi", inverse=True)
        k = 1 + max(i for *_, i in gates if i is not None)

        def step(theta: np.ndarray, guess: np.ndarray) -> np.ndarray:
            def infidelity(phi: np.ndarray) -> float:
                return 1 - probability_all_zero(ctx, f, {"theta": list(theta), "phi": list(phi)}, n)

            def grad(phi: np.ndarray) -> np.ndarray:  # parameter shift: the overlap is a degree-1 trig polynomial in each phi_i
                out = np.zeros(k)
                for i in range(k):
                    sh = np.zeros(k)
                    sh[i] = math.pi / 2
                    out[i] = (infidelity(phi + sh) - infidelity(phi - sh)) / 2
                return out

            res = minimize(infidelity, guess, jac=grad, method="L-BFGS-B", options={"maxiter": 100, "gtol": 1e-10, "ftol": 1e-14})
            return np.asarray(res.x)

        return step


# -- ADAPT-VQE (row 23) ----------------------------------------------------------------------------------------


def qubit_pool(n: int) -> list[str]:
    """Real generators (an odd number of Y) on one or two adjacent-or-not qubits: Y_i, and Y/X, Y/Z pairs."""
    pool = []
    for i in range(n):
        label = ["I"] * n
        label[n - 1 - i] = "Y"
        pool.append("".join(label))
    for i, j in itertools.combinations(range(n), 2):
        for a, b in (("Y", "X"), ("X", "Y"), ("Y", "Z"), ("Z", "Y")):
            label = ["I"] * n
            label[n - 1 - i], label[n - 1 - j] = a, b
            pool.append("".join(label))
    return pool


def adapt_fragment(n: int, reference: str, operators: list[str]) -> Fragment:
    """|ref> then exp(-i theta_k P_k / 2) for each chosen operator, in order (symbol theta)."""
    f = Fragment(n)
    for q in range(n):
        if reference[n - 1 - q] == "1":
            f.g("x", q)
    for k, p in enumerate(operators):
        pauli_rotation(f, p, sym_ref("theta", k))  # type: ignore[arg-type]
    if operators:
        f.symbols["theta"] = len(operators)
    return f


class AdaptVQE(NodeImpl):
    """ADAPT-VQE: grows the ansatz one pool operator at a time, choosing the largest energy gradient (Grimsley et al. 2019)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 3))
        errs = terms_problems(params.get("hamiltonian"), n)
        ref = str(params.get("reference", "0" * n))
        if len(ref) != n or set(ref) - {"0", "1"}:
            errs.append(f"reference must be an {n}-bit string")
        for p in params.get("pool") or []:
            if len(str(p)) != n or set(str(p)) - set("IXYZ"):
                errs.append(f"pool entry {p!r} must be a Pauli string of length {n}")
        return errs

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        from scipy.optimize import minimize

        p = ctx.params
        n = int(p["n"])
        terms = parse_terms(p["hamiltonian"], n)
        reference = str(p.get("reference", "0" * n))
        pool = [str(x) for x in p.get("pool") or qubit_pool(n)]
        tol, max_ops = float(p.get("gradient_tolerance", 1e-3)), int(p.get("max_operators", 12))
        chosen: list[str] = []
        theta = np.zeros(0)
        history = []
        energy = energy_of(ctx, adapt_fragment(n, reference, []), {}, terms)
        stopped = "max_operators"
        while len(chosen) < max_ops:
            trial = {op: adapt_fragment(n, reference, [*chosen, op]) for op in pool}
            grads = {}
            for op, frag in trial.items():  # dE/dtheta_new at 0, by the parameter shift
                plus = energy_of(ctx, frag, {"theta": [*theta, math.pi / 2]}, terms)
                minus = energy_of(ctx, frag, {"theta": [*theta, -math.pi / 2]}, terms)
                grads[op] = (plus - minus) / 2
            best = max(pool, key=lambda o: abs(grads[o]))
            if abs(grads[best]) < tol:
                stopped = "gradient_below_tolerance"
                break
            chosen.append(best)
            frag = trial[best]
            k = len(chosen)

            def e(x: np.ndarray, frag: Fragment = frag) -> float:
                return energy_of(ctx, frag, {"theta": list(x)}, terms)

            def de(x: np.ndarray, frag: Fragment = frag, k: int = k) -> np.ndarray:
                g = np.zeros(k)
                for i in range(k):
                    sh = np.zeros(k)
                    sh[i] = math.pi / 2
                    g[i] = (e(x + sh) - e(x - sh)) / 2
                return g

            res = minimize(e, np.append(theta, 0.0), jac=de, method="BFGS", options={"gtol": 1e-8, "maxiter": 200})
            theta, energy = np.asarray(res.x), float(res.fun)
            history.append({"operator": best, "gradient": grads[best], "energy": energy, "parameters": k})
            ctx.log(f"ADAPT step {k}: {best} (|gradient| {abs(grads[best]):.3g}), energy {energy:.8f}")
        return {
            "params": {"values": [float(v) for v in theta], "operators": chosen},
            "energy": {"value": energy, "parameters": len(chosen), "history": history, "stopped": stopped, "pool_size": len(pool)},
        }


# -- Dürr–Høyer minimum finding and adiabatic evolution (row 29) --------------------------------------------


def grover_search_fragment(n: int, marked: list[int], iterations: int) -> Fragment:
    from .textbook import grover_iterate, marked_oracle

    f = Fragment(n)
    for q in range(n):
        f.g("h", q)
    if iterations:
        f.subs["G"] = grover_iterate(n, marked_oracle(n, [format(x, f"0{n}b") for x in marked]))
        for _ in range(iterations):
            f.call("G", list(range(n)))
    f.measure(list(range(n)), "c")
    return f


class DurrHoyerMinimum(NodeImpl):
    """The index of the smallest entry of a table, by repeated Grover searches below a falling threshold
    (Dürr & Høyer 1996, with the exponential search of Boyer, Brassard, Høyer and Tapp)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 3))
        values = params.get("values") or []
        return [] if len(values) == 2**n else [f"values must list {2**n} numbers (one per index)"]

    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        p = ctx.params
        n = int(p["n"])
        values = [float(v) for v in p["values"]]
        size = 2**n
        budget = int(p.get("max_queries") or math.ceil(22.5 * math.sqrt(size) + 1.4 * math.log2(size) ** 2))
        rng = np.random.default_rng(int(p.get("seed", ctx.seed if ctx.seed is not None else 0)))
        y = int(rng.integers(size))
        m, growth = 1.0, 6 / 5
        queries = 0
        history = [{"queries": 0, "index": y, "value": values[y]}]
        cache: dict[tuple[tuple[int, ...], int], dict[str, int]] = {}
        shots = int(p.get("shots_per_circuit", 256))
        while queries < budget:
            marked = [x for x in range(size) if values[x] < values[y]]
            j = int(rng.integers(0, max(1, int(m))))
            key = (tuple(marked), j)
            if key not in cache:  # one batch of shots per distinct circuit; each round draws one of them
                cache[key] = ctx.sample(grover_search_fragment(n, marked, j), {}, shots)
            outcomes, weights = zip(*sorted(cache[key].items()), strict=True)
            x = int(outcomes[int(rng.choice(len(outcomes), p=np.asarray(weights) / sum(weights)))], 2)
            queries += j + 1  # j oracle calls in the circuit, one to read f(x)
            if values[x] < values[y]:
                y, m = x, 1.0
                history.append({"queries": queries, "index": y, "value": values[y]})
            else:
                m = min(growth * m, math.sqrt(size))
        return {
            "minimum": {"index": y, "bitstring": format(y, f"0{n}b"), "value": values[y], "queries": queries, "budget": budget, "history": history},
        }


def adiabatic_fragment(n: int, h: list[float], couplings: list[list[float]], total: float, steps: int) -> Fragment:
    """|+...+> (ground state of -sum X) evolved under H(s) = -(1 - s) sum X_i + s H_P, s linear in time, by one
    second-order product-formula step per slice at the slice midpoint (H_P = sum h_i Z_i + sum J_ij Z_i Z_j)."""
    f = Fragment(n)
    for q in range(n):
        f.g("h", q)

    def z(*qs: int) -> str:
        label = ["I"] * n
        for q in qs:
            label[n - 1 - q] = "Z"
        return "".join(label)

    def x(q: int) -> str:
        label = ["I"] * n
        label[n - 1 - q] = "X"
        return "".join(label)

    dt = total / steps
    for k in range(steps):
        s = (k + 0.5) / steps
        terms = [(-(1 - s), x(q)) for q in range(n)] + [(s * h[q], z(q)) for q in range(n) if h[q]] + [(s * float(j), z(int(a), int(b))) for a, b, j in couplings]
        f.subs[f"s{k}"] = trotter(n, terms, dt, 1, 2)
        f.call(f"s{k}", list(range(n)))
    return f


class AdiabaticEvolution(NodeImpl):
    """Simulated adiabatic optimisation of an Ising problem (Farhi, Goldstone, Gutmann, Sipser 2000): measures how often
    the evolution ends in a ground state."""

    validate_params = PartitionFunction.validate_params

    def expand(self, ctx: ExpandContext) -> Fragment:
        p = ctx.params
        n = int(p["n"])
        f = adiabatic_fragment(n, [float(v) for v in p["h"]], p.get("couplings") or [], float(p.get("time", 5.0)), int(p.get("steps", 20)))
        f.measure(list(range(n)), "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        p = ctx.params
        n = int(p["n"])
        e = ising_energies(n, [float(v) for v in p["h"]], p.get("couplings") or [])
        ground = {format(i, f"0{n}b") for i in np.flatnonzero(np.isclose(e, e.min()))}
        shots = sum(c.values()) or 1
        best = min(c, key=lambda b: (e[int(b, 2)], -c[b])) if c else None
        return {
            "counts": c,
            "solution": {
                "success_probability": sum(k for b, k in c.items() if b in ground) / shots,
                "ground_states": sorted(ground),
                "ground_energy": float(e.min()),
                "best": best,
                "best_energy": float(e[int(best, 2)]) if best else None,
                "time": float(p.get("time", 5.0)),
            },
        }
