"""Database migrations as an explicit release step: ``qstudio migrate`` / ``python -m qstudio_api.migrate``.

Applies every missing schema step, the product's (``store.MIGRATIONS``) and
each module's namespace (``migrations_ns.py``), while holding a
database-wide lock, so two migrators (two replicas, a retried pre-deploy
command) never race:

* PostgreSQL: ``pg_advisory_lock`` on a dedicated connection (released when it closes);
* SQLite: an exclusive lock on ``<database>.migrate.lock`` next to the file.

Before it changes anything it takes a backup (KI-DB-3), unless nothing is
pending or the database is empty:

* SQLite: a consistent copy with the sqlite3 backup API, ``<file>.pre-migrate-core<N>-<UTC time>``
  next to the file (or in ``QSTUDIO_MIGRATE_BACKUP_DIR``);
* PostgreSQL: ``pg_dump --format=custom`` to ``QSTUDIO_MIGRATE_BACKUP_DIR``, or, without it, to the
  object store under ``backups/pre-migrate/`` (the pre-deploy container's own disk is thrown away).

If the backup cannot be taken, production refuses to migrate (exit 4) unless the operator sets
``QSTUDIO_MIGRATE_SKIP_BACKUP`` to a reason (logged); elsewhere it warns and migrates. A schema newer
than this code (a newer release migrated it) is refused before anything else (exit 5, KI-DB-1).

With ``QSTUDIO_ENV=production`` the API, the scheduler and the workers never
migrate on start; they refuse a schema that is behind (``SchemaBehindError``,
``/readyz`` 503). On Railway this command is the ``api`` service's pre-deploy
command. In development the store still migrates itself when opened.

    qstudio migrate            # apply, then print the state
    qstudio migrate --check    # exit 1 if anything is behind (changes nothing)
    qstudio migrate --json

Exit codes: 0 at head; 1 still behind (``--check``: behind); 2 cannot open the database; 3 lock timeout;
4 backup failed (refused); 5 the schema is newer than this code.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import logging
import os
import qstudio_config
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from . import store as store_mod
from .store import SCHEMA_VERSION, PostgresStore, SchemaAheadError, SqliteStore, SqlStore, ahead_message

log = logging.getLogger("qstudio.migrate")

#: Every module that owns a migration namespace (``NAMESPACE`` and ``STEPS``).
NAMESPACE_MODULES = (
    "qstudio_api.audit",
    # The deployment platform's namespaces (events, keys, compute, databases, functions, monitor, storage) were
    # removed with it; their tables stay untouched in existing databases.
    # Phase 2.2 B1: the admin contract's Studio-owned tables, then the contract schema (PostgreSQL only).
    "qstudio_api.admin_contract.schema",
    "qstudio_api.admin_contract.pg",
    # Phase 2.5 M3: real-hardware job records, approvals and run-start idempotency keys.
    "qstudio_api.hardware",
    # Phase 2.5 M6: the Batteries ledger's reconciliation checkpoints.
    "qstudio_api.ledger_check",
)
#: pg_advisory_lock key: "qstudio-migrate" (any fixed 64-bit value; documented for operators).
LOCK_KEY = 0x71737475646D6967
#: Where a PostgreSQL pre-migrate dump goes in the object store when ``QSTUDIO_MIGRATE_BACKUP_DIR`` is not set.
BACKUP_PREFIX = "backups/pre-migrate/"
#: Seconds pg_dump may take before the backup counts as failed.
PG_DUMP_TIMEOUT_S = 3600


def namespaces(store: SqlStore | None = None) -> list[tuple[str, list[list[str]]]]:
    """Every namespace; for ``store``, only those its dialect runs (``POSTGRES_ONLY`` ones need PostgreSQL)."""
    out = []
    for name in NAMESPACE_MODULES:
        mod = importlib.import_module(name)
        if store is not None and getattr(mod, "POSTGRES_ONLY", False) and not isinstance(store, PostgresStore):
            continue
        out.append((str(mod.NAMESPACE), list(mod.STEPS)))
    return out


def status(store: SqlStore) -> dict[str, Any]:
    """Applied vs needed for the core schema and every namespace; ``behind`` lists what is missing."""
    from .migrations_ns import applied_readonly

    core = store.schema_version()
    parts = {"core": {"applied": core, "head": SCHEMA_VERSION}}
    for ns, steps in namespaces(store):
        parts[ns] = {"applied": applied_readonly(store, ns), "head": len(steps)}
    behind = [k for k, v in parts.items() if v["applied"] < v["head"]]
    ahead = [k for k, v in parts.items() if v["applied"] > v["head"]]
    return {"at_head": not behind and not ahead, "behind": behind, "ahead": ahead, "schema": parts}


def refuse_ahead(st: dict[str, Any]) -> None:
    """KI-DB-1: a schema (core or a namespace) newer than this code is never migrated or opened."""
    if st["ahead"]:
        k = st["ahead"][0]
        what = "core" if k == "core" else f"namespace {k!r}"
        raise SchemaAheadError(ahead_message(what, st["schema"][k]["applied"], st["schema"][k]["head"]))


# -- the pre-migrate backup (KI-DB-3) -----------------------------------------------------------------------


class BackupRefused(RuntimeError):
    """The backup before a migration could not be taken, and this environment does not migrate without one."""


class _BackupFailed(Exception):
    pass


def _production() -> bool:
    return (qstudio_config.environ.get("QSTUDIO_ENV") or "").strip().lower() == "production"


def _stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def _split_password(url: str) -> tuple[str, str | None]:
    """(URL without its password, the password): the password goes to pg_dump as PGPASSWORD, never on argv."""
    parts = urlsplit(url)
    if parts.password is None:
        return url, None
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    user = quote(unquote(parts.username or ""), safe="")
    netloc = (f"{user}@" if user else "") + host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)), unquote(parts.password)


def _backup_dir() -> Path | None:
    raw = (qstudio_config.environ.get("QSTUDIO_MIGRATE_BACKUP_DIR") or "").strip()
    return Path(raw).expanduser() if raw else None


def _object_store() -> Any:
    from .objects import open_objects

    return open_objects()


def _sqlite_backup(store: SqliteStore, dest: Path) -> None:
    """A consistent copy with the online backup API (the same as ``schema_repair``), written then renamed."""
    tmp = dest.with_name(dest.name + ".tmp")
    out = sqlite3.connect(tmp)
    try:
        with store._lock:
            store._db.backup(out)
    finally:
        out.close()
    tmp.replace(dest)


def pg_dump_file(url: str, dest: Path, *, snapshot: str | None = None) -> None:
    """``pg_dump --format=custom`` of ``url`` into ``dest`` (written then renamed); the password goes as PGPASSWORD.

    ``snapshot``: an exported snapshot id (``pg_export_snapshot()``) so the dump sees exactly what a caller's open
    transaction sees (the scheduled backup counts rows in that transaction). Raises ``_BackupFailed``.
    """
    exe = shutil.which("pg_dump")
    if not exe:
        raise _BackupFailed("pg_dump is not installed here (install the PostgreSQL client tools, of the server's major version or newer)")
    bare_url, password = _split_password(url)
    env = {k: v for k, v in os.environ.items() if k != "PGPASSWORD"}
    if password is not None:
        env["PGPASSWORD"] = password
    tmp = dest.with_name(dest.name + ".tmp")
    args = [exe, "--format=custom", "--no-owner", "--no-acl", "--file", str(tmp)]
    if snapshot:
        args += ["--snapshot", snapshot]
    try:
        proc = subprocess.run([*args, "--dbname", bare_url], env=env, capture_output=True, check=False, timeout=PG_DUMP_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _BackupFailed(f"pg_dump could not run: {type(exc).__name__}: {exc}") from exc
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode(errors="replace").strip()
        if password:
            err = err.replace(password, "***")
        tmp.unlink(missing_ok=True)
        raise _BackupFailed(f"pg_dump failed (exit {proc.returncode}): {err[-1500:]}")
    tmp.replace(dest)


def _pg_dump(store: PostgresStore, name: str) -> dict[str, Any]:
    if not shutil.which("pg_dump"):
        raise _BackupFailed("pg_dump is not installed here (install the PostgreSQL client tools, of the server's major version or newer)")
    where = _backup_dir()
    objects = None
    if where is None:
        objects = _object_store()
        if _production() and getattr(objects, "kind", "local") == "local":
            raise _BackupFailed(
                "there is nowhere durable to write the dump: set QSTUDIO_MIGRATE_BACKUP_DIR to a mounted volume, or configure the "
                "S3 bucket (QSTUDIO_S3_ENDPOINT, QSTUDIO_S3_BUCKET) so it goes under " + BACKUP_PREFIX
            )
    with tempfile.TemporaryDirectory(prefix="qstudio-pre-migrate-") as scratch:
        if where is not None:
            where.mkdir(parents=True, exist_ok=True)
        dest = (where or Path(scratch)) / name
        pg_dump_file(store.url, dest)
        if where is not None:
            return {"path": str(dest)}
        key = BACKUP_PREFIX + name
        assert objects is not None
        objects.put_file(key, dest, "application/octet-stream")
        return {"path": None, "object": key}


def backup_before(store: SqlStore, before: dict[str, Any]) -> dict[str, Any] | None:
    """Back the database up before a migration changes it; what was written (None: nothing pending).

    Raises ``BackupRefused`` in production when the backup fails and ``QSTUDIO_MIGRATE_SKIP_BACKUP`` holds no reason.
    """
    if not before["behind"]:
        return None
    if all(int(v["applied"]) == 0 for v in before["schema"].values()):
        return {"path": None, "skipped": "the database was empty: nothing to back up"}
    core = int(before["schema"]["core"]["applied"])
    try:
        if isinstance(store, PostgresStore):
            db = unquote(urlsplit(store.url).path.lstrip("/")) or "postgres"
            out = _pg_dump(store, f"{db}.pre-migrate-core{core}-{_stamp()}.dump")
        else:
            path = Path(getattr(store, "path", "qstudio.db"))
            dest = (_backup_dir() or path.parent) / f"{path.name}.pre-migrate-core{core}-{_stamp()}.sqlite"
            dest.parent.mkdir(parents=True, exist_ok=True)
            _sqlite_backup(store, dest)  # type: ignore[arg-type]
            out = {"path": str(dest)}
    except Exception as exc:  # noqa: BLE001 - every failure is reported the same way
        problem = str(exc) or type(exc).__name__
        reason = (qstudio_config.environ.get("QSTUDIO_MIGRATE_SKIP_BACKUP") or "").strip()
        if reason:
            log.warning("migrating WITHOUT a backup: %s; operator override QSTUDIO_MIGRATE_SKIP_BACKUP: %s", problem, reason)
            return {"path": None, "skipped": f"operator override: {reason}"}
        if _production():
            raise BackupRefused(
                f"no backup could be taken before migrating, so nothing was migrated: {problem}. Fix it and run `qstudio migrate` again; "
                "or, having taken a backup another way, set QSTUDIO_MIGRATE_SKIP_BACKUP to the reason (it is logged) for this one run."
            ) from exc
        log.warning("migrating without a backup (QSTUDIO_ENV is not production): %s", problem)
        return {"path": None, "skipped": f"backup failed (not production, migrated anyway): {problem}"}
    where = out.get("path") or out.get("object")
    log.warning("pre-migrate backup written: %s (restore: docs/release/ROLLBACK.md)", where)
    return out


@contextlib.contextmanager
def lock(store: SqlStore, timeout_s: float | None = None) -> Iterator[float]:
    """Hold the migration lock; yields the seconds spent waiting for it."""
    t0 = time.monotonic()
    if isinstance(store, PostgresStore):
        import psycopg

        with psycopg.connect(store.url, autocommit=True) as conn:
            if timeout_s is None:
                conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
            else:
                while not (conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone() or (False,))[0]:
                    if time.monotonic() - t0 > timeout_s:
                        raise TimeoutError(f"another migrator holds the database lock (waited {timeout_s:.0f} s)")
                    time.sleep(0.2)
            try:
                yield time.monotonic() - t0
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        return
    path = Path(getattr(store, "path", "qstudio.db")).with_name(Path(getattr(store, "path", "qstudio.db")).name + ".migrate.lock")
    with open(path, "a+b") as fh:
        _file_lock(fh, t0, timeout_s)
        try:
            yield time.monotonic() - t0
        finally:
            _file_unlock(fh)


def _file_lock(fh: Any, t0: float, timeout_s: float | None) -> None:
    try:
        import fcntl
    except ImportError:  # Windows
        import msvcrt

        while True:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
                return
            except OSError:
                if timeout_s is not None and time.monotonic() - t0 > timeout_s:
                    raise TimeoutError(f"another migrator holds {fh.name} (waited {timeout_s:.0f} s)") from None
                time.sleep(0.2)
    if timeout_s is None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        return
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() - t0 > timeout_s:
                raise TimeoutError(f"another migrator holds {fh.name} (waited {timeout_s:.0f} s)") from None
            time.sleep(0.2)


def _file_unlock(fh: Any) -> None:
    try:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except ImportError:
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]


def lock_free(store: SqlStore) -> bool:
    """Whether no migrator holds the lock right now (doctor --cloud); never waits."""
    try:
        with lock(store, timeout_s=0):
            return True
    except TimeoutError:
        return False


def open_unmigrated() -> SqlStore:
    """The configured store, opened without migrating or checking (the caller takes the lock)."""
    from .settings import apply_aliases

    apply_aliases()
    previous = store_mod._mode_override
    store_mod.set_migration_mode("none")
    try:
        url = qstudio_config.environ.get("QSTUDIO_DATABASE_URL")
        return PostgresStore(url) if url else SqliteStore()
    finally:
        store_mod.set_migration_mode(previous)


def migrate_all(store: SqlStore, timeout_s: float | None = None) -> dict[str, Any]:
    """Under the lock: every missing core step, then every namespace. The state before and after."""
    from .migrations_ns import migrate as migrate_namespace

    with lock(store, timeout_s) as waited:
        before = status(store)
        refuse_ahead(before)
        backup = backup_before(store, before)
        store.migrate()
        for ns, steps in namespaces(store):
            migrate_namespace(store, ns, steps, apply=True)
        after = status(store)
    return {"waited_s": round(waited, 3), "before": before, "after": after, "applied": before["behind"], "backup": backup}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qstudio migrate", description="Apply the database migrations (the release step), under a database lock.")
    ap.add_argument("--check", action="store_true", help="change nothing; exit 1 if the schema is behind this code")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--timeout", type=float, default=None, help="give up after this many seconds waiting for the lock (default: wait)")
    args = ap.parse_args(argv)
    from .settings import SettingsError, enforce

    try:
        # Fail fast like every service (Phase 2.5 M5): in production a missing QSTUDIO_DATABASE_URL used to migrate
        # a SQLite file inside the container and exit 0, so the deploy went on to an API that refused to start.
        enforce((qstudio_config.environ.get("QSTUDIO_ROLE") or "api").strip().lower() or "api")
    except SettingsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        store = open_unmigrated()
    except Exception as exc:  # noqa: BLE001 - a clear line instead of a traceback
        print(f"qstudio migrate: cannot open the database: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    where = "postgres" if isinstance(store, PostgresStore) else f"sqlite {getattr(store, 'path', '')}"
    if args.check:
        st = status(store)
        if args.json:
            print(json.dumps({"database": where, **st}))
        elif st["ahead"]:
            print(f"database {where}: NEWER than this code: " + ", ".join(f"{k} {st['schema'][k]['applied']}/{st['schema'][k]['head']}" for k in st["ahead"]))
        else:
            print(f"database {where}: " + ("at head" if st["at_head"] else "behind: " + ", ".join(f"{k} {st['schema'][k]['applied']}/{st['schema'][k]['head']}" for k in st["behind"])))
        return 5 if st["ahead"] else 0 if st["at_head"] else 1
    try:
        res = migrate_all(store, args.timeout)
    except TimeoutError as exc:
        print(f"qstudio migrate: {exc}", file=sys.stderr)
        return 3
    except BackupRefused as exc:
        print(f"qstudio migrate: {exc}", file=sys.stderr)
        return 4
    except SchemaAheadError as exc:
        print(f"qstudio migrate: the database is newer than this code. {exc}", file=sys.stderr)
        return 5
    if args.json:
        print(json.dumps({"database": where, **res}))
    else:
        applied = ", ".join(res["applied"]) or "nothing (already at head)"
        backup = res["backup"] or {}
        saved = backup.get("path") or backup.get("object") or (f"none ({backup['skipped']})" if backup.get("skipped") else "none (nothing pending)")
        print(f"database {where}: migrated {applied}; core schema step {res['after']['schema']['core']['applied']}; backup {saved}; waited {res['waited_s']} s for the lock")
    return 0 if res["after"]["at_head"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
