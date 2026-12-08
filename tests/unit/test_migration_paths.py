"""Phase 2.5 M1: the migration paths a release must take, on SQLite (PostgreSQL variants skip without a server).

* an empty database to head;
* a database written by release ``v0.9.0-beta.1`` to head: ``tests/fixtures/db/v0.9.0-beta.1.sqlite``, made by
  that tag's own code (``tests/fixtures/db/make_v0_9_0_beta_1.py``, which documents the rows it wrote).

Each upgrade runs ``qstudio migrate`` (``migrate.main``), keeps every row, and ends with the same tables and
columns as a database this code creates from nothing.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import migrate, schema_repair, store as store_mod
from qstudio_api.store import MIGRATIONS, SCHEMA_VERSION, SqliteStore

DB_FIXTURES = Path(__file__).parent.parent / "fixtures" / "db"
BETA1 = DB_FIXTURES / "v0.9.0-beta.1.sqlite"
BETA1_VERSION = 18
ORG, PROJECT, RUN = "o-beta1-org", "p-beta1-project", "r-beta1-run"
PG = os.environ.get("QSTUDIO_IT_PG_URL")
NO_PG = "PostgreSQL not available: set QSTUDIO_IT_PG_URL to a throwaway database (it is emptied); needs Docker or a server, not run in M1"


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in ("QSTUDIO_DATABASE_URL", "DATABASE_URL", "QSTUDIO_MIGRATE_BACKUP_DIR", "QSTUDIO_MIGRATE_SKIP_BACKUP", "QSTUDIO_ENV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("QSTUDIO_OBJECTS_DIR", str(tmp_path / "objects"))
    yield
    store_mod.set_migration_mode(None)


def _migrate(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], db: Path) -> dict[str, Any]:
    monkeypatch.setenv("QSTUDIO_DB", str(db))
    code = migrate.main(["--json"])
    out = capsys.readouterr()
    assert code == 0, out.err
    res: dict[str, Any] = json.loads(out.out)
    return res


#: Tables of the deployment platform (removed 2026-11-23): an older database keeps them, untouched, and a new
#: one never has them.
LEFT_BEHIND = {
    "compute_domains",
    "compute_endpoints",
    "compute_exec_grants",
    "compute_job_runs",
    "compute_meter",
    "compute_requests",
    "compute_revisions",
    "compute_snapshots",
    "compute_state",
    "database_backups",
    "database_heartbeats",
    "database_meter",
    "database_ops",
    "database_queries",
    "database_state",
    "database_users",
    "database_verifications",
    "database_wal",
    "functions_alias_history",
    "functions_aliases",
    "functions_bundles",
    "functions_invocations",
    "functions_messages",
    "functions_state",
    "functions_versions",
    "functions_workers",
    "monitor_alarm_history",
    "monitor_alarm_state",
    "monitor_deliveries",
    "monitor_leases",
    "monitor_log_cursors",
    "monitor_spans",
    "monitor_uptime_results",
    "platform_event_cursors",
    "platform_event_receipts",
    "platform_keys",
    "platform_outbox",
    "platform_resources",
    "storage_attachments",
    "storage_buckets",
    "storage_event_keys",
    "storage_scopes",
    "storage_usage",
}
#: The platform's migration namespaces, likewise left in older databases.
LEFT_BEHIND_NAMESPACES = {"compute", "databases", "events", "functions", "keys", "monitor", "resources", "storage"}


def _schema(path: Path) -> dict[str, set[str]]:
    """Every table and its column names (SQLite)."""
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        return {t: {r[1] for r in db.execute(f'PRAGMA table_info("{t}")')} for t in tables}


def _indexes(path: Path) -> set[str]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")}


def _steps(path: Path) -> dict[str, int]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return dict(db.execute("SELECT namespace, MAX(step) FROM platform_migrations GROUP BY namespace").fetchall())


@pytest.fixture(scope="module")
def head(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A database this code creates from nothing (``qstudio migrate`` on an empty file)."""
    path = tmp_path_factory.mktemp("head") / "head.db"
    store_mod.set_migration_mode("none")
    try:
        res = migrate.migrate_all(SqliteStore(str(path)))
    finally:
        store_mod.set_migration_mode(None)
    assert res["after"]["at_head"]
    return path


def test_an_empty_database_migrates_to_head(head: Path) -> None:
    with sqlite3.connect(head) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == len(MIGRATIONS)
    assert _steps(head) == {ns: len(steps) for ns, steps in migrate.namespaces(SqliteStore(str(head)))}
    # The product tables are exactly what the migration list produces (the reference schema_repair checks against).
    ref = schema_repair.reference(MIGRATIONS)
    want = {t: {c for c in schema_repair._columns(ref, t)} for t in schema_repair._tables(ref)}
    assert {t: cols for t, cols in _schema(head).items() if t in want} == want


def test_the_beta1_fixture_is_that_release(tmp_path: Path) -> None:
    with sqlite3.connect(f"file:{BETA1}?mode=ro", uri=True) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == BETA1_VERSION
        assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    # Namespaces as that release had them (the M3 hardware namespace, the admin contract's, Aiden's came later).
    assert "hardware" not in _steps(BETA1)


def test_a_beta1_database_migrates_to_head_and_keeps_its_data(tmp_path: Path, head: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "runs.db"
    shutil.copyfile(BETA1, db)
    with sqlite3.connect(db) as conn:
        before = {t: sorted(conn.execute(f'SELECT * FROM "{t}"').fetchall(), key=repr) for t in ("projects", "project_workflows", "workflows", "battery_ledger", "datasets", "orgs", "users", "memberships")}
        before_cols = {t: [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')] for t in before}

    res = _migrate(monkeypatch, capsys, db)

    assert res["after"]["at_head"] and "core" in res["applied"]
    assert res["backup"]["path"] and Path(res["backup"]["path"]).exists()  # KI-DB-3: the beta.1 file, kept
    # Data survives: every row of these tables, in the columns it had.
    with sqlite3.connect(db) as conn:
        for t, rows in before.items():
            cols = ", ".join(f'"{c}"' for c in before_cols[t])
            assert sorted(conn.execute(f'SELECT {cols} FROM "{t}"').fetchall(), key=repr) == rows, t
    s = SqliteStore(str(db))
    run = s.get(RUN)
    assert run is not None and run["status"] == "succeeded" and run["org_id"] == ORG and run["project_id"] == PROJECT
    assert run["result"]["results"]["aer_shots"]["counts"] == {"00": 509, "11": 515}
    assert s.query("SELECT COALESCE(SUM(delta), 0) AS level FROM battery_ledger WHERE org_id = ?", (ORG,))[0]["level"] == 10_000_000 - 1_250
    assert [d["name"] for d in s.query("SELECT name FROM datasets WHERE org_id = ?", (ORG,))] == ["Iris"]
    assert '"bell_state"' in s.query("SELECT doc FROM project_workflows WHERE project_id = ?", (PROJECT,))[0]["doc"]
    # Same schema as a database this code creates from nothing: tables, columns, indexes, namespace steps.
    assert {t: c for t, c in _schema(db).items() if t not in LEFT_BEHIND} == _schema(head)
    assert {i for i in _indexes(db) if not any(i.startswith(t) for t in ("compute_", "database_", "functions_", "monitor_", "storage_", "platform_resources", "platform_outbox", "platform_keys", "platform_event"))} == _indexes(head)
    assert {n: v for n, v in _steps(db).items() if n not in LEFT_BEHIND_NAMESPACES} == _steps(head)
    # And it opens in production (check mode): nothing behind, nothing ahead.
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    assert migrate.status(SqliteStore(str(db)))["at_head"]


# -- PostgreSQL (written, skipped without a server) ------------------------------------------------------------


def _pg_reset(url: str) -> None:
    import psycopg

    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")


def _pg_schema(url: str) -> dict[str, set[str]]:
    import psycopg

    with psycopg.connect(url) as conn:
        rows = conn.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'").fetchall()
    out: dict[str, set[str]] = {}
    for t, c in rows:
        out.setdefault(t, set()).add(c)
    return out


@pytest.mark.skipif(not PG, reason=NO_PG)
def test_postgres_an_empty_database_migrates_to_head(head: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert PG is not None
    _pg_reset(PG)
    store_mod.set_migration_mode("none")
    res = migrate.migrate_all(store_mod.PostgresStore(PG))
    store_mod.set_migration_mode(None)
    assert res["after"]["at_head"]
    pg = _pg_schema(PG)
    sqlite_head = _schema(head)
    # PostgreSQL has the version table and the PostgreSQL-only namespaces on top; every SQLite table is there alike.
    assert {t: pg.get(t) for t in sqlite_head} == sqlite_head


@pytest.mark.skipif(not PG, reason=NO_PG)
def test_postgres_a_beta1_database_migrates_to_head_and_keeps_its_data(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert PG is not None
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", "v0.9.0-beta.1^{commit}"], cwd=DB_FIXTURES, capture_output=True).returncode != 0:
        pytest.skip("the v0.9.0-beta.1 tag is not in this clone (the PostgreSQL variant builds the database with the tag's code)")
    import importlib.util

    spec = importlib.util.spec_from_file_location("make_beta1", DB_FIXTURES / "make_v0_9_0_beta_1.py")
    assert spec and spec.loader
    make = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make)
    _pg_reset(PG)
    make.build_postgres(PG, tmp_path)
    monkeypatch.setenv("QSTUDIO_MIGRATE_BACKUP_DIR", str(tmp_path / "dumps"))
    store_mod.set_migration_mode("none")
    s = store_mod.PostgresStore(PG)
    res = migrate.migrate_all(s)
    store_mod.set_migration_mode(None)
    assert res["after"]["at_head"] and res["backup"]["path"]  # pg_dump ran (needs a client of the server's major)
    run = s.get(RUN)
    assert run is not None and run["status"] == "succeeded"
    assert s.query("SELECT COALESCE(SUM(delta), 0) AS level FROM battery_ledger WHERE org_id = ?", (ORG,))[0]["level"] == 10_000_000 - 1_250
    assert [d["name"] for d in s.query("SELECT name FROM datasets WHERE org_id = ?", (ORG,))] == ["Iris"]
    assert len(s.query("SELECT id FROM project_workflows WHERE project_id = ?", (PROJECT,))) == 1
    upgraded = _pg_schema(PG)
    _pg_reset(PG)
    store_mod.set_migration_mode("none")
    migrate.migrate_all(store_mod.PostgresStore(PG))
    store_mod.set_migration_mode(None)
    assert upgraded == _pg_schema(PG)  # the same tables and columns as a database created by this code
