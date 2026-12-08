"""Acceptance test 8: switching the configured Build Factory changes no outputs.

Runs only when the opt-in native build is installed (`uv sync --extra native`);
otherwise it is reported as skipped, never silently passed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from importlib.metadata import entry_points

import pytest

from conftest import GRAPHS, ROOT

NATIVE = any(ep.name == "native" for ep in entry_points(group="qstudio.build_factory"))
pytestmark = pytest.mark.skipif(not NATIVE, reason="native Build Factory not installed (uv sync --extra native)")

SCRIPT = """
import json, sys
sys.path.insert(0, {bench!r})
from graphs import SUITE
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig, run_graph
f = get_build_factory()
out = {{"factory": f.name}}
for p in sorted({graphs!r}):
    out[p] = f.build(json.load(open(p))).content_hash
for name in ("mixed-1k", "chain-1k", "nested-200"):
    out[name] = f.build(SUITE[name]()).content_hash
g = json.load(open({run_graph!r}))
out["run"] = run_graph(g, RunConfig(backends=["aer_shots"], conditions={{"aer_shots": {{"shots": 256, "seed": 3}}}}))["results"]
print(json.dumps(out, sort_keys=True))
"""


def outputs(factory: str) -> dict:
    code = SCRIPT.format(
        bench=str(ROOT / "bench"),
        graphs=[str(p) for p in GRAPHS.glob("*.json")],
        run_graph=str(GRAPHS / "two_stage_bridge.json"),
    )
    env = {"QSTUDIO_BUILD_FACTORY": factory}
    import os

    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, **env}, check=True)
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_8_switching_python_native_changes_no_outputs() -> None:
    py, nat = outputs("python"), outputs("native")
    assert py.pop("factory") == "python" and nat.pop("factory") == "native"
    assert py == nat
