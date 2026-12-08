"""Phase 1.5 M2: the three node types, the four edge kinds, and every rule that
rejects an invalid case — one test per rule, plus end-to-end checks that the
modifiers and qubit maps mean what they say."""

from __future__ import annotations

import json
from typing import Any

import jsonschema
import pytest

from conftest import ROOT
from qstudio_build import PythonBuildFactory
from qstudio_exec import RunConfig, run_graph
from qstudio_nodes import Fragment, Registry
from qstudio_nodes.estimate import estimate_fragment
from qstudio_nodes.fragment import apply_modifiers, controlled, inverse
from qstudio_nodes.registry import builtin_manifests
from semnodes import HYBRID_ON_WIRES, MEASURING_GATE

IR_SCHEMA = json.loads((ROOT / "schemas" / "qstudio-ir-v0.4.json").read_text())


def E(a: str, b: str, c: str, d: str, **extra: Any) -> dict[str, Any]:
    return {"source": a, "sourcePort": b, "target": c, "targetPort": d, **extra}


def check(graph: dict[str, Any], factory: PythonBuildFactory | None = None) -> tuple[Any, list[Any]]:
    ir, errors, _ = (factory or PythonBuildFactory()).check(graph)
    return ir, errors


def codes(graph: dict[str, Any], factory: PythonBuildFactory | None = None) -> list[str]:
    return [e.code for e in check(graph, factory)[1]]


def test_factory() -> PythonBuildFactory:
    return PythonBuildFactory(Registry([*builtin_manifests(), MEASURING_GATE, HYBRID_ON_WIRES]))


def result(run: dict[str, Any], node: str, port: str) -> Any:
    return next(r["value"] for r in run["results"] if r["node"] == node and r["port"] == port)


T_BLOCK = {"num_qubits": 1, "ops": [{"op": "t", "q": [0]}]}
MEASURING_BLOCK = {"num_qubits": 1, "ops": [{"op": "h", "q": [0]}, {"op": "measure", "q": [0], "c": "m"}]}


def qpe(state: str, block: dict[str, Any], **edge: Any) -> dict[str, Any]:
    """QPE (3 counting qubits) of ``block`` on the basis state ``state``."""
    return {
        "schema": "qstudio-graph/v0.2",
        "nodes": [
            {"id": "p", "type": "state_prep", "params": {"n": len(state), "mode": "basis", "state": state}},
            {"id": "u", "type": "circuit_block", "params": block},
            {"id": "q", "type": "qpe", "params": {"t": 3}},
        ],
        "edges": [E("p", "out", "q", "target"), E("u", "unitary", "q", "unitary", **edge)],
    }


# -- node types -------------------------------------------------------------------------------


def test_every_node_declares_a_formal_type_and_metadata() -> None:
    for m in builtin_manifests():
        assert m["node_type"] in {"algorithm", "subroutine", "circuit_block", "measurement", "classical"}
        assert {"author", "license", "docs", "tags"} <= set(m["metadata"])
        assert m["version"].count(".") == 2


def test_ir_records_node_types_and_unitarity() -> None:
    ir, errors = check(qpe("1", T_BLOCK))
    assert not errors
    nodes = ir.data["nodes"]
    assert (nodes["q"]["node_type"], nodes["q"]["is_unitary"]) == ("algorithm", False)
    assert (nodes["u"]["node_type"], nodes["u"]["is_unitary"]) == ("circuit_block", True)
    assert nodes["p"]["node_type"] == "subroutine"
    jsonschema.validate(ir.data, IR_SCHEMA)


def test_circuit_block_unitarity_is_detected() -> None:
    assert Fragment(1, [{"op": "h", "q": [0]}]).is_unitary()
    for op in ({"op": "measure", "q": [0], "c": "m"}, {"op": "reset", "q": [0]}, {"op": "prep", "q": [0], "amps": [1, 0]}):
        assert not Fragment(1, [op], cregs={"m": 1}).is_unitary()
    inner = Fragment(1, [{"op": "measure", "q": [0], "c": "m"}], cregs={"m": 1})
    assert not Fragment(1, [{"op": "call", "sub": "s", "q": [0]}], subs={"s": inner}).is_unitary()


def test_non_unitary_block_has_no_gate_output() -> None:
    """A measuring block cannot be wired into a slot: its Unitary port does not exist."""
    ir, errors = check(qpe("1", MEASURING_BLOCK))
    assert [e.code for e in errors] == ["unknown_port"]
    assert "not unitary" in errors[0].message and "measure" in errors[0].message
    assert errors[0].fix == {"action": "remove_edge"}


def test_promote_block_to_subroutine() -> None:
    ir, errors = check(qpe("1", {**T_BLOCK, "promoted": {"name": "T gate", "docs": "π/4 phase"}}))
    assert not errors and ir.data["nodes"]["u"]["node_type"] == "subroutine"
    _, errors = check(qpe("1", {**MEASURING_BLOCK, "promoted": {"name": "nope"}}))
    assert any(e.code == "bad_params" and "only a unitary block can be promoted" in e.message for e in errors)


# -- edge kinds -------------------------------------------------------------------------------


def test_edges_are_recorded_with_their_kind() -> None:
    graph = {
        "nodes": [
            {"id": "a", "type": "qft", "params": {"n": 2}},
            {"id": "b", "type": "iqft"},
            {"id": "m", "type": "measure"},
            {"id": "r", "type": "result"},
        ],
        "edges": [E("a", "out", "b", "in"), E("b", "out", "m", "in"), E("m", "counts", "r", "in")],
    }
    ir, errors = check(graph)
    assert not errors
    assert [(e["from"]["node"], e["kind"]) for e in ir.data["edges"]] == [("a", "compose"), ("b", "measure"), ("m", "dataflow")]
    _, errors = check(qpe("1", T_BLOCK))
    assert not errors


def test_declared_kind_must_match() -> None:
    graph = qpe("1", T_BLOCK)
    graph["edges"][1]["kind"] = "invoke"
    assert codes(graph) == []
    graph["edges"][1]["kind"] = "compose"
    assert codes(graph) == ["edge_kind_mismatch"]


def test_coherent_edge_across_boundary_is_rejected() -> None:
    graph = {
        "nodes": [{"id": "p", "type": "state_prep", "params": {"n": 1}}, {"id": "h", "type": "test_hybrid_on_wires"}],
        "edges": [E("p", "out", "h", "in")],
    }
    _, errors = check(graph, test_factory())
    (err,) = [e for e in errors if e.code == "coherent_boundary"]
    assert "qubits cannot survive" in err.message and err.fix == {"action": "insert_measure"}


def test_qubits_into_classical_suggests_a_measure() -> None:
    graph = {"nodes": [{"id": "p", "type": "state_prep", "params": {"n": 1}}, {"id": "r", "type": "result"}], "edges": [E("p", "out", "r", "in")]}
    (err,) = check(graph)[1]
    assert err.code == "incompatible_ports" and err.fix == {"action": "insert_measure"}


def test_cycle_points_to_the_loop_node() -> None:
    graph = {
        "nodes": [{"id": "a", "type": "qft", "params": {"n": 2}}, {"id": "b", "type": "iqft", "params": {"n": 2}}],
        "edges": [E("a", "out", "b", "in"), E("b", "out", "a", "in")],
    }
    (err,) = [e for e in check(graph)[1] if e.code == "cycle"]
    assert err.fix == {"action": "use_loop"}


# -- invoke modifiers -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("modifiers", "state", "phase"),
    [
        ({}, "1", 0.125),
        ({"inv": True}, "1", 0.875),
        ({"power": 2}, "1", 0.25),
        ({"repeat": 3}, "1", 0.375),
        ({"power": 2, "inv": True}, "1", 0.75),
        # ctrl(1): control is local qubit 0 (rightmost bit), T acts on qubit 1.
        ({"ctrl": 1}, "11", 0.125),
        ({"ctrl": 1}, "01", 0.0),
        ({"ctrl": 1}, "10", 0.0),
    ],
)
def test_modifiers_change_the_phase_qpe_reads(modifiers: dict[str, Any], state: str, phase: float) -> None:
    graph = qpe(state, T_BLOCK, modifiers=modifiers)
    run = run_graph(graph, RunConfig(backends=["aer_shots"]))
    assert result(run, "q", "phase")["phase"] == pytest.approx(phase)


def test_modifiers_are_recorded_and_hashed_without_identities() -> None:
    a, _ = check(qpe("1", T_BLOCK, modifiers={"inv": True, "power": 1, "ctrl": 0}))
    b, _ = check(qpe("1", T_BLOCK, modifiers={"inv": True}))
    assert a.content_hash == b.content_hash
    assert a.data["nodes"]["q"]["operands"]["unitary"] == {"sub": "u", "modifiers": {"inv": True}}
    (edge,) = [e for e in a.data["edges"] if e["kind"] == "invoke"]
    assert edge["modifiers"] == {"inv": True}
    jsonschema.validate(a.data, IR_SCHEMA)


def test_modifier_on_non_unitary_is_rejected() -> None:
    graph = {
        "nodes": [{"id": "g", "type": "test_measuring_gate"}, {"id": "s", "type": "grover", "params": {"n": 1}}],
        "edges": [E("g", "unitary", "s", "oracle", modifiers={"inv": True})],
    }
    (err,) = [e for e in check(graph, test_factory())[1] if e.code == "not_unitary"]
    assert "modifiers (inv) need a unitary gate" in err.message and err.fix == {"action": "remove_modifiers"}
    graph["edges"][0].pop("modifiers")
    (err,) = [e for e in check(graph, test_factory())[1] if e.code == "not_unitary"]
    assert "cannot be invoked as a gate" in err.message


def test_modifiers_only_on_invoke_edges() -> None:
    graph = {
        "nodes": [{"id": "a", "type": "qft", "params": {"n": 2}}, {"id": "m", "type": "measure"}],
        "edges": [E("a", "out", "m", "in", modifiers={"inv": True})],
    }
    assert codes(graph) == ["modifiers_not_allowed"]


@pytest.mark.parametrize("modifiers", [{"twice": True}, {"ctrl": -1}, {"power": 0}, {"inv": "yes"}, {"repeat": 1.5}, ["inv"]])
def test_bad_modifiers(modifiers: Any) -> None:
    assert codes(qpe("1", T_BLOCK, modifiers=modifiers)) == ["bad_modifiers"]


def test_ctrl_widens_the_invoked_gate() -> None:
    # T is 1 qubit wide; ctrl(1) makes it 2, which must match QPE's 1-qubit target.
    assert "width_mismatch" in codes(qpe("1", T_BLOCK, modifiers={"ctrl": 1}))


def test_fragment_modifier_helpers() -> None:
    t = Fragment(1, [{"op": "t", "q": [0]}])
    assert inverse(t).ops == [{"op": "call", "sub": "g", "q": [0], "ctrl": 0, "inv": True, "pow": 1}]
    assert controlled(t, 2).num_qubits == 3
    assert len(apply_modifiers(t, {"repeat": 3}).ops) == 3
    assert apply_modifiers(t, {"inv": False}) is t
    with pytest.raises(ValueError, match="unitary"):
        apply_modifiers(Fragment(1, [{"op": "measure", "q": [0], "c": "m"}], cregs={"m": 1}), {"inv": True})


# -- compose qubit maps -----------------------------------------------------------------------


def mapped(qubit_map: Any, *, src_n: int = 2, dst_n: int = 3) -> dict[str, Any]:
    return {
        "nodes": [
            {"id": "p", "type": "state_prep", "params": {"n": src_n, "mode": "basis", "state": "0" * (src_n - 1) + "1"}},
            {"id": "b", "type": "circuit_block", "params": {"num_qubits": dst_n, "ops": []}},
            {"id": "m", "type": "measure"},
        ],
        "edges": [E("p", "out", "b", "in", **({} if qubit_map is None else {"qubit_map": qubit_map})), E("b", "out", "m", "in")],
    }


def test_qubit_mismatch_opens_the_mapper() -> None:
    (err,) = check(mapped(None))[1]
    assert err.code == "qubit_mismatch"
    assert err.fix == {"action": "open_qubit_mapper", "source_width": 2, "target_width": 3}


def test_qubit_map_places_qubits_and_ancillas() -> None:
    # Source |01⟩ (qubit 0 set). Target qubit 2 takes source qubit 0, qubit 0
    # takes source qubit 1, qubit 1 is a fresh ancilla: the result reads 100.
    graph = mapped([1, None, 0])
    ir, errors = check(graph)
    assert not errors
    assert ir.data["stages"][0]["num_qubits"] == 3  # 2 source qubits + 1 ancilla
    jsonschema.validate(ir.data, IR_SCHEMA)
    run = run_graph(graph, RunConfig(backends=["aer_shots"]))
    assert result(run, "m", "counts") == {"100": 2048}


def test_qubit_map_may_drop_qubits() -> None:
    _, errors = check(mapped([0], src_n=2, dst_n=1))
    assert not errors


@pytest.mark.parametrize(
    ("qubit_map", "message"),
    [([0, 1], "has 2 entries"), ([0, 5, None], "does not exist"), ([0, 0, 1], "mapped twice"), ("01", "must be a list")],
)
def test_bad_qubit_maps(qubit_map: Any, message: str) -> None:
    (err,) = check(mapped(qubit_map))[1]
    assert err.code == "bad_qubit_map" and message in err.message


def test_qubit_map_only_on_compose_edges() -> None:
    graph = qpe("1", T_BLOCK, qubit_map=[0])
    assert codes(graph) == ["qubit_map_not_allowed"]


# -- composites -------------------------------------------------------------------------------


def test_composite_contents_decide_unitarity() -> None:
    """A composite exporting a measuring block's gate output has nothing to export."""

    def composite(block: dict[str, Any]) -> dict[str, Any]:
        inner = {"nodes": [{"id": "x", "type": "circuit_block", "params": block}], "edges": [], "outputs": [{"name": "u", "kind": "Unitary", "from": ["x", "unitary"]}]}
        return {
            "nodes": [
                {"id": "p", "type": "state_prep", "params": {"n": 1, "mode": "basis", "state": "1"}},
                {"id": "c", "type": "composite", "params": {"graph": inner}},
                {"id": "q", "type": "qpe", "params": {"t": 3}},
            ],
            "edges": [E("p", "out", "q", "target"), E("c", "u", "q", "unitary", modifiers={"inv": True})],
        }

    assert codes(composite(T_BLOCK)) == []
    assert "bad_export" in codes(composite(MEASURING_BLOCK))


# -- migration --------------------------------------------------------------------------------


def test_v01_graph_upgrades_to_the_same_ir() -> None:
    v01 = json.loads((ROOT / "tests" / "fixtures" / "graphs" / "qpe_t_gate.json").read_text())
    assert v01["schema"] == "qstudio-graph/v0.1"
    v02 = {**v01, "schema": "qstudio-graph/v0.2", "edges": [{**e, "kind": k, "modifiers": {}} for e, k in zip(v01["edges"], ["compose", "invoke"], strict=True)]}
    a, b = PythonBuildFactory().build(v01), PythonBuildFactory().build(v02)
    assert a.data["schema"] == "qstudio-ir/v0.4"
    assert a.content_hash == b.content_hash


def test_unknown_schema_is_rejected() -> None:
    assert codes({"schema": "qstudio-graph/v9", "nodes": [], "edges": []}) == ["bad_schema"]


# -- resource estimates -----------------------------------------------------------------------


def test_estimate_counts_controls_and_powers() -> None:
    t = Fragment(1, [{"op": "h", "q": [0]}, {"op": "t", "q": [0]}])
    est = estimate_fragment(apply_modifiers(t, {"ctrl": 1, "power": 3}))
    assert est["qubits"] == 2
    assert est["gate_counts"] == {"c1-h": 3, "c1-t": 3}
    assert est["two_qubit_gates"] == 6 and est["depth"] == 6
    assert est["unitary"] and not est["exact"]


def test_estimate_endpoint() -> None:
    from fastapi.testclient import TestClient

    from qstudio_api.main import app

    graph = json.loads((ROOT / "tests" / "fixtures" / "graphs" / "two_stage_bridge.json").read_text())
    body = TestClient(app).post("/graphs/estimate", json={"graph": graph}).json()
    first, second = body["stages"]
    assert first["qubits"] == 3 and first["measured"] and first["exact"] is False
    assert second["late_bound"] is True
