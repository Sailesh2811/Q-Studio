"""Workflow specs, versioned (docs/middleware/PLAN.md §3; the engine is ``qstudio_middleware.spec``).

    POST /workflows/{wid}/spec/draft         a draft derived from the graph (nothing saved)
    GET  /workflows/{wid}/spec               the current version and the history
    POST /workflows/{wid}/spec               a new version (the first creates the spec)
    GET  /workflows/{wid}/spec/diff?a=&b=    what changed between two versions
    POST /workflows/{wid}/spec/invalidation  what a proposed change would make stale (before approving it)

Versions are never edited. Changing a locked field needs ``approve_locked_changes``
from a person; automated stages are refused (``actor``). Approving such
a change marks the workflow's earlier runs and their artifacts stale (cause
``spec_version``), so nothing computed under the old spec looks current.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from qstudio_middleware.spec import SpecError, check_change, derive, diff, lock_check, spec_hash, validate

from .auth import Principal
from .stale import StaleMarks
from .store import uuid7


class SpecService:
    def __init__(self, store: Any) -> None:
        self.store = store

    def current(self, org_id: str, workflow_id: str) -> dict[str, Any] | None:
        rows = self.store.query("SELECT id, current_version FROM specs WHERE org_id = ? AND workflow_id = ?", (org_id, workflow_id))
        if not rows:
            return None
        return self.version(org_id, rows[0]["id"], int(rows[0]["current_version"]))

    def version(self, org_id: str, spec_id: str, version: int) -> dict[str, Any] | None:
        rows = self.store.query("SELECT * FROM spec_versions WHERE org_id = ? AND spec_id = ? AND version = ?", (org_id, spec_id, version))
        return self._row(rows[0]) if rows else None

    def history(self, org_id: str, spec_id: str) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT * FROM spec_versions WHERE org_id = ? AND spec_id = ? ORDER BY version", (org_id, spec_id))
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(r: dict[str, Any]) -> dict[str, Any]:
        out = dict(r)
        out["doc"] = json.loads(r["doc"])
        out["locked_changes"] = json.loads(r["locked_changes"]) if r.get("locked_changes") else []
        return out

    def save(self, org_id: str, workflow_id: str, doc: dict[str, Any], *, actor: str, user_id: str | None, approve_locked_changes: bool = False, reason: str | None = None) -> dict[str, Any]:
        """A new version (or the first). Raises SpecError when the change is not allowed."""
        from qstudio_middleware.provenance import SecretFound, scan_secrets

        try:
            scan_secrets(doc, "spec")  # a spec is shared and bundled: it never holds a secret
        except SecretFound as exc:
            raise SpecError(f"refused: {exc}") from exc
        cur = self.current(org_id, workflow_id)
        changes = check_change(cur["doc"] if cur else None, doc, actor=actor, approved=approve_locked_changes)
        if cur and spec_hash(cur["doc"]) == spec_hash(doc):
            return cur  # nothing changed: no new version
        now = time.time()
        if cur is None:
            spec_id, version = uuid7(), 1
            self.store.execute("INSERT INTO specs (id, org_id, workflow_id, pack, current_version, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?)", (spec_id, org_id, workflow_id, doc["pack"], 1, now, now))
        else:
            spec_id, version = cur["spec_id"], int(cur["version"]) + 1
            self.store.execute("UPDATE specs SET current_version = ?, pack = ?, updated = ? WHERE id = ? AND org_id = ?", (version, doc["pack"], now, spec_id, org_id))
        self.store.execute(
            "INSERT INTO spec_versions (spec_id, org_id, version, doc, hash, actor, created_by, approved_by, reason, locked_changes, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (spec_id, org_id, version, json.dumps(doc, sort_keys=True), spec_hash(doc), actor, user_id, user_id if changes else None, reason, json.dumps(changes), now),
        )
        if changes:
            marks = StaleMarks(self.store)
            for entity, entity_id in self.invalidation(org_id, workflow_id)["entities"]:
                marks.mark(org_id, entity, entity_id, "spec_version", f"The spec changed (version {version}): {', '.join(changes)}", detail={"spec_id": spec_id, "version": version, "changes": changes})
        saved = self.version(org_id, spec_id, version)
        assert saved is not None
        return saved

    def invalidation(self, org_id: str, workflow_id: str) -> dict[str, Any]:
        """What a locked change makes stale, from lineage: the workflow's runs, their check reports, their artifacts."""
        runs = self.store.query("SELECT id, status, created FROM runs WHERE org_id = ? AND workflow_id = ? ORDER BY created DESC", (org_id, workflow_id))
        ids = [r["id"] for r in runs]
        arts: list[dict[str, Any]] = []
        for i in range(0, len(ids), 200):
            chunk = ids[i : i + 200]
            arts += self.store.query(f"SELECT id, run_id, kind FROM artifacts WHERE org_id = ? AND run_id IN ({','.join('?' * len(chunk))})", (org_id, *chunk)) if chunk else []
        tree = [{"run": r["id"], "status": r["status"], "check_report": True, "artifacts": [a["id"] for a in arts if a["run_id"] == r["id"]]} for r in runs]
        entities = [("run", r["id"]) for r in runs] + [("check_report", r["id"]) for r in runs] + [("artifact", a["id"]) for a in arts]
        return {"runs": len(runs), "artifacts": len(arts), "tree": tree, "entities": entities}


class SpecBody(BaseModel):
    doc: dict[str, Any]
    approve_locked_changes: bool = False
    reason: str | None = None


class GraphBody(BaseModel):
    graph: dict[str, Any]


class ChangeBody(BaseModel):
    doc: dict[str, Any]


def make_router(svc: SpecService, current: Callable[..., Principal]) -> APIRouter:
    r = APIRouter()

    def mine(workflow_id: str, who: Principal) -> None:
        """A workflow saved in another organization is not found here (an unsaved workflow's id is the caller's own)."""
        for table in ("workflows", "project_workflows"):
            rows = svc.store.query(f"SELECT org_id FROM {table} WHERE id = ?", (workflow_id,))
            if rows and all(row["org_id"] != who.org_id for row in rows):
                raise HTTPException(404, "no such workflow")

    @r.post("/workflows/{workflow_id}/spec/draft")
    def draft(workflow_id: str, body: GraphBody, who: Principal = Depends(current)) -> dict[str, Any]:
        mine(workflow_id, who)
        try:
            doc = derive(body.graph)
        except SpecError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"draft": doc, "hash": spec_hash(doc), "lock_check": lock_check(doc, body.graph)}

    @r.get("/workflows/{workflow_id}/spec")
    def get_spec(workflow_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        mine(workflow_id, who)
        cur = svc.current(who.org_id, workflow_id)
        if cur is None:
            # Not having a spec is the normal state of a workflow, not an error: answering 404 put a red
            # "failed to load" in the browser console on every run. The panel offers to draft one.
            return {"current": None, "history": []}
        return {"current": cur, "history": svc.history(who.org_id, cur["spec_id"])}

    @r.post("/workflows/{workflow_id}/spec")
    def save(workflow_id: str, body: SpecBody, who: Principal = Depends(current)) -> dict[str, Any]:
        mine(workflow_id, who)
        # Requests through the API are a person's.
        try:
            return svc.save(who.org_id, workflow_id, body.doc, actor="user", user_id=who.user_id, approve_locked_changes=body.approve_locked_changes, reason=body.reason)
        except SpecError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/workflows/{workflow_id}/spec/diff")
    def spec_diff(workflow_id: str, a: int, b: int, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        mine(workflow_id, who)
        cur = svc.current(who.org_id, workflow_id)
        va = svc.version(who.org_id, cur["spec_id"], a) if cur else None
        vb = svc.version(who.org_id, cur["spec_id"], b) if cur else None
        if va is None or vb is None:
            raise HTTPException(404, "no such version")
        return diff(va["doc"], vb["doc"])

    @r.post("/workflows/{workflow_id}/spec/invalidation")
    def invalidation(workflow_id: str, body: ChangeBody, who: Principal = Depends(current)) -> dict[str, Any]:
        mine(workflow_id, who)
        cur = svc.current(who.org_id, workflow_id)
        try:
            validate(body.doc)
        except SpecError as exc:
            raise HTTPException(422, str(exc)) from exc
        from qstudio_middleware.spec import locked_changes

        changes = locked_changes(cur["doc"], body.doc) if cur else []
        out = svc.invalidation(who.org_id, workflow_id) if changes else {"runs": 0, "artifacts": 0, "tree": [], "entities": []}
        out.pop("entities")
        return {"locked_changes": changes, "changes": diff(cur["doc"], body.doc) if cur else [], **out}

    return r
