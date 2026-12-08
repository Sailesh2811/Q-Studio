"""Conformance suite: every Build Factory implementation must reproduce the golden IR.

Regenerate goldens (after an intentional IR change) with:
    QSTUDIO_UPDATE_GOLDEN=1 uv run pytest tests/conformance
"""

from __future__ import annotations

import json
import os
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import pytest

from conftest import GRAPHS
from qstudio_build import BuildError, get_build_factory

GOLDEN = Path(__file__).parent / "golden"
FACTORIES = sorted(ep.name for ep in entry_points(group="qstudio.build_factory"))
GRAPH_NAMES = sorted(p.stem for p in GRAPHS.glob("*.json"))


@pytest.mark.parametrize("factory", FACTORIES)
@pytest.mark.parametrize("name", GRAPH_NAMES)
def test_golden_ir(factory: str, name: str) -> None:
    graph: dict[str, Any] = json.loads((GRAPHS / f"{name}.json").read_text())
    try:
        produced = json.loads(get_build_factory(factory).build(graph).to_json())
    except BuildError as exc:
        produced = {"errors": [d.to_json() for d in exc.diagnostics]}
    path = GOLDEN / f"{name}.json"
    if os.environ.get("QSTUDIO_UPDATE_GOLDEN") and factory == "python":
        path.write_text(json.dumps(produced, indent=2, sort_keys=True) + "\n")
    assert path.exists(), f"missing golden {path.name}; run with QSTUDIO_UPDATE_GOLDEN=1"
    assert produced == json.loads(path.read_text())
