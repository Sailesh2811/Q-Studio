"""Per-module schema migrations, so each module owns its own steps.

``store.MIGRATIONS`` is one ordered list for the whole product; if Storage,
Databases and Functions all appended to it, two branches adding a step would
collide on the same number. Here each module names a **namespace** and keeps
its own ordered list of steps; applied steps are rows of
``platform_migrations (namespace, step)``. A step and its row commit in one
transaction (DDL is transactional on SQLite and Postgres), so a failed step
leaves the namespace at the previous one.

Steps are append-only: never edit or reorder a step that may have run. Use
``{FLOAT}`` for a 64-bit float column, as in ``store.MIGRATIONS``. Two API
processes starting at once may both try a step; the loser's marker insert hits
the primary key and rolls its transaction back, which is why steps use
``IF NOT EXISTS`` where the dialects allow it.
"""

from __future__ import annotations

import threading
import time
import weakref

from .store import SchemaAheadError, SchemaBehindError, SqlStore, ahead_message, behind_message, migration_mode

_TABLE = """CREATE TABLE IF NOT EXISTS platform_migrations (
    namespace TEXT NOT NULL, step INTEGER NOT NULL, applied {FLOAT} NOT NULL,
    PRIMARY KEY (namespace, step))"""

_done: weakref.WeakKeyDictionary[SqlStore, dict[str, int]] = weakref.WeakKeyDictionary()
_lock = threading.Lock()


def applied(store: SqlStore, namespace: str) -> int:
    """The last step of ``namespace`` applied to this database (0 if none)."""
    store.execute(_TABLE.replace("{FLOAT}", store.float_type))
    rows = store.query("SELECT MAX(step) AS step FROM platform_migrations WHERE namespace = ?", (namespace,))
    return int(rows[0]["step"] or 0)


def applied_readonly(store: SqlStore, namespace: str) -> int:
    """``applied`` without creating the bookkeeping table (0 when it does not exist yet)."""
    try:
        rows = store.query("SELECT MAX(step) AS step FROM platform_migrations WHERE namespace = ?", (namespace,))
    except Exception:  # noqa: BLE001 - no platform_migrations table: nothing applied
        return 0
    return int(rows[0]["step"] or 0)


def migrate(store: SqlStore, namespace: str, steps: list[list[str]], *, apply: bool | None = None) -> int:
    """Apply the steps of ``namespace`` not applied yet, in order; the version afterwards.

    Cheap to call repeatedly: a store already migrated in this process is skipped. ``apply=None``
    follows the store's migration mode: with QSTUDIO_ENV=production nothing is applied here and a
    namespace that is behind raises ``SchemaBehindError`` (``qstudio migrate`` passes ``apply=True``).
    """
    with _lock:
        done = _done.setdefault(store, {})
        if done.get(namespace) == len(steps):
            return len(steps)
        mode = "migrate" if apply else migration_mode()
        if mode != "migrate":
            version = applied_readonly(store, namespace)
            if version > len(steps) and mode == "check":
                raise SchemaAheadError(ahead_message(f"platform namespace {namespace!r}", version, len(steps)))
            if version < len(steps) and mode == "check":
                raise SchemaBehindError(behind_message(f"platform namespace {namespace!r}", version, len(steps)))
            if version >= len(steps):
                done[namespace] = len(steps)
            return version
        version = applied(store, namespace)
        if version > len(steps):
            raise SchemaAheadError(ahead_message(f"platform namespace {namespace!r}", version, len(steps)))
        for number, statements in enumerate(steps, start=1):
            if number <= version:
                continue
            ddl = [(s.replace("{FLOAT}", store.float_type), ()) for s in statements]
            marker = ("INSERT INTO platform_migrations (namespace, step, applied) VALUES (?, ?, ?)", (namespace, number, time.time()))
            try:
                store.execute_many([*ddl, marker])
            except Exception:
                # Another process applied it first: fine if the marker is there now.
                if applied(store, namespace) < number:
                    raise
        done[namespace] = len(steps)
        return len(steps)
