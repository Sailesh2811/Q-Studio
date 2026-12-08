"""Server-sent change events for an org (Phase 1.6 M11, D7): the UI refetches only on a change.

``GET /events`` streams one event per change of the caller's org:

* ``instances`` — an instance or deployment was created, changed status,
  slept, woke or was removed;
* ``usage`` — an instance served calls (its metrics changed);
* ``batteries`` — the battery ledger changed (a drain, gift, grant, recharge).

The stream compares a fingerprint of the org's rows (the latest update time
and count per table, all indexed reads) once a second and pushes a topic
only when its part changed, plus a comment every 15 s to keep proxies from
closing it. Before this, each open page re-fetched everything every 4–5 s,
including Docker-backed instance views, whether or not anything changed.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from .store import SqlStore

INTERVAL_S = 1.0
KEEPALIVE_S = 15.0

QUERIES: dict[str, str] = {
    "instances": "SELECT COUNT(*) AS n, MAX(i.updated) AS t, (SELECT COUNT(*) FROM deployments d JOIN instances j ON d.instance_id = j.id WHERE j.org_id = ?) AS d, "
    "(SELECT MAX(COALESCE(d.finished, d.created)) FROM deployments d JOIN instances j ON d.instance_id = j.id WHERE j.org_id = ?) AS dt FROM instances i WHERE i.org_id = ?",
    "usage": "SELECT COUNT(*) AS n, MAX(u.ts) AS t FROM instance_usage u JOIN instances i ON u.instance_id = i.id WHERE i.org_id = ?",
    "batteries": "SELECT COUNT(*) AS n, MAX(ts) AS t FROM battery_ledger WHERE org_id = ?",
}


def fingerprint(store: SqlStore, org_id: str) -> dict[str, Any]:
    out = {}
    for topic, sql in QUERIES.items():
        args = (org_id, org_id, org_id) if topic == "instances" else (org_id,)
        row = store.query(sql, args)[0]
        out[topic] = json.dumps(row, sort_keys=True, default=str)
    return out


async def stream(store: SqlStore, org_id: str, is_disconnected: Any) -> AsyncIterator[str]:
    seen = await asyncio.to_thread(fingerprint, store, org_id)
    yield f"event: ready\ndata: {json.dumps({'topics': sorted(QUERIES)})}\n\n"
    quiet = 0.0
    while not await is_disconnected():
        await asyncio.sleep(INTERVAL_S)
        now = await asyncio.to_thread(fingerprint, store, org_id)
        changed = [t for t in QUERIES if now[t] != seen[t]]
        seen = now
        for topic in changed:
            yield f"event: {topic}\ndata: {json.dumps({'topic': topic})}\n\n"
        quiet = 0.0 if changed else quiet + INTERVAL_S
        if quiet >= KEEPALIVE_S:
            quiet = 0.0
            yield ": keep-alive\n\n"
