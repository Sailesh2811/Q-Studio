"""Acceptance test 7: tests 1–3 give statistically matching results on Qiskit Aer and PennyLane."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_exec import RunConfig, run_graph

pytestmark = [pytest.mark.slow, pytest.mark.parity]

SHOTS = 8192
AER, PL = "aer_shots", "pennylane_default"


def counts(run: dict[str, Any], node: str) -> dict[str, int]:
    return next(r["value"] for r in run["results"] if r["node"] == node and r["port"] == "counts")


def tvd(a: dict[str, int], b: dict[str, int]) -> float:
    na, nb = sum(a.values()), sum(b.values())
    return 0.5 * sum(abs(a.get(k, 0) / na - b.get(k, 0) / nb) for k in set(a) | set(b))


def run(graph: dict[str, Any], backend: str) -> dict[str, Any]:
    return run_graph(graph, RunConfig(backends=[backend], conditions={backend: {"shots": SHOTS, "seed": 11}}))


def test_7_parity_vqc_grover(graph: Any) -> None:
    a, p = run(graph("vqc_grover"), AER), run(graph("vqc_grover"), PL)
    pos_a = a["stages"][1]["outputs"]["c2o.positives"]
    pos_p = p["stages"][1]["outputs"]["c2o.positives"]
    assert pos_a == pos_p  # both SDKs learn the same classifier
    assert tvd(counts(a, "m"), counts(p, "m")) < 0.05


def test_7_parity_shor(graph: Any) -> None:
    a, p = run(graph("shor_iqft_composite"), AER), run(graph("shor_iqft_composite"), PL)
    fa = next(r["value"] for r in a["results"] if r["port"] == "factors")
    fp = next(r["value"] for r in p["results"] if r["port"] == "factors")
    assert fa["factors"] == fp["factors"] == [3, 5]
    assert tvd(counts(a, "shor"), counts(p, "shor")) < 0.05


def test_7_parity_custom_oracle(graph: Any) -> None:
    a, p = run(graph("custom_oracle_grover"), AER), run(graph("custom_oracle_grover"), PL)
    ca, cp = counts(a, "m"), counts(p, "m")
    assert max(ca, key=ca.get) == max(cp, key=cp.get) == "1011"
    assert tvd(ca, cp) < 0.05
