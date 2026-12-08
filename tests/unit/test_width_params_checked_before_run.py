"""Parameters whose size must match the register width are refused by the Build Factory, at the node, before a
run (Phase 2.1 M0 finding): a Bernstein–Vazirani secret, a Deutsch–Jozsa mask or Grover marked states of the
wrong length, and QAOA edges naming a qubit outside 0..n-1, used to pass the check and fail only when the run
expanded the node ("stage s0 failed: ...")."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_build import get_build_factory


def _codes(graph: dict[str, Any]) -> list[tuple[str, str, str]]:
    _ir, errors, _w = get_build_factory().check(graph)
    return [(e.code, e.node or "", e.message) for e in errors]


def _one(node: dict[str, Any], *, measure: bool = True, oracle: bool = False) -> dict[str, Any]:
    nodes = [node]
    edges = []
    if measure:
        nodes.append({"id": "m", "type": "measure", "params": {}})
        edges.append({"id": "e", "source": node["id"], "sourcePort": "out", "target": "m", "targetPort": "in", "kind": "measure"})
    if oracle:
        n = node["params"]["n"]
        nodes.append({"id": "o", "type": "circuit_block", "params": {"num_qubits": n, "source": "composer", "ops": [{"op": "z", "q": [0]}]}})
        edges.append({"id": "eo", "source": "o", "sourcePort": "unitary", "target": node["id"], "targetPort": "oracle", "kind": "invoke"})
    return {"schema": "qstudio-graph/v0.2", "nodes": nodes, "edges": edges}


@pytest.mark.parametrize(
    ("node", "needle"),
    [
        ({"id": "bv", "type": "bernstein_vazirani", "params": {"n": 4, "secret": "101"}}, "secret '101' has 3 bits"),
        ({"id": "bv", "type": "bernstein_vazirani", "params": {"n": 5}}, "secret '1011' has 4 bits"),  # the default secret, n changed
        ({"id": "dj", "type": "deutsch_jozsa", "params": {"n": 3, "function": "balanced", "mask": "10"}}, "mask '10' has 2 bits"),
        ({"id": "dj", "type": "deutsch_jozsa", "params": {"n": 3, "function": "balanced", "mask": "000"}}, "non-zero mask"),
        ({"id": "g", "type": "grover", "params": {"n": 3, "marked": ["101", "11"]}}, "marked state '11' has 2 bits"),
    ],
)
def test_a_bit_string_that_does_not_fit_the_register_is_a_build_error(node: dict[str, Any], needle: str) -> None:
    got = _codes(_one(node))
    assert any(code == "bad_params" and where == node["id"] and needle in msg for code, where, msg in got), got


def test_qaoa_edges_outside_the_register_are_a_build_error() -> None:
    for edges, needle in (([[0, 1], [1, 5]], "edge [1, 5]"), ([[2, 2]], "edge [2, 2]"), ([[0, -1]], "edge [0, -1]")):
        got = _codes({"schema": "qstudio-graph/v0.2", "nodes": [{"id": "q", "type": "qaoa", "params": {"n": 4, "edges": edges}}], "edges": []})
        assert any(code == "bad_params" and where == "q" and needle in msg for code, where, msg in got), got


def test_valid_widths_still_build() -> None:
    assert _codes(_one({"id": "bv", "type": "bernstein_vazirani", "params": {"n": 4, "secret": "1011"}})) == []
    assert _codes(_one({"id": "dj", "type": "deutsch_jozsa", "params": {"n": 3, "function": "constant0"}})) == []
    assert _codes(_one({"id": "g", "type": "grover", "params": {"n": 3, "marked": ["101"]}})) == []
    assert _codes({"schema": "qstudio-graph/v0.2", "nodes": [{"id": "q", "type": "qaoa", "params": {"n": 4, "edges": [[0, 1, 2.5], [3, 0]]}}], "edges": []}) == []


def test_a_connected_oracle_makes_the_bit_string_moot() -> None:
    """With an oracle in the slot the node never reads its secret, mask or marked states: no error for them."""
    assert _codes(_one({"id": "bv", "type": "bernstein_vazirani", "params": {"n": 4, "secret": "101"}}, oracle=True)) == []
    assert _codes(_one({"id": "dj", "type": "deutsch_jozsa", "params": {"n": 4, "function": "balanced", "mask": "10"}}, oracle=True)) == []
    assert _codes(_one({"id": "g", "type": "grover", "params": {"n": 4, "marked": ["11"]}}, oracle=True)) == []


def test_a_param_the_schema_already_refused_is_reported_once() -> None:
    """'10x1' fails the manifest's pattern; the width check must not add a second error for the same parameter."""
    got = _codes(_one({"id": "bv", "type": "bernstein_vazirani", "params": {"n": 4, "secret": "10x1"}}))
    assert [code for code, _w, _m in got] == ["bad_params"], got
