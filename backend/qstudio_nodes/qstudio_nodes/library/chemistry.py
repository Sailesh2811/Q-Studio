"""Phase 2.2 Part C, Tier 1: chemistry ansätze (UCCSD, all singles and doubles, excitation-preserving).

Each is a unitary subroutine on n spin orbitals (one qubit each, Jordan–Wigner order) whose trainable angles are the
symbol ``theta``; UCCSD and all-singles-doubles start from the Hartree–Fock state (the first ``electrons`` orbitals
occupied). Plug one into VQE's or VQD's ansatz slot. Gate sequences follow the excitation operators' standard
decompositions, so the states equal PennyLane 0.45.1's templates exactly (checked; PennyLane wire w = qubit w).
Hamiltonians are not shipped: build them where they are used (for instance with ``pennylane.qchem``).
"""

from __future__ import annotations

from typing import Any

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment, sym


def excitations(electrons: int, orbitals: int) -> tuple[list[list[int]], list[list[int]]]:
    """Spin-conserving single and double excitations from the Hartree–Fock state (even orbitals spin up, odd down),
    in PennyLane's ``qchem.excitations`` order."""
    sz = [0.5 if i % 2 == 0 else -0.5 for i in range(orbitals)]
    singles = [[r, p] for r in range(electrons) for p in range(electrons, orbitals) if sz[p] - sz[r] == 0]
    doubles = [
        [s, r, q, p]
        for s in range(electrons - 1)
        for r in range(s + 1, electrons)
        for q in range(electrons, orbitals - 1)
        for p in range(q + 1, orbitals)
        if sz[p] + sz[q] - sz[r] - sz[s] == 0
    ]
    return singles, doubles


def _pauli_exp(f: Fragment, ladder: list[int], basis: dict[int, str], angle: dict[str, Any]) -> None:
    """exp(-i angle/2 P), P = X or Y on the ``basis`` qubits and Z on the rest of the ladder: basis changes (H for X,
    RX(-pi/2) for Y), a CNOT ladder, RZ(angle) on the last qubit, and the reverse."""
    for q, p in basis.items():
        f.g("h", q) if p == "X" else f.g("rx", q, params=[-1.5707963267948966])
    for a, b in zip(ladder, ladder[1:], strict=False):
        f.g("cx", a, b)
    f.g("rz", ladder[-1], params=[angle])
    for a, b in reversed(list(zip(ladder, ladder[1:], strict=False))):
        f.g("cx", a, b)
    for q, p in basis.items():
        f.g("h", q) if p == "X" else f.g("rx", q, params=[1.5707963267948966])


#: The eight Pauli words of a fermionic double excitation on (s, r, q, p), with the sign of their angle.
_DOUBLE_WORDS = [("XXYX", 1), ("YXYY", 1), ("XYYY", 1), ("XXXY", 1), ("YXXX", -1), ("XYXX", -1), ("YYYX", -1), ("YYXY", -1)]


def fermionic_single(f: Fragment, r: int, p: int, k: int) -> None:
    """exp(theta_k (a_p^dagger a_r - h.c.)) under Jordan–Wigner: two commuting Pauli exponentials (Y..X and X..Y)."""
    ladder = list(range(r, p + 1))
    _pauli_exp(f, ladder, {r: "Y", p: "X"}, sym("theta", k, mul=0.5))
    _pauli_exp(f, ladder, {r: "X", p: "Y"}, sym("theta", k, mul=-0.5))


def fermionic_double(f: Fragment, s: int, r: int, q: int, p: int, k: int) -> None:
    """exp(theta_k (a_p^dagger a_q^dagger a_r a_s - h.c.)) under Jordan–Wigner: eight commuting Pauli exponentials."""
    ladder = list(range(s, r + 1)) + list(range(q, p + 1))
    for word, sign in _DOUBLE_WORDS:
        _pauli_exp(f, ladder, dict(zip((s, r, q, p), word, strict=True)), sym("theta", k, mul=sign / 8))


def givens_single(f: Fragment, a: int, b: int, k: int) -> None:
    """SingleExcitation(theta_k): a rotation by theta/2 between |01> and |10> of (a, b)."""
    f.g("h", a).g("cx", a, b)
    f.g("ry", a, params=[sym("theta", k, mul=-0.5)]).g("ry", b, params=[sym("theta", k, mul=-0.5)])
    f.g("cx", a, b).g("h", a)


def givens_double(f: Fragment, w: list[int], k: int) -> None:
    """DoubleExcitation(theta_k): a rotation by theta/2 between |0011> and |1100> of the four qubits w."""
    a, b, c, d = w
    plus, minus = sym("theta", k, mul=1 / 8), sym("theta", k, mul=-1 / 8)
    f.g("cx", c, d).g("cx", a, c).g("h", d).g("h", a).g("cx", c, d).g("cx", a, b)
    f.g("ry", b, params=[plus]).g("ry", a, params=[minus]).g("cx", a, d).g("h", d).g("cx", d, b)
    f.g("ry", b, params=[plus]).g("ry", a, params=[minus]).g("cx", c, b).g("cx", c, a)
    f.g("ry", b, params=[minus]).g("ry", a, params=[plus]).g("cx", d, b).g("h", d).g("cx", a, d)
    f.g("ry", b, params=[minus]).g("ry", a, params=[plus]).g("cx", a, b).g("cx", c, a)
    f.g("h", a).g("h", d).g("cx", a, c).g("cx", c, d)


def uccsd(n: int, electrons: int, repeats: int = 1) -> Fragment:
    """Hartree–Fock, then (per repeat) every double and then every single fermionic excitation; thetas are the
    singles first, then the doubles, per repeat."""
    singles, doubles = excitations(electrons, n)
    f = Fragment(n)
    for q in range(electrons):
        f.g("x", q)
    per = len(singles) + len(doubles)
    for rep in range(repeats):
        base = rep * per
        for i, (s, r, q, p) in enumerate(doubles):
            fermionic_double(f, s, r, q, p, base + len(singles) + i)
        for j, (r, p) in enumerate(singles):
            fermionic_single(f, r, p, base + j)
    f.symbols["theta"] = per * repeats
    return f


def all_singles_doubles(n: int, electrons: int) -> Fragment:
    """Hartree–Fock, then a Givens double excitation per double and a Givens single excitation per single."""
    singles, doubles = excitations(electrons, n)
    f = Fragment(n)
    for q in range(electrons):
        f.g("x", q)
    for i, w in enumerate(doubles):
        givens_double(f, w, len(singles) + i)
    for j, (a, b) in enumerate(singles):
        givens_single(f, a, b, j)
    f.symbols["theta"] = len(singles) + len(doubles)
    return f


def excitation_preserving(n: int, reps: int, electrons: int = 0) -> Fragment:
    """Particle-conserving layers (as Qiskit's ``excitation_preserving``, iswap mode, full entanglement): RZ on every
    qubit, then RXX(t) RYY(t) with one shared angle on every pair, ``reps`` times, and a last RZ layer. It keeps the
    number of 1s, so it is started from ``electrons`` occupied orbitals."""
    from .qml import pairs

    f = Fragment(n)
    for q in range(electrons):
        f.g("x", q)
    k = 0
    for layer in range(reps + 1):
        for q in range(n):
            f.g("rz", q, params=[sym("theta", k)])
            k += 1
        if layer == reps:
            break
        for i, j in pairs(n):
            t = sym("theta", k)
            f.g("h", i).g("h", j).g("rzz", i, j, params=[t]).g("h", i).g("h", j)  # RXX(t)
            f.g("rx", i, params=[1.5707963267948966]).g("rx", j, params=[1.5707963267948966])
            f.g("rzz", i, j, params=[t])  # RYY(t)
            f.g("rx", i, params=[-1.5707963267948966]).g("rx", j, params=[-1.5707963267948966])
            k += 1
    f.symbols["theta"] = k
    return f


class ChemistryAnsatz(NodeImpl):
    KINDS = ("uccsd", "all_singles_doubles", "excitation_preserving")

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n, e = int(params.get("n", 4)), int(params.get("electrons", 2))
        errs = [] if params.get("ansatz", "uccsd") in self.KINDS else [f"ansatz must be one of {list(self.KINDS)}"]
        if not 0 < e < n:
            errs.append(f"electrons must lie in 1..{n - 1} for n = {n} spin orbitals")
        return errs

    def expand(self, ctx: ExpandContext) -> Fragment:
        p = ctx.params
        n = ctx.widths.get("in") or int(p.get("n", 4))
        e = int(p.get("electrons", 2))
        kind = p.get("ansatz", "uccsd")
        if kind == "uccsd":
            return uccsd(n, e, int(p.get("repeats", 1)))
        if kind == "all_singles_doubles":
            return all_singles_doubles(n, e)
        return excitation_preserving(n, int(p.get("reps", 2)), e)
