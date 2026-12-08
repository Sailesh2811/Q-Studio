"""The ``admin_tables`` migration namespace: Studio-owned tables behind the admin contract (Phase 2.2 B1).

These are ordinary Studio tables (SQLite and PostgreSQL), read and enforced by Studio's own code:

* ``entitlement_grants``: a perk granted to one org on top of its plan (``Batteries.perks``), until it
  expires or is revoked. Rows are never deleted; a revoke stamps ``revoked``.
* ``platform_settings``: platform-wide switches; ``access_mode`` is ``open``, ``invite_only`` or
  ``approval_required`` (Accounts, on a new sign-in).
* ``invites``: emails invited while sign-up is invite-only.
* ``plan_catalog``: the plans as Studio loaded them from ``config/plans.yaml`` (synced at start), so the
  contract can validate a plan or a perk and the admin app can show them. Not an editable copy: plan
  definitions stay a Studio config change.
* ``plan_overrides`` (contract 2.1.0): a platform-wide change to a plan's monthly recharge and rollover cap, set
  through the contract (``set_plan_recharge``, always approved by a second super admin in the admin app). Rows
  are only inserted; the newest row per plan is in force. Studio merges it over ``config/plans.yaml``
  (``batteries.effective_plan``, cached ``PLAN_OVERRIDE_TTL_S``): periods opened after the change recharge the
  new amount; ledger rows already written never change.
* ``admin_contract_audit``: Studio's own append-only record of every write that came through the contract
  (who, what, before and after, reason, request id).

The contract itself (schema ``admin_contract``: views, functions, a role) is PostgreSQL-only: ``pg.py``.
"""

from __future__ import annotations

from typing import Any

NAMESPACE = "admin_tables"
STEPS: list[list[str]] = [
    [
        """CREATE TABLE IF NOT EXISTS entitlement_grants (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, perk TEXT NOT NULL, value TEXT NOT NULL,
            expires {FLOAT}, granted_by TEXT NOT NULL, reason TEXT NOT NULL, created {FLOAT} NOT NULL,
            revoked {FLOAT}, revoked_by TEXT)""",
        "CREATE INDEX IF NOT EXISTS entitlement_grants_org ON entitlement_grants (org_id, perk)",
        """CREATE TABLE IF NOT EXISTS platform_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated {FLOAT} NOT NULL, updated_by TEXT)""",
        """CREATE TABLE IF NOT EXISTS invites (
            id TEXT PRIMARY KEY, email TEXT NOT NULL, created_by TEXT NOT NULL, created {FLOAT} NOT NULL,
            expires {FLOAT} NOT NULL, used {FLOAT}, used_by TEXT)""",
        "CREATE INDEX IF NOT EXISTS invites_email ON invites (email)",
        """CREATE TABLE IF NOT EXISTS plan_catalog (
            key TEXT PRIMARY KEY, name TEXT NOT NULL, position INTEGER NOT NULL, recharge {FLOAT} NOT NULL,
            rollover_cap {FLOAT} NOT NULL, storage_quota_gb {FLOAT} NOT NULL, perks TEXT NOT NULL,
            is_default INTEGER NOT NULL, synced {FLOAT} NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS admin_contract_audit (
            id TEXT PRIMARY KEY, ts {FLOAT} NOT NULL, actor TEXT NOT NULL, fn TEXT NOT NULL, target TEXT,
            args TEXT NOT NULL, before_value TEXT, after_value TEXT, reason TEXT NOT NULL, request_id TEXT NOT NULL)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS admin_contract_audit_request ON admin_contract_audit (fn, request_id)",
        "CREATE INDEX IF NOT EXISTS admin_contract_audit_target ON admin_contract_audit (target, ts)",
        # Accounts the purge removed: the admin app reads these to delete the Supabase Auth user (Studio holds
        # no Supabase secret key), then marks it done here through the contract.
        """CREATE TABLE IF NOT EXISTS purged_accounts (
            user_id TEXT PRIMARY KEY, auth_subject TEXT NOT NULL, purged {FLOAT} NOT NULL,
            auth_deleted {FLOAT}, auth_deleted_by TEXT)""",
        # The contract's "last active" and usage views read runs by user.
        "CREATE INDEX IF NOT EXISTS runs_user ON runs (user_id, created)",
    ],
    # Contract 2.1.0: plan recharge overrides (append-only; the newest row per plan wins).
    [
        """CREATE TABLE IF NOT EXISTS plan_overrides (
            id TEXT PRIMARY KEY, plan TEXT NOT NULL, recharge {FLOAT} NOT NULL, rollover_cap {FLOAT} NOT NULL,
            set_by TEXT NOT NULL, set_at {FLOAT} NOT NULL, reason TEXT NOT NULL, request_id TEXT, approval TEXT)""",
        "CREATE INDEX IF NOT EXISTS plan_overrides_plan ON plan_overrides (plan, set_at)",
    ],
]


def ensure(store: Any) -> int:
    from ..migrations_ns import migrate

    return migrate(store, NAMESPACE, STEPS)
