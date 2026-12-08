"""The subroutine library: your own blocks, saved, versioned and reusable.

An item is a circuit block or a composite, with a name, a semantic version,
tags, a description and a visibility:

* ``private`` — only its owner,
* ``org`` — everyone in the owner's org,
* ``public`` — every signed-in user (the future public registry is this flag
  plus a browse page, not a different data model).

Versions are immutable: changing a block means saving a new version. Every
item is validated by the Build Factory before it is stored, and records its
node type and whether it is unitary (only unitary items can be invoked with
modifiers).
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from qstudio_build.dag import build_dag
from qstudio_build.expand import expand
from qstudio_build.factory import normalise_graph
from qstudio_build.types import Diagnostic
from qstudio_nodes import default_registry
from qstudio_nodes.base import NodeType

from .auth import Principal
from .store import SqlStore, uuid7

SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
VISIBILITY = ("private", "org", "public")
STRICTNESS = [NodeType.CLASSICAL, NodeType.MEASUREMENT, NodeType.SUBROUTINE, NodeType.CIRCUIT_BLOCK, NodeType.ALGORITHM]
#: Errors expected when a block is checked on its own (nothing is wired to it).
_ALONE = {"missing_input"}


class LibraryError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def classify(node: dict[str, Any]) -> tuple[str, bool]:
    """(node type, is unitary) of a block or composite, after validating it."""
    if node.get("type") not in ("circuit_block", "composite"):
        raise LibraryError("Only circuit blocks and composites can be saved to the library.")
    diags: list[Diagnostic] = []
    flat = expand(normalise_graph({"nodes": [{"id": "item", "type": node["type"], "params": node.get("params") or {}}], "edges": []}, keep_edge_ids=True), diags)
    dag = build_dag(flat, default_registry(), diags)
    problems = [d.message for d in diags if d.code not in _ALONE]
    if problems:
        raise LibraryError("This block does not build: " + "; ".join(problems))
    if node["type"] == "circuit_block":
        n = dag.nodes["item"]
        return n.node_type.value, n.unitary
    # A composite: as strict as its strictest part; unitary when every gate it
    # exports comes from a unitary node.
    strictest = NodeType.SUBROUTINE
    for n in dag.nodes.values():
        if STRICTNESS.index(n.node_type) > STRICTNESS.index(strictest):
            strictest = n.node_type
    gates = [ex for ex in flat.exports if ex.direction == "out" and ex.kind in ("Unitary", "Oracle")]
    unitary = bool(gates) and all(dag.nodes[ex.endpoint[0]].unitary for ex in gates if ex.endpoint[0] in dag.nodes)
    return strictest.value, unitary


def _decode(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["tags"] = json.loads(out.get("tags") or "[]")
    out["node"] = json.loads(out["node"])
    out["is_unitary"] = bool(out.get("is_unitary"))
    return out


class Library:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    def create(self, who: Principal, body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name") or "").strip()
        if not name or len(name) > 80:
            raise LibraryError("A library item needs a name (up to 80 characters).")
        version = str(body.get("version") or "1.0.0")
        if not SEMVER.match(version):
            raise LibraryError(f"Version {version!r} is not semantic (MAJOR.MINOR.PATCH, e.g. 1.0.0).")
        visibility = str(body.get("visibility") or "private")
        if visibility not in VISIBILITY:
            raise LibraryError("Visibility must be private, org or public.")
        tags = [str(t).strip() for t in body.get("tags") or [] if str(t).strip()]
        node = body.get("node") or {}
        node_type, unitary = classify(node)
        clash = self.store.query("SELECT 1 FROM library WHERE org_id = ? AND name = ? AND version = ?", (who.org_id, name, version))
        if clash:
            raise LibraryError(f"{name} {version} already exists; versions are immutable, save a new version.", 409)
        item_id = f"lib-{uuid7()}"
        self.store.execute(
            "INSERT INTO library (id, org_id, owner_id, name, version, description, tags, visibility, node, node_type, is_unitary, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item_id, who.org_id, who.user_id, name, version, str(body.get("description") or ""), json.dumps(tags), visibility, json.dumps({"type": node["type"], "params": node.get("params") or {}}), node_type, int(unitary), time.time()),
        )
        return self.get(who, item_id)

    def _visible_sql(self, who: Principal) -> tuple[str, tuple[Any, ...]]:
        orgs = [o["id"] for o in who.orgs]
        marks = ", ".join("?" * len(orgs))
        return (
            f"(visibility = 'public' OR (visibility = 'org' AND org_id IN ({marks})) OR (visibility = 'private' AND owner_id = ?))",
            (*orgs, who.user_id),
        )

    def list(self, who: Principal, q: str | None = None, scope: str = "all") -> list[dict[str, Any]]:
        cond, args = self._visible_sql(who)
        sql = f"SELECT * FROM library WHERE {cond}"
        if scope == "mine":
            sql += " AND owner_id = ?"
            args = (*args, who.user_id)
        elif scope == "public":
            sql += " AND visibility = 'public'"
        if q:
            sql += " AND (name LIKE ? OR description LIKE ? OR tags LIKE ?)"
            like = f"%{q}%"
            args = (*args, like, like, like)
        rows = self.store.query(sql + " ORDER BY name, created DESC", args)
        return [_decode(r) for r in rows]

    def get(self, who: Principal, item_id: str) -> dict[str, Any]:
        cond, args = self._visible_sql(who)
        rows = self.store.query(f"SELECT * FROM library WHERE id = ? AND {cond}", (item_id, *args))
        if not rows:
            raise LibraryError("No such library item (or it is not shared with you).", 404)
        return _decode(rows[0])

    def update(self, who: Principal, item_id: str, body: dict[str, Any]) -> dict[str, Any]:
        item = self.get(who, item_id)
        if item["owner_id"] != who.user_id and who.role_in(item["org_id"]) != "admin":
            raise LibraryError("Only the owner or an org admin can change this item.", 403)
        fields: dict[str, Any] = {}
        if "visibility" in body:
            if body["visibility"] not in VISIBILITY:
                raise LibraryError("Visibility must be private, org or public.")
            fields["visibility"] = body["visibility"]
        if "description" in body:
            fields["description"] = str(body["description"] or "")
        if "tags" in body:
            fields["tags"] = json.dumps([str(t) for t in body["tags"] or []])
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.store.execute(f"UPDATE library SET {sets} WHERE id = ?", (*fields.values(), item_id))
        return self.get(who, item_id)

    def delete(self, who: Principal, item_id: str) -> None:
        item = self.get(who, item_id)
        if item["owner_id"] != who.user_id and who.role_in(item["org_id"]) != "admin":
            raise LibraryError("Only the owner or an org admin can delete this item.", 403)
        self.store.execute("DELETE FROM library WHERE id = ?", (item_id,))
