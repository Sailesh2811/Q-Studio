"""Migrations as an explicit release step (Phase 1.12 M3): `qstudio migrate`, its lock, and production never migrating on start."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from qstudio_api import migrate, store as store_mod
from qstudio_api import migrations_ns as migrations
from qstudio_api.store import SCHEMA_VERSION, SchemaBehindError, SqliteStore

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    yield
    store_mod.set_migration_mode(None)


def _env(db: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("QSTUDIO_")}
    env.update({"QSTUDIO_DB": str(db), **extra})
    return env


def test_development_still_migrates_on_open(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "dev.db"))
    assert s.schema_version() == SCHEMA_VERSION


def test_production_never_migrates_on_open(tmp_path: Path, production: None) -> None:
    db = tmp_path / "prod.db"
    with pytest.raises(SchemaBehindError, match="qstudio migrate"):
        SqliteStore(str(db))
    # Nothing was created by the refused open.
    store_mod.set_migration_mode("none")
    assert SqliteStore(str(db)).schema_version() == 0
    store_mod.set_migration_mode(None)


def test_production_opens_a_migrated_database(tmp_path: Path, production: None) -> None:
    db = tmp_path / "prod.db"
    store_mod.set_migration_mode("none")
    res = migrate.migrate_all(SqliteStore(str(db)))
    store_mod.set_migration_mode(None)
    assert res["after"]["at_head"] and "core" in res["applied"]
    s = SqliteStore(str(db))  # check mode: at head, opens
    assert s.schema_version() == SCHEMA_VERSION
    assert migrate.status(s)["at_head"]


def test_a_namespace_behind_is_refused_in_production(tmp_path: Path, production: None) -> None:
    store_mod.set_migration_mode("none")
    s = SqliteStore(str(tmp_path / "ns.db"))
    s.migrate()  # core only
    store_mod.set_migration_mode(None)
    ns, steps = migrate.namespaces()[0]
    with pytest.raises(SchemaBehindError, match=ns):
        migrations.migrate(s, ns, steps)
    assert migrations.migrate(s, ns, steps, apply=True) == len(steps)
    assert migrations.migrate(s, ns, steps) == len(steps)  # now at head: no error


def test_every_namespace_module_is_registered() -> None:
    """A new migration namespace must be in migrate.NAMESPACE_MODULES, or `qstudio migrate` would miss it."""
    found = set()
    for path in (ROOT / "backend/qstudio_api/qstudio_api").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "migrate(store, NAMESPACE, STEPS)" in text:
            rel = path.relative_to(ROOT / "backend/qstudio_api").with_suffix("").as_posix().replace("/", ".")
            found.add(rel)
    assert found == set(migrate.NAMESPACE_MODULES)


def test_cli_check_and_apply(tmp_path: Path) -> None:
    # Staging: production refuses a SQLite database before migrating (settings checked first, Phase 2.5 M5;
    # tests/unit/test_fail_fast_roles.py). The lock and the CLI behave the same.
    db = tmp_path / "cli.db"
    env = _env(db, QSTUDIO_ENV="staging")
    run = lambda *a: subprocess.run([sys.executable, "-m", "qstudio_api.migrate", *a], env=env, capture_output=True, text=True, timeout=300, cwd=ROOT)  # noqa: E731
    behind = run("--check", "--json")
    assert behind.returncode == 1 and json.loads(behind.stdout)["behind"][0] == "core"
    applied = run("--json")
    assert applied.returncode == 0, applied.stderr
    assert json.loads(applied.stdout)["after"]["at_head"]
    assert run("--check").returncode == 0
    again = run("--json")
    assert json.loads(again.stdout)["applied"] == []


def test_two_concurrent_migrators_sqlite(tmp_path: Path) -> None:
    """Both finish, the schema is at head, and the lock serialised them (one waited or found nothing to do)."""
    db = tmp_path / "race.db"
    env = _env(db, QSTUDIO_ENV="staging")  # production refuses SQLite (see test_cli_check_and_apply)
    procs = [subprocess.Popen([sys.executable, "-m", "qstudio_api.migrate", "--json"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT) for _ in range(2)]
    outs = [p.communicate(timeout=300) for p in procs]
    assert [p.returncode for p in procs] == [0, 0], [o[1][-500:] for o in outs]
    results = [json.loads(o[0]) for o in outs]
    assert all(r["after"]["at_head"] for r in results)
    # Exactly one of them applied the core schema; the other saw it at head under the lock.
    assert sorted(bool(r["applied"]) for r in results) == [False, True]
    assert (tmp_path / "race.db.migrate.lock").exists()


def test_lock_excludes_a_second_holder(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "lock.db"))
    with migrate.lock(s):
        assert not migrate.lock_free(s)
        child = subprocess.run(
            [sys.executable, "-c", "import sys; from qstudio_api import migrate; from qstudio_api.store import SqliteStore; sys.exit(0 if migrate.lock_free(SqliteStore(sys.argv[1])) else 7)", str(tmp_path / "lock.db")],
            env=_env(tmp_path / "lock.db"), capture_output=True, text=True, timeout=120, cwd=ROOT,
        )
        assert child.returncode == 7, child.stderr
    assert migrate.lock_free(s)


PG = os.environ.get("QSTUDIO_IT_PG_URL")


@pytest.mark.skipif(not PG, reason="set QSTUDIO_IT_PG_URL to a throwaway PostgreSQL database (it is dropped and recreated)")
def test_two_concurrent_migrators_postgres() -> None:
    import psycopg

    assert PG is not None
    with psycopg.connect(PG, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    # Staging: production checks every setting before migrating (Phase 2.5 M5); this test is about the lock.
    env = {**_env(Path("unused")), "QSTUDIO_ENV": "staging", "QSTUDIO_DATABASE_URL": PG}
    env.pop("QSTUDIO_DB")
    t0 = time.time()
    procs = [subprocess.Popen([sys.executable, "-m", "qstudio_api.migrate", "--json"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT) for _ in range(3)]
    outs = [p.communicate(timeout=300) for p in procs]
    assert [p.returncode for p in procs] == [0, 0, 0], [o[1][-800:] for o in outs]
    results = [json.loads(o[0]) for o in outs]
    assert sum(1 for r in results if r["applied"]) == 1, results
    assert all(r["after"]["at_head"] for r in results)
    assert time.time() - t0 < 300
