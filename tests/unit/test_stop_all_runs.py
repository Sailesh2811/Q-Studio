"""Stop all simulations: one call ends every queued or running simulator run of the caller's (POST /runs/stop-all),
which frees the plan's concurrent-run places at once. Real-hardware runs and other people's runs are left alone."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from qstudio_api import batteries as bat

from qstudio_api.main import app, store

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[2]
BV = json.loads((ROOT / "templates" / "workflows" / "bernstein-vazirani.qstudio.json").read_text())["graph"]


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")


def login() -> tuple[dict[str, str], dict[str, Any]]:
    body = client.post("/auth/dev/login", json={"email": f"stop-{uuid.uuid4().hex[:8]}@example.com"}).json()
    h = {"Authorization": f"Bearer {body['token']}"}
    return h, client.get("/me", headers=h).json()


def row(me: dict[str, Any], status: str, backends: list[str], user: str | None = None) -> str:
    run_id = f"stop-{uuid.uuid4().hex}"
    store.create({"id": run_id, "created": time.time(), "status": status, "ir_hash": "h", "org_id": me["org_id"],
                  "user_id": user or me["user"]["id"], "backends": backends})
    return run_id


def status(run_id: str) -> str:
    return store.get(run_id)["status"]  # type: ignore[index]


def test_stop_all_cancels_my_queued_and_stuck_simulations(dev: None) -> None:
    h, me = login()
    queued = row(me, "queued", ["aer_shots"])
    stuck = row(me, "running", ["menos"])  # only the row says running: no worker holds it
    done = row(me, "succeeded", ["aer_shots"])
    r = client.post("/runs/stop-all", headers=h)
    assert r.status_code == 200, r.text
    assert sorted(r.json()["stopped"]) == sorted([queued, stuck])
    assert status(queued) == "cancelled" and status(stuck) == "cancelled" and status(done) == "succeeded"
    # Nothing left to stop: a second press is a no-op, not an error.
    assert client.post("/runs/stop-all", headers=h).json() == {"stopped": [], "stopping": [], "skipped_hardware": 0}


def test_stop_all_leaves_hardware_and_other_peoples_runs(dev: None) -> None:
    h, me = login()
    qpu = row(me, "queued", ["ibm_runtime"])
    mixed = row(me, "queued", ["aer_shots", "ibm_runtime"])
    theirs = row(me, "queued", ["aer_shots"], user="u-someone-else")
    body = client.post("/runs/stop-all", headers=h).json()
    assert body["stopped"] == [] and body["skipped_hardware"] == 2
    assert status(qpu) == status(mixed) == status(theirs) == "queued"


def test_stop_all_needs_sign_in(dev: None) -> None:
    assert client.post("/runs/stop-all").status_code == 401


@pytest.fixture
def metered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    for name in ("batteries", "plans"):
        path = tmp_path / f"{name}.yaml"
        path.write_text(yaml.safe_dump(yaml.safe_load((ROOT / "config" / f"{name}.yaml").read_text())))
        monkeypatch.setenv(f"QSTUDIO_{name.upper()}_CONFIG", str(path))
    bat.config.cache_clear()
    yield
    bat.config.cache_clear()


def finished(run_id: str, h: dict[str, str]) -> dict[str, Any]:
    for _ in range(1200):
        rec = client.get(f"/runs/{run_id}", headers=h).json()
        if rec["status"] in ("succeeded", "failed", "cancelled", "blocked"):
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_a_run_blocked_by_the_concurrency_limit_offers_the_switch_and_it_frees_the_places(metered: Any) -> None:
    h, me = login()
    limit = int(bat.Batteries(store).perks(me["org_id"])["concurrent_runs"])
    stuck = [row(me, "queued", ["aer_shots"]) for _ in range(limit)]  # as if no worker ever picked them up
    # The web app always runs the checks; the Cost gate is where the limit stops it, with the switch offered.
    first = client.post("/runs", json={"graph": BV, "backends": ["aer_shots"], "no_cache": True, "checks": True}, headers=h)
    assert first.status_code == 200, first.text
    blocked = finished(first.json()["run_id"], h)
    assert blocked["status"] == "blocked" and blocked["checks"]["blocked"]["stage"] == "cost"
    assert [o["action"] for o in blocked["checks"]["blocked"]["options"]] == ["stop_simulations"]
    assert sorted(client.post("/runs/stop-all", headers=h).json()["stopped"]) == sorted(stuck)
    again = client.post("/runs", json={"graph": BV, "backends": ["aer_shots"], "no_cache": True, "checks": True}, headers=h)
    assert again.status_code == 200, again.text
    assert finished(again.json()["run_id"], h)["status"] == "succeeded"
