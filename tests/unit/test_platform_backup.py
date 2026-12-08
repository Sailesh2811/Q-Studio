"""scripts/platform_backup.py on SQLite: backup, restore, row counts, the migrate check (docs/release/BACKUP_RESTORE.md).

The data is the previous release's database (tests/fixtures/db/c74b312.sqlite, see test_migrations_upgrade.py),
upgraded to this code's schema first, so the backup carries real rows of every kind that release wrote.
PostgreSQL and the bucket copy are tested in tests/integration/test_backup_restore.py.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from types import ModuleType

import pytest

from conftest import ROOT
from qstudio_api import migrate
from qstudio_api import store as store_mod
from qstudio_api.store import SqliteStore

FIXTURE = ROOT / "tests" / "fixtures" / "db" / "c74b312.sqlite"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("platform_backup_under_test", ROOT / "scripts" / "platform_backup.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


pb = _load()


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """The previous release's database, migrated to head (as `qstudio migrate` does)."""
    path = tmp_path / "live" / "runs.db"
    path.parent.mkdir()
    shutil.copy(FIXTURE, path)
    store_mod.set_migration_mode("none")
    try:
        res = migrate.migrate_all(SqliteStore(str(path)))
    finally:
        store_mod.set_migration_mode(None)
    assert res["after"]["at_head"]
    return path


def test_backup_restore_round_trip_keeps_every_row(db: Path, tmp_path: Path) -> None:
    before = pb.counts(str(db))
    assert sum(before.values()) > 0 and before["runs"] >= 2 and before["project_workflows"] >= 2

    info = pb.backup(str(db), tmp_path / "b" / "runs.sqlite")
    assert info["kind"] == "sqlite" and info["bytes"] > 0
    assert pb.check_checksum(tmp_path / "b" / "runs.sqlite") is True

    target = tmp_path / "restored" / "runs.db"
    pb.restore(str(target), tmp_path / "b" / "runs.sqlite")
    cmp = pb.compare(before, pb.counts(str(target)))
    assert cmp["equal"], cmp["differences"]
    assert cmp["tables"] == len(before)

    # The restored file is at this code's schema head: `qstudio migrate --check` in a child process says so.
    report = pb.migrate_check(str(target))
    assert report["at_head"] is True, report

    # Same content, not only the same counts.
    a = sqlite3.connect(db).execute("SELECT id, doc FROM project_workflows ORDER BY id").fetchall()
    b = sqlite3.connect(target).execute("SELECT id, doc FROM project_workflows ORDER BY id").fetchall()
    assert a == b


def test_restore_refuses_an_existing_file_without_recreate(db: Path, tmp_path: Path) -> None:
    pb.backup(str(db), tmp_path / "x.sqlite")
    with pytest.raises(pb.BackupError, match="--recreate"):
        pb.restore(str(db), tmp_path / "x.sqlite")


def test_recreate_moves_the_old_file_aside(db: Path, tmp_path: Path) -> None:
    pb.backup(str(db), tmp_path / "x.sqlite")
    sqlite3.connect(db).execute("DELETE FROM runs").connection.commit()
    out = pb.restore(str(db), tmp_path / "x.sqlite", recreate=True)
    assert Path(out["previous_file"]).exists()
    assert pb.counts(str(db))["runs"] >= 2
    assert pb.counts(out["previous_file"])["runs"] == 0


def test_a_damaged_backup_is_refused(db: Path, tmp_path: Path) -> None:
    pb.backup(str(db), tmp_path / "x.sqlite")
    with (tmp_path / "x.sqlite").open("ab") as fh:
        fh.write(b"tampered")
    with pytest.raises(pb.BackupError, match="sha256"):
        pb.restore(str(tmp_path / "new.db"), tmp_path / "x.sqlite")


def test_migrate_check_reports_a_schema_behind(tmp_path: Path) -> None:
    old = tmp_path / "old.db"
    shutil.copy(FIXTURE, old)
    assert pb.migrate_check(str(old))["at_head"] is False


def test_counts_cli_compares_two_databases(db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = tmp_path / "other.db"
    shutil.copy(db, other)
    assert pb.main(["counts", "--db", str(db), "--db", str(other)]) == 0
    assert json.loads(capsys.readouterr().out)["equal"] is True
    sqlite3.connect(other).execute("DELETE FROM runs").connection.commit()
    assert pb.main(["counts", "--db", str(db), "--db", str(other)]) == 1
    assert "runs" in json.loads(capsys.readouterr().out)["differences"]


def test_passwords_never_printed_or_passed_as_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "postgresql://qstudio:s3cr%40t-pw@db.example:5432/qstudio?sslmode=require"
    assert "s3cr" not in pb.redact(url) and pb.redact(url).startswith("postgresql://qstudio:***@db.example:5432/qstudio")
    bare, pw = pb.split_password(url)
    assert pw == "s3cr@t-pw" and "s3cr" not in bare and bare.endswith("@db.example:5432/qstudio?sslmode=require")
    # The image route passes PGPASSWORD by name only.
    monkeypatch.setattr(pb.shutil, "which", lambda tool: "/usr/bin/docker" if tool == "docker" else None)
    argv = pb.pg_command("pg_dump", ["--dbname", bare], "auto", pb.PG_IMAGE)
    assert argv[:2] == ["docker", "run"] and "PGPASSWORD" in argv and not any("s3cr" in a for a in argv)
    assert pb.with_database(url, "postgres").split("?")[0].endswith("/postgres")


def test_bucket_sync_needs_both_remotes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in list(pb.os.environ):
        if k.startswith("RCLONE_CONFIG_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("RCLONE_CONFIG_SRC_TYPE", "s3")
    with pytest.raises(pb.BackupError, match="RCLONE_CONFIG_DST_TYPE"):
        pb.bucket_sync("a", "b")


