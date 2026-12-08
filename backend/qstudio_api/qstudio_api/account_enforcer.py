"""What an account's status means for work already started (Phase 2.2 A3; docs/phase2_2/PLAN.md §2.4).

The status can change from outside Studio's API: the admin app writes it through the ``admin_contract``
functions, straight into the database. So the policy runs here, on the scheduler loop, rather than in a
request handler:

* **suspended** or **deletion_scheduled**: every queued or running run of the account is cancelled
  through ``RunService.cancel``, the same path as the Cancel button. Partial work is billed as for any
  cancelled run. Each run gets a log event naming the reason.
* **pending** accounts cannot have started anything (every request is refused), so nothing is done.
* **deletion_scheduled** past its ``purge_after``: the purge (``purge_account``). Deployed instances are torn
  down first, then the
  org's files and rows are deleted. Kept: the battery ledger (append-only; its opaque user id then resolves to
  nobody) and the audit trails.
  The admin app then deletes the Supabase Auth user (``purged_accounts``).

New requests are refused by ``Accounts.require_active`` on every call, within ``QSTUDIO_AUTH_STATUS_TTL``.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

log = logging.getLogger("qstudio.accounts")

STOPPED_STATUSES = ("suspended", "deletion_scheduled")
#: Runs already asked to stop (a running run takes until its next event to end): one warning each.
_asked: set[str] = set()


def blocked_runs(store: Any) -> list[dict[str, Any]]:
    """Queued or running runs whose user is suspended or scheduled for deletion."""
    return store.query(
        "SELECT r.id, r.user_id, s.status FROM runs r JOIN account_status s ON s.user_id = r.user_id "
        "WHERE r.status IN ('queued', 'running') AND s.status IN (?, ?)",
        STOPPED_STATUSES,
    )


def stop_blocked_runs(store: Any, runs: Any) -> list[str]:
    """Cancel those runs; returns the ids asked to stop."""
    stopped = []
    for row in blocked_runs(store):
        if row["id"] in _asked:
            continue
        _asked.add(row["id"])
        why = "account suspended" if row["status"] == "suspended" else "account scheduled for deletion"
        runs.jobs.add_event(row["id"], {"type": "warning", "message": f"cancelled: {why}"})
        runs.cancel(row["id"])
        stopped.append(row["id"])
    if stopped:
        log.info("account policy: asked %d run(s) of blocked accounts to stop", len(stopped))
    return stopped


def start(store: Any, runs: Any, interval: float, **services: Any) -> threading.Thread:
    """The loop (role ``all`` or ``scheduler``): every ``interval`` seconds, stop blocked runs; every tenth
    pass, purge the accounts whose deletion grace period has ended."""

    from .lifecycle import draining, loops

    loops.register("account-policy", interval)

    def loop() -> None:
        n = 0
        while not draining.is_set():
            with loops.tick("account-policy", interval):
                try:
                    stop_blocked_runs(store, runs)
                    if n % 10 == 0:
                        purge_due(store, objects=runs.objects, **services)
                except Exception:  # noqa: BLE001 - one failed pass must not end the loop
                    log.exception("account policy pass failed")
            n += 1
            time.sleep(interval)

    t = threading.Thread(target=loop, name="account-enforcer", daemon=True)
    t.start()
    return t


# -- the deletion purge (request_account_deletion; Phase 2.2 B1) ----------------------------------------------

#: Kept after a purge: the battery ledger and its billing periods (the financial record, append-only; the opaque
#: user id in it resolves to nobody once the user row is gone) and the audit trails. Everything else that carries
#: the org's id goes.
KEEP_TABLES = {"battery_ledger", "battery_periods", "ledger_checkpoints", "platform_audit", "admin_contract_audit", "monitor_leases", "platform_migrations", "purged_accounts"}
#: Rows owned through another id rather than the org's.
CHILD_ROWS = (
    ("assistant_messages", "chat_id", "SELECT id FROM assistant_chats WHERE org_id = ?"),
    ("listing_versions", "listing_id", "SELECT id FROM listings WHERE org_id = ?"),
    ("instance_jobs", "instance_id", "SELECT id FROM instances WHERE org_id = ?"),
    ("instance_requests", "instance_id", "SELECT id FROM instances WHERE org_id = ?"),
    ("instance_usage", "instance_id", "SELECT id FROM instances WHERE org_id = ?"),
    ("deployments", "instance_id", "SELECT id FROM instances WHERE org_id = ?"),
)
#: A user's own rows in an org they share with others (their content in that org stays with the org).
PERSONAL_TABLES = ("assistant_chats", "assistant_notes", "snippets", "user_settings", "profiles", "personal_tokens", "ws_tickets", "battery_alerts", "aiden_buffer", "aiden_episodes", "forks")
#: Object-store prefixes that hold one org's data.
#: ``uploads/<org>/`` holds unfinished dataset uploads (M6: they were left behind).
OBJECT_PREFIXES = ("blobs/{org}/", "results/{org}/", "uploads/{org}/")


def _columns(store: Any) -> dict[str, set[str]]:
    """Table → column names, on SQLite or PostgreSQL."""
    from .store import PostgresStore

    if isinstance(store, PostgresStore):
        rows = store.query("SELECT table_name AS t, column_name AS c FROM information_schema.columns WHERE table_schema = 'public'")
        out: dict[str, set[str]] = {}
        for r in rows:
            out.setdefault(r["t"], set()).add(r["c"])
        return out
    tables = [r["name"] for r in store.query("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {t: {c["name"] for c in store.query(f'PRAGMA table_info("{t}")')} for t in tables}


def due_deletions(store: Any, now: float | None = None) -> list[str]:
    now = now if now is not None else time.time()
    return [r["user_id"] for r in store.query("SELECT user_id FROM account_status WHERE status = 'deletion_scheduled' AND purge_after IS NOT NULL AND purge_after <= ?", (now,))]


def purge_account(store: Any, user_id: str, *, instances: Any = None, objects: Any = None) -> str:
    """One pass of the purge for one account: ``"waiting"`` while infrastructure is still being torn down,
    ``"purged"`` once nothing of the account remains but the ledger and the audit trails."""
    from .auth import Principal

    user = store.query("SELECT id, subject, email FROM users WHERE id = ?", (user_id,))
    if not user:
        return "purged"
    orgs = store.query("SELECT m.org_id, (SELECT COUNT(*) FROM memberships x WHERE x.org_id = m.org_id) AS members FROM memberships m WHERE m.user_id = ?", (user_id,))
    sole = [o["org_id"] for o in orgs if int(o["members"]) == 1]
    shared = [o["org_id"] for o in orgs if int(o["members"]) > 1]
    cols = _columns(store)

    # 1. Infrastructure first, through its own services, so nothing keeps running unowned.
    waiting = False
    for org in sole:
        who = Principal(user_id, user[0]["email"], None, org, [{"id": org, "name": "", "personal": True, "role": "admin"}])
        if instances is not None and "instances" in cols:
            for inst in store.query("SELECT id FROM instances WHERE org_id = ?", (org,)):
                instances.destroy(who, inst["id"])
    if waiting:
        return "waiting"

    # 2. Files, then rows.
    if objects is not None:
        for org in sole:
            for prefix in OBJECT_PREFIXES:
                for key in list(objects.keys(prefix.format(org=org))):
                    objects.delete(key)
    statements: list[tuple[str, tuple[Any, ...]]] = []
    for org in sole:
        for table, column, parents in CHILD_ROWS:
            if table in cols and column in cols[table]:
                statements.append((f'DELETE FROM "{table}" WHERE "{column}" IN ({parents})', (org,)))
        for table, columns in sorted(cols.items()):
            if table in KEEP_TABLES:
                continue
            for column in ("org_id", "to_org", "from_org", "reporter_org"):
                if column in columns:
                    statements.append((f'DELETE FROM "{table}" WHERE "{column}" = ?', (org,)))
        statements.append(("DELETE FROM orgs WHERE id = ?", (org,)))
    for org in shared:
        statements.append(("DELETE FROM memberships WHERE org_id = ? AND user_id = ?", (org, user_id)))
    # The person's chats in shared orgs go below (PERSONAL_TABLES); their messages are keyed by chat, so they
    # go first (DAT-13: they were left behind).
    if "assistant_messages" in cols and "assistant_chats" in cols:
        statements.append(("DELETE FROM assistant_messages WHERE chat_id IN (SELECT id FROM assistant_chats WHERE user_id = ?)", (user_id,)))
    for table in PERSONAL_TABLES:
        if table in cols and "user_id" in cols[table]:
            statements.append((f'DELETE FROM "{table}" WHERE user_id = ?', (user_id,)))
    # The ledger is append-only (never updated): its rows keep the user's opaque id, which no longer resolves
    # to anyone once the user row below is gone.
    statements += [
        ("DELETE FROM invites WHERE email = ?", ((user[0]["email"] or "").lower(),)),
        (
            "INSERT INTO purged_accounts (user_id, auth_subject, purged) VALUES (?, ?, ?) ON CONFLICT (user_id) DO NOTHING",
            (user_id, user[0]["subject"], time.time()),
        ),
        ("DELETE FROM account_status WHERE user_id = ?", (user_id,)),
        ("DELETE FROM users WHERE id = ?", (user_id,)),
    ]
    # The purge's own audit row (M6), in the same transaction: platform_audit is kept after a purge.
    from . import audit

    audit.ensure(store)
    statements.append(audit.statement(actor="scheduler:account-purge", org_id=sole[0] if sole else (shared[0] if shared else "_platform"), action="account.purge",
                                      resource={"id": user_id, "kind": "account"}, detail={"orgs_deleted": sole, "memberships_left": shared, "object_prefixes": list(OBJECT_PREFIXES)}))
    store.execute_many(statements)
    log.info("account purge: %s removed (%d org(s) deleted, %d membership(s) left)", user_id, len(sole), len(shared))
    return "purged"


def purge_due(store: Any, **services: Any) -> dict[str, str]:
    out = {}
    for user_id in due_deletions(store):
        try:
            out[user_id] = purge_account(store, user_id, **services)
        except Exception:  # noqa: BLE001 - one account's failure must not stop the others; retried next pass
            log.exception("account purge failed for %s; retried on the next pass", user_id)
            out[user_id] = "failed"
    return out
