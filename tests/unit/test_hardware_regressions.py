"""Phase 2.5 M3: regression tests for the hardware-path bugs of docs/release/BUG_TRIAGE.md.

Each test here was written first and run against the base commit (2efe6a0), where it failed; the failure
is recorded in docs/release/BUG_TRIAGE.md next to the fix. All offline: the QPU is ``hwkit.FakeQPU`` (Aer
underneath) or IBM Runtime on recorded jobs (``hwkit.fake_ibm``).

* BT-01: a variational loop on a billable QPU was estimated at 0 batteries.
* BT-02: QPU work of a stage that failed, was cancelled or paused was never charged.
* BT-03: cancelling a run did not cancel the IBM job, and the result wait had no limit.
* BT-09: a paused QPU loop could not be resumed (resume could not carry the cost confirmation).
* BT-11: the QPU estimate covered only the first QPU backend of a run.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT
from hwkit import FakeQPU, fake_ibm, register  # noqa: F401  (fake_ibm is a fixture)
from qstudio_api import batteries as bat
from qstudio_api.main import app, batteries, runs
from qstudio_build import get_build_factory
from qstudio_exec import RunCancelled, RunConfig, RunError, RunPaused, Runner
from qstudio_build import IRDocument

client = TestClient(app)
GRAPHS = ROOT / "tests" / "fixtures" / "graphs"
CONFIG = ROOT / "config"


def graph(name: str) -> dict[str, Any]:
    return json.loads((GRAPHS / f"{name}.json").read_text())


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Dev auth with Batteries on; returns a helper to edit the YAML config for this test."""
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    files = {"batteries": yaml.safe_load((CONFIG / "batteries.yaml").read_text()), "plans": yaml.safe_load((CONFIG / "plans.yaml").read_text())}

    def configure(edit: Any = None) -> dict[str, Any]:
        if edit:
            edit(files)
        for name, data in files.items():
            path = tmp_path / f"{name}.yaml"
            path.write_text(yaml.safe_dump(data))
            monkeypatch.setenv(f"QSTUDIO_{name.upper()}_CONFIG", str(path))
        bat.config.cache_clear()
        return files

    configure()
    yield configure
    bat.config.cache_clear()


def pro_admin(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, str], dict[str, Any]]:
    """A signed-in platform admin whose org is on the pro plan (QPU access)."""
    email = f"admin-{uuid.uuid4().hex[:6]}@example.com"
    body = client.post("/auth/dev/login", json={"email": email}).json()
    h = {"Authorization": f"Bearer {body['token']}"}
    me = client.get("/me", headers=h).json()
    monkeypatch.setenv("QSTUDIO_ADMINS", email)
    assert client.put(f"/admin/orgs/{me['org_id']}/plan", json={"plan": "pro"}, headers=h).status_code == 200
    return h, me


def per_second(f: dict[str, Any]) -> None:
    f["batteries"]["qpu"]["usd_per_battery"] = 0.10
    f["batteries"]["qpu"]["vendors"]["ibm_runtime"].update({"price_per_second_usd": 1.60, "price_per_shot_usd": None, "price_per_task_usd": None})


# -- BT-01 ---------------------------------------------------------------------------------------------------


def test_bt01_a_variational_loop_on_a_billable_qpu_is_never_estimated_at_zero(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    on(per_second)
    h, _ = pro_admin(monkeypatch)
    body = {"graph": graph("vqe_demo"), "backends": ["ibm_runtime"], "conditions": {"ibm_runtime": {"shots": 1000}}}
    r = client.post("/runs", json=body, headers=h)
    # Refused before it starts: to confirm (409), or (with the loop now priced) over the battery level (402).
    assert r.status_code in (402, 409), r.text
    drain = r.json()["detail"]["drain"]
    assert drain["micro"] > 0, f"a hybrid loop on IBM was estimated at {drain['micro']} micro-batteries: {drain['basis']}"
    assert drain["exact"] is False
    # 200 iterations × 1 evaluation (COBYLA) × 3 observables + 1 = 601 jobs, capped at the server's per-run caps.
    assert "601 jobs" in drain["basis"] and drain["jobs"] == 200


# -- BT-11 ---------------------------------------------------------------------------------------------------


def test_bt11_the_estimate_covers_every_qpu_backend_of_a_run(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    register(monkeypatch, "fake_qpu", FakeQPU)

    def prices(f: dict[str, Any]) -> None:
        f["batteries"]["qpu"]["usd_per_battery"] = 0.10
        f["batteries"]["qpu"]["vendors"]["ibm_runtime"].update({"price_per_second_usd": None, "price_per_shot_usd": 0.0005, "price_per_task_usd": 0.30})
        f["batteries"]["qpu"]["vendors"]["fake_qpu"] = {"price_per_second_usd": None, "price_per_shot_usd": None, "price_per_task_usd": 1.00, "source": "test"}

    on(prices)
    h, _ = pro_admin(monkeypatch)
    body = {
        "graph": graph("two_stage_bridge"),
        "backends": ["ibm_runtime"],
        "stage_backends": {"s1": "fake_qpu"},
        "conditions": {"ibm_runtime": {"shots": 1000}, "fake_qpu": {"shots": 100}},
    }
    r = client.post("/runs", json=body, headers=h)
    assert r.status_code == 409, r.text
    drain = r.json()["detail"]["drain"]
    # s0 on IBM: (0.30 + 1000 × 0.0005) × 1.2 / 0.10 = 9.6; s1 on fake_qpu: 1.00 × 1.2 / 0.10 = 12.0.
    assert drain["micro"] == 21_600_000, drain


# -- BT-02 ---------------------------------------------------------------------------------------------------


def _ir(g: dict[str, Any]) -> IRDocument:
    return get_build_factory().build(g)


def test_bt02_qpu_work_of_a_failed_stage_is_metered(monkeypatch: pytest.MonkeyPatch) -> None:
    register(monkeypatch, "fake_qpu", FakeQPU)
    monkeypatch.setattr(FakeQPU, "fail_after", 0)
    metered: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    runner = Runner(_ir(graph("grover_builtin")), RunConfig(backends=["fake_qpu"]), meter=lambda stage, backend, usage: metered.append((stage, usage)))
    with pytest.raises(RunError):
        runner.run()
    assert metered, "the failed stage's QPU job was never metered"
    stage, usage = metered[0]
    assert usage and usage["tasks"] == 1 and usage["billable"] and stage.get("failed")


@pytest.mark.parametrize("stop", ["cancel", "pause"])
def test_bt02_qpu_work_of_a_cancelled_or_paused_loop_is_metered(monkeypatch: pytest.MonkeyPatch, stop: str) -> None:
    register(monkeypatch, "fake_qpu", FakeQPU)
    metered: list[dict[str, Any] | None] = []
    g = {"nodes": [{"id": "v", "type": "vqe", "params": {"n": 2, "hamiltonian": [[1.0, "ZZ"]], "max_iters": 50}}], "edges": []}

    def asked() -> bool:
        return bool(FakeQPU.made) and FakeQPU.made[-1].jobs >= 4

    runner = Runner(
        _ir(g), RunConfig(backends=["fake_qpu"]),
        meter=lambda stage, backend, usage: metered.append(usage),
        should_cancel=asked if stop == "cancel" else None,
        should_pause=asked if stop == "pause" else None,
    )
    with pytest.raises(RunCancelled if stop == "cancel" else RunPaused):
        runner.run()
    assert metered and metered[0] and metered[0]["tasks"] >= 4, "the loop's QPU jobs before the stop were never metered"


# -- BT-03 ---------------------------------------------------------------------------------------------------


def test_bt03_cancelling_a_run_cancels_the_ibm_job(fake_ibm: Any) -> None:
    flag = {"cancel": False}
    fake_ibm.behaviour.update(done=False, on_submit=lambda job: flag.update(cancel=True))
    runner = Runner(_ir(graph("grover_builtin")), RunConfig(backends=["ibm_runtime"]), should_cancel=lambda: flag["cancel"])
    with pytest.raises(RunCancelled):
        runner.run()
    assert len(fake_ibm.jobs) == 1 and fake_ibm.jobs[0].cancel_calls == 1


def test_bt03_the_result_wait_times_out_and_cancels_the_job(fake_ibm: Any) -> None:
    from qstudio_exec.hardware import Caps, HardwareControl

    fake_ibm.behaviour.update(done=False)
    config = RunConfig(backends=["ibm_runtime"])
    config.hardware = HardwareControl(caps=Caps(result_timeout_s=0.3, poll_interval_s=0.05))
    t0 = time.monotonic()
    with pytest.raises(RunError, match="timed out"):
        Runner(_ir(graph("grover_builtin")), config).run()
    assert time.monotonic() - t0 < 10
    assert fake_ibm.jobs[0].cancel_calls == 1


# -- BT-09 ---------------------------------------------------------------------------------------------------


def test_bt09_a_paused_qpu_loop_can_be_resumed_with_its_confirmation(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    on(per_second)
    h, me = pro_admin(monkeypatch)
    batteries.grant(me["org_id"], 10_000, "hardware test", "test")
    g = {"nodes": [{"id": "v", "type": "vqe", "params": {"n": 2, "hamiltonian": [[1.0, "ZZ"]], "max_iters": 3}}], "edges": []}
    ir = _ir(g)
    run_id = f"r-{uuid.uuid4().hex[:12]}"
    runs.store.create({
        "id": run_id, "created": time.time(), "status": "paused", "ir_hash": ir.content_hash, "backends": ["ibm_runtime"], "graph": g, "ir": ir.data,
        "config": {"backends": ["ibm_runtime"], "conditions": {"ibm_runtime": {"shots": 100}}, "stage_backends": {}},
        "org_id": me["org_id"], "user_id": me["user"]["id"], "checkpoint": {"s0": {"x": [0.1] * 8, "i": 1}}, "events": [],
    })
    first = client.post(f"/runs/{run_id}/resume", headers=h)
    assert first.status_code == 409 and first.json()["detail"]["code"] == "confirm_drain", first.text
    drain = first.json()["detail"]["drain"]["micro"]
    made = client.post("/hardware/approvals", json={"run_id": run_id, "confirm_drain": drain}, headers={**h, "X-QStudio-User-Action": "approve-hardware"})
    approval = made.json().get("approval_id") if made.status_code == 200 else None
    r = client.post(f"/runs/{run_id}/resume", json={"confirm_drain": drain, "approval_id": approval}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "queued"
    client.post(f"/runs/{run_id}/cancel", headers=h)
    runs.wait(run_id, 60)
