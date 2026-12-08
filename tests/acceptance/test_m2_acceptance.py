"""M2 acceptance tests 1, 2 and 4 from the spec."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_build import PythonBuildFactory
from qstudio_exec import RunConfig, run_graph
from qstudio_nodes import Fragment
from qstudio_nodes.assemble import StageAssembler
from qstudio_nodes.library.primitives import qft

pytestmark = pytest.mark.slow


def result(run: dict[str, Any], node: str, port: str) -> Any:
    return next(r["value"] for r in run["results"] if r["node"] == node and r["port"] == port)


def test_1_vqc_trains_and_grover_amplifies_its_positives(graph: Any) -> None:
    events: list[dict[str, Any]] = []
    run = run_graph(graph("vqc_grover"), RunConfig(backends=["aer_statevector"]), emit=events.append)
    stages = {s["id"]: s for s in run["stages"]}
    assert [s["engine"] for s in run["stages"]] == ["hybrid", "hybrid", "quantum"]
    weights = stages["s0"]["outputs"]["vqc.weights"]
    assert weights["accuracy"] >= 0.9
    positives = stages["s1"]["outputs"]["c2o.positives"]
    assert 1 <= len(positives) <= 4  # M <= N/4 so Grover can amplify
    counts = result(run, "m", "counts")
    p_marked = sum(counts.get(b, 0) for b in positives) / sum(counts.values())
    assert p_marked >= 0.8 and p_marked > 2 * len(positives) / 16
    # every hand-off is an explicit, logged execution boundary
    boundaries = [e["message"] for e in events if e["type"] == "boundary"]
    assert any("vqc.weights → s1:c2o.weights" in b for b in boundaries)
    assert any("c2o.oracle → s2:search.oracle (Oracle)" in b for b in boundaries)
    assert any(e["type"] == "log" and "training accuracy" in e["message"] for e in events)


def test_vqc_training_is_bounded_in_the_ir(graph: Any) -> None:
    ir = PythonBuildFactory().build(graph("vqc_grover"))
    assert ir.stages[0]["bounds"] == {"max_iters": 150, "optimizer": "cobyla"}


@pytest.mark.parametrize("name", ["shor_iqft_composite", "shor_nested_composites"])
def test_2_shor_factors_15_with_composite_iqft(graph: Any, name: str) -> None:
    run = run_graph(graph(name), RunConfig(backends=["aer_shots"]))
    factors = result(run, "shor", "factors")
    assert factors["factors"] == [3, 5] and factors["order"] == 4


def test_4_nested_composite_slot_matches_reference(graph: Any) -> None:
    ir = PythonBuildFactory().build(graph("shor_nested_composites"))
    assert "wrap/core/inv" in ir.data["nodes"]
    assert ir.data["nodes"]["shor"]["operands"] == {"iqft": {"sub": "wrap/core/inv"}}
    frag = StageAssembler(ir.data).assemble(ir.stages[0]).fragment
    (iqft_sub,) = [f for name, f in frag.subs.items() if name.endswith("__iqft")]
    assert iqft_sub.to_json() == qft(8, inverse=True).to_json()
    plain = PythonBuildFactory().build({"nodes": [{"id": "shor", "type": "shor", "params": {"a": 7}}], "edges": []})
    plain_frag = StageAssembler(plain.data).assemble(plain.stages[0]).fragment
    assert [o for o in frag.ops] == [o for o in plain_frag.ops]
    assert isinstance(iqft_sub, Fragment)
