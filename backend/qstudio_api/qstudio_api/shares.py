"""Read-only share links, and forks.

Sharing stores a *snapshot* of the workflow (the same ``qstudio-workflow/v1``
document Save writes) plus, optionally, the run whose results go with it. The
link's token is the capability: anyone holding it can read the snapshot and
those results, nothing else. Later edits to the original do not change a
share; sharing again makes a new link. Forking copies the snapshot into the
viewer's account (their org is recorded) and returns it to be opened.
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

from .auth import Principal
from .store import SqlStore, uuid7


class ShareError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _check_doc(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict) or doc.get("format") != "qstudio-workflow/v1" or not isinstance(doc.get("graph"), dict):
        raise ShareError("A share needs a qstudio-workflow/v1 document (what File → Save to file writes).")
    return doc


class Shares:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    def create(self, who: Principal, doc: Any, run_id: str | None) -> dict[str, Any]:
        doc = _check_doc(doc)
        if run_id is not None:
            run = self.store.get(run_id)
            if run is None or run.get("org_id") != who.org_id:
                raise ShareError("That run is not in your organisation.", 404)
        token = secrets.token_urlsafe(18)
        self.store.execute(
            "INSERT INTO shares (token, org_id, owner_id, name, doc, run_id, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (token, who.org_id, who.user_id, str(doc.get("name") or "Shared workflow"), json.dumps(doc), run_id, time.time()),
        )
        return {"token": token, "name": doc.get("name")}

    def _row(self, token: str) -> dict[str, Any]:
        rows = self.store.query("SELECT * FROM shares WHERE token = ? AND revoked = 0", (token,))
        if not rows:
            raise ShareError("This share link does not exist or was revoked.", 404)
        return rows[0]

    def read(self, token: str) -> dict[str, Any]:
        """What the link shows: the snapshot, who shared it, and its run's results."""
        row = self._row(token)
        owner = self.store.query("SELECT name, email FROM users WHERE id = ?", (row["owner_id"],))
        run = None
        if row["run_id"]:
            rec = self.store.get(row["run_id"])
            if rec is not None:
                run = {k: rec.get(k) for k in ("id", "status", "ir_hash", "backends", "created", "finished", "result", "error", "versions")}
        forks = self.store.query("SELECT COUNT(*) AS n FROM forks WHERE share_token = ?", (token,))[0]["n"]
        return {
            "token": token,
            "name": row["name"],
            "doc": json.loads(row["doc"]),
            "shared_by": (owner[0]["name"] or owner[0]["email"]) if owner else None,
            "created": row["created"],
            "run": run,
            "forks": forks,
        }

    def fork(self, who: Principal, token: str) -> dict[str, Any]:
        shared = self.read(token)
        doc = dict(shared["doc"])
        doc["name"] = f"{shared['name']} (fork)"
        doc["savedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        fork_id = f"fork-{uuid7()}"
        self.store.execute(
            "INSERT INTO forks (id, share_token, org_id, user_id, created) VALUES (?, ?, ?, ?, ?)",
            (fork_id, token, who.org_id, who.user_id, time.time()),
        )
        return {"fork_id": fork_id, "doc": doc, "forked_from": token}

    def mine(self, who: Principal) -> list[dict[str, Any]]:
        return self.store.query(
            "SELECT s.token, s.name, s.run_id, s.created, (SELECT COUNT(*) FROM forks f WHERE f.share_token = s.token) AS forks FROM shares s WHERE s.org_id = ? AND s.revoked = 0 ORDER BY s.created DESC",
            (who.org_id,),
        )

    def revoke(self, who: Principal, token: str) -> None:
        row = self._row(token)
        if row["org_id"] != who.org_id or (row["owner_id"] != who.user_id and who.role_in(row["org_id"]) != "admin"):
            raise ShareError("Only the person who shared it (or an org admin) can revoke this link.", 403)
        self.store.execute("UPDATE shares SET revoked = 1 WHERE token = ?", (token,))
