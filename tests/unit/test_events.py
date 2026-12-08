"""Pushed change events (Phase 1.6 M11, D7): each topic moves only on its own changes."""

from __future__ import annotations

import time
from pathlib import Path

from qstudio_api.batteries import Batteries
from qstudio_api.events import fingerprint
from qstudio_api.store import SqliteStore


def test_each_topic_changes_only_with_its_rows(tmp_path: Path) -> None:
    store = SqliteStore(str(tmp_path / "e.db"))
    before = fingerprint(store, "o-1")
    Batteries(store).write("o-1", -10, "drain", meta={"feature": "sweep"})
    after = fingerprint(store, "o-1")
    assert [t for t in after if after[t] != before[t]] == ["batteries"]
    now = time.time()
    store.execute(
        "INSERT INTO instances (id, org_id, user_id, name, environment, project, status, size, replicas, backend, conditions, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("i-1", "o-1", "u", "x", "development", None, "deploying", "small", 1, "menos", "{}", now, now),
    )
    later = fingerprint(store, "o-1")
    assert [t for t in later if later[t] != after[t]] == ["instances"]
    store.execute("INSERT INTO instance_usage (id, instance_id, ts, job_id, key_id, cached, queue_ms, micro) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ("u-1", "i-1", now, None, None, 0, None, 0))
    last = fingerprint(store, "o-1")
    assert [t for t in last if last[t] != later[t]] == ["usage"]
    # Another org's rows never move this org's fingerprint.
    Batteries(store).write("o-2", -10, "drain")
    assert fingerprint(store, "o-1") == last
