"""Phase 2.5 M6: retention and deletion jobs. Defaults keep today's behaviour; each job that removes audits it."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import retention
from qstudio_api.objects import LocalObjectStore
from qstudio_api import audit
from qstudio_api.projects import Projects
from qstudio_api.store import SqliteStore

DAY = 86400.0
NOW = time.time()


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    for n in ("QSTUDIO_TRASH_DAYS", "QSTUDIO_RETAIN_RUNS_DAYS", "QSTUDIO_RETAIN_RUN_LOGS_DAYS", "QSTUDIO_RETAIN_CACHE_DAYS"):
        monkeypatch.delenv(n, raising=False)
    store = SqliteStore(str(tmp_path / "r.db"))
    audit.ensure(store)
    objects = LocalObjectStore(str(tmp_path / "objects"))
    _seed(store, objects)
    return {"store": store, "objects": objects, "projects": Projects(store)}


def _seed(store: SqliteStore, objects: LocalObjectStore) -> None:
    for i, age in enumerate((1, 40, 400)):
        created = NOW - age * DAY
        store.create({"id": f"run-{age}", "created": created, "status": "succeeded", "ir_hash": "h", "org_id": "o1", "result_ref": f"results/o1/run-{age}.json", "events": [{"type": "log", "line": "x"}]})
        objects.put(f"results/o1/run-{age}.json", b"{}")
        store.execute("INSERT INTO result_cache (key, org_id, run_id, created) VALUES (?, 'o1', ?, ?)", (f"k{i}", f"run-{age}", created))
        store.execute("INSERT INTO stage_cache (org_id, key, value, created) VALUES ('o1', ?, '{}', ?)", (f"s{i}", created))
        store.execute("INSERT INTO projects (id, org_id, name, created, updated, deleted_at) VALUES (?, 'o1', ?, ?, ?, ?)", (f"p-{age}", f"p-{age}", created, created, created))
    # A run still running long ago: never removed. A cached run pointing at an old run's stored result.
    store.create({"id": "run-running", "created": NOW - 400 * DAY, "status": "running", "ir_hash": "h", "org_id": "o1"})
    store.create({"id": "run-cached", "created": NOW - 1 * DAY, "status": "succeeded", "ir_hash": "h", "org_id": "o1", "result_ref": "results/o1/run-400.json", "cached_from": "run-400"})
    store.execute("INSERT INTO battery_ledger (id, org_id, delta, reason, run_id, ts, meta) VALUES ('l-1', 'o1', -5, 'drain', 'run-400', ?, '{}')", (NOW - 400 * DAY,))


def _ids(store: SqliteStore, sql: str) -> set[str]:
    return {r["id"] for r in store.query(sql)}


def _audit_rows(store: SqliteStore, job: str) -> list[dict[str, Any]]:
    return [{**r, "detail": json.loads(r["detail"]) if r["detail"] else None} for r in store.query("SELECT actor, action, result, detail FROM platform_audit WHERE action = ?", (f"retention.{job}",))]


def test_the_defaults_keep_everything_but_the_trash_after_30_days(ctx: dict[str, Any]) -> None:
    store = ctx["store"]
    res = retention.run_all(store, ctx, now=NOW)
    for job in ("runs", "run_logs", "caches"):
        assert res[job]["skipped"].startswith("keep"), job
        assert _audit_rows(store, job) == []
    assert len(_ids(store, "SELECT id FROM runs")) == 5
    assert _ids(store, "SELECT id FROM projects") == {"p-1"}  # the Trash: 30 days, as before
    assert res["trash"]["projects"] == 2
    [row] = _audit_rows(store, "trash")
    assert row["actor"] == "scheduler:retention" and row["detail"]["projects"] == 2 and row["detail"]["days"] == 30


def test_trash_days_is_configurable(ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_TRASH_DAYS", "500")
    assert retention.run_job("trash", ctx["store"], ctx, now=NOW)["removed"] == 0
    assert len(_ids(ctx["store"], "SELECT id FROM projects")) == 3


def test_run_retention_removes_finished_runs_and_unshared_results(ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    store, objects = ctx["store"], ctx["objects"]
    monkeypatch.setenv("QSTUDIO_RETAIN_RUNS_DAYS", "30")
    dry = retention.run_job("runs", store, ctx, now=NOW, dry_run=True)
    assert dry["would_remove"] == 2 and len(_ids(store, "SELECT id FROM runs")) == 5 and _audit_rows(store, "runs") == []
    res = retention.run_job("runs", store, ctx, now=NOW)
    assert res["runs"] == 2
    assert _ids(store, "SELECT id FROM runs") == {"run-1", "run-running", "run-cached"}
    assert objects.size("results/o1/run-40.json") is None
    assert objects.size("results/o1/run-400.json") is not None  # still the cached run's result
    assert _ids(store, "SELECT run_id AS id FROM result_cache") == {"run-1"}
    assert store.query("SELECT id FROM battery_ledger") == [{"id": "l-1"}]  # the ledger is never touched
    [row] = _audit_rows(store, "runs")
    assert row["detail"]["runs"] == 2 and row["detail"]["result_objects"] == 1


def test_run_log_retention_drops_only_the_event_log(ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    store = ctx["store"]
    monkeypatch.setenv("QSTUDIO_RETAIN_RUN_LOGS_DAYS", "30")
    assert retention.run_job("run_logs", store, ctx, now=NOW)["runs"] == 2
    assert store.get("run-40")["events"] in (None, []) and store.get("run-1")["events"]
    assert _audit_rows(store, "run_logs")[0]["detail"]["runs"] == 2




def test_cache_retention(ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    store = ctx["store"]
    monkeypatch.setenv("QSTUDIO_RETAIN_CACHE_DAYS", "7")
    res = retention.run_job("caches", store, ctx, now=NOW)
    assert res["result_cache"] == 2 and res["stage_cache"] == 2
    assert _audit_rows(store, "caches")[0]["detail"]["stage_cache"] == 2




def test_a_failing_job_is_audited_and_the_others_still_run(ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    store = ctx["store"]

    def boom(*a: Any) -> dict[str, Any]:
        raise RuntimeError("disk full")

    monkeypatch.setitem(retention.JOBS, "caches", boom)
    res = retention.run_all(store, ctx, now=NOW)
    assert res["caches"] == {"error": "RuntimeError: disk full"} and res["trash"]["projects"] == 2
    assert _audit_rows(store, "caches")[0]["result"] == "error"


def test_the_cli_dry_run_removes_nothing(ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("QSTUDIO_DB", ctx["store"].path)
    monkeypatch.delenv("QSTUDIO_DATABASE_URL", raising=False)
    monkeypatch.setenv("QSTUDIO_OBJECTS_DIR", str(ctx["objects"].root))
    monkeypatch.setenv("QSTUDIO_RETAIN_RUNS_DAYS", "30")
    assert retention.main(["run", "--dry-run", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["runs"]["would_remove"] == 2 and out["trash"]["would_remove"] == 2
    assert len(_ids(ctx["store"], "SELECT id FROM runs")) == 5


def test_the_cli_refuses_a_database_behind_this_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Regression (M6): `qstudio retention run` on a never-migrated database failed job by job with OperationalError."""
    import sqlite3

    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    monkeypatch.setenv("QSTUDIO_DB", str(empty))
    monkeypatch.delenv("QSTUDIO_DATABASE_URL", raising=False)
    monkeypatch.setenv("QSTUDIO_OBJECTS_DIR", str(tmp_path / "o"))
    assert retention.main(["run", "--dry-run"]) == 2
    assert "qstudio migrate" in capsys.readouterr().err
