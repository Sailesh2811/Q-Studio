"""Phase 2.5 M7: under too much work the API answers 429 with a reason instead of piling runs up, and a dependency
that is off or down degrades only its own feature (hardware off:
the simulator works)."""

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

ROOT = Path(__file__).resolve().parents[2]
client = TestClient(app)
BV = json.loads((ROOT / "templates" / "workflows" / "bernstein-vazirani.qstudio.json").read_text())["graph"]


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    for name in ("batteries", "plans"):
        path = tmp_path / f"{name}.yaml"
        path.write_text(yaml.safe_dump(yaml.safe_load((ROOT / "config" / f"{name}.yaml").read_text())))
        monkeypatch.setenv(f"QSTUDIO_{name.upper()}_CONFIG", str(path))
    bat.config.cache_clear()
    yield
    bat.config.cache_clear()


def login() -> tuple[dict[str, str], dict[str, Any]]:
    body = client.post("/auth/dev/login", json={"email": f"bp-{uuid.uuid4().hex[:8]}@example.com"}).json()
    h = {"Authorization": f"Bearer {body['token']}"}
    return h, client.get("/me", headers=h).json()


def wait(run_id: str, h: dict[str, str] | None = None) -> dict[str, Any]:
    for _ in range(1200):
        rec = client.get(f"/runs/{run_id}", headers=h or {}).json()
        if rec["status"] in ("succeeded", "failed", "cancelled", "blocked"):
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_a_burst_over_the_concurrency_cap_is_answered_429_and_does_not_pile_up(on: Any) -> None:
    h, me = login()
    limit = int(bat.Batteries(store).perks(me["org_id"])["concurrent_runs"])
    # Hold every slot (as if the workers were busy), then burst: each extra start is refused at once with a reason
    # and Retry guidance, and no queued row is written for it.
    for _ in range(limit):
        store.create({"id": f"busy-{uuid.uuid4().hex}", "created": time.time(), "status": "running", "ir_hash": "h", "org_id": me["org_id"]})
    before = store.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ? AND status IN ('queued', 'running', 'checking')", (me["org_id"],))[0]["n"]
    codes = []
    for _ in range(10):
        r = client.post("/runs", json={"graph": BV, "backends": ["aer_shots"], "no_cache": True}, headers=h)
        codes.append(r.status_code)
        if r.status_code == 429:
            assert r.json()["detail"]["code"] == "concurrency" and "Wait for one to finish" in r.json()["detail"]["message"]
    assert codes == [429] * 10
    after = store.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ? AND status IN ('queued', 'running', 'checking')", (me["org_id"],))[0]["n"]
    assert after == before, "refused starts must not leave queued work behind"


# The per-IP and per-credential rate limits answering 429 with Retry-After (not 5xx, not a pile-up) are held by
# tests/unit/test_hardening.py::test_rate_limit_per_ip_answers_429_with_retry_after and its neighbours; the 429s
# are counted in qstudio.ratelimit.hits (test_correlation_and_metrics.py).




def test_the_simulator_works_with_hardware_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_HARDWARE_ENABLED", "off")
    r = client.post("/runs", json={"graph": BV, "backends": ["aer_shots"], "checks": True, "no_cache": True})
    assert r.status_code == 200
    assert wait(r.json()["run_id"])["status"] == "succeeded"
    assert client.get("/v1/backends/available").status_code == 200
