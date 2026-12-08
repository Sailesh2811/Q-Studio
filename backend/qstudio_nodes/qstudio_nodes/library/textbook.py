"""Phase 2.2 Part C, Tier 1, batch 1: components verified against analytic results (docs/components/).

Each class is a node implementation; its manifest (``manifests/<id>.json``) carries the provenance (citations,
tier, status). The checks that earn a component its "Verified" mark are in tests/acceptance/test_components.py.
Explanations are original; the sources are cited, not copied.

Bit order everywhere is Qiskit's: in a bitstring, character ``i`` is qubit ``n - 1 - i``.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment
from .algorithms import _iqft_operand, phase_estimation_ops, top_outcomes


def _bits(s: str, n: int, name: str) -> list[int]:
    if len(s) != n or set(s) - {"0", "1"}:
        raise ValueError(f"{name} {s!r} must be an {n}-bit string of 0 and 1")
    return [int(s[n - 1 - q]) for q in range(n)]  # qubit q's bit


# -- Simon ------------------------------------------------------------------------------------------------


def simon_oracle(n: int, mask: str) -> Fragment:
    """|x>|0> -> |x>|f(x)> with f(x) = f(x XOR s): copy x, then fold along s (Simon 1997)."""
    s = _bits(mask, n, "mask")
    f = Fragment(2 * n)
    for q in range(n):
        f.g("cx", q, n + q)
    if any(s):
        j = s.index(1)  # a qubit where s has a 1
        for q in range(n):
            if s[q]:
                f.g("cx", j, n + q)
    return f


def gf2_nullspace(rows: list[list[int]], n: int) -> list[list[int]]:
    """A basis of {s : y . s = 0 (mod 2) for every row y}, by Gaussian elimination over GF(2)."""
    m = [r[:] for r in rows]
    pivots: list[int] = []
    r = 0
    for c in range(n):
        piv = next((i for i in range(r, len(m)) if m[i][c]), None)
        if piv is None:
            continue
        m[r], m[piv] = m[piv], m[r]
        for i in range(len(m)):
            if i != r and m[i][c]:
                m[i] = [a ^ b for a, b in zip(m[i], m[r], strict=True)]
        pivots.append(c)
        r += 1
    free = [c for c in range(n) if c not in pivots]
    basis = []
    for fc in free:
        v = [0] * n
        v[fc] = 1
        for i, pc in enumerate(pivots):
            v[pc] = m[i][fc]
        basis.append(v)
    return basis


class Simon(NodeImpl):
    """Simon's problem: find the hidden XOR-mask s of a 2-to-1 function with O(n) quantum queries."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 3))
        mask = str(params.get("mask", "1" * n))
        if len(mask) != n or set(mask) - {"0", "1"}:
            return [f"mask must be an {n}-bit string"]
        if "1" not in mask:
            return ["mask must be non-zero (s = 0 makes f one-to-one, not Simon's problem)"]
        return []

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params.get("n", 3))
        f = Fragment(2 * n)
        f.subs["oracle"] = ctx.operands.get("oracle") or simon_oracle(n, str(ctx.params.get("mask", "1" * n)))
        x = list(range(n))
        for q in x:
            f.g("h", q)
        f.call("oracle", list(range(2 * n)))
        for q in x:
            f.g("h", q)
        f.measure(x, "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        n = int(ctx.params.get("n", 3))
        rows = [[int(b[n - 1 - q]) for q in range(n)] for b in c if "1" in b]
        basis = gf2_nullspace(rows, n)
        found = None
        if len(basis) == 1:
            found = "".join(str(basis[0][n - 1 - i]) for i in range(n))
        return {
            "counts": c,
            "mask": {
                "mask": found,
                "equations": len({tuple(r) for r in rows}),
                "solved": found is not None,
                "message": None if found else f"{len(basis)} candidate masks remain: run more shots (each shot is one equation y . s = 0)",
            },
        }


# -- quantum counting -------------------------------------------------------------------------------------


def marked_oracle(n: int, marked: list[str]) -> Fragment:
    """Phase -1 on each marked basis state."""
    f = Fragment(n)
    for m in marked:
        bits = _bits(m, n, "marked state")
        zeros = [q for q in range(n) if not bits[q]]
        for q in zeros:
            f.g("x", q)
        f.g("mcz", *range(n)) if n > 1 else f.g("z", 0)
        for q in zeros:
            f.g("x", q)
    return f


def grover_iterate(n: int, oracle: Fragment) -> Fragment:
    """G = D O with D = 2|s><s| - I exactly (the global sign matters once G is controlled)."""
    g = Fragment(n)
    g.subs["oracle"] = oracle
    qs = list(range(n))
    g.call("oracle", qs)
    for q in qs:
        g.g("h", q)
        g.g("x", q)
    g.g("mcz", *qs) if n > 1 else g.g("z", 0)
    for q in qs:
        g.g("x", q)
        g.g("h", q)
    g.g("x", 0).g("z", 0).g("x", 0).g("z", 0)  # -I: H X MCZ X H is -D
    return g


class QuantumCounting(NodeImpl):
    """Counts the marked items M among N = 2^n by phase estimation of the Grover iterate (Brassard, Høyer, Tapp)."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 3))
        marked = params.get("marked") or []
        errs = [f"marked state {m!r} must be an {n}-bit string" for m in marked if len(str(m)) != n or set(str(m)) - {"0", "1"}]
        if len({str(m) for m in marked}) != len(marked):
            errs.append("marked states must be distinct")
        return errs

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params.get("n", 3))
        t = int(ctx.params.get("t", 5))
        oracle = ctx.operands.get("oracle") or marked_oracle(n, [str(m) for m in ctx.params.get("marked") or []])
        f = Fragment(n + t)
        work, counting = list(range(n)), list(range(n, n + t))
        f.subs["G"] = grover_iterate(n, oracle)
        f.subs["iqft"] = _iqft_operand(ctx, t)
        for q in work:
            f.g("h", q)
        phase_estimation_ops(f, counting, work, "G", "iqft")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        n, t = int(ctx.params.get("n", 3)), int(ctx.params.get("t", 5))
        big_n = 2**n
        top = top_outcomes(c, 4)
        best = top[0][0] if top else "0" * t
        estimate = big_n * math.sin(math.pi * int(best, 2) / 2**t) ** 2
        return {
            "counts": c,
            "count": {
                "estimate": estimate,
                "rounded": round(estimate),
                "N": big_n,
                "outcome": best,
                "top": [{"outcome": b, "estimate": big_n * math.sin(math.pi * int(b, 2) / 2**t) ** 2, "shots": k} for b, k in top],
            },
        }


# -- protocols (dynamic circuits) -------------------------------------------------------------------------


def _state_ops(f: Fragment, q: int, theta: float, phi: float, inverse: bool = False) -> None:
    """|psi> = Ry(theta) then Rz(phi) on |0> (inverse: undo it)."""
    if inverse:
        f.g("rz", q, params=[-phi]).g("ry", q, params=[-theta])
    else:
        f.g("ry", q, params=[theta]).g("rz", q, params=[phi])


class Teleportation(NodeImpl):
    """Moves an arbitrary one-qubit state with one Bell pair, two measured bits and real feed-forward corrections.

    Self-checking: after the transfer, the receiver undoes the preparation and measures; "0" in every shot means
    fidelity 1."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        theta, phi = float(ctx.params.get("theta", 1.1)), float(ctx.params.get("phi", 0.7))
        f = Fragment(3)
        _state_ops(f, 0, theta, phi)
        f.g("h", 1).g("cx", 1, 2)  # Bell pair between sender (1) and receiver (2)
        f.g("cx", 0, 1).g("h", 0)  # Bell-basis measurement of (0, 1)
        f.measure([0], "m0").measure([1], "m1")
        f.ops.append({"op": "if", "c": "m1", "value": 1, "body": [{"op": "x", "q": [2]}]})
        f.ops.append({"op": "if", "c": "m0", "value": 1, "body": [{"op": "z", "q": [2]}]})
        _state_ops(f, 2, theta, phi, inverse=True)
        f.measure([2], "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        shots = sum(c.values()) or 1
        return {"counts": c, "fidelity": {"fidelity": c.get("0", 0) / shots, "shots": shots, "method": "receiver undoes the preparation; P(0) is the fidelity"}}


class SuperdenseCoding(NodeImpl):
    """Two classical bits sent with one qubit and a shared Bell pair."""

    ENCODE = {"00": [], "01": ["x"], "10": ["z"], "11": ["x", "z"]}

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return [] if str(params.get("message", "10")) in self.ENCODE else ["message must be two bits: 00, 01, 10 or 11"]

    def expand(self, ctx: ExpandContext) -> Fragment:
        msg = str(ctx.params.get("message", "10"))
        f = Fragment(2)
        f.g("h", 0).g("cx", 0, 1)
        for gate in self.ENCODE[msg]:
            f.g(gate, 0)  # the sender touches only her qubit
        f.g("cx", 0, 1).g("h", 0)
        f.measure([0, 1], "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        best = max(c, key=lambda k: c[k]) if c else None
        decoded = None if best is None else best[1] + best[0]  # register order (q1 q0) -> message order (q0 q1)
        return {"counts": c, "decoded": {"message": decoded, "sent": str(ctx.params.get("message", "10")), "correct": decoded == str(ctx.params.get("message", "10"))}}


class EntanglementSwapping(NodeImpl):
    """Entangles qubits 0 and 3, which never interact, by a Bell measurement on 1 and 2 and feed-forward.

    Self-checking: the pair (0, 3) is mapped back from |Phi+> to |00>; "00" in every shot means a perfect swap."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        f = Fragment(4)
        f.g("h", 0).g("cx", 0, 1).g("h", 2).g("cx", 2, 3)
        f.g("cx", 1, 2).g("h", 1)
        f.measure([1], "m1").measure([2], "m2")
        f.ops.append({"op": "if", "c": "m2", "value": 1, "body": [{"op": "x", "q": [3]}]})
        f.ops.append({"op": "if", "c": "m1", "value": 1, "body": [{"op": "z", "q": [3]}]})
        f.g("cx", 0, 3).g("h", 0)
        f.measure([0, 3], "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        shots = sum(c.values()) or 1
        return {"counts": c, "fidelity": {"fidelity": c.get("00", 0) / shots, "shots": shots, "method": "the swapped pair is rotated back to |00>; P(00) is the Bell fidelity"}}


class SwapTest(NodeImpl):
    """Estimates |<a|b>|^2 of two product states from one ancilla: P(0) = (1 + |<a|b>|^2) / 2."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        a, b = params.get("a") or [[0.4, 0.0]], params.get("b") or [[1.3, 0.5]]
        return [] if len(a) == len(b) and all(len(x) == 2 for x in a + b) else ["a and b must list the same number of [theta, phi] pairs"]

    def expand(self, ctx: ExpandContext) -> Fragment:
        a, b = ctx.params.get("a") or [[0.4, 0.0]], ctx.params.get("b") or [[1.3, 0.5]]
        k = len(a)
        f = Fragment(1 + 2 * k)
        for i, (th, ph) in enumerate(a):
            _state_ops(f, 1 + i, float(th), float(ph))
        for i, (th, ph) in enumerate(b):
            _state_ops(f, 1 + k + i, float(th), float(ph))
        f.g("h", 0)
        for i in range(k):
            f.g("cswap", 0, 1 + i, 1 + k + i)
        f.g("h", 0)
        f.measure([0], "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        shots = sum(c.values()) or 1
        p0 = c.get("0", 0) / shots
        return {"counts": c, "overlap": {"overlap": max(0.0, 2 * p0 - 1), "p0": p0, "shots": shots, "stderr": math.sqrt(max(p0 * (1 - p0), 1e-12) / shots) * 2}}


# -- states and arithmetic (unitary subroutines) ----------------------------------------------------------


class GHZ(NodeImpl):
    """(|0...0> + |1...1>)/sqrt(2) from |0...0>: H, then a CNOT chain."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths.get("in") or int(ctx.params["n"])
        f = Fragment(n).g("h", 0)
        for q in range(n - 1):
            f.g("cx", q, q + 1)
        return f


class GraphState(NodeImpl):
    """|G> = prod_{(i,j) in E} CZ_ij H^n |0...0>: one stabilizer state per graph."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 4))
        edges = params.get("edges") or []
        bad = [e for e in edges if len(e) != 2 or e[0] == e[1] or not all(0 <= int(v) < n for v in e)]
        return [f"edges must be pairs of distinct qubits 0..{n - 1} (bad: {bad})"] if bad else []

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths.get("in") or int(ctx.params["n"])
        f = Fragment(n)
        for q in range(n):
            f.g("h", q)
        for i, j in ctx.params.get("edges") or [[q, q + 1] for q in range(n - 1)]:
            f.g("cz", int(i), int(j))
        return f


def draper_adder(n: int) -> Fragment:
    """|a>|b> -> |a>|a + b mod 2^n> (Draper 2000).

    The QFT maps |b> to sum_y exp(2 pi i b y / 2^n)|y>. Adding a is the diagonal phase exp(2 pi i a y / 2^n),
    which factors over the bits a_i and y_j as exp(2 pi i a_i y_j 2^(i + j - n)): a controlled phase for each
    pair with i + j < n (the others are whole turns). Then the inverse QFT."""
    from .fourier import qft

    f = Fragment(2 * n)
    a, b = list(range(n)), list(range(n, 2 * n))
    f.subs["qft"] = qft(n, inverse=False, swaps=True)
    f.call("qft", b)
    for j in range(n):
        for i in range(n - j):
            f.g("cp", a[i], b[j], params=[2 * math.pi * 2 ** (i + j) / 2**n])
    f.call("qft", b, inv=True)
    return f


class DraperAdder(NodeImpl):
    """In-place modular addition in the Fourier basis: b <- a + b mod 2^n, a unchanged. Uses no ancilla."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        return draper_adder(int(ctx.params["n"]))


# -- Hamiltonian simulation -------------------------------------------------------------------------------


def pauli_rotation(f: Fragment, pauli: str, angle: float) -> None:
    """exp(-i angle/2 P) for a Pauli string (Qiskit order: character i is qubit n-1-i)."""
    n = len(pauli)
    qs = [q for q in range(n) if pauli[n - 1 - q] != "I"]
    if not qs:
        return  # identity: a global phase
    for q in qs:
        p = pauli[n - 1 - q]
        if p == "X":
            f.g("h", q)
        elif p == "Y":
            f.g("sdg", q).g("h", q)
    for a, b in zip(qs, qs[1:], strict=False):
        f.g("cx", a, b)
    f.g("rz", qs[-1], params=[angle])
    for a, b in reversed(list(zip(qs, qs[1:], strict=False))):
        f.g("cx", a, b)
    for q in qs:
        p = pauli[n - 1 - q]
        if p == "X":
            f.g("h", q)
        elif p == "Y":
            f.g("h", q).g("s", q)


def trotter(n: int, terms: list[tuple[float, str]], time: float, steps: int, order: int) -> Fragment:
    """Product-formula approximation of exp(-i H time), H = sum c_k P_k (Trotter 1959; Suzuki 1991).

    Order 1: prod_k exp(-i c_k P_k dt). Order 2: the symmetric (Strang) splitting. Order 4: Suzuki's recursion
    S4(dt) = S2(p dt)^2 S2((1 - 4p) dt) S2(p dt)^2 with p = 1 / (4 - 4^(1/3))."""
    f = Fragment(n)
    dt = time / steps

    def s1(h: float) -> None:
        for c, p in terms:
            pauli_rotation(f, p, 2 * c * h)

    def s2(h: float) -> None:
        for c, p in terms:
            pauli_rotation(f, p, c * h)
        for c, p in reversed(terms):
            pauli_rotation(f, p, c * h)

    def s4(h: float) -> None:
        p = 1 / (4 - 4 ** (1 / 3))
        for w in (p, p, 1 - 4 * p, p, p):
            s2(w * h)

    step = {1: s1, 2: s2, 4: s4}[order]
    for _ in range(steps):
        step(dt)
    return f


class TrotterEvolution(NodeImpl):
    """exp(-i H t) approximated by a Trotter–Suzuki product formula of order 1, 2 or 4."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        n = int(params.get("n", 2))
        errs = []
        for term in params.get("hamiltonian") or []:
            if len(term) != 2 or len(str(term[1])) != n or set(str(term[1])) - set("IXYZ"):
                errs.append(f"each Hamiltonian term is [coefficient, Pauli string of length {n}] (got {term!r})")
        if int(params.get("order", 2)) not in (1, 2, 4):
            errs.append("order must be 1, 2 or 4")
        return errs

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths.get("in") or int(ctx.params["n"])
        terms = [(float(c), str(p)) for c, p in ctx.params.get("hamiltonian") or [[1.0, "ZZ"], [0.5, "XI"], [0.5, "IX"]]]
        return trotter(n, terms, float(ctx.params.get("time", 1.0)), int(ctx.params.get("steps", 4)), int(ctx.params.get("order", 2)))


# -- quantum walk -------------------------------------------------------------------------------------------


def walk_step(f: Fragment, pos: list[int], coin: int) -> None:
    """One step of the Hadamard walk on a cycle of 2^m sites: H on the coin, then position +1 if coin is 1, -1 if 0."""
    m = len(pos)
    f.g("h", coin)
    # increment controlled on coin = 1: flip bits from the top, each controlled on the coin and all lower bits
    for k in reversed(range(m)):
        f.g("mcx", coin, *pos[:k], pos[k])
    # decrement controlled on coin = 0: bit k flips when every lower bit is 0; top bit first, so each
    # condition reads the bits before they change
    f.g("x", coin)
    for k in reversed(range(m)):
        for q in pos[:k]:
            f.g("x", q)
        f.g("mcx", coin, *pos[:k], pos[k])
        for q in pos[:k]:
            f.g("x", q)
    f.g("x", coin)


class QuantumWalkCycle(NodeImpl):
    """Discrete-time coined (Hadamard) quantum walk on a cycle of 2^m sites; measures the position."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        m, steps = int(ctx.params.get("m", 3)), int(ctx.params.get("steps", 3))
        f = Fragment(m + 1)
        pos, coin = list(range(m)), m
        if ctx.params.get("symmetric", True):
            f.g("h", coin).g("s", coin)  # (|0> + i|1>)/sqrt(2): the symmetric start
        for _ in range(steps):
            walk_step(f, pos, coin)
        f.measure(pos, "c")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        shots = sum(c.values()) or 1
        m = int(ctx.params.get("m", 3))
        dist = Counter({int(k, 2): v / shots for k, v in c.items()})
        return {"counts": c, "distribution": {"sites": 2**m, "probabilities": [dist.get(i, 0.0) for i in range(2**m)]}}
