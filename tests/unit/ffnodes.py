"""Test-only node types for exercising the feed-forward check.

The built-in library has no node that both continues live qubits *and* emits a
classical result (Measure ends its register), so a genuine in-segment
feed-forward cannot be drawn with it. These two nodes model the M2 shapes.
"""

from __future__ import annotations

from qstudio_nodes import ExpandContext, Fragment, NodeImpl

MID_MEASURE = {
    "id": "test_mid_measure",
    "version": "0.0.1",
    "kind": "measure",
    "node_type": "measurement",
    "label": "Mid-circuit measure (test)",
    "inputs": [{"name": "in", "kind": "QReg", "arity": "n"}],
    "outputs": [
        {"name": "out", "kind": "QReg", "arity": "n", "passthrough": "in"},
        {"name": "bits", "kind": "Bitstrings"},
    ],
    "params": {"type": "object", "properties": {"n": {"type": "integer", "default": 1}}},
    "implementations": {"python": "ffnodes:MidMeasure"},
}

CONDITIONAL_X = {
    "id": "test_conditional_x",
    "version": "0.0.1",
    "kind": "algorithm",
    "node_type": "subroutine",
    "label": "Classically controlled X (test)",
    "inputs": [{"name": "in", "kind": "QReg", "arity": "n"}, {"name": "bits", "kind": "Bitstrings"}],
    "outputs": [{"name": "out", "kind": "QReg", "arity": "n", "passthrough": "in"}],
    "params": {"type": "object", "properties": {"n": {"type": "integer", "default": 1}}},
    "implementations": {"python": "ffnodes:ConditionalX"},
}


class MidMeasure(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        n = ctx.widths["in"]
        return Fragment(n).measure(list(range(n)), "m")


class ConditionalX(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        raise NotImplementedError("classically controlled gates are not supported yet")
