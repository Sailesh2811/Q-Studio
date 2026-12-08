"""Phase 2.2 B1: the admin contract on a real PostgreSQL (PLAN §3.1, §3.5; B6 items 2–5).

Runs against the server in ``QSTUDIO_CONTRACTS_PG_URL`` (CI's Postgres service; locally any throwaway
server), in a fresh database created and dropped here. Those tests are skipped without it; the tests of the
generated SQL (version, the role-rename guard, step 1 frozen) need no database and always run.

What it proves: the contract exists at its version; the role reaches the views and functions and nothing
else; the views expose metadata only (a column allow-list); every function requires a reason, is idempotent
on its request id and leaves an audit row; and each write takes effect through Studio's own code (plans,
perks, status, access mode), with the battery views reconciling exactly with ``Batteries``.
"""

from __future__ import annotations

import os
import random
import time
import uuid
from collections.abc import Iterator
from typing import Any

from pathlib import Path

import pytest

PG = os.environ.get("QSTUDIO_CONTRACTS_PG_URL")
ROOT = Path(__file__).resolve().parents[2]

#: Every column the contract may show. A new column fails here until someone decides it is metadata.
ALLOWED_COLUMNS = {
    "accounts_v1": {"user_id", "email", "display_name", "status", "status_reason", "purge_after", "created_at", "last_active_at", "personal_org_id", "plan", "mfa_enabled"},
    "battery_balances_v1": {"org_id", "org_name", "personal", "balance", "plan", "monthly_allowance", "rollover_cap", "next_recharge_at", "spend_cap"},
    "battery_usage_daily_v1": {"org_id", "day", "reason", "service", "backend", "batteries_delta", "batteries_used", "batteries_metered_uncharged", "runs", "entries"},
    "plan_assignments_v1": {"org_id", "plan", "period_anchor", "assigned_at", "assigned_by"},
    "entitlement_grants_v1": {"grant_id", "org_id", "perk", "value", "expires_at", "granted_by", "reason", "created_at", "revoked_at", "revoked_by", "active"},
    "usage_summary_v1": {"org_id", "projects", "instances", "api_keys", "datasets", "artifacts", "runs_total", "runs_30d", "members", "storage_bytes"},
    "aiden_usage_daily_v1": {"org_id", "day", "requests", "input_tokens", "cached_tokens", "output_tokens", "list_usd"},
    "plans_v1": {"plan", "name", "position", "recharge", "rollover_cap", "storage_quota_gb", "perks", "is_default", "synced_at"},
    # 2.1.0: the plans as Studio applies them (plans.yaml with the newest admin override of recharge and cap).
    "effective_plans_v1": {
        "plan", "name", "position", "recharge", "rollover_cap", "base_recharge", "base_rollover_cap", "overridden",
        "override_set_by", "override_set_at", "override_reason", "storage_quota_gb", "is_default",
    },
    "access_settings_v1": {"access_mode", "updated_at", "updated_by"},
    "invites_v1": {"invite_id", "email", "created_by", "created_at", "expires_at", "used_at", "used_by"},
    "purged_accounts_v1": {"user_id", "auth_subject", "purged_at", "auth_deleted_at", "auth_deleted_by"},
    "contract_audit_v1": {"id", "at", "actor", "fn", "target", "reason", "request_id", "before_value", "after_value"},
}
#: Words that would mean customer content or a secret in a column name.
FORBIDDEN = ("graph", "ir", "result", "content", "secret", "hash", "token", "password", "message", "value_enc", "events", "config", "doc")


@pytest.fixture(scope="module")
def db() -> Iterator[Any]:
    if not PG:
        pytest.skip("QSTUDIO_CONTRACTS_PG_URL is not set (CI sets it)")
    import psycopg

    from qstudio_api import admin_contract, migrate
    from qstudio_api import store as store_mod
    from qstudio_api.batteries import config

    name = f"qstudio_admin_contract_{os.getpid()}"
    with psycopg.connect(PG, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        admin.execute(f'CREATE DATABASE "{name}"')
    url = psycopg.conninfo.make_conninfo(PG, dbname=name)
    previous = store_mod._mode_override
    store_mod.set_migration_mode("none")
    try:
        st = store_mod.PostgresStore(url)
    finally:
        store_mod.set_migration_mode(previous)
    migrate.migrate_all(st)
    admin_contract.sync_plans(st, config())
    try:
        yield st
    finally:
        conn = getattr(st._local, "conn", None)
        if conn is not None:
            conn.close()
        with psycopg.connect(PG, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def sql(st: Any, query: str, *args: Any, role: bool = True) -> list[dict[str, Any]]:
    """Run ``query`` as the contract role (``role=True``) on the store's database."""
    import psycopg
    from psycopg.rows import dict_row

    from qstudio_api.admin_contract import pg

    with psycopg.connect(st.url, row_factory=dict_row, autocommit=True) as conn:
        if role:
            conn.execute(f"SET ROLE {pg.ROLE}")
        cur = conn.execute(query, args)
        return [dict(r) for r in cur.fetchall()] if cur.description else []


_NO_APPROVAL_ARG = object()


def call(st: Any, fn: str, *args: Any, reason: str = "support ticket 42", request_id: str | None = None, approval: Any = _NO_APPROVAL_ARG) -> dict[str, Any]:
    """``approval``: the 2.1.0 functions' last argument (the four-eyes approval id, or None)."""
    from decimal import Decimal

    rid = request_id or str(uuid.uuid4())
    args = tuple(Decimal(str(a)) if isinstance(a, float) else a for a in args)  # numeric, as the admin app sends
    tail = (rid,) if approval is _NO_APPROVAL_ARG else (rid, approval)
    marks = ", ".join(["%s"] * (len(args) + 2 + len(tail)))
    row = sql(st, f"SELECT admin_contract.{fn}({marks}) AS r", *args, "ada@staff", reason, *tail)
    return dict(row[0]["r"])


@pytest.fixture
def account(db: Any) -> dict[str, Any]:
    from qstudio_api.auth import Accounts

    accounts = Accounts(db)
    sub = uuid.uuid4().hex[:10]
    user_id = accounts.user_for_subject(f"supabase:{sub}", f"{sub}@example.com", "Test User")
    org_id = accounts.orgs_of(user_id)[0]["id"]
    return {"user_id": user_id, "org_id": org_id, "accounts": accounts}


# -- the contract and the role ---------------------------------------------------------------------------


def test_the_contract_has_its_version_and_only_these_views(db: Any) -> None:
    from qstudio_api.admin_contract import pg

    assert sql(db, "SELECT admin_contract.contract_version() AS v")[0]["v"] == pg.CONTRACT_VERSION == "2.1.0"
    views = {r["table_name"] for r in sql(db, "SELECT table_name FROM information_schema.views WHERE table_schema = 'admin_contract'", role=False)}
    assert views == set(ALLOWED_COLUMNS)
    tables = sql(db, "SELECT table_name FROM information_schema.tables WHERE table_schema = 'admin_contract' AND table_type = 'BASE TABLE'", role=False)
    assert tables == []  # the contract holds no data of its own


def test_views_expose_metadata_only(db: Any) -> None:
    for view, allowed in ALLOWED_COLUMNS.items():
        cols = {r["column_name"] for r in sql(db, "SELECT column_name FROM information_schema.columns WHERE table_schema = 'admin_contract' AND table_name = %s", view, role=False)}
        assert cols == allowed, f"{view}: {sorted(cols ^ allowed)}"
        for c in cols:
            if c in ("before_value", "after_value"):
                continue  # the contract's own audit of what it changed (plans, statuses, amounts)
            assert not any(word == c or c.startswith(word + "_") or c.endswith("_" + word) for word in FORBIDDEN), f"{view}.{c}"


def test_the_role_reaches_the_contract_and_nothing_else(db: Any, account: dict[str, Any]) -> None:
    import psycopg

    for view in ALLOWED_COLUMNS:
        sql(db, f"SELECT * FROM admin_contract.{view} LIMIT 1")  # readable
    for forbidden in (
        "SELECT * FROM public.runs LIMIT 1",
        "SELECT * FROM public.workflows LIMIT 1",
        "SELECT * FROM public.secrets LIMIT 1",
        "SELECT * FROM public.users LIMIT 1",
        "SELECT * FROM public.battery_ledger LIMIT 1",
        "INSERT INTO public.battery_ledger (id, org_id, delta, reason, ts) VALUES ('x', 'o', 1, 'grant', 0)",
        "UPDATE public.org_plans SET plan = 'team'",
        "SELECT admin_contract._audit('x', 'a', 't', '{}'::jsonb, NULL, NULL, 'reason', gen_random_uuid())",
        "CREATE TABLE public.sneaky (id int)",
        "CREATE VIEW admin_contract.sneaky AS SELECT 1",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            sql(db, forbidden)
    from qstudio_api.admin_contract import pg

    role = sql(db, "SELECT rolsuper, rolcreaterole, rolcreatedb, rolinherit FROM pg_roles WHERE rolname = %s", pg.ROLE, role=False)[0]
    assert role == {"rolsuper": False, "rolcreaterole": False, "rolcreatedb": False, "rolinherit": False}
    # Migrated from scratch: step 1 made the 1.0.0 role, step 2 renamed it. No role is left under the old name.
    assert sql(db, "SELECT count(*) AS n FROM pg_roles WHERE rolname = %s", pg.OLD_ROLE, role=False)[0]["n"] == 0


def test_every_write_needs_an_actor_a_reason_and_a_request_id(db: Any, account: dict[str, Any]) -> None:
    import psycopg

    for args in (("ada@staff", "", str(uuid.uuid4())), ("", "a real reason", str(uuid.uuid4())), ("ada@staff", "a real reason", None)):
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            sql(db, "SELECT admin_contract.set_account_status(%s, 'suspended', %s, %s, %s)", account["user_id"], *args)


# -- each write takes effect through Studio's own code ----------------------------------------------------


def test_grant_plan_assigns_and_studio_recharges_it(db: Any, account: dict[str, Any]) -> None:
    import psycopg

    from qstudio_api.batteries import Batteries, config

    b = Batteries(db)
    org = account["org_id"]
    b.ensure_recharged(org)
    out = call(db, "grant_plan", org, "pro")
    assert out == {"ok": True, "org_id": org, "plan": "pro"}
    assert b.plan_of(org)[0] == "pro"
    before = b.level(org)
    b.ensure_recharged(org)  # what Studio's scheduler (or the next request) does
    assert b.level(org) - before == round(float(config().plan("pro")["recharge"]) * 1_000_000)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        call(db, "grant_plan", org, "platinum")


def test_adjust_batteries_appends_once_per_request_and_reconciles(db: Any, account: dict[str, Any]) -> None:
    import psycopg

    from qstudio_api.batteries import Batteries

    b = Batteries(db)
    org = account["org_id"]
    start = b.level(org)
    rid = str(uuid.uuid4())
    first = call(db, "adjust_batteries", org, 12.5, request_id=rid)
    again = call(db, "adjust_batteries", org, 12.5, request_id=rid)
    assert first["ok"] and again["replayed"] and again["ledger_id"] == first["ledger_id"]
    assert b.level(org) - start == 12_500_000  # one row, not two
    call(db, "adjust_batteries", org, -2)
    assert b.level(org) - start == 10_500_000
    rows = sql(db, "SELECT reason, delta, user_id FROM public.battery_ledger WHERE org_id = %s AND id LIKE 'l-admin-%%' ORDER BY ts", org, role=False)
    assert [(r["reason"], r["delta"]) for r in rows] == [("grant", 12_500_000), ("admin_deduct", -2_000_000)]
    assert all(r["user_id"] == "admin:ada@staff" for r in rows)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        call(db, "adjust_batteries", org, 0)
    audit = sql(db, "SELECT fn, reason, target FROM admin_contract.contract_audit_v1 WHERE target = %s AND fn = 'adjust_batteries'", org)
    assert len(audit) == 2 and all(a["reason"] == "support ticket 42" for a in audit)


def test_entitlement_grants_change_the_perks_studio_enforces(db: Any, account: dict[str, Any]) -> None:
    import psycopg

    from qstudio_api.batteries import Batteries

    b = Batteries(db)
    org = account["org_id"]
    assert b.perks(org)["qpu"] is False
    call(db, "set_entitlement_grant", org, "qpu", psycopg.types.json.Jsonb(True), None)
    call(db, "set_entitlement_grant", org, "sim_qubits", psycopg.types.json.Jsonb(28), None)
    perks = b.perks(org)
    assert perks["qpu"] is True and perks["sim_qubits"] == 28
    call(db, "set_entitlement_grant", org, "qpu", None, None)  # revoke
    assert b.perks(org)["qpu"] is False
    past = "2020-01-01T00:00:00Z"
    call(db, "set_entitlement_grant", org, "priority_queue", psycopg.types.json.Jsonb(True), past)
    assert b.perks(org)["priority_queue"] is False  # expired
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        call(db, "set_entitlement_grant", org, "free_lunch", psycopg.types.json.Jsonb(True), None)
    active = sql(db, "SELECT perk FROM admin_contract.entitlement_grants_v1 WHERE org_id = %s AND active", org)
    assert {r["perk"] for r in active} == {"sim_qubits"}


def test_status_changes_reach_studios_request_check(db: Any, account: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    from qstudio_api import auth

    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_AUTH_STATUS_TTL", "0")
    accounts, user = account["accounts"], account["user_id"]
    accounts.require_active(user)
    call(db, "set_account_status", user, "suspended")
    with pytest.raises(HTTPException) as info:
        accounts.require_active(user)
    assert info.value.detail["code"] == "account_suspended"
    call(db, "set_account_status", user, "active")
    accounts.require_active(user)
    out = call(db, "request_account_deletion", user, 30)
    assert out["status"] == "deletion_scheduled"
    with pytest.raises(HTTPException) as info:
        accounts.require_active(user)
    assert info.value.detail["code"] == "account_deleted"
    row = sql(db, "SELECT status, purge_after FROM admin_contract.accounts_v1 WHERE user_id = %s", user)[0]
    assert row["status"] == "deletion_scheduled" and row["purge_after"] is not None
    assert auth._status_cache is not None


def test_force_sign_out_sets_the_cutoff_studio_checks(db: Any, account: dict[str, Any]) -> None:
    from qstudio_api.auth import signed_in_at

    uid = account["user_id"]
    out = call(db, "force_sign_out", uid)
    cutoff = db.query("SELECT tokens_valid_after FROM users WHERE id = ?", (uid,))[0]["tokens_valid_after"]
    assert out["ok"] and cutoff and abs(cutoff - time.time()) < 5
    assert signed_in_at({"iat": time.time(), "amr": [{"method": "password", "timestamp": cutoff - 60}]}) < cutoff
    assert signed_in_at({"iat": cutoff + 5}) >= cutoff


def test_access_mode_invites_and_the_approval_queue(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import psycopg

    from qstudio_api import admin_contract
    from qstudio_api.auth import Accounts

    call(db, "set_access_mode", "invite_only")
    assert sql(db, "SELECT access_mode FROM admin_contract.access_settings_v1")[0]["access_mode"] == "invite_only"
    call(db, "create_invite", "Invited@Example.com", 7)
    assert admin_contract.admit(db, "invited@example.com") == ("active", None)
    assert admin_contract.admit(db, "invited@example.com")[0] == "pending"  # an invite is used once
    assert admin_contract.admit(db, "stranger@example.com")[0] == "pending"
    call(db, "set_access_mode", "approval_required")
    accounts = Accounts(db)
    uid = accounts.user_for_subject(f"supabase:{uuid.uuid4().hex[:8]}", "new@example.com", "New")
    status, why = admin_contract.admit(db, "new@example.com")
    accounts.set_status(uid, status, reason=why, by="access_mode")
    pending = sql(db, "SELECT user_id FROM admin_contract.accounts_v1 WHERE status = 'pending'")
    assert uid in {r["user_id"] for r in pending}
    assert call(db, "decide_pending", uid, True)["status"] == "active"
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        call(db, "decide_pending", uid, False)  # no longer pending
    call(db, "set_access_mode", "open")
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        call(db, "set_access_mode", "everyone")


def test_spend_cap_is_the_org_budget_studio_already_enforces(db: Any, account: dict[str, Any]) -> None:
    from qstudio_api.batteries import Batteries

    org = account["org_id"]
    call(db, "set_spend_cap", org, 25)
    assert Batteries(db).budgets(org)[""] == 25_000_000
    assert float(sql(db, "SELECT spend_cap FROM admin_contract.battery_balances_v1 WHERE org_id = %s", org)[0]["spend_cap"]) == 25.0
    call(db, "set_spend_cap", org, None)
    assert "" not in Batteries(db).budgets(org)


def test_battery_views_reconcile_exactly_with_the_ledger(db: Any, account: dict[str, Any]) -> None:
    """B6 item 4: 1,000 random ledger operations; every balance and daily total equals Studio's own sums."""
    from qstudio_api.batteries import Batteries

    b = Batteries(db)
    rng = random.Random(7)
    orgs = [account["org_id"]]
    for _ in range(2):
        sub = uuid.uuid4().hex[:8]
        uid = account["accounts"].user_for_subject(f"supabase:{sub}", f"{sub}@example.com", None)
        orgs.append(account["accounts"].orgs_of(uid)[0]["id"])
    now = time.time()
    rows = []
    for i in range(1000):
        org = rng.choice(orgs)
        reason = rng.choice(["drain", "drain", "recharge", "grant", "storage", "gift_in"])
        delta = rng.randint(1, 5_000_000) * (-1 if reason in ("drain", "storage") else 1)
        rows.append(b._row(org, delta, reason, backend=rng.choice(["menos", "aer", None]), ts=now - rng.randint(0, 40) * 86400 - i))
    db.execute_many(rows)
    for _ in range(20):
        call(db, "adjust_batteries", rng.choice(orgs), rng.choice([-3, 5, 7.25]))
    balances = {r["org_id"]: r["balance"] for r in sql(db, "SELECT org_id, balance FROM admin_contract.battery_balances_v1 WHERE org_id = ANY(%s)", orgs)}
    for org in orgs:
        from decimal import Decimal

        assert balances[org] == Decimal(b.level(org)) / Decimal(1_000_000), org
        daily = sql(db, "SELECT coalesce(sum(batteries_delta), 0) AS s FROM admin_contract.battery_usage_daily_v1 WHERE org_id = %s", org)[0]["s"]
        assert daily == Decimal(b.level(org)) / Decimal(1_000_000)


def test_plans_view_mirrors_plans_yaml(db: Any) -> None:
    from qstudio_api.batteries import config

    rows = sql(db, "SELECT plan, name, recharge, is_default FROM admin_contract.plans_v1 ORDER BY position")
    assert [r["plan"] for r in rows] == list(config().plan_order)
    assert [r["plan"] for r in rows if r["is_default"]] == [config().plans["default_plan"]]


def test_the_exported_sql_builds_the_same_contract_as_the_migration(db: Any) -> None:
    """The fixture script, run on a database the migration already set up, changes nothing and keeps one role."""
    import psycopg

    from qstudio_api.admin_contract import pg

    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute(pg.sql_text())  # type: ignore[arg-type] - generated SQL, no parameters
    assert sql(db, "SELECT admin_contract.contract_version() AS v")[0]["v"] == "2.1.0"
    names = {r["rolname"] for r in sql(db, "SELECT rolname FROM pg_roles WHERE rolname IN (%s, %s)", pg.ROLE, pg.OLD_ROLE, role=False)}
    assert names == {pg.ROLE}


def test_the_rename_guard_moves_a_1_0_0_role_and_keeps_its_grants(db: Any) -> None:
    """A database at 1.0.0 (old role, its grants) upgraded by step 2: the same role under the new name."""
    import psycopg

    from qstudio_api.admin_contract import pg

    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute(f"ALTER ROLE {pg.ROLE} RENAME TO {pg.OLD_ROLE}")
        oid = conn.execute("SELECT oid FROM pg_roles WHERE rolname = %s", (pg.OLD_ROLE,)).fetchone()[0]
        for statement in pg.STEPS[1]:
            conn.execute(statement)  # type: ignore[arg-type] - generated SQL
        conn.execute(pg.ROLE_GUARD)  # a second run is a no-op
        for statement in pg.STEPS[2]:
            conn.execute(statement)  # type: ignore[arg-type] - then 2.1.0, as an upgrade from 1.0.0 runs it
        rows = conn.execute("SELECT rolname, oid FROM pg_roles WHERE rolname IN (%s, %s)", (pg.ROLE, pg.OLD_ROLE)).fetchall()
    assert rows == [(pg.ROLE, oid)]
    sql(db, "SELECT * FROM admin_contract.plans_v1 LIMIT 1")  # the grants followed the role


# -- the generated SQL (no database needed) ---------------------------------------------------------------


def test_contract_2_0_0_renames_the_role() -> None:
    from qstudio_api.admin_contract import pg

    assert pg.CONTRACT_VERSION == "2.1.0" and pg._V2_VERSION == "2.0.0"
    assert pg.ROLE == "qaulium_admin_contract" and pg.OLD_ROLE == "qualium_admin_contract"


def test_the_exported_sql_has_the_rename_guard_before_any_grant() -> None:
    from qstudio_api.admin_contract import pg

    text = pg.sql_text()
    assert text.startswith("-- admin_contract 2.1.0") and "CREATE OR REPLACE FUNCTION admin_contract.grant_plan" in text
    assert text.count(";\n\n") == len(pg.current_statements())
    guard = (
        "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qualium_admin_contract')\n"
        "           AND NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qaulium_admin_contract') THEN\n"
        "            ALTER ROLE qualium_admin_contract RENAME TO qaulium_admin_contract;\n"
        "        ELSIF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qaulium_admin_contract') THEN\n"
        "            CREATE ROLE qaulium_admin_contract NOLOGIN NOINHERIT;"
    )
    assert text.count(guard) == 1
    assert text.index(guard) < text.index("GRANT ")
    # The old name appears only in the guard: never created, never granted anything.
    assert text.count("qualium_admin_contract") == 2 and "CREATE ROLE qualium_admin_contract" not in text
    assert "TO qaulium_admin_contract" in text and "TO qualium_admin_contract" not in text
    assert "DROP ROLE" not in text


def test_migration_step_1_is_version_1_0_0_unchanged() -> None:
    """Steps are append-only: step 1 is exactly the 1.0.0 contract (contracts/admin_contract_v1.sql); step 2 is the rename."""
    from qstudio_api.admin_contract import pg

    v1 = (ROOT / "contracts" / "admin_contract_v1.sql").read_text(encoding="utf-8")
    head, body = v1.split("\n", 1)
    assert head.startswith("-- admin_contract 1.0.0")
    assert "".join(f"{s.strip()};\n\n" for s in pg.STEPS[0]) == body
    assert len(pg.STEPS) == 4 and pg.STEPS[1][0] == pg.ROLE_GUARD and "'2.0.0'" in pg.STEPS[1][1]


#: sha256 of each shipped step's statements joined by NUL: steps are append-only, so these never change.
FROZEN_STEPS = {
    0: "f7dfb3c503f8556e104b754442d25c20d19aeada498bd4017b156c1640484138",  # 1.0.0
    1: "250affdcb6523f63cbe5160eb2f30dd156fc172ad2264e4842eab57b41c04478",  # 2.0.0
}


def test_shipped_steps_are_byte_identical() -> None:
    """2.1.0 is a new step 3; steps 1 (1.0.0) and 2 (2.0.0) are exactly as they shipped."""
    import hashlib

    from qstudio_api.admin_contract import pg, schema

    for i, digest in FROZEN_STEPS.items():
        assert hashlib.sha256("\x00".join(pg.STEPS[i]).encode()).hexdigest() == digest, f"step {i + 1} changed"
    assert "'2.1.0'" in "".join(pg.STEPS[2]) and "recharge_now" in "".join(pg.STEPS[2])
    # admin_tables step 1 as shipped; plan_overrides is its step 2.
    assert hashlib.sha256("\x00".join(schema.STEPS[0]).encode()).hexdigest() == "8cffc9ced3fb8d98554b5b3344b7aa2c6da4ac5c0bef27816eb00b70e2b23dce"
    assert "plan_overrides" in schema.STEPS[1][0]


def test_the_generated_v2_file_is_current() -> None:
    from qstudio_api.admin_contract import pg

    assert (ROOT / "contracts" / "admin_contract_v2.sql").read_text(encoding="utf-8") == pg.sql_text()


@pytest.mark.parametrize("anchor_iso", ["2025-01-31T10:00:00+00:00", "2024-02-29T23:59:59+00:00", "2026-10-15T00:00:00+00:00", "2025-12-31T12:00:00+00:00"])
def test_next_recharge_matches_studios_billing_period(db: Any, account: dict[str, Any], anchor_iso: str) -> None:
    from datetime import datetime

    from qstudio_api.batteries import Batteries

    org = account["org_id"]
    anchor = round(datetime.fromisoformat(anchor_iso).timestamp(), 3)
    b = Batteries(db)
    b.plan_of(org)
    db.execute("UPDATE org_plans SET anchor = ? WHERE org_id = ?", (anchor, org))
    _, end = b.period(org)
    got = sql(db, "SELECT next_recharge_at FROM admin_contract.battery_balances_v1 WHERE org_id = %s", org)[0]["next_recharge_at"]
    assert abs(got.timestamp() - end) < 0.01, (anchor_iso, got, datetime.fromtimestamp(end))


def test_enable_login_lets_the_admin_app_connect_with_its_password(db: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import secrets

    import psycopg

    from qstudio_api.admin_contract.__main__ import main

    password = secrets.token_urlsafe(32)
    monkeypatch.setenv("QSTUDIO_DATABASE_URL", db.url)
    monkeypatch.setenv("QSTUDIO_ADMIN_CONTRACT_PASSWORD", password)
    assert main(["enable-login"]) == 0
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert password not in out and "grants outside admin_contract: 0" in out
    from qstudio_api.admin_contract import pg

    as_role = psycopg.conninfo.make_conninfo(db.url, user=pg.ROLE, password=password)
    with psycopg.connect(as_role) as conn:
        assert conn.execute("SELECT admin_contract.contract_version()").fetchone()[0] == "2.1.0"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT count(*) FROM public.users")
    assert main(["disable-login"]) == 0
    with pytest.raises(psycopg.OperationalError):
        psycopg.connect(as_role).close()
    monkeypatch.setenv("QSTUDIO_ADMIN_CONTRACT_PASSWORD", "short")
    assert main(["enable-login"]) == 2


def test_deletion_request_purge_and_auth_confirmation_on_postgres(db: Any, account: dict[str, Any]) -> None:
    import psycopg

    from qstudio_api import account_enforcer

    uid, org = account["user_id"], account["org_id"]
    db.execute("INSERT INTO projects (id, org_id, name, created_by, created, updated) VALUES (?, ?, 'p', ?, ?, ?)", (f"pr-{uid}", org, uid, time.time(), time.time()))
    db.execute("INSERT INTO battery_ledger (id, org_id, user_id, delta, reason, ts, meta) VALUES (?, ?, ?, 1, 'grant', ?, '{}')", (f"l-{uid}", org, uid, time.time()))
    call(db, "request_account_deletion", uid, 0)
    assert uid in account_enforcer.due_deletions(db, time.time() + 1)
    assert account_enforcer.purge_account(db, uid) == "purged"
    assert sql(db, "SELECT user_id FROM admin_contract.accounts_v1 WHERE user_id = %s", uid) == []
    assert db.query("SELECT id FROM projects WHERE org_id = ?", (org,)) == []
    assert db.query("SELECT user_id FROM battery_ledger WHERE id = ?", (f"l-{uid}",)) == [{"user_id": uid}]  # append-only
    assert db.query("SELECT id FROM users WHERE id = ?", (uid,)) == []
    purged = sql(db, "SELECT auth_subject, auth_deleted_at FROM admin_contract.purged_accounts_v1 WHERE user_id = %s", uid)
    assert purged[0]["auth_subject"].startswith("supabase:") and purged[0]["auth_deleted_at"] is None
    sql(db, "SELECT admin_contract.confirm_auth_deleted(%s, 'ada@staff', 'Auth user deleted', %s)", uid, str(uuid.uuid4()))
    assert sql(db, "SELECT auth_deleted_at FROM admin_contract.purged_accounts_v1 WHERE user_id = %s", uid)[0]["auth_deleted_at"] is not None
    with pytest.raises(psycopg.errors.NoDataFound):
        sql(db, "SELECT admin_contract.confirm_auth_deleted(%s, 'ada@staff', 'again', %s)", uid, str(uuid.uuid4()))


# -- 2.1.0: recharge now, plan recharge overrides ----------------------------------------------------------


def _ledger(st: Any, org: str) -> list[tuple[str, int]]:
    rows = st.query("SELECT reason, delta FROM battery_ledger WHERE org_id = ? ORDER BY ts, id", (org,))
    return [(r["reason"], int(r["delta"])) for r in rows]


def test_recharge_now_opens_a_period_as_set_plan_does(db: Any, account: dict[str, Any]) -> None:
    """recharge_now on one org and Batteries.set_plan (same plan) on its twin write the same ledger rows."""
    import psycopg

    from qstudio_api.batteries import Batteries, config
    from qstudio_api.ledger_check import reconcile

    b = Batteries(db)
    org = account["org_id"]
    b.ensure_recharged(org)  # the first period (no cap)
    twin = account["accounts"].orgs_of(account["accounts"].user_for_subject(f"supabase:{uuid.uuid4().hex[:10]}", "twin@example.com", "Twin"))[0]["id"]
    b.ensure_recharged(twin)
    free = config().plan("free")
    for o in (org, twin):  # above the rollover cap, so the cap rule shows
        db.execute("INSERT INTO battery_ledger (id, org_id, user_id, delta, reason, ts, meta) VALUES (?, ?, NULL, ?, 'grant', ?, '{}')", (f"l-t-{o}", o, 25_000_000, time.time()))
    rid = str(uuid.uuid4())
    out = call(db, "recharge_now", org, request_id=rid, approval=None)
    b.set_plan(twin, b.plan_of(twin)[0], "admin:test")
    cap, recharge = round(float(free["rollover_cap"]) * 1e6), round(float(free["recharge"]) * 1e6)
    expected_tail = [("rollover_cap", cap - (recharge + 25_000_000)), ("recharge", recharge)]
    assert _ledger(db, org)[-2:] == expected_tail == _ledger(db, twin)[-2:]
    assert b.level(org) == b.level(twin) == cap + recharge
    assert out["ok"] and out["plan"] == "free" and float(out["balance"]) == (cap + recharge) / 1e6
    # Studio sees the period as open: its scheduler adds nothing more now.
    before = b.level(org)
    b.ensure_recharged(org)
    assert b.level(org) == before
    # Idempotent: the same request id returns the first answer and writes nothing.
    again = call(db, "recharge_now", org, request_id=rid, approval=None)
    assert again["replayed"] and b.level(org) == before
    audit = sql(db, "SELECT fn, target, before_value, after_value FROM admin_contract.contract_audit_v1 WHERE request_id = %s", rid)
    assert len(audit) == 1 and audit[0]["target"] == org and float(audit[0]["before_value"]["balance"]) == (recharge + 25_000_000) / 1e6
    # Each period has its recharge row, the ledger reconciles.
    assert [d for d in reconcile(db, write=False)["drift"] if d.get("org_id") in (org, twin)] == []
    with pytest.raises(psycopg.errors.NoDataFound):
        call(db, "recharge_now", "o-nope", approval=None)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        call(db, "recharge_now", org, reason="", approval=None)


def test_set_plan_recharge_validates_audits_and_studio_applies_it(db: Any, account: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    import psycopg

    from qstudio_api import batteries as bat

    b = bat.Batteries(db)
    org = account["org_id"]
    b.ensure_recharged(org)
    ledger_before = db.query("SELECT id, delta, reason, ts, meta FROM battery_ledger ORDER BY id")
    approval = str(uuid.uuid4())
    for plan, recharge, cap, appr in (
        ("platinum", 10, 20, approval),  # no such plan
        ("pro", -1, 20, approval),  # negative
        ("pro", 50, 20, approval),  # cap below the recharge
        ("pro", 2_000_000, 3_000_000, approval),  # above the bound
        ("pro", 50, 20_000_000, approval),  # cap above the bound
        ("pro", 50, 100, None),  # no second admin's approval
        ("pro", None, 100, approval),
    ):
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            call(db, "set_plan_recharge", plan, recharge, cap, approval=appr)
    rid = str(uuid.uuid4())
    out = call(db, "set_plan_recharge", "free", 25, 40, request_id=rid, approval=approval)
    assert out["ok"] and out["plan"] == "free"
    assert call(db, "set_plan_recharge", "free", 25, 40, request_id=rid, approval=approval)["replayed"]
    assert len(db.query("SELECT id FROM plan_overrides WHERE plan = 'free'")) == 1  # the retry wrote nothing
    eff = sql(db, "SELECT * FROM admin_contract.effective_plans_v1 WHERE plan = 'free'")[0]
    assert (eff["recharge"], eff["rollover_cap"], eff["overridden"], eff["base_recharge"]) == (25, 40, True, 10)
    assert eff["override_set_by"] == "admin:ada@staff"
    assert sql(db, "SELECT monthly_allowance, rollover_cap FROM admin_contract.battery_balances_v1 WHERE org_id = %s", org)[0] == {"monthly_allowance": 25, "rollover_cap": 40}
    audit = sql(db, "SELECT target, before_value, after_value FROM admin_contract.contract_audit_v1 WHERE request_id = %s", rid)[0]
    assert audit["target"] == "plan:free" and audit["before_value"]["recharge"] == 10 and audit["after_value"]["recharge"] == 25
    # Studio: after the cache's TTL (forced fresh here), the plan it applies has the new values...
    bat.plan_overrides(db, fresh=True)
    assert bat.effective_plan(db, "free")["recharge"] == 25 and bat.effective_plan(db, "free")["rollover_cap"] == 40
    assert bat.effective_plans(db)["plans"]["pro"]["recharge"] == bat.config().plan("pro")["recharge"]
    # ...the next period it opens recharges the new amount, and no ledger row written before changed.
    level = b.level(org)
    call(db, "recharge_now", org, approval=None)
    assert _ledger(db, org)[-1] == ("recharge", 25_000_000)
    assert b.level(org) == min(level, 40_000_000) + 25_000_000
    after = {r["id"]: r for r in db.query("SELECT id, delta, reason, ts, meta FROM battery_ledger ORDER BY id")}
    assert all(after[r["id"]] == r for r in ledger_before)
    # The role calls the function but cannot write the table itself.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        sql(db, "INSERT INTO public.plan_overrides (id, plan, recharge, rollover_cap, set_by, set_at, reason) VALUES ('x', 'free', 1, 1, 'x', 0, 'x')")
    call(db, "set_plan_recharge", "free", 10, 10, approval=approval)  # back to plans.yaml's values for the other tests
    bat.plan_overrides(db, fresh=True)
