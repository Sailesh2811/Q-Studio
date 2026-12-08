"""Deterministic benchmark graphs for the Build Factory.

* ``mixed(n)``   — ~n nodes in repeated 7-node groups that exercise every pass:
  coherent chains, a classical boundary, an operator bridge into a slot.
* ``chain(n)``   — one coherent chain of n circuit blocks (width inference and
  allocation across a single long segment).
* ``nested(d)``  — a circuit block inside d levels of composites, in Grover's
  diffuser slot (composite expansion depth).
"""

from __future__ import annotations

from typing import Any

BLOCK_OPS = [{"op": "h", "q": [0]}, {"op": "cx", "q": [0, 1]}, {"op": "rz", "q": [2], "p": [0.25]}]


def _e(a: str, ap: str, b: str, bp: str) -> dict[str, str]:
    return {"source": a, "sourcePort": ap, "target": b, "targetPort": bp}


def mixed(n: int) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    groups = max(1, n // 7)
    for g in range(groups):
        p = f"g{g}_"
        nodes += [
            {"id": p + "prep", "type": "state_prep", "params": {"n": 3, "mode": "basis", "state": "101"}},
            {"id": p + "blk", "type": "circuit_block", "params": {"num_qubits": 3, "ops": BLOCK_OPS}},
            {"id": p + "qft", "type": "qft"},
            {"id": p + "m0", "type": "measure"},
            {"id": p + "bridge", "type": "bitstrings_to_oracle", "params": {"n": 3}},
            {"id": p + "search", "type": "grover", "params": {"n": 3}},
            {"id": p + "m1", "type": "measure"},
        ]
        edges += [
            _e(p + "prep", "out", p + "blk", "in"),
            _e(p + "blk", "out", p + "qft", "in"),
            _e(p + "qft", "out", p + "m0", "in"),
            _e(p + "m0", "counts", p + "bridge", "bits"),
            _e(p + "bridge", "oracle", p + "search", "oracle"),
            _e(p + "search", "out", p + "m1", "in"),
        ]
    return {"schema": "qstudio-graph/v0.1", "nodes": nodes, "edges": edges}


def chain(n: int) -> dict[str, Any]:
    nodes = [{"id": "prep", "type": "state_prep", "params": {"n": 3}}]
    edges = []
    prev = "prep"
    for i in range(n - 2):
        nid = f"b{i:05d}"
        nodes.append({"id": nid, "type": "circuit_block", "params": {"num_qubits": 3, "ops": BLOCK_OPS}})
        edges.append(_e(prev, "out", nid, "in"))
        prev = nid
    nodes.append({"id": "m", "type": "measure"})
    edges.append(_e(prev, "out", "m", "in"))
    return {"schema": "qstudio-graph/v0.1", "nodes": nodes, "edges": edges}


def nested(depth: int) -> dict[str, Any]:
    inner: dict[str, Any] = {
        "nodes": [{"id": "blk", "type": "circuit_block", "params": {"num_qubits": 2, "ops": BLOCK_OPS[:2]}}],
        "edges": [],
        "outputs": [{"name": "unitary", "kind": "Unitary", "arity": 2, "from": ["blk", "unitary"]}],
    }
    for _ in range(depth - 1):
        inner = {
            "nodes": [{"id": "c", "type": "composite", "params": {"graph": inner}}],
            "edges": [],
            "outputs": [{"name": "unitary", "kind": "Unitary", "arity": 2, "from": ["c", "unitary"]}],
        }
    return {
        "schema": "qstudio-graph/v0.1",
        "nodes": [
            {"id": "wrap", "type": "composite", "params": {"graph": inner}},
            {"id": "search", "type": "grover", "params": {"n": 2, "marked": ["10"]}},
            {"id": "m", "type": "measure"},
        ],
        "edges": [_e("wrap", "unitary", "search", "diffuser"), _e("search", "out", "m", "in")],
    }


SUITE: dict[str, Any] = {
    "mixed-10": lambda: mixed(10),
    "mixed-100": lambda: mixed(100),
    "mixed-1k": lambda: mixed(1000),
    "mixed-10k": lambda: mixed(10_000),
    "chain-1k": lambda: chain(1000),
    "chain-10k": lambda: chain(10_000),
    "nested-50": lambda: nested(50),
    "nested-200": lambda: nested(200),
}
