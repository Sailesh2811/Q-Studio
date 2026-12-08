"""pytest-benchmark suite (regression tracking):

    uv run pytest bench --benchmark-only            # python implementation
    uv sync --extra native && uv run pytest bench --benchmark-only   # + native
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

import pytest

from graphs import SUITE
from qstudio_build import get_build_factory

FACTORIES = sorted(ep.name for ep in entry_points(group="qstudio.build_factory"))


@pytest.mark.parametrize("factory", FACTORIES)
@pytest.mark.parametrize("case", list(SUITE))
def test_build(benchmark: Any, factory: str, case: str) -> None:
    f = get_build_factory(factory)
    graph = SUITE[case]()
    f.build(graph)  # warm-up
    ir = benchmark(f.build, graph)
    assert ir.data["schema"] == "qstudio-ir/v0.2"
