"""Build Factory behaviour: typing, widths, stages, boundaries, nesting, errors."""

from __future__ import annotations

import json
from typing import Any

import jsonschema
import pytest

from conftest import ROOT
from qstudio_build import BuildError, PythonBuildFactory

IR_SCHEMA = json.loads((ROOT / "schemas" / "qstudio-ir-v0.4.json").read_text())


def codes(graph: dict[str, Any]) -> list[str]:
    _, errors, _ = PythonBuildFactory().check(graph)
    return [e.code for e in errors]


def g(nodes: list[dict[str, Any]], edges: list[tuple[str, str, str, str]], **extra: Any) -> dict[str, Any]:
    return {
        "schema": "qstudio-graph/v0.1",
        "nodes": nodes,
        "edges": [{"source": a, "sourcePort": b, "target": c, "targetPort": d} for a, b, c, d in edges],
        **extra,
    }


@pytest.mark.parametrize("name", ["grover_builtin", "two_stage_bridge", "nested_composites", "qft_roundtrip"])
def test_fixture_ir_matches_schema(graph: Any, name: str) -> None:
    ir = PythonBuildFactory().build(graph(name))
    jsonschema.validate(ir.data, IR_SCHEMA)


def test_width_inferred_across_edges(graph: Any) -> None:
    ir = PythonBuildFactory().build(graph("qft_roundtrip"))
    assert ir.data["nodes"]["f"]["params"]["n"] == 4
    assert ir.data["nodes"]["m"]["widths"] == {"in": 4}
    (stage,) = ir.stages
    assert stage["num_qubits"] == 4
    assert stage["layout"]["prep"] == stage["layout"]["f"] == stage["layout"]["m"] == [0, 1, 2, 3]


def test_classical_edge_creates_boundary(graph: Any) -> None:
    ir = PythonBuildFactory().build(graph("two_stage_bridge"))
    s0, s1 = ir.stages
    assert s0["nodes"] == ["prep", "m0"]
    assert s1["nodes"] == ["search", "m1"]
    assert s1["subroutines"] == ["bridge"]
    assert s1["depends_on"] == ["s0"]
    assert ir.data["bindings"] == [
        {"from": {"stage": "s0", "node": "m0", "port": "counts"}, "to": {"stage": "s1", "node": "bridge", "port": "bits"}, "kind": "Counts", "boundary": {"type": "measure_to_classical", "format": "json", "max_bytes": 1_000_000, "where": "same_worker"}}
    ]
    assert ir.data["nodes"]["search"]["operands"] == {"oracle": {"sub": "bridge"}}


def test_nested_composites_expand_with_paths(graph: Any) -> None:
    ir = PythonBuildFactory().build(graph("nested_composites"))
    assert "diff/core/blk" in ir.data["nodes"]
    assert ir.data["nodes"]["search"]["operands"] == {"diffuser": {"sub": "diff/core/blk"}}
    assert ir.stages[0]["subroutines"] == ["diff/core/blk"]


def test_counts_to_qreg_rejected() -> None:
    graph = g(
        [{"id": "a", "type": "state_prep", "params": {"n": 2}}, {"id": "m", "type": "measure"}, {"id": "q", "type": "qft"}],
        [("a", "out", "m", "in"), ("m", "counts", "q", "in")],
    )
    _, errors, _ = PythonBuildFactory().check(graph)
    (err,) = errors
    assert err.code == "incompatible_ports"
    assert "Counts is a measured classical result; it cannot feed live qubits (QReg)" in err.message
    assert err.node == "q"


def test_cycle_rejected_with_path() -> None:
    graph = g(
        [{"id": "a", "type": "qft", "params": {"n": 2}}, {"id": "b", "type": "iqft", "params": {"n": 2}}, {"id": "c", "type": "qft", "params": {"n": 2}}],
        [("a", "out", "b", "in"), ("b", "out", "c", "in"), ("c", "out", "a", "in")],
    )
    with pytest.raises(BuildError) as exc:
        PythonBuildFactory().build(graph)
    (d,) = [d for d in exc.value.diagnostics if d.code == "cycle"]
    assert d.path == ("a", "b", "c")
    assert "a → b → c → a" in d.message and "Loop node" in d.message


def test_width_mismatch() -> None:
    # Qubits into qubits of another width: the qubit mapper is the fix.
    graph = g([{"id": "a", "type": "qft", "params": {"n": 3}}, {"id": "b", "type": "iqft", "params": {"n": 2}}], [("a", "out", "b", "in")])
    assert codes(graph) == ["qubit_mismatch"]
    # A gate of the wrong width in a slot is a plain width mismatch.
    graph = g([{"id": "a", "type": "qft", "params": {"n": 3}}, {"id": "s", "type": "grover", "params": {"n": 2}}], [("a", "unitary", "s", "oracle")])
    assert "width_mismatch" in codes(graph)


def test_no_cloning() -> None:
    graph = g(
        [{"id": "a", "type": "state_prep", "params": {"n": 2}}, {"id": "b", "type": "measure"}, {"id": "c", "type": "measure"}],
        [("a", "out", "b", "in"), ("a", "out", "c", "in")],
    )
    assert codes(graph) == ["no_cloning"]


def test_unknown_type_and_port() -> None:
    assert codes(g([{"id": "a", "type": "nope"}], [])) == ["unknown_node_type"]
    graph = g([{"id": "a", "type": "qft", "params": {"n": 2}}, {"id": "b", "type": "measure"}], [("a", "bogus", "b", "in")])
    assert codes(graph) == ["unknown_port"]


def test_dual_use_is_recorded_per_edge() -> None:
    """A node may sit on wires and be invoked as a gate; the IR records both uses."""
    graph = g(
        [{"id": "a", "type": "qft", "params": {"n": 2}}, {"id": "s", "type": "grover", "params": {"n": 2}}, {"id": "m", "type": "measure"}],
        [("a", "unitary", "s", "oracle"), ("a", "out", "m", "in")],
    )
    ir = PythonBuildFactory().build(graph).data
    assert ir["nodes"]["a"]["role"] == "wired"
    kinds = {(e["from"]["node"], e["to"]["node"]): e["kind"] for e in ir["edges"]}
    assert kinds == {("a", "s"): "invoke", ("a", "m"): "measure"}
    assert ir["nodes"]["s"]["operands"] == {"oracle": {"sub": "a"}}


def test_measured_result_fed_back_is_a_cycle() -> None:
    graph = g(
        [
            {"id": "p", "type": "state_prep", "params": {"n": 2}},
            {"id": "m", "type": "measure"},
            {"id": "o", "type": "bitstrings_to_oracle", "params": {"n": 2}},
            {"id": "s", "type": "grover", "params": {"n": 2}},
        ],
        [("p", "out", "s", "in"), ("s", "out", "m", "in"), ("m", "counts", "o", "bits"), ("o", "oracle", "s", "oracle")],
    )
    assert codes(graph) == ["cycle"]


def test_recursive_composite_rejected() -> None:
    lib = {"a": {"nodes": [{"id": "x", "type": "composite", "params": {"ref": "b"}}], "edges": []}, "b": {"nodes": [{"id": "y", "type": "composite", "params": {"ref": "a"}}], "edges": []}}
    graph = g([{"id": "top", "type": "composite", "params": {"ref": "a"}}], [], library=lib)
    assert codes(graph) == ["recursive_composite"]


def test_bad_params_reported() -> None:
    graph = g([{"id": "s", "type": "grover", "params": {"n": 2, "iterations": -1}}], [])
    assert codes(graph) == ["bad_params"]


def test_version_pin_checked() -> None:
    graph = g([{"id": "s", "type": "grover", "version": "9.9.9", "params": {"n": 2, "marked": ["01"]}}], [])
    assert codes(graph) == ["version_mismatch"]


def test_unmeasured_stage_warns(graph: Any) -> None:
    gr = graph("grover_builtin")
    gr["nodes"] = gr["nodes"][:1]
    gr["edges"] = []
    _, errors, warnings = PythonBuildFactory().check(gr)
    assert not errors and [w.code for w in warnings] == ["unmeasured_stage"]
