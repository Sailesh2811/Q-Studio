"""Assertion nodes: checks on the quantum state that add no gates.

Each compiles to a barrier carrying the check (``op["assert"]``). The runner
finds those barriers in the stage's circuit, simulates the circuit up to each
one exactly, and evaluates the check (``qstudio_verify.assertions``); a
failure fails the run with a message naming the node.
"""

from __future__ import annotations

from ..base import ExpandContext, NodeImpl
from ..fragment import Fragment

#: Parameters each check reads (besides its name).
FIELDS = ("qubits", "value", "bitstring", "op", "p", "pauli", "low", "high")


class Assertion(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths.get("in") or int(ctx.params["n"])
        check = {"check": self.manifest.id, "node": ctx.node_id, **{k: ctx.params[k] for k in FIELDS if ctx.params.get(k) not in (None, "", [])}}
        f = Fragment(n)
        f.ops.append({"op": "barrier", "q": list(range(n)), "assert": check})
        return f
