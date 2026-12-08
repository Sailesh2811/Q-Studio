"""Phase 2.5 M6: the daily Batteries ledger reconciliation, with injected drift."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import ledger_check
from qstudio_api.batteries import Batteries
from qstudio_api.store import SqliteStore

HOUR = 3600.0


@pytest.fixture
def store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(str(tmp_path / "ledger.db"))


def _seed(store: SqliteStore, org: str = "o-a", t0: float | None = None) -> float:
    t0 = time.time() - 5 * HOUR if t0 is None else t0
    bat = Batteries(store)
    store.execute("INSERT INTO battery_periods (org_id, start, done) VALUES (?, ?, ?)", (org, t0, t0))
    bat.write(org, 50_000_000, "recharge", meta={"plan": "free", "period_start": t0}, ts=t0)
    for i in range(10):
        bat.write(org, -100_000 * (i + 1), "drain", run_id=f"r-{i}", ts=t0 + 60 * (i + 1))
    bat.write(org, 2_000_000, "grant", ts=t0 + 1000)
    return t0


def test_a_clean_ledger_reconciles_and_writes_checkpoints(store: SqliteStore) -> None:
    _seed(store, "o-a")
    _seed(store, "o-b")
    res = ledger_check.reconcile(store)
    assert res == {"ok": True, "ts": res["ts"], "orgs": 2, "drift": []}
    cps = store.query("SELECT org_id, row_count, total FROM ledger_checkpoints ORDER BY org_id")
    assert cps == [{"org_id": "o-a", "row_count": 12, "total": 50_000_000 - 5_500_000 + 2_000_000}, {"org_id": "o-b", "row_count": 12, "total": 46_500_000}]
    # Appending is what a ledger does: the next pass still reconciles.
    Batteries(store).write("o-a", -1, "drain")
    assert ledger_check.reconcile(store)["ok"]
    assert ledger_check.health(store) == {"last_check": pytest.approx(time.time(), abs=60), "ok": True, "findings": 0}


@pytest.mark.parametrize(
    "inject",
    [
        "UPDATE battery_ledger SET delta = delta - 1 WHERE org_id = 'o-a' AND reason = 'drain' AND run_id = 'r-3'",
        "DELETE FROM battery_ledger WHERE org_id = 'o-a' AND run_id = 'r-7'",
        "UPDATE battery_ledger SET meta = '{{\"note\":\"edited\"}}' WHERE org_id = 'o-a' AND reason = 'grant'",
        "INSERT INTO battery_ledger (id, org_id, delta, reason, ts, meta) VALUES ('l-backdated', 'o-a', 9000000, 'grant', {t0}, '{{}}')",
    ],
    ids=["update", "delete", "edit-meta", "backdated-insert"],
)
def test_injected_drift_is_found_logged_and_alerted(store: SqliteStore, inject: str, caplog: pytest.LogCaptureFixture) -> None:
    t0 = _seed(store, "o-a")
    _seed(store, "o-b")
    assert ledger_check.reconcile(store)["ok"]
    store.execute(inject.format(t0=t0 + 5))
    with caplog.at_level(logging.ERROR, logger="qstudio.ledger_check"):
        res = ledger_check.reconcile(store)
    assert not res["ok"]
    assert [(d["org_id"], d["kind"]) for d in res["drift"]] == [("o-a", "tampered")]
    rec = [r for r in caplog.records if getattr(r, "event", None) == "ledger.drift"]
    assert rec and rec[0].alert == "ledger_drift" and rec[0].org == "o-a"
    h = ledger_check.health(store)
    assert h["alert"] == "ledger_drift" and h["findings"] == 1
    # The drifted org keeps its old checkpoint, so the finding repeats until someone looks; o-b moved on.
    assert not ledger_check.reconcile(store)["ok"]
    assert len(store.query("SELECT 1 FROM ledger_checkpoints WHERE org_id = 'o-a'")) == 1
    assert len(store.query("SELECT 1 FROM ledger_checkpoints WHERE org_id = 'o-b'")) == 3


def test_an_org_whose_rows_all_vanished_is_still_checked(store: SqliteStore) -> None:
    _seed(store, "o-gone")
    ledger_check.reconcile(store)
    store.execute("DELETE FROM battery_ledger WHERE org_id = 'o-gone'")
    res = ledger_check.reconcile(store)
    assert ("o-gone", "tampered") in [(d["org_id"], d["kind"]) for d in res["drift"]]


def test_a_period_without_its_recharge_is_drift(store: SqliteStore) -> None:
    t0 = _seed(store, "o-a")
    store.execute("INSERT INTO battery_periods (org_id, start, done) VALUES (?, ?, ?)", ("o-a", t0 + 2 * HOUR, t0 + 2 * HOUR))
    res = ledger_check.reconcile(store)
    assert [(d["kind"], d["period_start"]) for d in res["drift"]] == [("period_without_recharge", t0 + 2 * HOUR)]


def test_a_level_the_code_reports_wrongly_is_drift(store: SqliteStore, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(store, "o-a")
    real = Batteries.level
    monkeypatch.setattr(Batteries, "level", lambda self, org: real(self, org) + 1)
    res = ledger_check.reconcile(store)
    assert [d["kind"] for d in res["drift"]] == ["level_mismatch"]


def test_rows_in_the_settle_window_are_left_to_the_next_checkpoint(store: SqliteStore) -> None:
    _seed(store, "o-a")
    Batteries(store).write("o-a", -5, "drain")  # now: inside the settle window
    ledger_check.reconcile(store)
    cp = store.query("SELECT row_count FROM ledger_checkpoints WHERE org_id = 'o-a'")
    assert cp == [{"row_count": 12}]


def test_the_cli_exits_1_on_drift(store: SqliteStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _seed(store, "o-a")
    monkeypatch.setenv("QSTUDIO_DB", store.path)
    monkeypatch.delenv("QSTUDIO_DATABASE_URL", raising=False)
    assert ledger_check.main(["check"]) == 0
    store.execute("DELETE FROM battery_ledger WHERE run_id = 'r-1'")
    assert ledger_check.main(["check", "--json"]) == 1
    out: dict[str, Any] = json.loads(capsys.readouterr().out.split("\n", 1)[1])
    assert out["drift"][0]["kind"] == "tampered"


def test_the_reconciliation_is_due_daily(store: SqliteStore) -> None:
    now = time.time()
    assert ledger_check.due(store, now)
    ledger_check.reconcile(store, now=now)
    assert not ledger_check.due(store, now + 23 * HOUR)
    assert ledger_check.due(store, now + 24 * HOUR)
    assert ledger_check.health(store, now + 49 * HOUR)["alert"] == "ledger_check_stale"


def test_an_investigated_finding_is_accepted_with_an_audited_reason(store: SqliteStore) -> None:
    from qstudio_api import audit

    _seed(store, "o-a")
    ledger_check.reconcile(store)
    store.execute("DELETE FROM battery_ledger WHERE org_id = 'o-a' AND run_id = 'r-2'")
    assert not ledger_check.reconcile(store)["ok"]
    with pytest.raises(ValueError, match="reason"):
        ledger_check.reconcile(store, accept=("o-a",))
    res = ledger_check.reconcile(store, accept=("o-a",), reason="INC-7: row removed by a manual fix; correction appended", actor="ops")
    assert not res["ok"]  # this pass still reports what it found
    assert ledger_check.reconcile(store)["ok"]  # from the new checkpoint on, clean
    audit.ensure(store)
    [row] = store.query("SELECT actor, detail FROM platform_audit WHERE action = 'ledger.checkpoint.accept'")
    assert row["actor"] == "ops:ledger-check" and "INC-7" in row["detail"] and "tampered" in row["detail"]


def test_a_database_without_the_ledger_is_reported_not_crashed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Regression (M6): `qstudio ledger check` on a database that was never migrated raised OperationalError."""
    import sqlite3

    from qstudio_api import store as store_mod

    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    store_mod.set_migration_mode("none")
    try:
        res = ledger_check.reconcile(SqliteStore(str(empty)), write=False)
    finally:
        store_mod.set_migration_mode(None)
    assert res["ok"] and res["orgs"] == 0 and "no battery_ledger" in res["note"]
    monkeypatch.setenv("QSTUDIO_DB", str(empty))
    monkeypatch.delenv("QSTUDIO_DATABASE_URL", raising=False)
    assert ledger_check.main(["check"]) == 2
    assert "qstudio migrate" in capsys.readouterr().err
