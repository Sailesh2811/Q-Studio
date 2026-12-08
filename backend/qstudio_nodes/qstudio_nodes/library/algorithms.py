"""Phase-estimation family and oracle algorithms: Shor (N=15), QPE, amplitude
estimation, Bernstein–Vazirani and Deutsch–Jozsa.

Bit order follows Qiskit: in a measured bitstring the rightmost character is
qubit 0 of the register.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment
from .primitives import qft, zero_controlled_z

SHOR_N = 15
SHOR_BASES = (2, 7, 8, 11, 13)


def amod15(a: int) -> Fragment:
    """Multiplication by ``a`` mod 15 on a 4-qubit work register."""
    f = Fragment(4)
    if a in (2, 13):
        f.g("swap", 2, 3).g("swap", 1, 2).g("swap", 0, 1)
    if a in (7, 8):
        f.g("swap", 0, 1).g("swap", 1, 2).g("swap", 2, 3)
    if a == 11:
        f.g("swap", 1, 3).g("swap", 0, 2)
    if a in (7, 11, 13):
        for q in range(4):
            f.g("x", q)
    return f


def top_outcomes(counts: dict[str, int], k: int = 4) -> list[tuple[str, int]]:
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:k]


def phase_estimation_ops(f: Fragment, counting: list[int], target: list[int], sub: str, iqft: str) -> None:
    """H on counting, controlled sub^(2^j), inverse QFT, measure counting."""
    for q in counting:
        f.g("h", q)
    for j, q in enumerate(counting):
        f.call(sub, [q, *target], ctrl=1, pow=2**j)
    f.call(iqft, counting)
    f.measure(counting, "c")


def _iqft_operand(ctx: ExpandContext, t: int) -> Fragment:
    op = ctx.operands.get("iqft")
    if op is None:
        return qft(t, inverse=True)
    if op.num_qubits != t:
        raise ValueError(f"the iqft slot acts on {op.num_qubits} qubits but the counting register has {t}")
    return op


class Shor(NodeImpl):
    """Order finding for N=15, then classical continued-fraction post-processing."""

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        errs = []
        if int(params.get("N", SHOR_N)) != SHOR_N:
            errs.append(f"only N=15 is supported in this release (got N={params.get('N')})")
        if int(params.get("a", 7)) not in SHOR_BASES:
            errs.append(f"a must be one of {list(SHOR_BASES)} for N=15 (got a={params.get('a')})")
        return errs

    def expand(self, ctx: ExpandContext) -> Fragment:
        t = int(ctx.params.get("t", 8))
        a = int(ctx.params.get("a", 7))
        f = Fragment(t + 4)
        counting, work = list(range(t)), list(range(t, t + 4))
        f.subs["amod15"] = amod15(a)
        f.subs["iqft"] = _iqft_operand(ctx, t)
        f.g("x", work[0])  # work register starts in |1>
        phase_estimation_ops(f, counting, work, "amod15", "iqft")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        t = int(ctx.params.get("t", 8))
        a = int(ctx.params.get("a", 7))
        tried: list[dict[str, Any]] = []
        for bits, _ in top_outcomes(c, 8):
            phase = int(bits, 2) / 2**t
            r = Fraction(phase).limit_denominator(SHOR_N).denominator
            attempt: dict[str, Any] = {"outcome": bits, "phase": phase, "order": r}
            tried.append(attempt)
            if phase == 0 or r % 2 or pow(a, r // 2, SHOR_N) == SHOR_N - 1:
                continue
            guesses = {math.gcd(pow(a, r // 2) - 1, SHOR_N), math.gcd(pow(a, r // 2) + 1, SHOR_N)}
            found = sorted(g for g in guesses if 1 < g < SHOR_N)
            if found:
                p = found[0]
                return {"counts": c, "factors": {"N": SHOR_N, "a": a, "order": r, "factors": sorted([p, SHOR_N // p]), "phase": phase, "outcome": bits}}
        return {"counts": c, "factors": {"N": SHOR_N, "a": a, "factors": [], "message": "no non-trivial factor from the measured phases; re-run", "tried": tried}}


def iterative_phase_estimation_ops(f: Fragment, ancilla: int, target: list[int], sub: str, t: int) -> None:
    """Single-ancilla (iterative) phase estimation with feed-forward (Kitaev; Dobšíček et al. 2007).

    For U|u> = exp(2 pi i phi)|u> with phi = 0.phi_1 phi_2 ... phi_t, round k = t, t-1, ..., 1 applies
    controlled U^(2^(k-1)), which puts the phase 2 pi 0.phi_k phi_(k+1) ... phi_t on the ancilla's |1>. The bits
    measured so far (phi_j, j > k) are subtracted by a phase gate under classical control, leaving 2 pi 0.phi_k,
    and a Hadamard turns that into the bit phi_k. Bit phi_k is stored at position t - k of the register ``c``,
    so the register reads exactly as the textbook circuit's counting register (most significant bit phi_1).
    """
    f.cregs["c"] = t
    for k in range(t, 0, -1):
        f.g("h", ancilla)
        f.call(sub, [ancilla, *target], ctrl=1, pow=2 ** (k - 1))
        for j in range(k + 1, t + 1):
            # phi_j sits at bit t - j; its share of the phase is 2 pi phi_j / 2^(j - k + 1)
            f.ops.append({"op": "if", "c": "c", "bit": t - j, "value": 1, "body": [{"op": "p", "q": [ancilla], "p": [-2 * math.pi / 2 ** (j - k + 1)]}]})
        f.g("h", ancilla)
        f.ops.append({"op": "measure", "q": [ancilla], "c": "c", "b": [t - k]})
        if k > 1:
            f.ops.append({"op": "reset", "q": [ancilla]})


class QPE(NodeImpl):
    """Quantum phase estimation of ``unitary`` on the ``target`` register.

    ``mode: textbook`` uses t counting qubits and an inverse QFT; ``mode: iterative`` uses one ancilla, measured
    and reset t times, with classically controlled phase corrections (a dynamic circuit)."""

    def register_sizes(self, params: dict[str, Any]) -> dict[str, int]:
        if params.get("mode", "textbook") == "iterative":
            return {"counting": 1}
        return super().register_sizes(params)

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        mode = params.get("mode", "textbook")
        return [] if mode in ("textbook", "iterative") else [f"mode must be textbook or iterative (got {mode!r})"]

    def expand(self, ctx: ExpandContext) -> Fragment:
        m = ctx.widths["target"]
        t = int(ctx.params.get("t", 3))
        u = ctx.operands.get("unitary")
        if u is None:
            raise ValueError("QPE needs a unitary: connect a block's Unitary output to the unitary slot")
        if ctx.params.get("mode", "textbook") == "iterative":
            if "iqft" in ctx.operands:
                raise ValueError("iterative phase estimation uses no inverse QFT: disconnect the iqft slot or use mode textbook")
            f = Fragment(m + 1)
            f.subs["unitary"] = u
            iterative_phase_estimation_ops(f, m, list(range(m)), "unitary", t)
            return f
        f = Fragment(m + t)
        target, counting = list(range(m)), list(range(m, m + t))
        f.subs["unitary"] = u
        f.subs["iqft"] = _iqft_operand(ctx, t)
        phase_estimation_ops(f, counting, target, "unitary", "iqft")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        t = int(ctx.params.get("t", 3))
        top = top_outcomes(c)
        best = top[0][0] if top else "0" * t
        return {
            "counts": c,
            "phase": {"phase": int(best, 2) / 2**t, "outcome": best, "resolution": 1 / 2**t, "top": [{"outcome": b, "phase": int(b, 2) / 2**t, "count": n} for b, n in top]},
        }


class AmplitudeEstimation(NodeImpl):
    """Canonical QAE: phase estimation of Q = -A S0 A^dagger S_chi."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params["n"])
        t = int(ctx.params.get("t", 4))
        a_op = ctx.operands.get("state_prep")
        oracle = ctx.operands.get("oracle")
        if a_op is None or oracle is None:
            raise ValueError("Amplitude estimation needs both slots: state_prep (A) and oracle (marks good states)")
        q = Fragment(n)
        q.subs["A"] = a_op
        q.subs["oracle"] = oracle
        all_q = list(range(n))
        q.call("oracle", all_q)
        q.call("A", all_q, inv=True)
        for i in all_q:
            q.g("x", i)
        zero_controlled_z(q, all_q)
        for i in all_q:
            q.g("x", i)
        q.call("A", all_q)
        q.g("x", 0).g("z", 0).g("x", 0).g("z", 0)  # global -1, relevant once controlled
        f = Fragment(n + t)
        work, counting = list(range(n)), list(range(n, n + t))
        f.subs["A"] = a_op
        f.subs["Q"] = q
        f.subs["iqft"] = _iqft_operand(ctx, t)
        f.call("A", work)
        phase_estimation_ops(f, counting, work, "Q", "iqft")
        return f

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("c", {})
        t = int(ctx.params.get("t", 4))
        top = top_outcomes(c)
        best = top[0][0] if top else "0" * t
        estimate = math.sin(math.pi * int(best, 2) / 2**t) ** 2
        return {"counts": c, "estimate": {"estimate": estimate, "outcome": best, "top": [{"outcome": b, "estimate": math.sin(math.pi * int(b, 2) / 2**t) ** 2, "count": n} for b, n in top]}}


def _width(params: dict[str, Any]) -> int | None:
    try:
        return int(params["n"])
    except (KeyError, TypeError, ValueError):
        return None


def bits_problem(name: str, bits: str, n: int) -> str | None:
    """Why ``bits`` is not an ``n``-bit string (the message names the parameter), or None."""
    if set(bits) - {"0", "1"}:
        return f"{name} {bits!r} must contain only 0 and 1"
    if len(bits) != n:
        return f"{name} {bits!r} has {len(bits)} bits; the register has n = {n}: give {n} bits, or change n"
    return None


def _parity_oracle(n: int, mask: str) -> Fragment:
    """Phase oracle (-1)^(mask . x)."""
    if len(mask) != n or set(mask) - {"0", "1"}:
        raise ValueError(f"mask/secret {mask!r} must be an {n}-bit string")
    f = Fragment(n)
    for q in range(n):
        if mask[n - 1 - q] == "1":
            f.g("z", q)
    return f


class BernsteinVazirani(NodeImpl):
    def connected_problems(self, params: dict[str, Any], connected: set[str]) -> list[str]:
        n = _width(params)
        if n is None or "oracle" in connected:
            return []
        problem = bits_problem("secret", str(params.get("secret", "1" * n)), n)
        return [problem] if problem else []

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["in"]
        f = Fragment(n)
        f.subs["oracle"] = ctx.operands.get("oracle") or _parity_oracle(n, str(ctx.params.get("secret", "1" * n)))
        qs = list(range(n))
        for q in qs:
            f.g("h", q)
        f.call("oracle", qs)
        for q in qs:
            f.g("h", q)
        return f


class DeutschJozsa(NodeImpl):
    def connected_problems(self, params: dict[str, Any], connected: set[str]) -> list[str]:
        n = _width(params)
        if n is None or "oracle" in connected or params.get("function", "balanced") != "balanced":
            return []
        mask = str(params.get("mask", "1" + "0" * (n - 1)))
        problem = bits_problem("mask", mask, n)
        if problem:
            return [problem]
        return [] if "1" in mask else ["a balanced function needs a non-zero mask (at least one 1)"]

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["in"]
        fn = str(ctx.params.get("function", "balanced"))
        if "oracle" in ctx.operands:
            oracle = ctx.operands["oracle"]
        elif fn == "constant0":
            oracle = Fragment(n)
        elif fn == "constant1":
            oracle = Fragment(n).g("x", 0).g("z", 0).g("x", 0).g("z", 0)  # global -1
        elif fn == "balanced":
            mask = str(ctx.params.get("mask", "1" + "0" * (n - 1)))
            if "1" not in mask:
                raise ValueError("a balanced function needs a non-zero mask")
            oracle = _parity_oracle(n, mask)
        else:
            raise ValueError(f"unknown function {fn!r}; use constant0, constant1 or balanced")
        f = Fragment(n)
        f.subs["oracle"] = oracle
        qs = list(range(n))
        for q in qs:
            f.g("h", q)
        f.call("oracle", qs)
        for q in qs:
            f.g("h", q)
        return f
