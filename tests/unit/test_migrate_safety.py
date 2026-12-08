"""Phase 2.5 M1: data safety at migration time.

* KI-DB-3: ``qstudio migrate`` takes a backup before it changes the schema (SQLite: a consistent copy with the
  backup API; PostgreSQL: ``pg_dump -Fc``), takes none when nothing is pending, and in production refuses to
  migrate when the backup cannot be taken (unless the operator sets ``QSTUDIO_MIGRATE_SKIP_BACKUP`` to a reason).
* KI-DB-1: a product schema newer than this code is refused, on start-up and by ``qstudio migrate``.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import migrate, store as store_mod
from qstudio_api.store import SCHEMA_VERSION, PostgresStore, SqliteStore

FIXTURE = Path(__file__).parent.parent / "fixtures" / "db" / "c74b312.sqlite"
FIXTURE_VERSION = 17


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in ("QSTUDIO_DATABASE_URL", "DATABASE_URL", "QSTUDIO_MIGRATE_BACKUP_DIR", "QSTUDIO_MIGRATE_SKIP_BACKUP", "QSTUDIO_ENV", "QSTUDIO_S3_ENDPOINT", "QSTUDIO_S3_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("QSTUDIO_OBJECTS_DIR", str(tmp_path / "objects"))
    yield
    store_mod.set_migration_mode(None)


def _version(path: Path) -> int:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return int(db.execute("PRAGMA user_version").fetchone()[0])


def _count(path: Path, table: str) -> int:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return int(db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])


def _cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], db: Path, *args: str) -> tuple[int, dict[str, Any], str]:
    monkeypatch.setenv("QSTUDIO_DB", str(db))
    code = migrate.main([*args, "--json"])
    out = capsys.readouterr()
    return code, (json.loads(out.out) if out.out.strip() else {}), out.err


# -- KI-DB-3: a backup before the schema changes -------------------------------------------------------------


def test_migrate_backs_up_a_sqlite_database_before_changing_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture) -> None:
    db = tmp_path / "runs.db"
    shutil.copyfile(FIXTURE, db)
    runs_before = _count(db, "runs")
    with caplog.at_level(logging.INFO, logger="qstudio.migrate"):
        code, res, err = _cli(monkeypatch, capsys, db)
    assert code == 0, err
    assert _version(db) == SCHEMA_VERSION
    backup = Path(res["backup"]["path"])
    assert backup.parent == tmp_path and backup.name.startswith("runs.db.pre-migrate-")
    assert str(backup) in caplog.text  # the path is logged
    # The backup is the database as it was: the old schema, every row.
    assert _version(backup) == FIXTURE_VERSION and _count(backup, "runs") == runs_before
    with sqlite3.connect(backup) as b:
        assert b.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # Restorable: put it back in place of the database, and it opens (and migrates again) like the original.
    restored = tmp_path / "restored.db"
    shutil.copyfile(backup, restored)
    store_mod.set_migration_mode("none")
    assert SqliteStore(str(restored)).schema_version() == FIXTURE_VERSION
    store_mod.set_migration_mode(None)
    code, res, err = _cli(monkeypatch, capsys, restored)
    assert code == 0 and res["after"]["at_head"], err


def test_the_backup_goes_to_the_configured_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "runs.db"
    shutil.copyfile(FIXTURE, db)
    monkeypatch.setenv("QSTUDIO_MIGRATE_BACKUP_DIR", str(tmp_path / "backups"))
    code, res, err = _cli(monkeypatch, capsys, db)
    assert code == 0, err
    backup = Path(res["backup"]["path"])
    assert backup.parent == tmp_path / "backups" and _version(backup) == FIXTURE_VERSION


def test_nothing_pending_takes_no_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "runs.db"
    shutil.copyfile(FIXTURE, db)
    code, first, _ = _cli(monkeypatch, capsys, db)
    assert code == 0 and first["backup"]["path"]
    files = sorted(p.name for p in tmp_path.iterdir())
    code, again, _ = _cli(monkeypatch, capsys, db)
    assert code == 0 and again["applied"] == [] and again["backup"] is None
    assert sorted(p.name for p in tmp_path.iterdir()) == files  # no second copy


def test_an_empty_database_needs_no_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "new.db"
    code, res, _ = _cli(monkeypatch, capsys, db)
    assert code == 0 and res["after"]["at_head"]
    assert res["backup"] == {"path": None, "skipped": "the database was empty: nothing to back up"}
    assert not list(tmp_path.glob("*.pre-migrate-*"))


def test_a_failed_backup_leaves_the_schema_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "runs.db"
    shutil.copyfile(FIXTURE, db)
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    # Production settings (which refuse SQLite before migrating, Phase 2.5 M5) are not what this test is about.
    monkeypatch.setattr("qstudio_api.settings.enforce", lambda *a, **k: [])

    def boom(*a: Any, **k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(migrate, "_sqlite_backup", boom)
    code, _, err = _cli(monkeypatch, capsys, db)
    assert code == 4 and "disk full" in err and "QSTUDIO_MIGRATE_SKIP_BACKUP" in err
    assert _version(db) == FIXTURE_VERSION


# -- PostgreSQL: pg_dump, refused in production when it fails (subprocess mocked; no server needed) ---------


def _pg_store(url: str = "postgresql://studio:s3cret@db.internal:5432/qstudio") -> PostgresStore:
    s = PostgresStore.__new__(PostgresStore)
    s.url = url
    return s


class _Proc:
    def __init__(self, code: int, stderr: bytes = b"") -> None:
        self.returncode, self.stderr, self.stdout = code, stderr, b""


def _pending() -> dict[str, Any]:
    return {"at_head": False, "behind": ["core"], "schema": {"core": {"applied": 18, "head": SCHEMA_VERSION}}}


def test_production_refuses_to_migrate_when_pg_dump_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setenv("QSTUDIO_MIGRATE_BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/pg_dump")
    seen: dict[str, Any] = {}

    def run(argv: list[str], **kw: Any) -> _Proc:
        seen["argv"], seen["env"] = argv, kw.get("env") or {}
        return _Proc(1, b'pg_dump: error: connection to server failed: password "s3cret" rejected')

    monkeypatch.setattr(migrate.subprocess, "run", run)
    with pytest.raises(migrate.BackupRefused) as exc:
        migrate.backup_before(_pg_store(), _pending())
    msg = str(exc.value)
    assert "pg_dump failed" in msg and "QSTUDIO_MIGRATE_SKIP_BACKUP" in msg and "s3cret" not in msg
    assert "--format=custom" in seen["argv"] and not any("s3cret" in a for a in seen["argv"])
    assert seen["env"].get("PGPASSWORD") == "s3cret"  # the password travels in the environment only


def test_production_refuses_to_migrate_without_pg_dump(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setenv("QSTUDIO_MIGRATE_BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: None)
    with pytest.raises(migrate.BackupRefused, match="pg_dump is not installed"):
        migrate.backup_before(_pg_store(), _pending())


def test_production_refuses_a_backup_that_would_be_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    """No backup directory and no S3 bucket: a dump inside the pre-deploy container would vanish with it."""
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/pg_dump")
    monkeypatch.setattr(migrate.subprocess, "run", lambda argv, **kw: _Proc(0))
    with pytest.raises(migrate.BackupRefused, match="QSTUDIO_MIGRATE_BACKUP_DIR"):
        migrate.backup_before(_pg_store(), _pending())


def test_the_operator_override_needs_a_reason_and_is_logged(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setattr(migrate.shutil, "which", lambda name: None)
    monkeypatch.setenv("QSTUDIO_MIGRATE_SKIP_BACKUP", "   ")  # blank is no reason: still refused
    with pytest.raises(migrate.BackupRefused):
        migrate.backup_before(_pg_store(), _pending())
    monkeypatch.setenv("QSTUDIO_MIGRATE_SKIP_BACKUP", "Railway volume snapshot taken 2026-11-09 10:00 by ops")
    with caplog.at_level(logging.WARNING, logger="qstudio.migrate"):
        res = migrate.backup_before(_pg_store(), _pending())
    assert res == {"path": None, "skipped": "operator override: Railway volume snapshot taken 2026-11-09 10:00 by ops"}
    assert "WITHOUT a backup" in caplog.text and "Railway volume snapshot" in caplog.text


def test_pg_dump_goes_to_the_backup_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setenv("QSTUDIO_MIGRATE_BACKUP_DIR", str(tmp_path / "dumps"))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/pg_dump")

    def run(argv: list[str], **kw: Any) -> _Proc:
        Path(argv[argv.index("--file") + 1]).write_bytes(b"PGDMP fake")
        return _Proc(0)

    monkeypatch.setattr(migrate.subprocess, "run", run)
    res = migrate.backup_before(_pg_store(), _pending())
    path = Path(res["path"])
    assert path.parent == tmp_path / "dumps" and path.name.startswith("qstudio.pre-migrate-core18-") and path.suffix == ".dump"
    assert path.read_bytes() == b"PGDMP fake"


def test_pg_dump_goes_to_the_object_store_without_a_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/pg_dump")

    def run(argv: list[str], **kw: Any) -> _Proc:
        Path(argv[argv.index("--file") + 1]).write_bytes(b"PGDMP fake")
        return _Proc(0)

    monkeypatch.setattr(migrate.subprocess, "run", run)
    from qstudio_api.objects import LocalObjectStore

    objects = LocalObjectStore(str(tmp_path / "bucket"))
    monkeypatch.setattr(migrate, "_object_store", lambda: objects)
    res = migrate.backup_before(_pg_store(), _pending())
    assert res["object"].startswith("backups/pre-migrate/qstudio.pre-migrate-core18-") and res["path"] is None
    assert objects.get(res["object"]) == b"PGDMP fake"
    assert not list(tmp_path.glob("**/*.dump.tmp"))


def test_outside_production_a_failed_dump_warns_and_migrates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("QSTUDIO_MIGRATE_BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: None)
    with caplog.at_level(logging.WARNING, logger="qstudio.migrate"):
        res = migrate.backup_before(_pg_store(), _pending())
    assert res["path"] is None and "pg_dump is not installed" in res["skipped"]
    assert "pg_dump is not installed" in caplog.text


def test_nothing_pending_runs_no_pg_dump(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*a: Any, **k: Any) -> None:
        raise AssertionError("pg_dump must not run")

    monkeypatch.setattr(migrate.subprocess, "run", never)
    assert migrate.backup_before(_pg_store(), {"at_head": True, "behind": [], "schema": {"core": {"applied": SCHEMA_VERSION, "head": SCHEMA_VERSION}}}) is None


# -- KI-DB-1: a schema newer than this code is refused ---------------------------------------------------------


def _ahead(path: Path) -> Path:
    SqliteStore(str(path))
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    return path


def test_startup_refuses_a_schema_newer_than_the_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = _ahead(tmp_path / "newer.db")
    with pytest.raises(store_mod.SchemaAheadError, match=rf"step {SCHEMA_VERSION + 1}.*knows {SCHEMA_VERSION}"):
        SqliteStore(str(db))  # development: migrate on open
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    with pytest.raises(store_mod.SchemaAheadError, match="restoring the backup"):
        SqliteStore(str(db))  # production: check on open
    assert _version(db) == SCHEMA_VERSION + 1  # nothing was changed


def test_migrate_refuses_a_schema_newer_than_the_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    db = _ahead(tmp_path / "newer.db")
    code, res, err = _cli(monkeypatch, capsys, db, "--check")
    assert code == 5 and res["ahead"] == ["core"], err
    code, _, err = _cli(monkeypatch, capsys, db)
    assert code == 5 and "newer than this code" in err
    assert not list(tmp_path.glob("*.pre-migrate-*"))  # refused before any backup or change
    assert _version(db) == SCHEMA_VERSION + 1


def test_a_platform_namespace_newer_than_the_code_is_refused_by_migrate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "ns.db"
    code, _, _ = _cli(monkeypatch, capsys, db)
    assert code == 0
    ns, steps = migrate.namespaces()[0]
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO platform_migrations (namespace, step, applied) VALUES (?, ?, 0)", (ns, len(steps) + 1))
    code, res, _ = _cli(monkeypatch, capsys, db, "--check")
    assert code == 5 and res["ahead"] == [ns]
