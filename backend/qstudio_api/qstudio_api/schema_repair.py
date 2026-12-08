"""Repair a local SQLite database whose schema drifted from its recorded version (KI-DB-2).

A database records the last migration step it applied (``PRAGMA user_version``),
not which code applied it. When two checkouts with different migration lists use
the same ``~/.qstudio/runs.db`` (a branch with its own step 19, an older build,
an edited step), the number can be current while tables and columns of some
steps are missing; queries then fail at run time (``no such column: l.card``).

After migrating, ``repair`` compares the database with the schema the migration
list produces on an empty database, and makes it whole:

* a missing table or index is created;
* a missing column is added (as nullable when it is ``NOT NULL`` without a default);
* a table whose columns differ in ``NOT NULL`` (a column a later step made
  nullable) is rebuilt with the reference definition, keeping every row and every
  column the reference does not know (another branch's data stays).

Tables, columns and indexes the reference does not have are never touched. The
database is copied to ``<path>.bak-<time>`` before the first change. SQLite only:
a PostgreSQL deployment migrates once, from one code base.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from typing import Any

log = logging.getLogger("qstudio.store")


def _statements(migrations: list[list[str]]) -> list[str]:
    out = []
    for step in migrations:
        for st in step:
            if st.startswith("@postgres "):
                continue
            out.append(st.removeprefix("@sqlite ").replace("{FLOAT}", "REAL"))
    return out


def reference(migrations: list[list[str]]) -> sqlite3.Connection:
    """An empty in-memory database with every migration step applied."""
    ref = sqlite3.connect(":memory:")
    for st in _statements(migrations):
        ref.execute(st)
    return ref


def _tables(db: sqlite3.Connection) -> dict[str, str]:
    return {name: sql for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}


def _indexes(db: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    return {name: (table, sql) for name, table, sql in db.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")}


def _columns(db: sqlite3.Connection, table: str) -> dict[str, dict[str, Any]]:
    return {r[1]: {"type": r[2], "notnull": bool(r[3]), "default": r[4], "pk": r[5]} for r in db.execute(f'PRAGMA table_info("{table}")')}


def _renamed(create: str, table: str, new: str) -> str:
    """The CREATE TABLE statement for ``table`` under a new name (SQLite stores a renamed table's name quoted)."""
    out, n = re.subn(rf'^\s*CREATE TABLE (IF NOT EXISTS )?("?){re.escape(table)}\2', f'CREATE TABLE "{new}"', create, count=1)
    if n != 1:
        raise ValueError(f"cannot rename the definition of {table}")
    return out


def _add_column(table: str, name: str, col: dict[str, Any]) -> str:
    sql = f'ALTER TABLE "{table}" ADD COLUMN "{name}" {col["type"]}'
    if col["notnull"] and col["default"] is not None:
        sql += f" NOT NULL DEFAULT {col['default']}"
    elif col["default"] is not None:
        sql += f" DEFAULT {col['default']}"
    return sql


def plan(db: sqlite3.Connection, migrations: list[list[str]]) -> list[tuple[str, list[str]]]:
    """What ``repair`` would do: (description, statements) per change, in order."""
    ref = reference(migrations)
    have, want = _tables(db), _tables(ref)
    changes: list[tuple[str, list[str]]] = []
    for table, create in want.items():
        if table not in have:
            changes.append((f"create table {table}", [create]))
            continue
        mine, theirs = _columns(db, table), _columns(ref, table)
        missing = [c for c in theirs if c not in mine]
        loosened = [c for c in theirs if c in mine and mine[c]["notnull"] and not theirs[c]["notnull"]]
        if loosened:
            tmp = f"{table}__repair"
            extra = [c for c in mine if c not in theirs]
            common = [c for c in theirs if c in mine]
            cols = ", ".join(f'"{c}"' for c in common + extra)
            stmts = [_renamed(create, table, tmp)]
            stmts += [_add_column(tmp, c, {**mine[c], "notnull": False}) for c in extra]
            stmts += [f'INSERT INTO "{tmp}" ({cols}) SELECT {cols} FROM "{table}"', f'DROP TABLE "{table}"', f'ALTER TABLE "{tmp}" RENAME TO "{table}"']
            changes.append((f"rebuild table {table} ({', '.join(loosened)} may be empty; adds {', '.join(missing) or 'nothing'})", stmts))
        elif missing:
            changes.append((f"add to {table}: {', '.join(missing)}", [_add_column(table, c, theirs[c]) for c in missing]))
    have_idx = _indexes(db)
    rebuilt = {d.split()[2] for d, _ in changes if d.startswith("rebuild table ")}
    for name, (table, sql) in _indexes(ref).items():
        if name not in have_idx or table in rebuilt:
            changes.append((f"create index {name}", [sql.replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1).replace("IF NOT EXISTS IF NOT EXISTS", "IF NOT EXISTS")]))
    return changes


def repair(db: sqlite3.Connection, path: str, migrations: list[list[str]]) -> list[str]:
    """Make the database's schema whole (see the module docstring); the changes made, as descriptions."""
    changes = plan(db, migrations)
    if not changes:
        return []
    if path != ":memory:":
        backup = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        dest = sqlite3.connect(backup)
        try:
            db.backup(dest)
        finally:
            dest.close()
        log.warning("the database schema drifted from its recorded version; a copy is at %s before repair", backup)
    done = []
    with db:
        if not db.in_transaction:
            db.execute("BEGIN")
        for desc, stmts in changes:
            for st in stmts:
                db.execute(st)
            done.append(desc)
    for d in done:
        log.warning("schema repair: %s", d)
    return done
