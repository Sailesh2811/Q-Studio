"""Phase 1.12 decision 1: beta prices, meter everything, charge zero.

* Prices are labelled beta in config and in every answer that shows them.
* Usage is metered into the Batteries ledger. With charging off (``billing.charge: false`` or
  ``QSTUDIO_BATTERIES_CHARGE=off``) each usage row has ``delta`` 0 and ``meta.would_charge``; credits are
  untouched; the level never drops. The shipped config charges since 2026-11-06 (the owner's decision).
"""

from __future__ import annotations

import json
from pathlib import Path
import secrets
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api import batteries as bat
from qstudio_api.batteries import Batteries
from qstudio_api.store import SqliteStore


def store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(str(tmp_path / f"billing-{secrets.token_hex(4)}.db"))


@pytest.fixture
def beta(monkeypatch: pytest.MonkeyPatch) -> None:
    """Metering on, charging off: the beta's metering-only mode (QSTUDIO_BATTERIES_CHARGE=off)."""
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    monkeypatch.setenv("QSTUDIO_BATTERIES_CHARGE", "off")
    monkeypatch.delenv("QSTUDIO_BATTERIES_CONFIG", raising=False)
    bat.config.cache_clear()
    yield
    bat.config.cache_clear()


def rows(s: Any, org: str) -> list[dict[str, Any]]:
    out = s.query("SELECT delta, reason, meta FROM battery_ledger WHERE org_id = ? ORDER BY ts, id", (org,))
    return [{**r, "meta": json.loads(r["meta"] or "{}")} for r in out]


# -- config ----------------------------------------------------------------------------------------------------


def test_shipped_config_is_beta_and_charges() -> None:
    cfg = yaml.safe_load((ROOT / "config" / "batteries.yaml").read_text())
    assert cfg["billing"] == {"beta": True, "charge": True}  # charging on since 2026-11-06 (the owner's decision)


def test_charge_switch_reads_config_and_env(beta: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QSTUDIO_BATTERIES_CHARGE")
    assert bat.charging() is True and bat.billing()["note"] == "Beta prices: usage is charged at these placeholder prices."
    monkeypatch.setenv("QSTUDIO_BATTERIES_CHARGE", "off")
    assert bat.charging() is False
    assert bat.billing() == {"beta": True, "charging": False, "note": "Beta prices: usage is metered, nothing is charged during the beta."}
    monkeypatch.setenv("QSTUDIO_BATTERIES_CHARGE", "on")
    assert bat.charging() is True and bat.billing()["charging"] is True


# -- the single write point ------------------------------------------------------------------------------------


def test_usage_is_metered_at_zero_with_what_it_would_have_charged(beta: None, tmp_path: Path) -> None:
    s = store(tmp_path)
    b = Batteries(s)
    b.write("o", 5_000_000, "grant", meta={"note": "start"})
    b.write("o", -1_250_000, "drain", run_id="r1", backend="aer_shots", stage="s0", meta={"engine": "quantum"})
    b.write("o", -500_000, "instance_uptime", meta={"instance": "i1"})
    b.write("o", -2_000, "platform", meta={"unit": "invocation"})
    got = rows(s, "o")
    assert got[0]["delta"] == 5_000_000  # credits are never touched
    for r, would in zip(got[1:], (1_250_000, 500_000, 2_000), strict=True):
        assert r["delta"] == 0 and r["meta"]["would_charge"] == would and r["meta"]["charged"] is False
    assert b.level("o") == 5_000_000
    assert b.used("o", 0) == 0 and b.would_charge("o", 0) == 1_752_000
    assert b.drained(["r1"]) == {"r1": 0}


def test_with_charging_on_the_same_rows_drain(beta: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_BATTERIES_CHARGE", "on")
    s = store(tmp_path)
    b = Batteries(s)
    b.write("o", -1_250_000, "drain", run_id="r1")
    (r,) = rows(s, "o")
    assert r["delta"] == -1_250_000 and "would_charge" not in r["meta"]


def test_a_stage_drain_event_says_metered_not_charged(beta: None, tmp_path: Path) -> None:
    s = store(tmp_path)
    b = Batteries(s)
    event = b.meter("o", "u", "r1", {"id": "s0", "elapsed_ms": 2000, "engine": "quantum", "backend": "aer_shots"}, "simulator", None)
    assert event is not None
    assert event["micro"] == 0 and event["charged"] is False and event["would_charge"] == pytest.approx(0.02)
    assert "metered, not charged" in event["message"]
    (r,) = rows(s, "o")
    assert r["reason"] == "drain" and r["delta"] == 0 and r["meta"]["would_charge"] == 20_000


# -- answers carry the beta label --------------------------------------------------------------------------------


def test_prices_in_api_answers_are_labelled_beta(beta: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api.main import app

    monkeypatch.setenv("QSTUDIO_AUTH", "off")
    client = TestClient(app)
    cfg = client.get("/batteries/config").json()
    assert cfg["billing"]["beta"] is True and cfg["billing"]["charging"] is False
    status = client.get("/batteries").json()
    assert status["billing"]["charging"] is False and "would_charge_this_period" in status
    assert bat.preview_cost([], cached=True)["billing"]["beta"] is True
