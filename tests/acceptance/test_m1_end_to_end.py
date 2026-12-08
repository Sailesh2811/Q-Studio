"""M1 end to end: graph -> Build Factory -> Qiskit -> Aer, incl. a classical boundary."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_exec import RunConfig, run_graph

pytestmark = pytest.mark.slow


def result(run: dict[str, Any], node: str, port: str) -> Any:
    return next(r["value"] for r in run["results"] if r["node"] == node and r["port"] == port)


@pytest.mark.parametrize("backend", ["aer_statevector", "aer_shots"])
def test_grover_builtin_oracle(graph: Any, backend: str) -> None:
    run = run_graph(graph("grover_builtin"), RunConfig(backends=[backend]))
    counts = result(run, "readout", "counts")
    total = sum(counts.values())
    assert max(counts, key=counts.get) == "101"
    assert counts["101"] / total > 0.85  # theory: 0.945


def test_bitstrings_bridge_runs_two_stages(graph: Any) -> None:
    events: list[dict[str, Any]] = []
    run = run_graph(graph("two_stage_bridge"), RunConfig(backends=["aer_shots"]), emit=events.append)
    assert [s["id"] for s in run["stages"]] == ["s0", "s1"]
    assert run["stages"][0]["outputs"]["m0.counts"] == {"110": 2048}
    counts = result(run, "m1", "counts")
    assert max(counts, key=counts.get) == "110"
    boundaries = [e for e in events if e["type"] == "boundary"]
    assert len(boundaries) == 1 and "s0:m0.counts → s1:bridge.bits" in boundaries[0]["message"]


def test_qft_roundtrip_identity(graph: Any) -> None:
    run = run_graph(graph("qft_roundtrip"), RunConfig(backends=["aer_shots"]))
    assert result(run, "m", "counts") == {"1011": 2048}


def test_nested_composite_diffuser_finds_marked(graph: Any) -> None:
    run = run_graph(graph("nested_composites"), RunConfig(backends=["aer_shots"]))
    assert result(run, "m", "counts") == {"10": 2048}  # 2-qubit Grover is exact


def test_noisy_simulator_still_amplifies(graph: Any) -> None:
    run = run_graph(graph("grover_builtin"), RunConfig(backends=["aer_noisy"]))
    counts = result(run, "readout", "counts")
    assert counts["101"] / sum(counts.values()) > 0.6
