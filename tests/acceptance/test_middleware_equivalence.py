"""Phase 2.3 M1, condition C1: every template runs identically on the legacy pipeline and the Middleware.

Same IR, same compile output, same check verdicts, same run-log events and the
same results (only timings and ids differ); plus the stage report's own
promises: all ten stages listed, nothing shown as run that did not run.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest

from conftest import ROOT
from qstudio_middleware import STAGE_IDS

pytestmark = pytest.mark.slow

_spec = importlib.util.spec_from_file_location("middleware_equivalence", ROOT / "scripts" / "middleware_equivalence.py")
assert _spec and _spec.loader
eq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eq)

ALL = sorted((ROOT / "templates" / "workflows").glob("*.qstudio.json"))
#: Physics templates are classical and long (up to ~25 minutes for two runs of a 3D cavity): every one runs with
#: QSTUDIO_EQUIVALENCE_PHYSICS=1 (run for the milestone and recorded in docs/middleware/PLAN.md); by default, one.
PHYSICS_SAMPLE = "mp-channel-mixing-reaction"
TEMPLATES = [p for p in ALL if not p.name.startswith("mp-") or os.environ.get("QSTUDIO_EQUIVALENCE_PHYSICS") == "1" or p.name.startswith(PHYSICS_SAMPLE)]


def _backend(doc: dict[str, Any]) -> list[str]:
    return [(doc.get("backends") or ["menos"])[0]]


def _stage_report_is_honest(rec: dict[str, Any]) -> None:
    report = rec["middleware"]
    assert [s["id"] for s in report["stages"]] == list(STAGE_IDS)
    for s in report["stages"]:
        if s["status"] != "passed":
            assert s["reason"], s
    by = {s["id"]: s for s in report["stages"]}
    if rec["status"] == "blocked":
        assert report["blocked"] is not None
    else:
        assert by["s7_execute"]["status"] == "passed"
        assert by["s1_gates"]["status"] != "failed", by["s1_gates"]["reason"]  # zero false positives (PLAN.md §15 C2)
    for sid in ("s8_post", "s9_provenance"):  # they run when the run ends (middleware_post, the provenance bundle)
        assert by[sid]["status"] == "skipped" and by[sid]["skip"] in ("not_applicable", "stopped")
    for sid in ("s2_load", "s3_compress", "s5_suppress"):
        assert by[sid]["status"] in ("passed", "skipped"), by[sid]


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.name.removesuffix(".qstudio.json"))
def test_template_runs_identically_on_both_hosts(path: Path) -> None:
    doc = json.loads(path.read_text())
    # A physics solve can run for many minutes (a 3D cavity, a placement sweep): wait for it to end.
    eq.RUN_TIMEOUT = float(os.environ.get("QSTUDIO_EQUIVALENCE_TIMEOUT") or (3600.0 if path.name.startswith("mp-") else 600.0))
    diffs, legacy, middleware = eq.compare(doc["graph"], _backend(doc), no_cache=True)
    assert not diffs, "\n".join(diffs[:20])
    assert legacy.get("middleware") is None
    _stage_report_is_honest(middleware)


def test_cached_checks_are_reused_identically() -> None:
    doc = json.loads((ROOT / "templates" / "workflows" / "bernstein-vazirani.qstudio.json").read_text())
    graph = {**doc["graph"], "name": "equivalence-cached"}
    eq.compare(graph, _backend(doc), no_cache=True)  # fills the check cache (both hosts share it)
    diffs, legacy, middleware = eq.compare(graph, _backend(doc), no_cache=False)
    assert not diffs, "\n".join(diffs[:20])
    assert legacy["checks"]["cached"] is True and middleware["checks"]["cached"] is True
    by = {s["id"]: s for s in middleware["middleware"]["stages"]}
    assert by["s1_gates"]["cached"] and by["s4_compile"]["cached"]


def test_a_fidelity_target_compiles_identically() -> None:
    doc = json.loads((ROOT / "templates" / "workflows" / "bernstein-vazirani.qstudio.json").read_text())
    diffs, legacy, _ = eq.compare(doc["graph"], ["aer_noisy"], no_cache=True, fidelity_target=0.5)
    assert not diffs, "\n".join(diffs[:20])
    assert legacy["checks"]["compile"]["target"] == 0.5


def test_a_blocked_run_blocks_identically() -> None:
    graph = {
        "schema": "qstudio-graph/v0.3",
        "name": "equivalence-unbound",
        "nodes": [
            {"id": "c", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0}]}], "symbols": {"theta": 1}}},
            {"id": "m", "type": "measure"},
        ],
        "edges": [{"id": "e", "source": "c", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }
    diffs, legacy, middleware = eq.compare(graph, ["aer_shots"], no_cache=True)
    assert not diffs, "\n".join(diffs[:20])
    assert legacy["status"] == middleware["status"] == "blocked"
    report = middleware["middleware"]
    assert report["blocked"]["stage"] == "s1_gates" and report["route"]["node"] == "c"
    assert all(s["skip"] == "stopped" for s in report["stages"][2:])
