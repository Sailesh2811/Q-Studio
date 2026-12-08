"""Owner decision 6 (Phase 2.5, after M7): no stale-backup alert on a fresh deploy that backs up fine.

The scheduler's leader takes the first backup as soon as its own health is good (after migrations, at start). While
no successful backup exists, ``backup-stale`` waits a 30-minute startup grace, counted from the first time anything
looked (the scheduler's start, ``/health`` or the alert probe); after it, no successful backup fires the alert. A test
clock drives everything here."""

from __future__ import annotations

import base64
import json
import secrets
import threading
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import backup, ops
from qstudio_api.objects import LocalObjectStore
from qstudio_api.store import SqliteStore

GRACE = 30 * 60
EVERY = 60.0  # the ops-alerts evaluation interval (QSTUDIO_ALERT_EVAL_S default)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    for n in ("QSTUDIO_ENV", "QSTUDIO_BACKUP", "QSTUDIO_BACKUP_S3_BUCKET", "QSTUDIO_BACKUP_S3_ENDPOINT", "QSTUDIO_BACKUP_ALERT_HOURS", "QSTUDIO_BACKUP_STARTUP_GRACE_MIN", "QSTUDIO_BACKUP_INTERVAL_HOURS"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setenv("QSTUDIO_BACKUP_KEY", base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
    monkeypatch.setenv("QSTUDIO_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("QSTUDIO_OBJECTS_DIR", str(tmp_path / "objects"))
    store = SqliteStore(str(tmp_path / "fresh.db"))
    return {"store": store, "objects": LocalObjectStore(str(tmp_path / "objects")), "dest": backup.destination()}


def _stale_alert(store: SqliteStore, t: float) -> ops.Result:
    alert = next(a for a in ops.load() if a.id == "backup-stale")
    return ops.evaluate(alert, ops.Sources(store, now=lambda: t))


def test_fresh_deploy_with_a_working_backup_never_alerts(env: dict[str, Any]) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    t0 = 1_800_000_000.0
    out = backup.first_run(store, objects, dest=dest, now=lambda: t0, ready=lambda: True)
    assert out["ran"] and "id" in out, out
    for dt in range(0, 3 * GRACE, int(EVERY)):
        r = _stale_alert(store, t0 + dt)
        assert r.state == "ok", (dt, r)
    assert not backup.status(store, t0 + 3 * GRACE)["stale"]


def test_a_failing_first_backup_alerts_after_the_grace_and_one_interval(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    monkeypatch.setattr(backup, "take", lambda *a, **k: (_ for _ in ()).throw(OSError("bucket unreachable")))
    t0 = 1_800_000_000.0
    out = backup.first_run(store, objects, dest=dest, now=lambda: t0, ready=lambda: True)
    assert out["error"] == "bucket unreachable"
    st = backup.status(store, t0)
    assert not st["stale"] and st["grace_until"] == t0 + GRACE and st["waiting_for_first"]
    sent: list[dict[str, Any]] = []
    clock = [t0]
    ev = ops.Evaluator(store, alerts=[a for a in ops.load() if a.id == "backup-stale"], now=lambda: clock[0], send=lambda b: (sent.append(b), (True, "ok"))[1])
    fired_at = None
    while clock[0] <= t0 + GRACE + EVERY:
        ev.tick()
        if sent and fired_at is None:
            fired_at = clock[0]
        clock[0] += EVERY
    assert fired_at is not None, "backup-stale never fired"
    assert t0 + GRACE < fired_at <= t0 + GRACE + EVERY
    assert sent[0]["alert"] == "backup-stale" and sent[0]["state"] == "firing"


def test_the_grace_starts_at_the_first_look_and_survives_a_restart(env: dict[str, Any]) -> None:
    store = env["store"]
    t0 = 1_800_000_000.0
    assert not backup.status(store, t0)["stale"]  # the first look (e.g. /health) starts the clock
    backup.mark_started(store, t0 + 600)  # a scheduler start later does not restart it
    assert backup.status(store, t0 + GRACE - 1)["grace_until"] == t0 + GRACE
    st = backup.status(store, t0 + GRACE + 1)
    assert st["stale"] and st["alert"] == "backup_stale" and st["last_success"] is None


def test_the_grace_is_configurable(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_BACKUP_STARTUP_GRACE_MIN", "5")
    store = env["store"]
    backup.mark_started(store, 0.0)
    assert not backup.status(store, 299.0)["stale"] and backup.status(store, 301.0)["stale"]


def test_the_first_backup_waits_for_the_scheduler_health(env: dict[str, Any]) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    states = iter([False, False, True])
    waits: list[float] = []
    out = backup.first_run(store, objects, dest=dest, ready=lambda: next(states), sleep=waits.append, poll_s=2.0, max_wait_s=60.0)
    assert out["ran"] and waits == [2.0, 2.0]
    # Never healthy within the wait: it tries anyway (a failure is recorded and alerts after the grace).
    out = backup.first_run(SqliteStore(str(Path(str(store.path)).with_name("other.db"))), objects, dest=dest, ready=lambda: False, sleep=lambda s: None, poll_s=10.0, max_wait_s=30.0)
    assert out["ran"] and out.get("not_ready") is True


def test_first_run_does_nothing_when_a_backup_exists(env: dict[str, Any]) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    store.set_meta(backup.META_LAST, json.dumps({"id": "b0", "finished": 1_800_000_000.0}))
    out = backup.first_run(store, objects, dest=dest, now=lambda: 1_800_000_100.0, ready=lambda: True)
    assert not out["ran"]


def test_the_scheduler_takes_the_first_backup_at_start(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api import lifecycle

    store, objects = env["store"], env["objects"]
    done = threading.Event()
    real = backup.tick

    def tick(*a: Any, **k: Any) -> dict[str, Any]:
        out = real(*a, **k)
        done.set()
        return out

    monkeypatch.setattr(backup, "tick", tick)
    lifecycle.draining.clear()
    try:
        backup.start_scheduler(store, objects, look_s=3600, ready=lambda: True)
        assert done.wait(30), "no backup at start"
        assert backup.status(store)["last_success"] is not None
        assert store.meta(backup.META_SINCE) is not None
    finally:
        lifecycle.loops._loops.pop("backup", None)  # the thread sleeps an hour (daemon); its heartbeat must not linger
