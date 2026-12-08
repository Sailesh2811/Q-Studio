"""BT-10: two simultaneous run starts, or two simultaneous gifts, must not both pass a check that only one fits.

Each test makes the race deterministic: both requests are held at a barrier right after their check,
then released together, so without an atomic check-and-write both would write.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from qstudio_api.batteries import Batteries
from qstudio_api.main import batteries, runs, store
from qstudio_api.store import PostgresStore, SqliteStore, SqlStore

from test_batteries import client, graph, ledger_sum, login, on  # noqa: F401 - the `on` fixture


def _race(n: int, fn: Any) -> list[Any]:
    out: list[Any] = [None] * n

    def go(i: int) -> None:
        out[i] = fn(i)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out


def _held(barrier: threading.Barrier) -> None:
    try:
        barrier.wait(timeout=3)
    except threading.BrokenBarrierError:
        pass  # serialised by a lock: the other one is not coming until this one is done


def test_two_simultaneous_starts_cannot_both_pass_the_concurrency_limit(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, me = login()
    org = me["org_id"]
    limit = batteries.perks(org)["concurrent_runs"]
    for _ in range(limit - 1):  # one slot left
        store.create({"id": f"busy-{uuid.uuid4().hex}", "created": time.time(), "status": "running", "ir_hash": "h", "org_id": org})
    monkeypatch.setattr(runs.jobs, "submit", lambda *a, **k: None)  # queued runs stay queued
    barrier = threading.Barrier(2)
    check = Batteries.check_start

    def held_check(self: Batteries, *a: Any, **k: Any) -> Any:
        out = check(self, *a, **k)
        _held(barrier)  # both requests have passed the check before either writes its run
        return out

    monkeypatch.setattr(Batteries, "check_start", held_check)
    body = {"graph": graph("grover_builtin"), "backends": ["aer_shots"], "no_cache": True}
    results = _race(2, lambda i: client.post("/runs", json=body, headers=h))
    codes = sorted(r.status_code for r in results)
    active = store.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ? AND status IN ('queued', 'running')", (org,))[0]["n"]
    try:
        assert active <= limit, f"{active} active runs with a limit of {limit}"
        assert codes == [200, 429], [r.text for r in results]
        refused = next(r for r in results if r.status_code == 429).json()["detail"]
        assert refused["code"] == "concurrency"
    finally:
        store.execute("UPDATE runs SET status = 'cancelled' WHERE org_id = ? AND status IN ('queued', 'running')", (org,))


def test_two_simultaneous_gifts_cannot_overdraw(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ha, ada = login()
    _, bob = login()
    _, cy = login()
    batteries.ensure_recharged(ada["org_id"])
    assert ledger_sum(ada["org_id"]) == 10_000_000
    barrier = threading.Barrier(2)
    level = Batteries.level

    def held_level(self: Batteries, org_id: str) -> int:
        out = level(self, org_id)
        if org_id == ada["org_id"]:
            _held(barrier)
        return out

    monkeypatch.setattr(Batteries, "level", held_level)
    to = [bob["user"]["email"], cy["user"]["email"]]
    results = _race(2, lambda i: client.post("/batteries/gifts", json={"to_email": to[i], "amount": 6}, headers=ha))
    monkeypatch.setattr(Batteries, "level", level)
    assert ledger_sum(ada["org_id"]) >= 0, "the battery was overdrawn"
    assert sorted(r.status_code for r in results) == [200, 402], [r.text for r in results]
    assert ledger_sum(ada["org_id"]) == 4_000_000
    assert len(store.query("SELECT id FROM gifts WHERE from_org = ?", (ada["org_id"],))) == 1


def test_two_simultaneous_boosts_cannot_overdraw(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ha, ada = login()
    teams = [client.post("/orgs", json={"name": f"Team {uuid.uuid4().hex[:4]}"}, headers=ha).json()["id"] for _ in range(2)]
    barrier = threading.Barrier(2)
    level = Batteries.level

    def held_level(self: Batteries, org_id: str) -> int:
        out = level(self, org_id)
        if org_id == ada["org_id"]:
            _held(barrier)
        return out

    monkeypatch.setattr(Batteries, "level", held_level)
    results = _race(2, lambda i: client.post("/batteries/boosts", json={"to_org": teams[i], "amount": 6}, headers=ha))
    monkeypatch.setattr(Batteries, "level", level)
    assert ledger_sum(ada["org_id"]) >= 0, "the battery was overdrawn"
    assert sorted(r.status_code for r in results) == [200, 402], [r.text for r in results]


def test_two_simultaneous_checked_runs_cannot_both_take_the_last_slot(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs with checks: admission is in the checks' thread, the run is queued later; the second is blocked."""
    h, me = login()
    org = me["org_id"]
    limit = batteries.perks(org)["concurrent_runs"]
    for _ in range(limit - 1):
        store.create({"id": f"busy-{uuid.uuid4().hex}", "created": time.time(), "status": "running", "ir_hash": "h", "org_id": org})
    monkeypatch.setattr(runs.jobs, "submit", lambda *a, **k: None)
    barrier = threading.Barrier(2)
    check = Batteries.check_start

    def held_check(self: Batteries, *a: Any, **k: Any) -> Any:
        out = check(self, *a, **k)
        _held(barrier)
        return out

    monkeypatch.setattr(Batteries, "check_start", held_check)
    body = {"graph": graph("grover_builtin"), "backends": ["aer_shots"], "no_cache": True, "checks": True}
    started = _race(2, lambda i: client.post("/runs", json=body, headers=h))
    assert [r.status_code for r in started] == [200, 200], [r.text for r in started]
    ids = [r.json()["run_id"] for r in started]
    try:
        final: dict[str, Any] = {}
        for _ in range(600):
            final = {i: store.get(i) for i in ids}
            if all(rec and rec["status"] not in ("checking", "pending") and rec.get("checks", {}).get("total_ms") for rec in final.values()):
                break
            time.sleep(0.05)
        statuses = sorted(rec["status"] for rec in final.values())
        active = store.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ? AND status IN ('queued', 'running')", (org,))[0]["n"]
        assert active <= limit, f"{active} active runs with a limit of {limit}"
        assert statuses == ["blocked", "queued"], statuses
        blocked = next(rec for rec in final.values() if rec["status"] == "blocked")
        assert blocked["checks"]["blocked"]["reason"] == "concurrency" and "Wait for one to finish" in blocked["error"]
    finally:
        store.execute("UPDATE runs SET status = 'cancelled' WHERE org_id = ? AND status IN ('queued', 'running')", (org,))


# -- SqlStore.atomic itself ----------------------------------------------------------------------------------


def _check_then_insert(s: SqlStore, barrier: threading.Barrier | None, key: str = "k") -> bool:
    with s.atomic(key) as tx:
        n = tx.query("SELECT COUNT(*) AS n FROM meta WHERE key LIKE 'slot-%'")[0]["n"]
        if barrier is not None:
            _held(barrier)
        if n >= 1:
            return False
        tx.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (f"slot-{uuid.uuid4().hex}", "x"))
        return True


def test_atomic_excludes_a_second_connection_to_the_same_sqlite_file(tmp_path: Path) -> None:
    """Two stores on one file stand for two processes: BEGIN IMMEDIATE lets one check-and-insert at a time."""
    path = str(tmp_path / "atomic.db")
    stores = [SqliteStore(path), SqliteStore(path)]
    barrier = threading.Barrier(2)
    won = _race(2, lambda i: _check_then_insert(stores[i], barrier))
    assert sorted(won) == [False, True]
    assert len(stores[0].query("SELECT key FROM meta WHERE key LIKE 'slot-%'")) == 1


def test_atomic_rolls_back_on_an_error(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "rollback.db"))
    with pytest.raises(RuntimeError), s.atomic("k") as tx:
        tx.execute("INSERT INTO meta (key, value) VALUES ('slot-a', 'x')")
        raise RuntimeError("refused")
    assert s.query("SELECT key FROM meta WHERE key = 'slot-a'") == []
    assert _check_then_insert(s, None) and not _check_then_insert(s, None)  # usable afterwards


PG = os.environ.get("QSTUDIO_IT_PG_URL")


@pytest.mark.skipif(not PG, reason="PostgreSQL not available: set QSTUDIO_IT_PG_URL to a throwaway database (needs Docker or a server; not run in M1)")
def test_atomic_excludes_a_second_postgres_connection() -> None:
    """pg_advisory_xact_lock: two stores (two replicas) on one database, one check-and-insert at a time."""
    assert PG is not None
    stores = [PostgresStore(PG), PostgresStore(PG)]
    key = f"test-{uuid.uuid4().hex}"
    stores[0].execute("DELETE FROM meta WHERE key LIKE 'slot-%'")
    barrier = threading.Barrier(2)
    won = _race(2, lambda i: _check_then_insert(stores[i], barrier, key))
    assert sorted(won) == [False, True]
    stores[0].execute("DELETE FROM meta WHERE key LIKE 'slot-%'")
