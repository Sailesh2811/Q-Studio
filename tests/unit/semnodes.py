"""Test-only node types for the semantics rules the built-in library cannot reach.

The library never offers a non-unitary node with a Unitary output, nor a
hybrid node on qubit wires, so these two exist to prove the checks fire.
"""

from __future__ import annotations

from qstudio_nodes import ExpandContext, Fragment, NodeImpl

MEASURING_GATE = {
    "id": "test_measuring_gate",
    "version": "0.0.1",
    "kind": "algorithm",
    "node_type": "subroutine",
    "unitary": False,
    "label": "Gate that measures (test)",
    "inputs": [],
    "outputs": [{"name": "unitary", "kind": "Unitary", "arity": 1}],
    "params": {"type": "object"},
    "implementations": {"python": "semnodes:MeasuringGate"},
}

HYBRID_ON_WIRES = {
    "id": "test_hybrid_on_wires",
    "version": "0.0.1",
    "kind": "loop",
    "node_type": "algorithm",
    "engine": "hybrid",
    "label": "Hybrid node with a qubit input (test)",
    "inputs": [{"name": "in", "kind": "QReg", "arity": "n"}],
    "outputs": [{"name": "value", "kind": "Expectation"}],
    "params": {"type": "object", "properties": {"n": {"type": "integer", "default": 1}}},
    "implementations": {"python": "semnodes:HybridOnWires"},
}


class MeasuringGate(NodeImpl):
    def expand(self, ctx: ExpandContext) -> Fragment:
        return Fragment(1).measure([0], "m")


class HybridOnWires(NodeImpl):
    pass
