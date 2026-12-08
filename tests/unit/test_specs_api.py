"""Phase 2.3 M2: specs through the API and in S0 (PLAN.md §3): versions, approvals, stale marks, lock checks."""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api.main import app, runs, specs
from qstudio_middleware import STAGE_IDS
from qstudio_middleware.spec import SpecError

client = TestClient(app)
UCCSD = json.loads((ROOT / "templates" / "workflows" / "vqe-h2-uccsd.qstudio.json").read_text())["graph"]


def wid() -> str:
    return f"wf-spec-{time.time_ns()}"


def make_spec(workflow_id: str, graph: dict[str, Any] = UCCSD) -> dict[str, Any]:
    draft = client.post(f"/workflows/{workflow_id}/spec/draft", json={"graph": graph}).json()
    assert draft["lock_check"] == []
    r = client.post(f"/workflows/{workflow_id}/spec", json={"doc": draft["draft"]})
    assert r.status_code == 200, r.text
    return r.json()


def run(graph: dict[str, Any], workflow_id: str, **body: Any) -> dict[str, Any]:
    r = client.post("/runs", json={"graph": graph, "backends": ["menos"], "workflow": {"id": workflow_id}, **body})
    assert r.status_code == 200, r.text
    rec = runs.wait(r.json()["run_id"], 300)
    assert rec is not None
    return rec


def s0(rec: dict[str, Any]) -> dict[str, Any]:
    return next(s for s in rec["middleware"]["stages"] if s["id"] == "s0_spec")


def test_versions_are_immutable_and_locked_changes_need_approval() -> None:
    w = wid()
    v1 = make_spec(w)
    assert v1["version"] == 1 and v1["actor"] == "user"
    new = copy.deepcopy(v1["doc"])
    new["system"]["electrons"] = 4
    r = client.post(f"/workflows/{w}/spec", json={"doc": new})
    assert r.status_code == 422 and "approval" in r.json()["detail"]
    preview = client.post(f"/workflows/{w}/spec/invalidation", json={"doc": new}).json()
    assert preview["locked_changes"] == ["system.electrons"]
    v2 = client.post(f"/workflows/{w}/spec", json={"doc": new, "approve_locked_changes": True, "reason": "a test"}).json()
    assert v2["version"] == 2 and v2["locked_changes"] == ["system.electrons"] and v2["approved_by"]
    got = client.get(f"/workflows/{w}/spec").json()
    assert [h["version"] for h in got["history"]] == [1, 2] and got["history"][0]["doc"]["system"]["electrons"] == 2
    assert client.get(f"/workflows/{w}/spec/diff", params={"a": 1, "b": 2}).json() == [{"field": "system.electrons", "old": 2, "new": 4}]
    # resaving identical content makes no new version
    assert client.post(f"/workflows/{w}/spec", json={"doc": new}).json()["version"] == 2


def test_automation_cannot_change_locked_fields() -> None:
    w = wid()
    v1 = make_spec(w)
    new = copy.deepcopy(v1["doc"])
    new["system"]["hamiltonian_hash"] = "pauli:" + "0" * 32
    for actor in ("automation",):
        with pytest.raises(SpecError, match="read-only"):
            specs.save("local", w, new, actor=actor, user_id=None, approve_locked_changes=True)
    assert specs.current("local", w)["version"] == 1


def test_a_locked_change_marks_earlier_runs_stale() -> None:
    w = wid()
    v1 = make_spec(w)
    rec = run(UCCSD, w, checks=True)
    new = copy.deepcopy(v1["doc"])
    new["system"]["electrons"] = 4
    preview = client.post(f"/workflows/{w}/spec/invalidation", json={"doc": new}).json()
    assert preview["runs"] == 1 and preview["tree"][0]["run"] == rec["id"]
    client.post(f"/workflows/{w}/spec", json={"doc": new, "approve_locked_changes": True})
    marks = client.get(f"/runs/{rec['id']}/stale").json()
    assert [m["cause"] for m in marks] == ["spec_version"] and "system.electrons" in marks[0]["reason"]


def test_s0_checks_the_locks_and_routes_to_the_node() -> None:
    w = wid()
    make_spec(w)
    ok = run(UCCSD, w, checks=True)
    assert s0(ok)["status"] == "passed" and "every locked field matches" in s0(ok)["summary"]
    bad = copy.deepcopy(UCCSD)
    vqe = next(n for n in bad["nodes"] if n["id"] == "vqe")
    vqe["params"]["hamiltonian"][1][0] = -vqe["params"]["hamiltonian"][1][0]  # one sign flipped
    rec = run(bad, w, checks=True)
    row = s0(rec)
    assert row["status"] == "failed" and row["mode"] == "warn" and row["blocking"] is False  # warn (Phase 2.4 Part 0): recorded, not blocking
    item = next(i for i in row["items"] if i["check"] == "spec_lock")
    assert (item["node"], item["field"]) == ("vqe", "system.hamiltonian_hash") and item["expected"] != item["actual"]
    assert rec["status"] == "succeeded"


def test_checks_off_records_the_spec_without_checking_it() -> None:
    w = wid()
    make_spec(w)
    bad = copy.deepcopy(UCCSD)
    next(n for n in bad["nodes"] if n["id"] == "ans")["params"]["electrons"] = 1
    row = s0(run(bad, w))
    assert row["status"] == "passed" and "skipped by user setting" in row["summary"]


def test_enforce_mode_blocks_a_lock_violation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    policy = yaml.safe_load((ROOT / "config" / "middleware.yaml").read_text())
    policy["stages"]["s0_spec"] = "enforce"
    f = tmp_path / "middleware.yaml"
    f.write_text(yaml.safe_dump(policy))
    monkeypatch.setenv("QSTUDIO_MIDDLEWARE_CONFIG", str(f))
    w = wid()
    make_spec(w)
    bad = copy.deepcopy(UCCSD)
    next(n for n in bad["nodes"] if n["id"] == "ans")["params"]["electrons"] = 1
    rec = run(bad, w, checks=True)
    assert rec["status"] == "blocked" and rec["checks"]["blocked"]["reason"] == "stage_enforced"
    assert rec["middleware"]["blocked"]["stage"] == "s0_spec" and rec["middleware"]["route"]["field"] == "system.electrons"
    assert [s["status"] for s in rec["middleware"]["stages"]][1:] == ["skipped"] * (len(STAGE_IDS) - 1)


def test_a_workflow_without_a_spec_is_a_normal_answer() -> None:
    """No spec yet is the usual state: 200 with current None (a 404 logged a console error on every run)."""
    w = wid()
    r = client.get(f"/workflows/{w}/spec")
    assert r.status_code == 200 and r.json() == {"current": None, "history": []}
