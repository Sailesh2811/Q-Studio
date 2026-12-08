"""Acceptance test 6: the same graph produces an identical IR hash."""

from __future__ import annotations

import json
import random
import subprocess
import sys
from typing import Any

import pytest

from conftest import GRAPHS
from qstudio_build import PythonBuildFactory

NAMES = ["grover_builtin", "two_stage_bridge", "nested_composites", "qft_roundtrip"]


@pytest.mark.parametrize("name", NAMES)
def test_same_graph_same_bytes(graph: Any, name: str) -> None:
    a = PythonBuildFactory().build(graph(name))
    b = PythonBuildFactory().build(graph(name))
    assert a.to_json() == b.to_json()
    assert a.content_hash == b.content_hash


@pytest.mark.parametrize("name", NAMES)
def test_order_and_ui_fields_do_not_matter(graph: Any, name: str) -> None:
    base = PythonBuildFactory().build(graph(name)).content_hash
    rng = random.Random(7)
    for _ in range(5):
        g = graph(name)
        rng.shuffle(g["nodes"])
        rng.shuffle(g["edges"])
        for n in g["nodes"]:
            n["position"] = {"x": rng.random(), "y": rng.random()}
            n.setdefault("params", {})
            n["params"] = dict(reversed(list(n["params"].items())))
        for e in g["edges"]:
            e["id"] = f"edge-{rng.random()}"
        assert PythonBuildFactory().build(g).content_hash == base


def test_fresh_process_same_hash(graph: Any) -> None:
    code = (
        "import json,sys;from qstudio_build import PythonBuildFactory;"
        f"g=json.load(open({str(GRAPHS / 'two_stage_bridge.json')!r}));"
        "print(PythonBuildFactory().build(g).content_hash)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()
    assert out == PythonBuildFactory().build(graph("two_stage_bridge")).content_hash


def test_semantic_change_changes_hash(graph: Any) -> None:
    a = graph("grover_builtin")
    b = graph("grover_builtin")
    b["nodes"][0]["params"]["marked"] = ["110"]
    assert PythonBuildFactory().build(a).content_hash != PythonBuildFactory().build(b).content_hash


def test_hash_covers_canonical_body(graph: Any) -> None:
    from qstudio_build.canonical import content_hash

    ir = PythonBuildFactory().build(graph("nested_composites"))
    body = {k: v for k, v in json.loads(ir.to_json()).items() if k != "content_hash"}
    assert content_hash(body) == ir.content_hash
