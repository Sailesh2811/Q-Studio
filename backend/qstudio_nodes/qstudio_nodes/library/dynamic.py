"""Dynamic-circuit nodes: mid-circuit measurement and classically controlled ops.

A ``dynamic: source`` node backs its Bitstrings output with a classical
register named after the port; a ``dynamic: sink`` node wired to it inside the
same circuit receives ``{"creg_ref": <register>}`` and emits an ``if`` block
on it (feed-forward). Connected across stages instead, the sink receives the
measured bitstrings and decides at compile time.
"""

from __future__ import annotations

from typing import Any

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment


class MidMeasure(NodeImpl):
    def validate_params(self, params: dict[str, Any]) -> list[str]:
        qs = params.get("qubits")
        if qs is not None and (not qs or len(set(qs)) != len(qs)):
            return ["qubits must be a non-empty list of distinct local qubit indices"]
        return []

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["in"]
        qubits = [int(q) for q in ctx.params.get("qubits") or range(n)]
        if any(q < 0 or q >= n for q in qubits):
            raise ValueError(f"mid-measure qubits {qubits} must lie in 0..{n - 1}")
        return Fragment(n).measure(qubits, "bits")

    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        c = counts.get("bits", {})
        return {"bits": [b for b, _ in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))]}


class Conditional(NodeImpl):
    """Apply ``ops`` (or the ``body`` slot) when the bits equal ``value``."""

    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["in"]
        value = int(ctx.params.get("value", 1))
        f = Fragment(n)
        if "body" in ctx.operands:
            f.subs["body"] = ctx.operands["body"]
            body: list[dict[str, Any]] = [{"op": "call", "sub": "body", "q": list(range(n)), "ctrl": 0, "inv": False, "pow": 1}]
        else:
            body = [dict(op) for op in ctx.params.get("ops", [{"op": "x", "q": [0]}])]
        bits = ctx.inputs.get("bits")
        if isinstance(bits, dict) and "creg_ref" in bits:  # same circuit: real feed-forward
            f.ops.append({"op": "if", "c": bits["creg_ref"], "c_global": True, "value": value, "body": body})
        elif isinstance(bits, list) and bits:  # earlier stage: decided at compile time
            if int(bits[0], 2) == value:
                f.ops.extend(body)
        elif bits is None:
            raise ValueError("Conditional needs its bits input connected (e.g. from a Mid-Circuit Measure)")
        return f
