"""Owner decision 1 (Phase 2.5, after M7): production needs somewhere to send alerts.

Without ``QSTUDIO_ALERT_WEBHOOK_URL`` the processes that deliver alerts (roles ``all`` and ``scheduler``) refuse to
start in production. ``QSTUDIO_ALLOW_NO_ALERTS=yes`` lets them start (staging, one-off use): it is logged at start,
``/api/health`` shows a critical alert, and ``qstudio doctor --cloud`` and ``qstudio verify-deploy`` fail."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from qstudio_api import ops, settings
from qstudio_api.store import SqliteStore

HOOK = {"QSTUDIO_ALERT_WEBHOOK_URL": "https://hooks.example/abc", "QSTUDIO_ALERT_WEBHOOK_SECRET": "k" * 48}


def _sev(env: dict[str, str], role: str = "scheduler") -> dict[str, str]:
    return {name: sev for name, _m, _f, sev in settings.alert_problems({"QSTUDIO_ENV": "production", **env}, role)}


@pytest.fixture
def alert_rules_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """``enforce`` judged on the alert rules alone (production's other rules have their own tests)."""
    monkeypatch.setattr(settings, "validate", lambda env=None, *, role="api": [settings.Problem(n, m, f, s) for n, m, f, s in settings.alert_problems(dict(env or {}), role)])


@pytest.mark.parametrize("role", ["scheduler", "all"])
def test_production_refuses_to_start_without_a_webhook(role: str, alert_rules_only: None) -> None:
    assert _sev({}, role)["QSTUDIO_ALERT_WEBHOOK_URL"] == settings.ERROR
    assert _sev({"QSTUDIO_ALERTS": "off"}, role)["QSTUDIO_ALERTS"] == settings.ERROR  # turning alerts off is the same
    with pytest.raises(settings.SettingsError, match="QSTUDIO_ALERT_WEBHOOK_URL"):
        settings.enforce(role, {"QSTUDIO_ENV": "production", "QSTUDIO_ROLE": role})


def test_roles_that_deliver_no_alert_do_not_need_the_webhook() -> None:
    assert "QSTUDIO_ALERT_WEBHOOK_URL" not in _sev({}, "api")
    assert "QSTUDIO_ALERT_WEBHOOK_URL" not in _sev({}, "worker")


def test_the_override_starts_with_a_logged_warning(caplog: pytest.LogCaptureFixture, alert_rules_only: None) -> None:
    assert _sev({"QSTUDIO_ALLOW_NO_ALERTS": "yes"}) == {"QSTUDIO_ALLOW_NO_ALERTS": settings.WARNING}
    assert _sev({"QSTUDIO_ALLOW_NO_ALERTS": "yes", "QSTUDIO_ALERTS": "off"}) == {"QSTUDIO_ALLOW_NO_ALERTS": settings.WARNING}
    assert _sev({"QSTUDIO_ALLOW_NO_ALERTS": "maybe"})["QSTUDIO_ALLOW_NO_ALERTS"] == settings.ERROR  # only "yes"
    assert _sev(HOOK) == {}
    caplog.set_level(logging.WARNING, logger="qstudio.settings")
    problems = settings.enforce("scheduler", {"QSTUDIO_ENV": "production", "QSTUDIO_ALLOW_NO_ALERTS": "yes"})
    assert [p.name for p in problems] == ["QSTUDIO_ALLOW_NO_ALERTS"]
    assert "QSTUDIO_ALLOW_NO_ALERTS" in caplog.text and "staging" in caplog.text


def test_the_scheduler_logs_the_override_at_start_and_records_it(tmp_path: Any, caplog: pytest.LogCaptureFixture) -> None:
    store = SqliteStore(str(tmp_path / "d.db"))
    caplog.set_level(logging.ERROR, logger="qstudio.ops")
    rec = ops.record_delivery(store, {"QSTUDIO_ENV": "production", "QSTUDIO_ALLOW_NO_ALERTS": "yes"}, now=100.0)
    assert rec == {"webhook": False, "override": True, "alerts": True, "env": "production", "ts": 100.0}
    assert "QSTUDIO_ALLOW_NO_ALERTS=yes" in caplog.text
    assert json.loads(store.meta(ops.META_DELIVERY))["override"] is True


def test_health_shows_a_critical_alert_when_alerts_reach_nobody(tmp_path: Any) -> None:
    store = SqliteStore(str(tmp_path / "h.db"))
    assert "alert" not in ops.delivery_health(store, {})  # no scheduler has run here yet, development
    ops.record_delivery(store, {"QSTUDIO_ENV": "production", **HOOK}, now=1.0)
    assert "alert" not in ops.delivery_health(store, {"QSTUDIO_ENV": "production"})
    ops.record_delivery(store, {"QSTUDIO_ENV": "production", "QSTUDIO_ALLOW_NO_ALERTS": "yes"}, now=2.0)
    h = ops.delivery_health(store, {"QSTUDIO_ENV": "production"})
    assert h["alert"] == "alerts_not_delivered" and h["severity"] == "critical" and h["override"] is True
    # The api's own variable counts too (role all, or the override copied to every service).
    store2 = SqliteStore(str(tmp_path / "h2.db"))
    assert ops.delivery_health(store2, {"QSTUDIO_ALLOW_NO_ALERTS": "yes"})["alert"] == "alerts_not_delivered"
    # A staging scheduler without a webhook: nobody is told either.
    store3 = SqliteStore(str(tmp_path / "h3.db"))
    ops.record_delivery(store3, {"QSTUDIO_ENV": "staging"}, now=3.0)
    assert ops.delivery_health(store3, {"QSTUDIO_ENV": "staging"})["alert"] == "alerts_not_delivered"


def test_the_health_endpoint_lists_it_in_data_safety_alerts(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api.main import app

    monkeypatch.setenv("QSTUDIO_ALLOW_NO_ALERTS", "yes")
    ds = TestClient(app).get("/health").json()["data_safety"]
    assert ds["alert_delivery"]["alert"] == "alerts_not_delivered" and ds["alert_delivery"]["severity"] == "critical"
    assert "alerts_not_delivered" in ds["alerts"]
    monkeypatch.delenv("QSTUDIO_ALLOW_NO_ALERTS")
    assert "alerts_not_delivered" not in TestClient(app).get("/health").json()["data_safety"]["alerts"]






# -- verify-deploy --------------------------------------------------------------------------------------------


def _health_client(health: dict[str, Any]) -> Any:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=health) if req.url.path.endswith("/health") else httpx.Response(404)

    return lambda base: httpx.Client(base_url=base, transport=httpx.MockTransport(handler))


