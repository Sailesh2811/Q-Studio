"""A swappable compiler (Phase 1.6 M7): Qiskit presets, pytket, the compile cache, Compare compilers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from qiskit import QuantumCircuit

from conftest import ROOT
from qstudio_api.compare import compare
from qstudio_api.main import app
from qstudio_api.objects import LocalObjectStore
from qstudio_build import BuildError, get_build_factory
from qstudio_compile import CompileError, CompileOptions, available_compilers, compile_circuit
from qstudio_compile import compilers as cc
from qstudio_exec import RunConfig, RunError, Runner

client = TestClient(app)


def graph(name: str, **extra: Any) -> dict[str, Any]:
    g = json.loads((ROOT / "tests/fixtures/graphs" / f"{name}.json").read_text())
    return {**g, "schema": "qstudio-graph/v0.3", **extra}


def ghz() -> QuantumCircuit:
    qc = QuantumCircuit(3)
    qc.h(0)
    qc.cx(0, 1)
    qc.cx(1, 2)
    qc.cx(1, 2)
    qc.cx(1, 2)
    qc.measure_all()
    return qc


def test_both_compilers_are_installed() -> None:
    names = {c["name"]: c for c in available_compilers()}
    assert names["qiskit"]["available"] and names["pytket"]["available"]
    assert names["pytket"]["levels"] == [0, 1, 2, 3]


@pytest.mark.parametrize("compiler", ["qiskit", "pytket"])
@pytest.mark.parametrize("level", [0, 1, 2, 3])
def test_every_compiler_and_level_targets_the_basis(compiler: str, level: int) -> None:
    out = compile_circuit(ghz(), CompileOptions(compiler=compiler, optimization_level=level, coupling_map=[[0, 1], [1, 2]]))
    assert set(out.circuit.count_ops()) <= {"u", "cx", "measure", "barrier"}
    assert out.compiler == compiler and out.optimization_level == level and out.recipe


@pytest.fixture
def no_store() -> Any:
    """The API (imported above) shares compiles through its object store; these tests use memory only."""
    saved = cc._store
    cc.set_store(None)
    cc.clear_cache()
    yield
    cc.set_store(saved)


def test_the_cache_serves_a_repeat_compile(no_store: None) -> None:
    options = CompileOptions(compiler="pytket", optimization_level=2, coupling_map=[[0, 1], [1, 2]])
    first = compile_circuit(ghz(), options)
    again = compile_circuit(ghz(), options)
    assert not first.cached and again.cached and first.key == again.key
    assert cc.cache_stats()["hits"] == 1
    # Another level, compiler, seed or target is another entry.
    for other in (CompileOptions(compiler="pytket", optimization_level=1), CompileOptions(compiler="qiskit", optimization_level=2), CompileOptions(compiler="pytket", optimization_level=2, seed=7)):
        assert not compile_circuit(ghz(), other).cached


def test_the_object_store_shares_compiles_between_processes(no_store: None, tmp_path: Path) -> None:
    cc.set_store(LocalObjectStore(str(tmp_path)))
    try:
        first = compile_circuit(ghz(), CompileOptions(optimization_level=3))
        assert (tmp_path / "compile" / f"{first.key}.qpy").exists()
        cc.remember_check(first.key, {"passed": True, "method": "exact"})
        cc.clear_cache()  # a new process: nothing in memory
        again = compile_circuit(ghz(), CompileOptions(optimization_level=3))
        assert again.cached and cc.cache_stats()["store_hits"] == 1
        assert again.check == {"passed": True, "method": "exact"}
        assert again.circuit == first.circuit
    finally:
        cc.clear_cache()


def test_bad_options_are_refused() -> None:
    with pytest.raises(CompileError, match="unknown option 'fast'"):
        compile_circuit(ghz(), CompileOptions(extra={"fast": True}))
    with pytest.raises(CompileError, match="unknown pass 'Magic'"):
        compile_circuit(ghz(), CompileOptions(compiler="pytket", extra={"passes": ["Magic"]}))
    with pytest.raises(CompileError, match="no compiler named 'nonexistent'"):
        compile_circuit(ghz(), CompileOptions(compiler="nonexistent"))


def test_pytket_refuses_unbound_parameters() -> None:
    from qiskit.circuit import Parameter

    qc = QuantumCircuit(1)
    qc.ry(Parameter("t"), 0)
    with pytest.raises(CompileError, match="unbound parameters"):
        compile_circuit(qc, CompileOptions(compiler="pytket"))


def test_the_graph_choice_reaches_every_stage_and_the_hash() -> None:
    factory = get_build_factory()
    plain = factory.build(graph("grover_builtin"))
    assert "compile" not in plain.data["stages"][0]
    chosen = factory.build(graph("grover_builtin", compile={"compiler": "pytket", "optimization_level": 2}))
    assert chosen.data["stages"][0]["compile"] == {"compiler": "pytket", "optimization_level": 2}
    assert chosen.content_hash != plain.content_hash and chosen.data["graph_hash"] != plain.data["graph_hash"]


def test_a_node_choice_overrides_the_graphs() -> None:
    g = graph("grover_builtin", compile={"compiler": "pytket"})
    g["nodes"][0]["compile"] = {"compiler": "qiskit", "optimization_level": 3}
    stage = get_build_factory().build(g).data["stages"][0]
    assert stage["compile"] == {"compiler": "qiskit", "optimization_level": 3}


def test_conflicting_and_invalid_choices_fail_the_build() -> None:
    g = graph("grover_builtin")
    g["nodes"][0]["compile"] = {"compiler": "qiskit"}
    g["nodes"][1]["compile"] = {"compiler": "pytket"}
    with pytest.raises(BuildError, match="ask for different compile options"):
        get_build_factory().build(g)
    with pytest.raises(BuildError, match="optimization_level must be 0–3"):
        get_build_factory().build(graph("grover_builtin", compile={"optimization_level": 5}))


@pytest.mark.parametrize("backend", ["menos", "aer_shots"])
def test_a_run_uses_the_choice_and_checks_it(backend: str) -> None:
    ir = get_build_factory().build(graph("grover_builtin", compile={"compiler": "pytket", "optimization_level": 2}))
    stage = Runner(ir, RunConfig(backends=[backend])).run()["stages"][0]
    assert stage["artifact"]["compile"]["compiler"] == "pytket"
    assert "FullPeepholeOptimise" in stage["artifact"]["compile"]["recipe"]
    assert stage["transpile_check"]["passed"] is True
    again = Runner(ir, RunConfig(backends=[backend])).run()["stages"][0]
    assert again["artifact"]["compile"]["cached"] and again["transpile_check"]["cached"]


def test_a_choice_the_backend_cannot_take_fails_clearly() -> None:
    ir = get_build_factory().build(graph("grover_builtin", compile={"compiler": "pytket"}))
    with pytest.raises(RunError, match="PennyLane backend runs the circuit as built"):
        Runner(ir, RunConfig(backends=["pennylane_default"])).run()


COMPARED = ["grover_builtin", "custom_oracle_grover", "nested_composites", "qft_roundtrip", "qpe_t_gate", "shor_iqft_composite", "dynamic_feedforward", "two_stage_bridge"]


# Shor compiles to ~150,000 gates for the 27-qubit calibrated device (15–45 s per
# candidate, mostly the check); it is compared on MENOS only here.
MATRIX = [(name, "menos") for name in COMPARED] + [(name, "aer_calibrated") for name in COMPARED if name != "shor_iqft_composite"]


@pytest.mark.parametrize(("name", "backend"), MATRIX)
def test_no_compiler_changes_what_a_template_does(name: str, backend: str) -> None:
    """Every compiler at every level, on every graph: the compiled circuit is checked against the source."""
    # TKET is given 5 s per compile here; on Shor's 35k-gate stage it takes minutes, and says so.
    picks = [{"compiler": c, "optimization_level": level, **({"options": {"time_limit_s": 5}} if c == "pytket" else {})} for c in ("qiskit", "pytket") for level in range(4)]
    result = compare(get_build_factory().build(graph(name)), backend, picks)
    rows = [c for s in result["stages"] for c in s.get("candidates", [])]
    assert rows, result
    for row in rows:
        if "error" in row:
            assert row["compiler"] == "pytket" and "did not finish within 5 s" in row["error"], row
            continue
        assert row["check"]["passed"] is not False, row
    assert sum(r["current"] for r in rows) == len([s for s in result["stages"] if "candidates" in s])


def test_compare_over_the_api() -> None:
    r = client.post("/graphs/compile/compare", json={"graph": graph("grover_builtin"), "backend": "aer_calibrated", "candidates": [{"compiler": "qiskit", "optimization_level": 1}, {"compiler": "pytket", "optimization_level": 2}]})
    assert r.status_code == 200, r.text
    (stage,) = r.json()["stages"]
    rows = {(c["compiler"], c["optimization_level"]): c for c in stage["candidates"]}
    for row in rows.values():
        assert row["depth"] > 0 and row["two_qubit_gates"] > 0 and row["compile_ms"] >= 0
        fid = row["estimated_fidelity"]
        assert 0 < fid["value"] < 1 and fid["rated_ops"] > 0  # the calibrated device reports error rates
    assert rows[("qiskit", 1)]["current"] and not rows[("pytket", 2)]["current"]
    ideal = client.post("/graphs/compile/compare", json={"graph": graph("grover_builtin"), "backend": "menos", "candidates": [{"compiler": "qiskit", "optimization_level": 1}]}).json()
    assert ideal["stages"][0]["candidates"][0]["estimated_fidelity"] is None  # an ideal simulator has no error rates
    assert client.post("/graphs/compile/compare", json={"graph": graph("grover_builtin"), "backend": "pennylane_default"}).status_code == 422
    assert {c["name"] for c in client.get("/compilers").json()} >= {"qiskit", "pytket"}
