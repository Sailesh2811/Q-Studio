"""Inline composites: validate → save → reload → execute; expansion limits."""

from __future__ import annotations

import json
from typing import Any

import pytest

from qstudio_build import PythonBuildFactory
from qstudio_exec import RunConfig, run_graph

DIFFUSER_OPS = [{"op": o, "q": [q]} for o in ("h", "x") for q in (0, 1)] + [{"op": "cz", "q": [0, 1]}] + [{"op": o, "q": [q]} for o in ("x", "h") for q in (0, 1)]


def inline_graph() -> dict[str, Any]:
    inner = {
        "nodes": [{"id": "blk", "type": "circuit_block", "params": {"num_qubits": 2, "ops": DIFFUSER_OPS}}],
        "edges": [],
        "outputs": [{"name": "unitary", "kind": "Unitary", "arity": 2, "from": ["blk", "unitary"]}],
    }
    outer = {"nodes": [{"id": "core", "type": "composite", "params": {"graph": inner}}], "edges": [], "outputs": [{"name": "unitary", "kind": "Unitary", "arity": 2, "from": ["core", "unitary"]}]}
    return {
        "nodes": [
            {"id": "diff", "type": "composite", "params": {"graph": outer}},
            {"id": "g", "type": "grover", "params": {"n": 2, "marked": ["10"]}},
            {"id": "m", "type": "measure"},
        ],
        "edges": [
            {"source": "diff", "sourcePort": "unitary", "target": "g", "targetPort": "diffuser"},
            {"source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"},
        ],
    }


def test_inline_composite_validates_and_reload_is_stable() -> None:
    f = PythonBuildFactory()
    ir, errors, _ = f.check(inline_graph())
    assert ir is not None and not errors
    reloaded = json.loads(json.dumps(inline_graph()))  # save → reload
    assert f.build(reloaded).content_hash == ir.content_hash
    assert "diff/core/blk" in ir.data["nodes"]


@pytest.mark.slow
def test_inline_composite_executes() -> None:
    run = run_graph(json.loads(json.dumps(inline_graph())), RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"shots": 500}}))
    assert run["results"][0]["value"] == {"10": 500}


def test_each_instance_expands_separately() -> None:
    g = inline_graph()
    g["nodes"].append({"id": "diff2", "type": "composite", "params": g["nodes"][0]["params"]})
    ir = PythonBuildFactory().build(g)
    assert "diff/core/blk" in ir.data["nodes"] and "diff2/core/blk" in ir.data["nodes"]


def test_deep_inline_nesting_is_bounded() -> None:
    graph: dict[str, Any] = {"nodes": [{"id": "leaf", "type": "qft", "params": {"n": 1}}], "edges": []}
    for _ in range(300):
        graph = {"nodes": [{"id": "c", "type": "composite", "params": {"graph": graph}}], "edges": []}
    _, errors, _ = PythonBuildFactory().check(graph)
    assert [e.code for e in errors] == ["nesting_too_deep"]


def test_library_ref_cycle_is_rejected() -> None:
    lib = {"a": {"nodes": [{"id": "x", "type": "composite", "params": {"ref": "a"}}], "edges": []}}
    _, errors, _ = PythonBuildFactory().check({"nodes": [{"id": "top", "type": "composite", "params": {"ref": "a"}}], "edges": [], "library": lib})
    assert [e.code for e in errors] == ["recursive_composite"]


@pytest.mark.slow
def test_frontend_grouped_composite_shape_builds_and_runs() -> None:
    """Exactly what frontend/src/lib/composite.ts emits (positions, label, to/from pairs)."""
    g = {
        "schema": "qstudio-graph/v0.1",
        "nodes": [
            {"id": "prep", "type": "state_prep", "params": {"n": 3, "mode": "basis", "state": "101"}},
            {
                "id": "c1",
                "type": "composite",
                "params": {
                    "label": "Fourier pair",
                    "graph": {
                        "nodes": [
                            {"id": "f", "type": "qft", "params": {"n": 3}, "position": {"x": 300, "y": 0}},
                            {"id": "fi", "type": "iqft", "params": {"n": 3}, "position": {"x": 600, "y": 0}},
                        ],
                        "edges": [{"source": "f", "sourcePort": "out", "target": "fi", "targetPort": "in"}],
                        "inputs": [{"name": "in", "kind": "QReg", "arity": 3, "to": ["f", "in"]}],
                        "outputs": [{"name": "out", "kind": "QReg", "arity": 3, "from": ["fi", "out"]}],
                    },
                },
            },
            {"id": "m", "type": "measure", "params": {}},
        ],
        "edges": [
            {"id": "prep.out->c1.in", "source": "prep", "sourcePort": "out", "target": "c1", "targetPort": "in"},
            {"id": "c1.out->m.in", "source": "c1", "sourcePort": "out", "target": "m", "targetPort": "in"},
        ],
    }
    ir = PythonBuildFactory().build(g)
    assert ir.stages[0]["nodes"] == ["prep", "c1/f", "c1/fi", "m"]
    moved = json.loads(json.dumps(g))
    moved["nodes"][1]["params"]["graph"]["nodes"][0]["position"] = {"x": 1, "y": 2}
    assert PythonBuildFactory().build(moved).content_hash == ir.content_hash  # positions are UI-only
    run = run_graph(g, RunConfig(backends=["aer_shots"], conditions={"aer_shots": {"shots": 100}}))
    assert run["results"][0]["value"] == {"101": 100}
