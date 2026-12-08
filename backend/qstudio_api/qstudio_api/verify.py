"""The Verify button: check a block's circuit against what it should do, and remember the result.

``verify_node`` builds one node on its own (its circuit, as the canvas would
run it), checks it against a declared spec (``qstudio_verify``) and stores
the result under the node's version hash, so badges survive reloads and a
later edit (a new hash) shows "not verified" again. Promoting a circuit block
to a Subroutine (library save) requires a passing result for its hash.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from qstudio_nodes import default_registry
from qstudio_verify import check_equivalent, spec_hash

from .auth import Principal
from .store import SqlStore, uuid7


class VerifyError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def node_hash(node: dict[str, Any], library: dict[str, Any] | None = None) -> str:
    """Identity of a block's version: its type, its manifest version, its parameters, and the
    composite definitions it refers to (editing any of them is a new version)."""
    registry = default_registry()
    version = registry.get(str(node["type"])).manifest.version if str(node["type"]) in registry else None
    # A promotion's name and notes are labels, not behaviour: promoting keeps the hash.
    params = {k: v for k, v in (node.get("params") or {}).items() if k != "promoted"}
    body = {"type": node["type"], "version": version, "params": params, "library": library if params.get("ref") else None}
    return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def node_circuit(node: dict[str, Any], library: dict[str, Any] | None = None) -> Any:
    """The block's circuit when it runs on its own (shared with the Python library's ``verify``)."""
    from qstudio.blocks import block_circuit

    try:
        return block_circuit(node, library)
    except ValueError as exc:
        raise VerifyError(str(exc)) from exc


class Verifications:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    def verify(self, who: Principal, graph: dict[str, Any], node_id: str, spec: dict[str, Any]) -> dict[str, Any]:
        node = next((n for n in graph.get("nodes", []) if str(n.get("id")) == node_id), None)
        if node is None:
            raise VerifyError(f"no block {node_id!r} in this graph", 404)
        circuit = node_circuit(node, graph.get("library"))
        try:
            result = check_equivalent(circuit, spec)
        except ValueError as exc:
            raise VerifyError(str(exc)) from exc
        h = node_hash(node, graph.get("library"))
        row = {
            "id": f"ver-{uuid7()}",
            "node_hash": h,
            "spec_hash": spec_hash(spec),
            "passed": result.get("passed"),
            "created": time.time(),
        }
        self.store.execute(
            "INSERT INTO verifications (id, org_id, user_id, node_hash, node_type, spec_hash, spec, passed, result, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row["id"], who.org_id, who.user_id, h, node["type"], row["spec_hash"], json.dumps(spec), None if result.get("passed") is None else int(bool(result["passed"])), json.dumps(result), row["created"]),
        )
        return {**row, "node": node_id, "result": result, "spec": spec}

    def latest(self, org_id: str, hashes: list[str]) -> dict[str, dict[str, Any]]:
        """The newest verification of each node hash in this org."""
        if not hashes:
            return {}
        marks = ", ".join("?" * len(hashes))
        rows = self.store.query(f"SELECT node_hash, spec, passed, result, created FROM verifications WHERE org_id = ? AND node_hash IN ({marks}) ORDER BY created", (org_id, *hashes))
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out[r["node_hash"]] = {
                "status": "verified" if r["passed"] == 1 else "failed" if r["passed"] == 0 else "unchecked",
                "spec": json.loads(r["spec"]),
                "result": json.loads(r["result"]),
                "created": r["created"],
            }
        return out

    def status(self, who: Principal, graph: dict[str, Any]) -> dict[str, Any]:
        """Badge per node: verified, failed or none (nothing recorded for this version)."""
        hashes = {}
        registry = default_registry()
        for n in graph.get("nodes", []):
            # Badges belong on blocks that can be verified against a spec.
            t = str(n.get("type"))
            if t not in ("circuit_block", "composite") and not (t in registry and registry.get(t).manifest.node_type.value == "subroutine"):
                continue
            try:
                hashes[str(n["id"])] = node_hash(n, graph.get("library"))
            except Exception:
                continue
        found = self.latest(who.org_id, list(hashes.values()))
        return {nid: {"node_hash": h, **(found.get(h) or {"status": "none"})} for nid, h in hashes.items()}

    def passed(self, org_id: str, node: dict[str, Any]) -> bool:
        latest = self.latest(org_id, [node_hash(node)])
        return any(v["status"] == "verified" for v in latest.values())
