"""Owner decision 3 (Phase 2.5, after M7): the outside checks are the owner's to set up (docs/release/OWNER_ACTIONS.md).

The owner lists the ones confirmed working in ``QSTUDIO_OUTSIDE_CHECKS_CONFIRMED`` on the api service; ``/api/health``
reports which are confirmed and which are not; ``qstudio verify-deploy`` reports the unconfirmed ones as a warning
(never a failure: the alert webhook is the one outside rule that fails, test_alert_delivery_required.py)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from qstudio_api import ops, settings

ROOT = Path(__file__).resolve().parents[2]


def test_the_outside_checks_and_what_is_confirmed() -> None:
    assert list(ops.OUTSIDE_CHECKS) == ["uptime", "health-keyword", "tls", "railway-usage", "on-call-webhook", "key-rotation"]
    assert ops.outside_checks({}) == {"confirmed": [], "unconfirmed": list(ops.OUTSIDE_CHECKS), "unknown": []}
    got = ops.outside_checks({"QSTUDIO_OUTSIDE_CHECKS_CONFIRMED": " uptime, tls ,typo"})
    assert got["confirmed"] == ["uptime", "tls"] and "uptime" not in got["unconfirmed"] and got["unknown"] == ["typo"]


def test_an_unknown_name_is_a_settings_warning() -> None:
    probs = {p.name: p.severity for p in settings.validate({"QSTUDIO_ENV": "production", "QSTUDIO_OUTSIDE_CHECKS_CONFIRMED": "uptime,uptim"}, role="api")}
    assert probs.get("QSTUDIO_OUTSIDE_CHECKS_CONFIRMED") == settings.WARNING


def test_health_reports_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api.main import app

    monkeypatch.setenv("QSTUDIO_OUTSIDE_CHECKS_CONFIRMED", "uptime,health-keyword")
    oc = TestClient(app).get("/health").json()["outside_checks"]
    assert oc["confirmed"] == ["uptime", "health-keyword"] and "tls" in oc["unconfirmed"]


def _client(health: dict[str, Any]) -> Any:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=health)

    return lambda base: httpx.Client(base_url=base, transport=httpx.MockTransport(handler))






def test_owner_actions_document_has_one_section_per_action_with_a_status() -> None:
    text = (ROOT / "docs" / "release" / "OWNER_ACTIONS.md").read_text()
    for cid in ops.OUTSIDE_CHECKS:
        assert f"`{cid}`" in text, cid
    for needle in ("QSTUDIO_OUTSIDE_CHECKS_CONFIRMED", "QSTUDIO_KEY_ROTATED_ON", "verify_key_revoked", "2026-11-23", "Terms", "Google", "§15", "two key holders", "LIVE_SMOKE_IBM", "security reviewer", "| Status |"):
        assert needle in text, needle


def test_the_documented_health_keyword_matches_the_real_body() -> None:
    """The outside keyword check looks for an exact string in /api/health. The API answers compact JSON
    ("alerts":[] without a space), so the keyword must be written that way, in the catalogue and in the docs."""
    import re

    from qstudio_api.main import app

    body = TestClient(app).get("/health").text
    check = next(a for a in ops.load() if a.id == "health-alerts-present").check or ""
    keyword = re.search(r"does not contain (.+?) \(keyword", check)
    assert keyword, check
    assert keyword[1] in body, (keyword[1], body[:200])
    for doc in ("docs/release/OWNER_ACTIONS.md", "docs/release/CLOUD_CONFIG_CHECKLIST.md"):
        text = (ROOT / doc).read_text()
        assert '"alerts":[]' in text and '"alerts": []' not in text, doc
