"""Acceptance test 3: an oracle built in the micro composer drives Grover."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_exec import RunConfig, run_graph

pytestmark = pytest.mark.slow


@pytest.mark.parametrize("backend", ["aer_statevector", "aer_shots"])
def test_3_composer_oracle_finds_marked_item(graph: Any, backend: str) -> None:
    run = run_graph(graph("custom_oracle_grover"), RunConfig(backends=[backend]))
    counts = next(r["value"] for r in run["results"] if r["node"] == "m")
    assert max(counts, key=counts.get) == "1011"
    assert counts["1011"] / sum(counts.values()) > 0.9  # 3 iterations on N=16: ~0.96
