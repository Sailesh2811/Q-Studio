"""The classical-side contract and IR v0.3 (Phase 1.6 M6)."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from conftest import ROOT
from qstudio import BitstringToInt, Graph, Grover, Measure
from qstudio_build import IR_SCHEMA, IRDocument, get_build_factory
from qstudio_build.migrate import upgrade_graph, upgrade_ir
from qstudio_exec import RunConfig, RunError, Runner, run_graph
from qstudio_exec.boundary import ContractError, check_value, decode, encode, serialize_output
from qstudio_nodes import default_registry


def decoder_graph(**params: Any) -> Graph:
    g = Graph("decode")
    s = g.add(Grover(n=3, marked=["101"]), "search")
    m = g.add(Measure(), "m")
    d = g.add(BitstringToInt(**params), "decode")
    g.connect(s.out, m["in"])
    g.connect(m.counts, d.counts)
    return g


def test_the_ir_carries_the_contract_and_every_boundary() -> None:
    ir = decoder_graph().build()
    assert ir["schema"] == IR_SCHEMA == "qstudio-ir/v0.4"
    contract = ir["nodes"]["decode"]["classical"]
    assert set(contract) == {"inputs", "outputs", "resources", "image", "deterministic", "loop_safe"}
    assert contract["image"] == "in-process" and contract["deterministic"] and contract["loop_safe"]
    (binding,) = ir["bindings"]
    assert binding["boundary"] == {"type": "measure_to_classical", "format": "json", "max_bytes": 1_000_000, "where": "same_worker"}
    hybrid = get_build_factory().build(json.loads((ROOT / "tests/fixtures/graphs/vqc_grover.json").read_text())).data
    assert {b["boundary"]["type"] for b in hybrid["bindings"]} == {"dataflow"}


def test_the_reference_classical_node_works_end_to_end() -> None:
    res = decoder_graph().run(backend="menos", shots=4000, seed=9)
    stage = res["stages"][-1]
    assert stage["engine"] == "classical" and stage["contract"]["image"] == "in-process"
    values = stage["outputs"]["decode.values"]
    assert values["most_likely"] == 5  # |101⟩
    assert values["integers"][0] == 5 and abs(sum(values["probabilities"]) - 1) < 1e-12
    parts = stage["boundary"]["values"]["parts"]
    assert parts["integers"]["format"] == parts["probabilities"]["format"] == "npy" and parts["most_likely"]["format"] == "json"


def test_signed_decoding() -> None:
    res = decoder_graph(signed=True).run(backend="menos", shots=1000, seed=9)
    assert res["stages"][-1]["outputs"]["decode.values"]["most_likely"] == -3  # 101 in two's complement


def test_a_node_that_breaks_its_contract_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    impl = default_registry().get("bitstring_to_int")
    monkeypatch.setattr(type(impl), "run_classical", lambda self, ctx: {"values": {"most_likely": 5, "integers": np.array([5.5]), "probabilities": np.array([1.0])}})
    with pytest.raises(RunError, match=r"classical contract: decode.values.integers: declared int64, got float64"):
        decoder_graph().run(backend="menos", shots=100)


def test_boundaries_are_size_limited() -> None:
    spec = {"name": "x", "dtype": "float64", "shape": [-1], "format": "npy"}
    serialize_output(np.zeros(10), spec, 1000, "x")
    with pytest.raises(ContractError, match="crosses a boundary limited to 1000"):
        serialize_output(np.zeros(1000), spec, 1000, "x")


@pytest.mark.parametrize(
    ("value", "fmt"),
    [({"00": 3, "11": 5}, "json"), (np.arange(6, dtype=np.int64).reshape(2, 3), "npy"), ({"a": [1, 2], "b": ["x", "y"]}, "arrow")],
)
def test_formats_round_trip(value: Any, fmt: str) -> None:
    back = decode(encode(value, fmt), fmt)
    if fmt == "arrow":
        assert back.to_pydict() == value
    elif fmt == "npy":
        assert np.array_equal(back, value) and back.dtype == value.dtype
    else:
        assert back == value


def test_shape_and_dtype_checks() -> None:
    check_value(np.zeros((2, 3)), {"dtype": "float64", "shape": [-1, 3]}, "v")
    with pytest.raises(ContractError, match="shape"):
        check_value(np.zeros((2, 4)), {"dtype": "float64", "shape": [-1, 3]}, "v")
    with pytest.raises(ContractError, match="counts"):
        check_value({"00": 1.5}, {"dtype": "counts"}, "v")


def test_a_stored_v02_ir_is_upgraded_and_still_runs() -> None:
    old = json.loads((ROOT / "tests/fixtures/ir/two_stage_bridge.v0.2.json").read_text())
    assert old["schema"] == "qstudio-ir/v0.2" and "boundary" not in old["bindings"][0]
    new = upgrade_ir(old)
    assert new["schema"] == IR_SCHEMA and new["upgraded_from"] == "qstudio-ir/v0.2"
    assert all(b["boundary"]["type"] == "measure_to_classical" for b in new["bindings"] if b["kind"] == "Counts")
    assert old["schema"] == "qstudio-ir/v0.2"  # the stored document is not modified
    # The runner upgrades on load: an old run re-runs.
    result = Runner(IRDocument(old), RunConfig(backends=["menos"])).run()
    assert result["stages"][-1]["outputs"]["m1.counts"]
    with pytest.raises(ValueError, match="unknown IR schema"):
        upgrade_ir({"schema": "qstudio-ir/v9"})


@pytest.mark.parametrize("schema", ["qstudio-graph/v0.1", "qstudio-graph/v0.2", "qstudio-graph/v0.3"])
def test_older_graphs_upgrade_to_the_same_ir(schema: str) -> None:
    g = json.loads((ROOT / "tests/fixtures/graphs/grover_builtin.json").read_text())
    assert upgrade_graph({**g, "schema": schema})["schema"] == "qstudio-graph/v0.3"
    hashes = {get_build_factory().build({**g, "schema": s}).content_hash for s in ("qstudio-graph/v0.1", "qstudio-graph/v0.2", schema)}
    assert len(hashes) == 1


def test_graph_compile_options_are_accepted() -> None:
    g = json.loads((ROOT / "tests/fixtures/graphs/grover_builtin.json").read_text())
    g = {**g, "schema": "qstudio-graph/v0.3", "compile": {"compiler": "qiskit", "optimization_level": 2}}
    assert run_graph(g, RunConfig(backends=["menos"]))["stages"]
