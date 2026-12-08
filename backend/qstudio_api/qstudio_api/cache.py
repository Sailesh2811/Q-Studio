"""Content-addressed result cache: identical work is never recomputed.

The key hashes everything that decides a run's outcome: the IR (content
hash), the resolved condition set of every backend used (shots, noise,
optimisation level, seed), stage pins, the SDK and package versions, and the
Build Factory. A run is cached only when it is deterministic — every backend
is a simulator and every condition set has a seed. Hardware runs never are.

Entries are per organisation, so a cache hit never reveals another org's
work. A hit creates a new run that points at the original
(``cached_from``) and says so in its log and in the UI.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from qstudio_build import IRDocument
from qstudio_exec import RunConfig, environment_versions, get_backend

from .store import SqlStore


def cache_key(ir: IRDocument, config: RunConfig) -> str | None:
    """The key, or None when the run must not be cached (not deterministic)."""
    names = list(dict.fromkeys([*config.backends, *config.stage_backends.values()]))
    resolved: dict[str, Any] = {}
    for name in names:
        backend = get_backend(name)
        if backend.kind != "simulator":
            return None
        cond = backend.requirements()
        for k, v in config.conditions.get(name, {}).items():
            if hasattr(cond, k):
                setattr(cond, k, v)
        if cond.seed is None:
            return None
        resolved[name] = cond.to_json()
    material = {
        "ir": ir.content_hash,
        "backends": config.backends,
        "stage_backends": dict(sorted(config.stage_backends.items())),
        "conditions": resolved,
        "versions": environment_versions(),
    }
    if config.sweep:
        material["sweep"] = config.sweep
    if config.stop_after:
        material["stop_after"] = config.stop_after
    text = json.dumps(material, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class ResultCache:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    def lookup(self, org_id: str, key: str) -> dict[str, Any] | None:
        """The succeeded run cached under ``key`` in this org, if it still exists."""
        rows = self.store.query("SELECT run_id FROM result_cache WHERE org_id = ? AND key = ?", (org_id, key))
        if not rows:
            return None
        run = self.store.get(rows[0]["run_id"])
        if run is None or run.get("status") != "succeeded" or run.get("org_id") != org_id:
            self.store.execute("DELETE FROM result_cache WHERE org_id = ? AND key = ?", (org_id, key))
            return None
        return run

    def remember(self, org_id: str, key: str, run_id: str) -> None:
        self.store.execute(
            "INSERT INTO result_cache (key, org_id, run_id, created) VALUES (?, ?, ?, ?) ON CONFLICT (org_id, key) DO NOTHING",
            (key, org_id, run_id, time.time()),
        )


class SqlStageCache:
    """Finished stages of one org by content (``qstudio_exec.runner.stage_cache_key``).

    Running one notebook cell, then the next, reuses the stages they share:
    the key covers the stage's nodes, the values flowing in, conditions, seed
    and versions, so it only matches work that would come out the same.
    """

    def __init__(self, store: SqlStore, org_id: str) -> None:
        self.store, self.org_id = store, org_id

    def get(self, key: str) -> dict[str, Any] | None:
        rows = self.store.query("SELECT value FROM stage_cache WHERE org_id = ? AND key = ?", (self.org_id, key))
        return json.loads(rows[0]["value"]) if rows else None

    def put(self, key: str, entry: dict[str, Any]) -> None:
        self.store.execute(
            "INSERT INTO stage_cache (org_id, key, value, created) VALUES (?, ?, ?, ?) ON CONFLICT (org_id, key) DO NOTHING",
            (self.org_id, key, json.dumps(entry, separators=(",", ":")), time.time()),
        )
