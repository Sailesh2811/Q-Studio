"""Feed-forward: what the Build Factory rejects today, demonstrated executably."""

from __future__ import annotations

from typing import Any

from ffnodes import CONDITIONAL_X, MID_MEASURE
from qstudio_build import PythonBuildFactory
from qstudio_nodes import Registry
from qstudio_nodes.registry import builtin_manifests


def factory() -> PythonBuildFactory:
    return PythonBuildFactory(Registry([*builtin_manifests(), MID_MEASURE, CONDITIONAL_X]))


def edges(*specs: tuple[str, str, str, str]) -> list[dict[str, str]]:
    return [{"source": a, "sourcePort": b, "target": c, "targetPort": d} for a, b, c, d in specs]


def test_in_segment_feedforward_is_rejected_specifically() -> None:
    """mid-measure → (bits) → conditional X on the *same* qubit chain: no node
    cycle exists, so this reaches the dedicated feed-forward diagnostic."""
    graph: dict[str, Any] = {
        "nodes": [
            {"id": "p", "type": "state_prep", "params": {"n": 1}},
            {"id": "mm", "type": "test_mid_measure"},
            {"id": "cx", "type": "test_conditional_x"},
            {"id": "m", "type": "measure"},
        ],
        "edges": edges(("p", "out", "mm", "in"), ("mm", "out", "cx", "in"), ("mm", "bits", "cx", "bits"), ("cx", "out", "m", "in")),
    }
    _, errors, _ = factory().check(graph)
    assert [e.code for e in errors] == ["feedforward"]
    assert "Mid-circuit feed-forward is not supported" in errors[0].message


def test_feedforward_across_segments_is_a_normal_boundary() -> None:
    """The same bits feeding a *different* circuit is an ordinary classical
    hand-off: two stages, one binding."""
    graph: dict[str, Any] = {
        "nodes": [
            {"id": "p", "type": "state_prep", "params": {"n": 1}},
            {"id": "mm", "type": "test_mid_measure"},
            {"id": "m0", "type": "measure"},
            {"id": "p2", "type": "state_prep", "params": {"n": 1}},
            {"id": "cx", "type": "test_conditional_x"},
            {"id": "m1", "type": "measure"},
        ],
        "edges": edges(
            ("p", "out", "mm", "in"), ("mm", "out", "m0", "in"),
            ("p2", "out", "cx", "in"), ("mm", "bits", "cx", "bits"), ("cx", "out", "m1", "in"),
        ),
    }
    ir = factory().build(graph)
    assert len(ir.stages) == 2 and ir.data["bindings"][0]["kind"] == "Bitstrings"


def test_generic_cycle_detection_still_works() -> None:
    graph: dict[str, Any] = {
        "nodes": [{"id": "a", "type": "qft", "params": {"n": 1}}, {"id": "b", "type": "measure"}, {"id": "o", "type": "bitstrings_to_oracle", "params": {"n": 1}}, {"id": "g", "type": "grover", "params": {"n": 1}}],
        "edges": edges(("g", "out", "b", "in"), ("b", "counts", "o", "bits"), ("o", "oracle", "g", "oracle")),
    }
    _, errors, _ = factory().check(graph)
    assert [e.code for e in errors] == ["cycle"]


# -- real dynamic circuits (M2c) ------------------------------------------------------------

import copy  # noqa: E402

import pytest  # noqa: E402

from qstudio_build import TargetSpec  # noqa: E402
from qstudio_exec import RunConfig, run_graph  # noqa: E402


def test_dynamic_nodes_build_one_stage_without_boundary(graph: Any) -> None:
    ir = PythonBuildFactory().build(graph("dynamic_feedforward"))
    (stage,) = ir.stages
    assert stage["target_hints"]["dynamic"] is True
    assert ir.data["bindings"] == []
    assert stage["inputs"] == [
        {"node": "cond", "port": "bits", "kind": "Bitstrings", "from": {"stage": "s0", "node": "mid", "port": "bits"}, "dynamic": True}
    ]


@pytest.mark.slow
@pytest.mark.parametrize(("state", "expected"), [("01", {"11": 200}), ("00", {"00": 200})])
def test_conditional_fires_iff_measured_bit_is_one(graph: Any, state: str, expected: dict[str, int]) -> None:
    g = graph("dynamic_feedforward")
    g["nodes"][0]["params"]["state"] = state
    run = run_graph(g, RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"shots": 200}}))
    assert next(r["value"] for r in run["results"] if r["port"] == "counts") == expected


def test_targets_without_dynamic_support_are_not_routed(graph: Any) -> None:
    f = PythonBuildFactory()
    ir = f.build(graph("dynamic_feedforward"))
    static = TargetSpec("static_qpu", "qpu", 127, supports_mid_circuit_measure=False)
    report = f.validate(ir, [static])
    assert not report.ok and "dynamic circuits" in report.errors[0].message
    assert f.validate(ir, [static, TargetSpec("aer", "simulator", 30, supports_mid_circuit_measure=True)]).routes == {"s0": "aer"}


@pytest.mark.slow
def test_conditional_across_stages_decides_at_compile_time(graph: Any) -> None:
    """Bits from an earlier stage: the branch is resolved before the circuit runs."""
    g = copy.deepcopy(graph("dynamic_feedforward"))
    g["nodes"] += [{"id": "m0", "type": "measure"}, {"id": "p2", "type": "state_prep", "params": {"n": 2, "mode": "zero"}}]
    g["edges"] = [
        {"source": "prep", "sourcePort": "out", "target": "mid", "targetPort": "in"},
        {"source": "mid", "sourcePort": "out", "target": "m0", "targetPort": "in"},
        {"source": "p2", "sourcePort": "out", "target": "cond", "targetPort": "in"},
        {"source": "mid", "sourcePort": "bits", "target": "cond", "targetPort": "bits"},
        {"source": "cond", "sourcePort": "out", "target": "m", "targetPort": "in"},
    ]
    run = run_graph(g, RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"shots": 100}}))
    assert len(run["stages"]) == 2
    assert next(r["value"] for r in run["results"] if r["node"] == "m") == {"10": 100}


def test_if_op_lowering_and_codegen() -> None:
    from qiskit_aer import AerSimulator

    from qstudio_compile.qiskit_adapter import fragment_to_circuit
    from qstudio_nodes import Fragment

    f = Fragment(2).g("x", 0).measure([0], "m")
    f.ops.append({"op": "if", "c": "m", "value": 1, "body": [{"op": "x", "q": [1]}]})
    f.measure([1], "r")
    assert f.validate() == []
    qc, source = fragment_to_circuit(f)
    assert "with qc.if_test((qc.cregs[0], 1)):" in source
    ns: dict[str, Any] = {}
    exec(source, ns)  # the emitted code is the same circuit
    sim = AerSimulator(seed_simulator=1)
    from qiskit import transpile

    assert sim.run(transpile(ns["qc"], sim), shots=50).result().get_counts() == {"1 1": 50}
    bad = Fragment(1)
    bad.ops.append({"op": "if", "c": "nope", "value": 1, "body": [{"op": "measure", "q": [0], "c": "x"}]})
    errs = bad.validate()
    assert any("unknown classical register" in e for e in errs) and any("may not measure" in e for e in errs)


def test_qasm_if_import() -> None:
    from qstudio_api.qasm import parse_qasm3

    r = parse_qasm3('OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; bit[1] c; c[0] = measure q[0]; if (c[0]) { x q[1]; }')
    assert r["ops"][-1] == {"op": "if", "q": [], "c": "c", "bit": 0, "value": 1, "body": [{"op": "x", "q": [1]}]}
