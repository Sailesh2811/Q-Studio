"""Studio's side of the admin contract (Phase 2.2 B1; docs/architecture/ADMIN_CONTRACT.md).

The admin app lives in its own repository and reaches Studio only through the ``admin_contract`` database
schema (``pg.py``). This package makes what it writes take effect through Studio's normal code:

* ``sync_plans``: the plan catalog the contract validates against, from ``config/plans.yaml``;
* ``active_grants`` / ``apply_grants``: entitlement grants on top of a plan's perks (``Batteries.perks``);
* ``access_mode`` / ``admit``: what a new sign-in becomes under the access mode (open, invite-only,
  approval required).
"""

from __future__ import annotations

import json
import time
from typing import Any

from ..store import SqlStore
from . import pg, schema

ACCESS_MODES = ("open", "invite_only", "approval_required")


def ensure(store: SqlStore) -> None:
    """The Studio-owned tables (every database); the contract schema itself on PostgreSQL only."""
    schema.ensure(store)
    pg.ensure(store)


def sync_plans(store: SqlStore, cfg: Any) -> int:
    """Write the loaded plans into ``plan_catalog`` (a mirror, rewritten at every start; plans.yaml decides)."""
    plans = cfg.plans
    now = time.time()
    statements: list[tuple[str, tuple[Any, ...]]] = [("DELETE FROM plan_catalog WHERE 1 = 1", ())]
    for i, key in enumerate(cfg.plan_order):
        p = plans["plans"][key]
        statements.append(
            (
                "INSERT INTO plan_catalog (key, name, position, recharge, rollover_cap, storage_quota_gb, perks, is_default, synced) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, p["name"], i, float(p["recharge"]), float(p["rollover_cap"]), float(p.get("storage_quota_gb") or 0), json.dumps(p.get("perks") or {}, sort_keys=True), int(key == plans["default_plan"]), now),
            )
        )
    store.execute_many(statements)
    return len(statements) - 1


def active_grants(store: SqlStore, org_id: str) -> dict[str, Any]:
    """Perk → value of the org's grants in force (not revoked, not expired); the newest wins."""
    rows = store.query(
        "SELECT perk, value FROM entitlement_grants WHERE org_id = ? AND revoked IS NULL AND (expires IS NULL OR expires > ?) ORDER BY created",
        (org_id, time.time()),
    )
    return {r["perk"]: json.loads(r["value"]) for r in rows}


def apply_grants(base: dict[str, Any], grants: dict[str, Any]) -> dict[str, Any]:
    """A grant sets the perk to its value (on, off, a higher limit); for a list it adds the items."""
    out = dict(base)
    for k, v in grants.items():
        if isinstance(v, list) and isinstance(out.get(k), list):
            out[k] = sorted(set(out[k]) | set(v))
        else:
            out[k] = v
    return out


def access_mode(store: SqlStore) -> str:
    rows = store.query("SELECT value FROM platform_settings WHERE key = 'access_mode'")
    mode = rows[0]["value"] if rows else "open"
    return mode if mode in ACCESS_MODES else "open"


def admit(store: SqlStore, email: str | None) -> tuple[str, str | None]:
    """(status, reason) for an account signing in for the first time, under the current access mode."""
    mode = access_mode(store)
    if mode == "open":
        return "active", None
    if mode == "invite_only":
        e = (email or "").strip().lower()
        rows = store.query("SELECT id FROM invites WHERE email = ? AND used IS NULL AND expires > ? ORDER BY created LIMIT 1", (e, time.time())) if e else []
        if rows:
            store.execute("UPDATE invites SET used = ?, used_by = ? WHERE id = ?", (time.time(), e, rows[0]["id"]))
            return "active", None
        return "pending", "sign-up is by invitation; no invitation for this address"
    return "pending", "new accounts are approved by an administrator"
