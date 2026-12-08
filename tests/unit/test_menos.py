"""MENOS as the default simulator: cross-checked against Aer, plans recorded, fallbacks visible."""

from __future__ import annotations

import json
from typing import Any

import pytest
from menos.qiskit.convert import convert_circuit
from qiskit import QuantumCircuit

from conftest import ROOT
from qstudio_exec import get_backend
from qstudio_exec.base import ConditionSet
from qstudio_exec.menos_backend import Infeasible, MenosBackend, max_threads, parse_plan, unsupported
from qstudio_exec.runner import RunConfig, run_graph

TEMPLATES = sorted(p.stem for p in (ROOT / "tests/fixtures/graphs").glob("*.json"))
SHOTS = 8192
# Total-variation distance between two 8192-shot samples of the same distribution
# stays well below this (≈ sqrt(outcomes / shots) / 2 for the templates' ≤ 16 outcomes).
TVD_BOUND = 0.05


def graph(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "tests/fixtures/graphs" / f"{name}.json").read_text())


def run(name: str, backend: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    res = run_graph(graph(name), RunConfig(backends=[backend], conditions={backend: {"shots": SHOTS, "seed": 11}}), emit=events.append)
    return res, events


def outputs(res: dict[str, Any]) -> dict[str, Any]:
    return {k: v for st in res["stages"] for k, v in (st.get("outputs") or {}).items()}


def tvd(a: dict[str, int], b: dict[str, int]) -> float:
    na, nb = sum(a.values()), sum(b.values())
    return 0.5 * sum(abs(a.get(k, 0) / na - b.get(k, 0) / nb) for k in set(a) | set(b))


def test_menos_is_the_default_backend() -> None:
    assert RunConfig().backends == ["menos"]


@pytest.mark.parametrize("name", TEMPLATES)
def test_every_template_agrees_with_aer(name: str) -> None:
    m, events = run(name, "menos")
    a, _ = run(name, "aer_shots")
    om, oa = outputs(m), outputs(a)
    assert om.keys() == oa.keys()
    for key, va in oa.items():
        vm = om[key]
        if isinstance(va, dict) and va and all(isinstance(x, int) for x in va.values()):
            assert tvd(vm, va) < TVD_BOUND, (key, vm, va)
        elif isinstance(va, dict) and isinstance(va.get("value"), float):
            # Optimised energies: both converge to the same minimum.
            assert vm["value"] == pytest.approx(va["value"], abs=0.05), key
    quantum = [s for s in m["stages"] if s["engine"] == "quantum"]
    for st in quantum:
        meta = st["metadata"]
        if meta.get("engine") == "menos":
            assert meta["plan"]["candidates"] and meta["plan"]["engine"], st["id"]
        else:
            assert meta["fallback_reason"] and any(e["type"] == "engine_fallback" for e in events)


def test_dynamic_circuits_fall_back_to_aer_with_the_reason() -> None:
    res, events = run("dynamic_feedforward", "menos")
    stage = next(s for s in res["stages"] if s["engine"] == "quantum")
    assert stage["metadata"]["engine"] == "aer"
    assert "classical control" in stage["metadata"]["fallback_reason"]
    fallback = [e for e in events if e["type"] == "engine_fallback"]
    assert fallback and "ran on Aer instead" in fallback[0]["message"]


def test_the_plan_names_the_engine_and_why_others_lost() -> None:
    import menos

    qc = QuantumCircuit(50, 50)
    qc.h(0)
    for i in range(49):
        qc.cx(i, i + 1)
    qc.measure(range(50), range(50))
    o = menos.RunOptions()
    o.shots = 100
    plan = parse_plan(menos.run(convert_circuit(qc), o).explain())
    by = {c["strategy"]: c for c in plan["candidates"]}
    assert by["direct_dense"]["feasible"] is False and "bytes" in by["direct_dense"]["reason"]
    assert sum(1 for c in plan["candidates"] if c.get("winner")) == 1
    assert plan["strategy"] and plan["exact"] is True
    assert plan["estimated"] and plan["actual"]["execute_s"] >= 0


def test_infeasible_jobs_say_why_and_what_to_change() -> None:
    qc = QuantumCircuit(40)
    for i in range(40):
        qc.t(i)
        qc.h(i)
    for i in range(40):
        qc.cx(i, (i * 7 + 3) % 40)
    backend = MenosBackend()
    with pytest.raises(Infeasible) as err:
        backend._run(convert_circuit(qc), backend._options(ConditionSet(), want_statevector=True), ConditionSet(), "statevector")
    msg = str(err.value)
    assert "no engine that fits" in msg and "16·2ⁿ bytes" in msg and "fewer qubits" in msg


def test_unsupported_circuits_are_recognised() -> None:
    reset = QuantumCircuit(1, 1)
    reset.h(0)
    reset.reset(0)
    reset.measure(0, 0)
    assert "reset" in (unsupported(reset) or "")
    mid = QuantumCircuit(2, 2)
    mid.measure(0, 0)
    mid.x(0)
    mid.measure(1, 1)
    assert "mid-circuit" in (unsupported(mid) or "")
    ok = QuantumCircuit(2, 2)
    ok.h(0)
    ok.cx(0, 1)
    ok.barrier()
    ok.measure([0, 1], [0, 1])
    assert unsupported(ok) is None


def test_an_identity_observable_is_exactly_one() -> None:
    from qstudio_compile import Artifact

    qc = QuantumCircuit(2)
    qc.h(0)
    qc.cx(0, 1)
    art = Artifact(stage_id="s0", sdk="qiskit", qasm3="", python_source="", native=qc, num_qubits=2)
    assert get_backend("menos").expectation(art, ["II", "ZZ", "XX"], {}, ConditionSet()) == pytest.approx([1.0, 1.0, 1.0])


def test_threads_follow_the_override(monkeypatch: pytest.MonkeyPatch) -> None:
    max_threads.cache_clear()
    monkeypatch.setenv("QSTUDIO_MENOS_THREADS", "3")
    assert max_threads() == 3
    max_threads.cache_clear()
