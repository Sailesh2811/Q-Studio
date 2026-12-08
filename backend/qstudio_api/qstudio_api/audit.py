"""The audit log: append-only, one row per write, in the write's own transaction.

Every control-plane write (create, update, delete, apply, key changes, phase
changes by the reconciler) goes through ``record``: it runs the caller's
statements and the audit insert in **one** transaction, so there is never a
change without its row, nor a row for a change that rolled back. A row holds
the actor, org, action, resource, request id, the sha256 of the spec before
and after, the result and the time; never a secret value.

Rows are only inserted. No code updates or deletes them (a unit test greps
for it), and in production the API's Postgres role should hold only INSERT
and SELECT on ``platform_audit``:

    REVOKE UPDATE, DELETE, TRUNCATE ON platform_audit FROM qstudio;
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import secrets
import threading

from .migrations_ns import migrate
from .store import SqlStore

_ids = threading.Lock()
_last_us = [0]


def event_id() -> str:
    """Time-ordered and strictly increasing within this process (``uuid7`` is random within a millisecond)."""
    with _ids:
        _last_us[0] = max(_last_us[0] + 1, time.time_ns() // 1000)
        return f"ev-{_last_us[0]:017d}-{secrets.token_hex(4)}"


NAMESPACE = "audit"
STEPS: list[list[str]] = [
    [
        """CREATE TABLE IF NOT EXISTS platform_audit (
            id TEXT PRIMARY KEY, ts {FLOAT} NOT NULL, actor TEXT NOT NULL, org_id TEXT NOT NULL,
            action TEXT NOT NULL, kind TEXT, resource_id TEXT, resource TEXT, project TEXT, environment TEXT,
            request_id TEXT, before_hash TEXT, after_hash TEXT, result TEXT NOT NULL, detail TEXT)""",
        "CREATE INDEX IF NOT EXISTS platform_audit_org ON platform_audit (org_id, ts)",
        "CREATE INDEX IF NOT EXISTS platform_audit_resource ON platform_audit (resource_id, ts)",
    ],
]

Statement = tuple[str, tuple[Any, ...]]
_COLS = "id, ts, actor, org_id, action, kind, resource_id, resource, project, environment, request_id, before_hash, after_hash, result, detail"


def ensure(store: SqlStore) -> None:
    migrate(store, NAMESPACE, STEPS)


def spec_hash(spec: dict[str, Any] | None) -> str | None:
    if spec is None:
        return None
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def statement(
    *,
    actor: str,
    org_id: str,
    action: str,
    result: str = "ok",
    resource: dict[str, Any] | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    request_id: str | None = None,
    detail: dict[str, Any] | None = None,
    guard: Statement | None = None,
    ts: float | None = None,
) -> Statement:
    """The audit insert. ``guard`` (``(sql_condition, args)``) makes it conditional, so it lands only if the guarded write did."""
    r = resource or {}
    values = (
        "au-" + event_id().removeprefix("ev-"),
        ts if ts is not None else time.time(),
        actor,
        org_id,
        action,
        r.get("kind"),
        r.get("id"),
        r.get("name"),
        r.get("project"),
        r.get("environment"),
        request_id,
        spec_hash(before),
        spec_hash(after),
        result,
        json.dumps(detail, separators=(",", ":"), default=str) if detail else None,
    )
    marks = ", ".join("?" * len(values))
    if guard is None:
        return (f"INSERT INTO platform_audit ({_COLS}) VALUES ({marks})", values)
    return (f"INSERT INTO platform_audit ({_COLS}) SELECT {marks} WHERE {guard[0]}", (*values, *guard[1]))


def record(store: SqlStore, *, writes: list[Statement] | None = None, **entry: Any) -> None:
    """Run ``writes`` and their audit row in one transaction (see ``statement`` for the fields)."""
    store.execute_many([*(writes or []), statement(**entry)])


def entries(store: SqlStore, org_id: str, *, resource_id: str | None = None, limit: int = 100, before: float | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM platform_audit WHERE org_id = ?"
    args: list[Any] = [org_id]
    if resource_id:
        sql += " AND resource_id = ?"
        args.append(resource_id)
    if before is not None:
        sql += " AND ts < ?"
        args.append(before)
    rows = store.query(sql + " ORDER BY ts DESC, id DESC LIMIT ?", (*args, max(1, min(limit, 1000))))
    for r in rows:
        r["detail"] = json.loads(r["detail"]) if r.get("detail") else None
    return rows
