"""Admin contract 2.1.0 on Studio's side: plan recharge overrides merged over plans.yaml (SQLite; no PostgreSQL).

The contract functions themselves (``recharge_now``, ``set_plan_recharge``) are PostgreSQL and are tested in
test_admin_contract.py. Here: the ``plan_overrides`` table exists on SQLite too, Studio merges the newest
override per plan over ``config/plans.yaml`` (cached ``PLAN_OVERRIDE_TTL_S``), periods opened after a change
recharge the new amount under the new rollover cap, ledger rows already written never change, and
``/batteries/config`` shows the effective values.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from qstudio_api import batteries as bat


@pytest.fixture
def st(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from qstudio_api import migrate
    from qstudio_api.store import SqliteStore

    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    monkeypatch.setenv("QSTUDIO_BATTERIES_CHARGE", "on")
    store = SqliteStore(str(tmp_path / "plans.db"))
    migrate.migrate_all(store)
    return store


def override(store: Any, plan: str, recharge: float, cap: float, at: float | None = None) -> None:
    """What ``admin_contract.set_plan_recharge`` inserts (PostgreSQL), written directly on SQLite."""
    store.execute(
        "INSERT INTO plan_overrides (id, plan, recharge, rollover_cap, set_by, set_at, reason, request_id, approval) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (f"po-{uuid.uuid4()}", plan, recharge, cap, "admin:ada@staff", at if at is not None else time.time(), "test", str(uuid.uuid4()), str(uuid.uuid4())),
    )


def org(store: Any) -> str:
    oid = f"o-{uuid.uuid4().hex[:8]}"
    store.execute("INSERT INTO orgs (id, name, personal, created) VALUES (?, ?, 1, ?)", (oid, oid, time.time() - 86400))
    return oid


def ledger(store: Any, org_id: str) -> list[tuple[str, int]]:
    return [(r["reason"], int(r["delta"])) for r in store.query("SELECT reason, delta FROM battery_ledger WHERE org_id = ? ORDER BY ts, id", (org_id,))]


def test_the_table_exists_on_sqlite_and_without_overrides_plans_yaml_decides(st: Any) -> None:
    assert st.query("SELECT count(*) AS n FROM plan_overrides")[0]["n"] == 0
    for key in bat.config().plan_order:
        assert bat.effective_plan(st, key) == bat.config().plan(key)
    assert bat.effective_plans(st)["plans"] == bat.config().plans["plans"]
    assert bat.effective_plan(None, "pro") == bat.config().plan("pro")


def test_the_newest_override_per_plan_wins_and_only_recharge_and_cap_change(st: Any) -> None:
    now = time.time()
    override(st, "pro", 150, 300, at=now - 10)
    override(st, "pro", 120, 240, at=now)  # newest
    override(st, "platinum", 1, 1)  # a plan plans.yaml no longer has: ignored
    bat.plan_overrides(st, fresh=True)
    pro = bat.effective_plan(st, "pro")
    assert (pro["recharge"], pro["rollover_cap"]) == (120, 240)
    assert {k: v for k, v in pro.items() if k not in ("recharge", "rollover_cap")} == {
        k: v for k, v in bat.config().plan("pro").items() if k not in ("recharge", "rollover_cap")
    }
    assert bat.effective_plan(st, "free") == bat.config().plan("free")
    assert bat.config().plan("pro")["recharge"] == 100  # plans.yaml itself is never rewritten
    assert "platinum" not in bat.effective_plans(st)["plans"]
    override(st, "free", 2.5, 2.5)
    assert isinstance(bat.effective_plan(st, "free")["recharge"], int)  # cached: not seen yet
    assert bat.plan_overrides(st, fresh=True)["free"] == {"recharge": 2.5, "rollover_cap": 2.5}
    assert bat.effective_plan(st, "free")["recharge"] == 2.5


def test_a_change_applies_after_the_cache_ttl(st: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert bat.PLAN_OVERRIDE_TTL_S <= 60  # "within a minute"
    bat.plan_overrides(st, fresh=True)
    override(st, "team", 700, 1400)
    assert bat.effective_plan(st, "team")["recharge"] == 500  # still the cached read
    monkeypatch.setattr(bat, "PLAN_OVERRIDE_TTL_S", 0.0)
    assert bat.effective_plan(st, "team")["recharge"] == 700


def test_periods_opened_after_the_change_recharge_the_new_amount_and_old_rows_stay(st: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bat, "PLAN_OVERRIDE_TTL_S", 0.0)
    b = bat.Batteries(st)
    o = org(st)
    b.ensure_recharged(o)  # first period: plans.yaml's free recharge, 10
    assert ledger(st, o) == [("recharge", 10_000_000)]
    b.write(o, 35_000_000, "grant")
    before = st.query("SELECT * FROM battery_ledger WHERE org_id = ? ORDER BY id", (o,))
    override(st, "free", 25, 40)
    # The same effect as admin_contract.recharge_now: a new period now, with the plan's (new) recharge and cap.
    b.set_plan(o, "free", "admin:test")
    assert ledger(st, o)[-2:] == [("rollover_cap", -5_000_000), ("recharge", 25_000_000)]  # 45 capped at 40, then 25
    assert b.level(o) == 40_000_000 + 25_000_000
    marks = ",".join("?" * len(before))
    assert st.query(f"SELECT * FROM battery_ledger WHERE org_id = ? AND id IN ({marks}) ORDER BY id", (o, *[r["id"] for r in before])) == before
    # The monthly rollover after the change uses it too: move the anchor a month back, then let Studio catch up.
    st.execute("UPDATE org_plans SET anchor = ? WHERE org_id = ?", (bat.add_months(time.time(), -1) - 60, o))
    st.execute("DELETE FROM battery_periods WHERE org_id = ?", (o,))
    st.execute("INSERT INTO battery_periods (org_id, start, done) VALUES (?, ?, ?)", (o, b.plan_of(o)[1], time.time()))
    level = b.level(o)
    b.ensure_recharged(o)
    assert ledger(st, o)[-1] == ("recharge", 25_000_000)
    assert b.level(o) == min(level, 40_000_000) + 25_000_000


def test_the_api_shows_the_effective_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    """``/batteries/config`` (the plans) and ``/batteries`` (the caller's plan) report the override."""
    from fastapi.testclient import TestClient
    from qstudio_api.main import app, store

    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    monkeypatch.setattr(bat, "PLAN_OVERRIDE_TTL_S", 0.0)
    client = TestClient(app)
    token = client.post("/auth/dev/login", json={"email": f"u-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    ids = [f"po-{uuid.uuid4()}", f"po-{uuid.uuid4()}"]
    for oid, plan, recharge, cap in ((ids[0], "pro", 175, 350), (ids[1], "free", 12, 24)):
        store.execute(
            "INSERT INTO plan_overrides (id, plan, recharge, rollover_cap, set_by, set_at, reason) VALUES (?, ?, ?, ?, 'admin:x', ?, 'test')",
            (oid, plan, recharge, cap, time.time() + 3600),  # the newest, whatever another test left
        )
    try:
        cfg = client.get("/batteries/config", headers=h).json()
        assert cfg["plans"]["plans"]["pro"]["recharge"] == 175 and cfg["plans"]["plans"]["pro"]["rollover_cap"] == 350
        assert cfg["plans"]["plans"]["team"]["recharge"] == bat.config().plan("team")["recharge"]
        assert cfg["plans"]["default_plan"] == bat.config().plans["default_plan"]
        mine = client.get("/batteries", headers=h).json()
        assert mine["plan"]["key"] == "free" and mine["plan"]["recharge"] == 12 and mine["plan"]["rollover_cap"] == 24
    finally:
        for oid in ids:
            store.execute("DELETE FROM plan_overrides WHERE id = ?", (oid,))  # test cleanup only; Studio never deletes
