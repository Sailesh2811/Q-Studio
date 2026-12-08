"""Phase 2.5 M5: a worker stopped for a deploy (SIGTERM) finishes the run in hand within its drain time, or hands
it back at once, so a deploy never leaves a run waiting for a lease to expire; and a worker's ``/readyz`` checks
what the API's does (database, schema at head, object store) besides its queue and heartbeat.

Redis is the in-memory stand-in ``redis_fake.FakeRedis`` (as in test_run_queue_reliability.py).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from qstudio_api.jobs import RedisJobs
from qstudio_api.runs import RunService
from qstudio_api.store import SqliteStore
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig

from redis_fake import FakeRedis


@pytest.fixture(autouse=True)
def _queue_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_QUEUE_LEASE_S", "30")
    monkeypatch.setenv("QSTUDIO_QUEUE_MAX_ATTEMPTS", "3")


def setup(tmp_path: Path, graph: Any, backends: list[str] | None = None) -> tuple[FakeRedis, SqliteStore, RunService, RunService, str]:
    fake = FakeRedis()
    store = SqliteStore(str(tmp_path / "runs.db"))
    api = RunService(store, RedisJobs("redis://fake", client=fake, worker_id="api"))
    worker = RunService(store, RedisJobs("redis://fake", client=fake, worker_id="worker-a"))
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = api.start(ir, RunConfig(backends=backends or ["aer_shots"]), org_id="o", use_cache=False)
    return fake, store, api, worker, run_id


class Timers:
    """Captures the drain timer instead of sleeping: ``fire()`` is the drain time running out."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, Any]] = []

    def __call__(self, seconds: float, fn: Any) -> None:
        self.calls.append((seconds, fn))

    def fire(self) -> Any:
        seconds, fn = self.calls[-1]
        return fn()


def queued(fake: FakeRedis, kind: str) -> list[str]:
    return [json.loads(x)["run_id"] for x in fake.lrange(f"qstudio:queue:{kind}", 0, -1)]


def test_a_simulator_run_still_running_at_the_drain_deadline_is_handed_back_at_once(tmp_path: Path, graph: Any) -> None:
    from qstudio_api.worker import Drain

    fake, store, api, worker, run_id = setup(tmp_path, graph)
    job = worker.jobs.take(["sim"], timeout_s=0)
    assert job is not None
    assert store.transition(run_id, ("queued",), status="running", started=time.time())
    timers = Timers()
    drain = Drain(worker, 25, timer=timers)
    drain.holding(job)
    drain.begin()
    assert drain.stopping.is_set() and timers.calls[0][0] == 25
    assert timers.fire() == "requeued"
    rec = store.get(run_id)
    assert rec["status"] == "queued" and any(e.get("type") == "requeued" for e in rec["events"])
    # Handed back now, not after the lease expires: nothing left on the worker, another worker can take it.
    assert fake.lrange("qstudio:processing:worker-a", 0, -1) == [] and fake.get(f"qstudio:lease:{run_id}") is None
    assert queued(fake, "sim") == [run_id]
    assert run_id in worker._lease_lost, "the run in hand stops at its next event and writes nothing"


def test_a_hardware_run_is_failed_on_hand_back_never_resubmitted(tmp_path: Path, graph: Any) -> None:
    from qstudio_api.worker import Drain

    fake, store, api, worker, run_id = setup(tmp_path, graph, backends=["ibm_runtime"])
    job = worker.jobs.take(["qpu"], timeout_s=0)
    assert job is not None
    store.transition(run_id, ("queued",), status="running", started=time.time())
    timers = Timers()
    drain = Drain(worker, 50, timer=timers)
    drain.holding(job)
    drain.begin()
    assert timers.fire() == "failed"
    rec = store.get(run_id)
    assert rec["status"] == "failed" and "shut down" in rec["error"].lower() and "hardware" in rec["error"].lower()
    assert queued(fake, "qpu") == []


def test_a_run_that_finished_within_the_drain_time_is_left_alone(tmp_path: Path, graph: Any) -> None:
    from qstudio_api.worker import Drain

    fake, store, api, worker, run_id = setup(tmp_path, graph)
    job = worker.jobs.take(["sim"], timeout_s=0)
    timers = Timers()
    drain = Drain(worker, 25, timer=timers)
    drain.holding(job)
    drain.begin()
    worker.execute(run_id)
    worker.jobs.ack(job)  # type: ignore[attr-defined]
    drain.holding(None)
    assert timers.fire() is None
    assert store.get(run_id)["status"] == "succeeded" and queued(fake, "sim") == []


def test_hand_back_after_the_ack_does_nothing(tmp_path: Path, graph: Any) -> None:
    fake, store, api, worker, run_id = setup(tmp_path, graph)
    job = worker.jobs.take(["sim"], timeout_s=0)
    worker.execute(run_id)
    worker.jobs.ack(job)  # type: ignore[attr-defined]
    assert worker.hand_back(job) == "dropped"
    assert store.get(run_id)["status"] == "succeeded"


def test_a_second_signal_does_not_restart_the_drain_timer(tmp_path: Path, graph: Any) -> None:
    from qstudio_api.worker import Drain

    timers = Timers()
    drain = Drain(object(), 10, timer=timers)
    drain.begin()
    drain.begin()
    assert len(timers.calls) == 1


def test_drain_seconds_fit_inside_the_platform_window() -> None:
    from qstudio_api.worker import drain_seconds

    assert drain_seconds({}) == 20.0
    assert drain_seconds({"RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "120"}) == 110.0
    assert drain_seconds({"RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "8"}) == 5.0
    assert drain_seconds({"QSTUDIO_WORKER_DRAIN_S": "42", "RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "120"}) == 42.0


def test_worker_readyz_checks_the_database_schema_and_objects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api import lifecycle
    from qstudio_api.worker import readiness

    # The process-wide flag another test's TestClient shutdown may have set; a worker never sets it.
    monkeypatch.setattr(lifecycle.draining, "is_set", lambda: False)

    fake = FakeRedis()
    jobs = RedisJobs("redis://fake", client=fake, worker_id="w")
    from qstudio_api import migrate

    store = SqliteStore(str(tmp_path / "runs.db"))
    migrate.migrate_all(store)
    ok, checks = readiness(jobs, time.time(), store, None, draining=False)
    assert ok, checks
    assert {c["name"] for c in checks} >= {"queue", "heartbeat", "database", "schema"}

    class Down:
        def query(self, *a: Any, **k: Any) -> Any:
            raise ConnectionError("database is down")

    ok, checks = readiness(jobs, time.time(), Down(), None, draining=False)
    assert not ok and any(c["name"] == "database" and not c["ok"] for c in checks)
    ok, checks = readiness(jobs, time.time(), store, None, draining=True)
    assert not ok and any(c["name"] == "draining" for c in checks)
