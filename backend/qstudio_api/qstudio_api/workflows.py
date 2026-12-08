"""Workflow documents kept on the platform: what a synced file and the canvas share.

A workflow is a ``qstudio-workflow/v1`` document (graph, layout and, from a
file, its ``verify`` specs) with a version number. Every save names the
version it was based on; a save based on an older version is refused with
the current document (409), so neither side silently overwrites the other.
The canvas does not edit ``verify`` specs, so a save without them keeps the
stored ones.
"""

from __future__ import annotations

import json
import time
from typing import Any

from .auth import Principal
from .store import SqlStore, uuid7

MAX_BYTES = 2_000_000


class WorkflowError(ValueError):
    def __init__(self, message: str, status: int = 422, current: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.current = current


def _check(doc: dict[str, Any]) -> None:
    graph = doc.get("graph")
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
        raise WorkflowError("a workflow document needs a graph with nodes (qstudio-workflow/v1)")
    if len(json.dumps(doc)) > MAX_BYTES:
        raise WorkflowError(f"a workflow document is limited to {MAX_BYTES // 1_000_000} MB")


class Workflows:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    def _row(self, who: Principal, wf_id: str) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM workflows WHERE id = ? AND org_id = ?", (wf_id, who.org_id))
        if not rows:
            raise WorkflowError("unknown workflow", 404)
        r = dict(rows[0])
        r["doc"] = json.loads(r["doc"])
        return r

    def view(self, row: dict[str, Any]) -> dict[str, Any]:
        return {k: row[k] for k in ("id", "name", "version", "source", "created", "updated", "updated_by", "doc") if k in row}

    def create(self, who: Principal, doc: dict[str, Any], source: str | None = None) -> dict[str, Any]:
        _check(doc)
        now = time.time()
        wf_id = f"wf-{uuid7()}"
        name = str(doc.get("name") or doc["graph"].get("name") or "untitled")
        self.store.execute(
            "INSERT INTO workflows (id, org_id, name, doc, version, source, created, updated, updated_by) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)",
            (wf_id, who.org_id, name, json.dumps(doc), source, now, now, who.user_id),
        )
        return self.view(self._row(who, wf_id))

    def get(self, who: Principal, wf_id: str) -> dict[str, Any]:
        return self.view(self._row(who, wf_id))

    def list(self, who: Principal) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT id, name, version, source, created, updated, updated_by FROM workflows WHERE org_id = ? ORDER BY updated DESC", (who.org_id,))
        return [dict(r) for r in rows]

    def save(self, who: Principal, wf_id: str, doc: dict[str, Any], base_version: int) -> dict[str, Any]:
        _check(doc)
        current = self._row(who, wf_id)
        if int(base_version) != int(current["version"]):
            raise WorkflowError(f"this workflow changed since version {base_version} (now {current['version']})", 409, self.view(current))
        if "verify" not in doc and current["doc"].get("verify"):
            doc = {**doc, "verify": current["doc"]["verify"]}
        name = str(doc.get("name") or doc["graph"].get("name") or current["name"])
        version = int(current["version"]) + 1
        ok = self.store.count(
            "UPDATE workflows SET doc = ?, name = ?, version = ?, updated = ?, updated_by = ? WHERE id = ? AND org_id = ? AND version = ?",
            (json.dumps(doc), name, version, time.time(), who.user_id, wf_id, who.org_id, current["version"]),
        )
        if ok == 0:  # someone else saved between the read and the write
            latest = self._row(who, wf_id)
            raise WorkflowError("this workflow changed while saving", 409, self.view(latest))
        return self.view(self._row(who, wf_id))

    def delete(self, who: Principal, wf_id: str) -> None:
        self._row(who, wf_id)
        self.store.execute("DELETE FROM workflows WHERE id = ? AND org_id = ?", (wf_id, who.org_id))

    def version(self, org_id: str, wf_id: str) -> int | None:
        rows = self.store.query("SELECT version FROM workflows WHERE id = ? AND org_id = ?", (wf_id, org_id))
        return int(rows[0]["version"]) if rows else None
