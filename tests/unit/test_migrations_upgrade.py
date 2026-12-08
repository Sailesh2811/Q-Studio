"""Upgrading a database written by the previous release, and rolling the upgrade back.

``tests/fixtures/db/c74b312.sqlite`` is a SQLite store written by commit c74b312
(origin/main before Phase 1.11: product schema 17, no ``platform_*`` tables). It was
made by running that commit's API (``uvicorn qstudio_api.main:app`` from a
``git worktree`` of c74b312, ``QSTUDIO_AUTH=dev``, every driver ``none``) on an empty
file and creating, through its HTTP API: a dev account (mig@example.test), a project
with two workflows and a folder, a user setting, a project secret and an org secret,
a snippet, a synced workflow, two simulator runs of
``tests/fixtures/graphs/grover_builtin.json`` (with their stage and result cache), a
saved artifact, a dataset plus the Iris sample dataset, and a deployed instance (its
Docker deploy failed, which leaves the instance and deployment records). The file was
then compacted (``PRAGMA page_size = 1024; VACUUM``).

Both secrets are throwaway values sealed with the throwaway key ``SECRET_KEY`` below
(base64 of 32 bytes ``b"m"``); nothing else secret is in the file.

The upgrade runs exactly as in production: a fresh process imports the API, which
migrates the product store and every platform namespace on start-up. Rollback is the
documented one (docs/deploy/operators/upgrades.md): restore the copy taken before the
upgrade.
"""

from __future__ import annotations

import base64
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import ROOT
from qstudio_api import store as store_mod
from qstudio_api.migrations_ns import applied, migrate
from qstudio_api.store import SCHEMA_VERSION, SqliteStore

FIXTURE = Path(__file__).parent.parent / "fixtures" / "db" / "c74b312.sqlite"
PREVIOUS_VERSION = 17
SECRET_KEY = base64.b64encode(b"m" * 32).decode()

ORG = "o-01a18697-aff6-7632-bce5-1c475051fc7a"
USER = "u-01a18697-aff6-7620-b48e-6a861c67f841"
PROJECT = "p-01a18697-affa-7502-9cef-605a82a46d61"
RUN = "01a18697-b017-7bde-87cd-0f3f7f93994c"
ARTIFACT = "art_01a18698199773c986eb055deea2ddff"
#: Rows the previous version wrote that the tests name (the rest is compared row by row).
EXPECTED = {"runs": 2, "artifacts": 21, "projects": 1, "project_workflows": 2, "workflows": 1, "datasets": 2, "dataset_versions": 1,
            "secrets": 1, "project_secrets": 1, "instances": 1, "deployments": 1, "users": 1, "orgs": 1, "snippets": 1}


def _tables(path: Path) -> list[str]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def _user_version(path: Path) -> int:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return int(db.execute("PRAGMA user_version").fetchone()[0])


def _rows(path: Path, tables: list[str]) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of ``tables``, in a stable order, over the columns the previous version had."""
    out = {}
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        for t in tables:
            out[t] = sorted(db.execute(f'SELECT * FROM "{t}"').fetchall(), key=repr)
    return out


def _columns(path: Path, table: str) -> list[str]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]


def _platform_steps(path: Path) -> dict[str, int]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        return {r[0]: r[1] for r in db.execute("SELECT namespace, MAX(step) FROM platform_migrations GROUP BY namespace")}


def _start_api(db: Path, tmp: Path) -> None:
    """Start-up of the current API on ``db`` in a fresh process (it migrates, then exits)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("QSTUDIO_")}
    env.update(
        QSTUDIO_DB=str(db), QSTUDIO_OBJECTS_DIR=str(tmp / "objects"), QSTUDIO_SECRET_KEY=SECRET_KEY, QSTUDIO_AUTH="off",
        QSTUDIO_BATTERIES="off", QSTUDIO_SEED_CATALOG="off", QSTUDIO_PLATFORM_LOOPS="off", QSTUDIO_INSTANCE_TICK="3600",
    )
    done = subprocess.run([sys.executable, "-c", "import qstudio_api.main"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-4000:]


@pytest.fixture
def previous(tmp_path: Path) -> Path:
    copy = tmp_path / "runs.db"
    shutil.copyfile(FIXTURE, copy)
    return copy


@pytest.fixture(scope="module")
def fresh_steps(tmp_path_factory: pytest.TempPathFactory) -> dict[str, int]:
    """The platform namespaces and steps an empty database reaches with this code."""
    tmp = tmp_path_factory.mktemp("fresh")
    _start_api(tmp / "empty.db", tmp)
    assert _user_version(tmp / "empty.db") == SCHEMA_VERSION
    return _platform_steps(tmp / "empty.db")


def test_the_fixture_is_the_previous_version() -> None:
    assert _user_version(FIXTURE) == PREVIOUS_VERSION
    tables = _tables(FIXTURE)
    assert not [t for t in tables if t.startswith("platform_")]
    rows = _rows(FIXTURE, list(EXPECTED))
    assert {t: len(r) for t, r in rows.items()} == EXPECTED


def test_upgrade_from_the_previous_version_keeps_every_row(previous: Path, tmp_path: Path, fresh_steps: dict[str, int], monkeypatch: pytest.MonkeyPatch) -> None:
    before_tables = _tables(previous)
    before = _rows(previous, before_tables)
    columns = {t: _columns(previous, t) for t in before_tables}

    _start_api(previous, tmp_path)

    assert _user_version(previous) == SCHEMA_VERSION
    assert _platform_steps(previous) == fresh_steps  # every namespace, every step
    assert set(before_tables) <= set(_tables(previous))
    # Every previous row is still there, unchanged, in the columns it had.
    with sqlite3.connect(f"file:{previous}?mode=ro", uri=True) as db:
        for t in before_tables:
            cols = ", ".join(f'"{c}"' for c in columns[t])
            after = sorted(db.execute(f'SELECT {cols} FROM "{t}"').fetchall(), key=repr)
            if t == "meta":  # the first start with a key records its key check (decision 7e), and the process that
                # ran the loops holds the scheduler's leader lock (leader.py, BT-16) and records its ledger check and
                # backup state (Phase 2.5 M6: runtime state, not migrated data); nothing else changes
                after = [r for r in after if r[0] != "secret_key_check" and not str(r[0]).startswith(("leader:", "ledger:", "backup:"))]
            assert after == before[t], t

    # Content through the current code: the run, the workflow documents, the artifact, the sealed secrets.
    monkeypatch.setenv("QSTUDIO_SECRET_KEY", SECRET_KEY)
    s = SqliteStore(str(previous))
    run = s.get(RUN)
    assert run is not None and run["status"] == "succeeded" and run["org_id"] == ORG and run["result"]["results"]
    docs = s.query("SELECT name, doc FROM project_workflows WHERE project_id = ? ORDER BY name", (PROJECT,))
    assert [d["name"] for d in docs] == ["Grover", "Second workflow"] and all('"nodes"' in d["doc"] for d in docs)
    art = s.query("SELECT name, run_id FROM artifacts WHERE id = ?", (ARTIFACT,))
    assert art == [{"name": "grover counts", "run_id": RUN}]
    from qstudio_api.vault import ProjectSecrets, Vault

    assert Vault(s).values(ORG) == {"ORG_TOKEN": "throwaway-org-value"}
    assert ProjectSecrets(s).values(ORG, PROJECT) == {"PROJ_TOKEN": "throwaway-project-value"}

    # A second start is a no-op on the data.
    after_first = _rows(previous, before_tables)
    _start_api(previous, tmp_path)
    assert _rows(previous, before_tables) == after_first
    assert _user_version(previous) == SCHEMA_VERSION


def test_rollback_restores_the_pre_upgrade_backup(previous: Path, tmp_path: Path) -> None:
    backup = tmp_path / "runs.db.before-upgrade"
    shutil.copyfile(previous, backup)  # the documented step 1 of an upgrade (API stopped)

    _start_api(previous, tmp_path)
    assert _user_version(previous) == SCHEMA_VERSION
    assert "platform_migrations" in _tables(previous)

    # Roll back: stop the API, put the backup back (and drop any journal of the newer file).
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{previous}{suffix}").unlink(missing_ok=True)
    shutil.copyfile(backup, previous)

    assert previous.read_bytes() == backup.read_bytes() == FIXTURE.read_bytes()
    assert _user_version(previous) == PREVIOUS_VERSION
    assert not [t for t in _tables(previous) if t.startswith("platform_")]
    # And the restored file upgrades again like the first time.
    _start_api(previous, tmp_path)
    assert _user_version(previous) == SCHEMA_VERSION


# -- a failed step leaves the previous schema (SQLite DDL is transactional only inside BEGIN) --------


def test_a_failed_store_step_leaves_no_partial_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = str(tmp_path / "runs.db")
    SqliteStore(path)
    bad = ["ALTER TABLE runs ADD COLUMN probe TEXT", "CREATE TABLE runs (id TEXT)"]  # the second fails
    monkeypatch.setattr(store_mod, "MIGRATIONS", [*store_mod.MIGRATIONS, bad])
    with pytest.raises(sqlite3.OperationalError):
        SqliteStore(path)
    assert _user_version(Path(path)) == SCHEMA_VERSION
    assert "probe" not in _columns(Path(path), "runs")  # the ALTER rolled back with the step
    # The corrected step then applies cleanly (it would fail with "duplicate column" if the ALTER had stuck).
    monkeypatch.setattr(store_mod, "MIGRATIONS", [*store_mod.MIGRATIONS[:-1], bad[:1]])
    SqliteStore(path)
    assert _user_version(Path(path)) == SCHEMA_VERSION + 1 and "probe" in _columns(Path(path), "runs")


def test_a_failed_platform_step_leaves_no_partial_schema(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "runs.db"))
    bad = [["CREATE TABLE IF NOT EXISTS mig_p (id TEXT PRIMARY KEY)", "ALTER TABLE mig_p ADD COLUMN since REAL", "CREATE TABLE mig_p (x TEXT)"]]
    with pytest.raises(sqlite3.OperationalError):
        migrate(s, "test.partial", bad)
    assert applied(s, "test.partial") == 0
    assert "mig_p" not in _tables(Path(s.path))
    assert migrate(s, "test.partial", [bad[0][:2]]) == 1
    assert _columns(Path(s.path), "mig_p") == ["id", "since"]
