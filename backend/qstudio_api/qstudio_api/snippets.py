"""Snippets: ready-made graph fragments the Code view inserts as real nodes.

Shipped snippets are files in ``templates/snippets`` (versioned with the
release, read-only); users save their own (per org). A snippet is nodes,
the edges between them, and where it attaches: the input port that takes
the selected cell's output, and the output the next cell can use. Inserting
one never writes code: it adds the nodes and edges to the graph.

  GET    /v1/snippets            shipped + this org's
  POST   /v1/snippets            {title, description?, tags?, nodes, edges, attach?}
  DELETE /v1/snippets/{snippet_id}   (your org's only)
"""

from __future__ import annotations

import json
import qstudio_config
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from qstudio_nodes import UnknownNodeType, default_registry

from .auth import Principal
from .store import SqlStore, uuid7

FORMAT = "qstudio-snippet/v1"
MAX_NODES = 40


class SnippetError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def snippets_dir() -> Path | None:
    for candidate in (qstudio_config.environ.get("QSTUDIO_SNIPPETS_DIR"), "templates/snippets", Path(__file__).resolve().parents[3] / "templates" / "snippets"):
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    return None


def check(body: dict[str, Any]) -> dict[str, Any]:
    """A snippet's fragment, checked: known node types, unique ids, edges between its own nodes."""
    nodes, edges = body.get("nodes"), body.get("edges") or []
    if not isinstance(nodes, list) or not nodes:
        raise SnippetError("a snippet needs at least one node")
    if len(nodes) > MAX_NODES:
        raise SnippetError(f"a snippet holds at most {MAX_NODES} nodes")
    registry = default_registry()
    ids: set[str] = set()
    for n in nodes:
        if not isinstance(n, dict) or not isinstance(n.get("id"), str) or not isinstance(n.get("type"), str):
            raise SnippetError("each node needs a string id and type")
        if n["id"] in ids:
            raise SnippetError(f"duplicate node id {n['id']!r}")
        try:
            registry.get(n["type"])
        except UnknownNodeType as exc:
            raise SnippetError(f"unknown node type {n['type']!r}") from exc
        ids.add(n["id"])
    if not isinstance(edges, list):
        raise SnippetError("edges must be a list")
    for e in edges:
        if not isinstance(e, dict) or e.get("source") not in ids or e.get("target") not in ids:
            raise SnippetError("an edge must connect two of the snippet's own nodes")
    attach = body.get("attach") or {}
    for side in ("input", "output"):
        a = attach.get(side)
        if a is not None and (not isinstance(a, dict) or a.get("node") not in ids or not isinstance(a.get("port"), str)):
            raise SnippetError(f"attach.{side} must name one of the snippet's nodes and a port")
    return {
        "nodes": [{"id": n["id"], "type": n["type"], "params": dict(n.get("params") or {})} for n in nodes],
        "edges": [{k: e[k] for k in ("source", "sourcePort", "target", "targetPort") if k in e} for e in edges],
        "attach": attach,
    }


class Snippets:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    def shipped(self) -> list[dict[str, Any]]:
        root = snippets_dir()
        if root is None:
            return []
        out = []
        for path in sorted(root.glob("*.json")):
            doc = json.loads(path.read_text())
            if doc.get("format") != FORMAT:
                continue
            out.append({"id": doc["id"], "title": doc["title"], "description": doc.get("description", ""), "tags": doc.get("tags", []), "version": doc.get("version", ""), "shipped": True, **check(doc)})
        return out

    def list(self, who: Principal) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT * FROM snippets WHERE org_id = ? ORDER BY updated DESC", (who.org_id,))
        own = [{"id": r["id"], "title": r["title"], "description": r["description"] or "", "tags": json.loads(r["tags"]), "version": "", "shipped": False, "created_by": r["user_id"], **json.loads(r["fragment"])} for r in rows]
        return own + self.shipped()

    def create(self, who: Principal, body: dict[str, Any]) -> dict[str, Any]:
        title = body.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 120:
            raise SnippetError("a snippet needs a title (at most 120 characters)")
        fragment = check(body)
        tags = [str(t)[:40] for t in body.get("tags") or [] if str(t).strip()][:12]
        now = time.time()
        sid = f"snip-{uuid7()}"
        self.store.execute(
            "INSERT INTO snippets (id, org_id, user_id, title, description, tags, fragment, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, who.org_id, who.user_id, title.strip(), str(body.get("description") or "")[:500], json.dumps(tags), json.dumps(fragment), now, now),
        )
        return next(s for s in self.list(who) if s["id"] == sid)

    def delete(self, who: Principal, snippet_id: str) -> None:
        if self.store.count("DELETE FROM snippets WHERE id = ? AND org_id = ?", (snippet_id, who.org_id)) == 0:
            raise SnippetError("unknown snippet (shipped snippets can't be deleted)", 404)


def make_router(snippets: Snippets, current: Any) -> APIRouter:
    r = APIRouter()

    def call(fn: Any, *args: Any) -> Any:
        try:
            return fn(*args)
        except SnippetError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @r.get("/v1/snippets")
    def list_snippets(who: Principal = Depends(current)) -> Any:
        return call(snippets.list, who)

    @r.post("/v1/snippets", status_code=201)
    def create_snippet(body: dict[str, Any] = Body(default_factory=dict), who: Principal = Depends(current)) -> Any:
        return call(snippets.create, who, body)

    @r.delete("/v1/snippets/{snippet_id}")
    def delete_snippet(snippet_id: str, who: Principal = Depends(current)) -> Any:
        call(snippets.delete, who, snippet_id)
        return {"deleted": snippet_id}

    return r
