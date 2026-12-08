"""Phase 2.1 M5: /v1/backends/available, the Run page's Backend panel.

Only providers whose credentials the org has are listed, with the provider's own status and queue and the
configured price; a provider that cannot be reached says so. No network: the IBM device is either a local fake
device or a stand-in shaped like IBM's documented ``status()`` and ``properties()`` (test data, not a reading).
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def no_ibm(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("QISKIT_IBM_TOKEN", "QSTUDIO_IBM_FAKE_BACKEND", "QISKIT_IBM_BACKEND"):
        monkeypatch.delenv(k, raising=False)


def test_without_credentials_nothing_is_listed_and_the_missing_secret_is_named() -> None:
    body = client.get("/v1/backends/available").json()
    assert body["backends"] == []
    ibm = next(m for m in body["not_configured"] if m["name"] == "ibm_runtime")
    assert ibm["needs"] == ["QISKIT_IBM_TOKEN"]


def test_a_local_fake_device_is_listed_as_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    [b] = client.get("/v1/backends/available").json()["backends"]
    assert b["name"] == "ibm_runtime" and b["status"]["fake"] is True and "not hardware" in b["status"]["status_msg"]
    assert b["billable"] is False


class Device:
    name = "ibm_test_device"

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def status(self) -> Any:
        if self.fail:
            raise ConnectionError("unreachable")
        return SimpleNamespace(operational=True, pending_jobs=12, status_msg="active")

    def properties(self) -> Any:
        return SimpleNamespace(last_update_date=dt.datetime(2026, 11, 2, 6, 0, tzinfo=dt.UTC))


def test_a_configured_provider_reports_its_own_status_queue_and_price(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.setenv("QISKIT_IBM_TOKEN", "test-only-not-a-token")
    monkeypatch.setattr(IBMRuntime, "device", lambda self: Device())
    [b] = client.get("/v1/backends/available").json()["backends"]
    assert b["status"] == {"device": "ibm_test_device", "fake": False, "operational": True, "pending_jobs": 12, "status_msg": "active", "calibrated": "2026-11-02T06:00:00+00:00"}
    # $1.60 per QPU second + 20 % fee, at $0.10 per battery (config/batteries.yaml).
    assert b["price"]["batteries_per_second"] == pytest.approx(19.2) and "estimate" in b["price"]["estimate"]
    assert b["billable"] is True


def test_an_unreachable_provider_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.setenv("QISKIT_IBM_TOKEN", "test-only-not-a-token")
    monkeypatch.setattr(IBMRuntime, "device", lambda self: Device(fail=True))
    [b] = client.get("/v1/backends/available").json()["backends"]
    assert b["status"] is None and "did not report its status (ConnectionError)" in b["status_error"]
