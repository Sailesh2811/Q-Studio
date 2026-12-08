"""Server-side stale marks (docs/middleware/PLAN.md §3.4).

A mark says an entity's results cannot be trusted as current, and why:

* ``gate_failure``: a gate failed at a node; the node and every node
  downstream of it (by the graph's edges) produced nothing in that run;
* ``spec_version`` (M2) and ``profile_drift`` (M5): an input changed.

Marks are per org, never deleted; clearing one records when.
"""

from __future__ import annotations

import json
import time
from collections import deque
from typing import Any

from .store import uuid7

CAUSES = ("gate_failure", "spec_version", "profile_drift")
ENTITIES = ("run", "artifact", "check_report", "compile")


def downstream(graph: dict[str, Any] | None, node: str) -> list[str]:
    """``node`` and every node reachable from it along the graph's edges, in breadth-first order."""
    edges = (graph or {}).get("edges") or []
    out: dict[str, list[str]] = {}
    for e in edges:
        out.setdefault(str(e.get("source")), []).append(str(e.get("target")))
    seen = [node]
    queue = deque([node])
    while queue:
        for nxt in out.get(queue.popleft(), []):
            if nxt not in seen:
                seen.append(nxt)
                queue.append(nxt)
    return seen


class StaleMarks:
    def __init__(self, store: Any) -> None:
        self.store = store

    def mark(self, org_id: str, entity: str, entity_id: str, cause: str, reason: str, *, node: str | None = None, stage: str | None = None, detail: dict[str, Any] | None = None) -> str:
        if entity not in ENTITIES:
            raise ValueError(f"unknown entity {entity!r}")
        if cause not in CAUSES:
            raise ValueError(f"unknown cause {cause!r}")
        mark_id = uuid7()
        self.store.execute(
            "INSERT INTO stale_marks (id, org_id, entity, entity_id, cause, node, stage, reason, detail, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mark_id, org_id, entity, entity_id, cause, node, stage, reason, json.dumps(detail) if detail is not None else None, time.time()),
        )
        return mark_id

    def gate_failure(self, org_id: str, run_id: str, graph: dict[str, Any] | None, stage: str, route: dict[str, Any]) -> str:
        """A run stopped by a gate at ``route['node']``: that node and everything downstream are stale in it."""
        node = str(route["node"])
        return self.mark(
            org_id, "run", run_id, "gate_failure", str(route.get("message") or "a gate failed"), node=node, stage=stage,
            detail={"downstream": downstream(graph, node), **{k: route[k] for k in ("check", "field", "fix") if route.get(k) is not None}},
        )

    def for_entity(self, org_id: str, entity: str, entity_id: str, *, include_cleared: bool = False) -> list[dict[str, Any]]:
        rows = self.store.query(
            "SELECT id, entity, entity_id, cause, node, stage, reason, detail, created, cleared FROM stale_marks WHERE org_id = ? AND entity = ? AND entity_id = ? ORDER BY created",
            (org_id, entity, entity_id),
        )
        out = []
        for r in rows:
            if r["cleared"] is not None and not include_cleared:
                continue
            out.append({**dict(r), "detail": json.loads(r["detail"]) if r["detail"] else None})
        return out

    def clear(self, org_id: str, mark_id: str) -> bool:
        return bool(self.store.count("UPDATE stale_marks SET cleared = ? WHERE org_id = ? AND id = ? AND cleared IS NULL", (time.time(), org_id, mark_id)))
