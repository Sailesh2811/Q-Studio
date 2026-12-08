"""Composite node: a saved subgraph acting as one node.

The Build Factory expands composites before anything else; this class only
answers port queries so composites can be type-checked on the canvas. A
definition declares its exported ports explicitly::

    {"nodes": [...], "edges": [...],
     "inputs":  [{"name": "in", "kind": "QReg", "arity": 3, "to": ["inner", "in"]}],
     "outputs": [{"name": "unitary", "kind": "Unitary", "arity": 3, "from": ["inner", "unitary"]}]}
"""

from __future__ import annotations

from typing import Any

from ..base import NodeImpl
from ..ports import PortSpec


class Composite(NodeImpl):
    def ports(self, params: dict[str, Any]) -> tuple[list[PortSpec], list[PortSpec]]:
        definition = params.get("graph") or {}
        ins = [PortSpec.from_json(p) for p in definition.get("inputs", [])]
        outs = [PortSpec.from_json(p) for p in definition.get("outputs", [])]
        return ins, outs
