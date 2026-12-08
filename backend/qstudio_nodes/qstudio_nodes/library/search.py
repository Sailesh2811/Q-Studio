"""Amplitude-amplification family: Grover, and oracle bridges."""

from __future__ import annotations

from typing import Any

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment
from .primitives import diffuser, grover_iterations, phase_oracle


class Grover(NodeImpl):
    """Grover search.

    Slots: ``oracle`` (Oracle[n], required unless ``marked`` is given) and
    ``diffuser`` (Unitary[n], defaults to the standard diffusion operator).
    ``iterations`` is an int or ``"auto"`` (uses ``num_solutions``).
    """

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        it = params.get("iterations", "auto")
        if it != "auto" and (not isinstance(it, int) or it < 0):
            return ["iterations must be 'auto' or a non-negative integer"]
        return []

    def connected_problems(self, params: dict[str, Any], connected: set[str]) -> list[str]:
        from .algorithms import bits_problem

        if "oracle" in connected or not params.get("marked"):
            return []
        try:
            n = int(params["n"])
        except (KeyError, TypeError, ValueError):
            return []
        out = [bits_problem("marked state", str(b), n) for b in params["marked"]]
        return [p for p in out if p]

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["in"]
        f = Fragment(n)
        qubits = list(range(n))
        if "oracle" in ctx.operands:
            f.subs["oracle"] = ctx.operands["oracle"]
            num_solutions = int(ctx.params.get("num_solutions", 1))
        elif ctx.params.get("marked"):
            marked = list(ctx.params["marked"])
            f.subs["oracle"] = phase_oracle(n, marked)
            num_solutions = len(set(marked))
        else:
            raise ValueError("Grover needs an oracle: connect the oracle slot or set 'marked'")
        if "num_solutions" in ctx.inputs:  # late-bound from a bridge
            num_solutions = int(ctx.inputs["num_solutions"])
        f.subs["diffuser"] = ctx.operands.get("diffuser") or diffuser(n)

        it = ctx.params.get("iterations", "auto")
        iterations = grover_iterations(n, num_solutions) if it == "auto" else int(it)
        if ctx.params.get("prepare", True):
            for q in qubits:
                f.g("h", q)
        for _ in range(iterations):
            f.call("oracle", qubits)
            f.call("diffuser", qubits)
        return f


class BitstringsToOracle(NodeImpl):
    """Bridge: classical bitstrings (or the top Counts) -> phase oracle."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = int(ctx.params["n"])
        return phase_oracle(n, self.marked(ctx))

    def marked(self, ctx: ExpandContext) -> list[str]:
        data = ctx.inputs.get("bits", ctx.params.get("marked"))
        if data is None:
            raise ValueError("BitstringsToOracle: connect 'bits' or set 'marked'")
        if isinstance(data, dict):  # Counts: keep the top_k most frequent
            k = int(ctx.params.get("top_k", 1))
            ranked = sorted(data.items(), key=lambda kv: (-kv[1], kv[0]))
            return [b for b, _ in ranked[:k]]
        return [str(b) for b in data]
