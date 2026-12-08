"""Phase 2.5 M1, BT-04 / AV-3: a worker that dies mid-run never leaves its run ``running`` for good or holding a
concurrency slot.

Jobs move atomically to the worker's processing list (``LMOVE``), carry a lease renewed by the worker's
heartbeat, are acknowledged when the run ends, and a reaper requeues (bounded) or fails what an expired lease left
behind. Redis is the in-memory stand-in ``redis_fake.FakeRedis`` with a test clock; the same paths against a real
Redis are in ``tests/integration/test_platform.py`` (Docker).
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

LEASE = 30.0


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fake(clock: Clock) -> FakeRedis:
    return FakeRedis(clock=clock)


@pytest.fixture(autouse=True)
def _queue_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_QUEUE_LEASE_S", str(int(LEASE)))
    monkeypatch.setenv("QSTUDIO_QUEUE_MAX_ATTEMPTS", "3")


def redis_jobs(fake: FakeRedis, worker: str) -> RedisJobs:
    """A ``RedisJobs`` on the fake (a worker identity per instance)."""
    try:
        return RedisJobs("redis://fake", client=fake, worker_id=worker)  # type: ignore[call-arg]
    except TypeError:  # before the fix: no injectable client or worker identity
        jobs = RedisJobs.__new__(RedisJobs)
        jobs.url, jobs.redis, jobs._aredis = "redis://fake", fake, None
        return jobs


def reap(runs: RunService) -> Any:
    """The queue reaper (scheduler sweep and worker start); before the fix only ``reap_orphans`` existed."""
    fn = getattr(runs, "reap_expired_leases", None)
    return fn() if fn is not None else runs.reap_orphans()


def active(store: SqliteStore, org: str = "o") -> int:
    """What ``Batteries.check_start`` counts against the plan's ``concurrent_runs`` (batteries.py)."""
    return int(store.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ? AND status IN ('queued', 'running')", (org,))[0]["n"])


def setup(tmp_path: Path, fake: FakeRedis, graph: Any, backends: list[str] | None = None) -> tuple[SqliteStore, RunService, RunService, RunService, str]:
    store = SqliteStore(str(tmp_path / "runs.db"))
    api = RunService(store, redis_jobs(fake, "api"))
    a = RunService(store, redis_jobs(fake, "worker-a"))
    b = RunService(store, redis_jobs(fake, "worker-b"))
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = api.start(ir, RunConfig(backends=backends or ["aer_shots"]), org_id="o", use_cache=False)
    return store, api, a, b, run_id


def queued_ids(fake: FakeRedis, kind: str = "sim") -> list[str]:
    return [json.loads(x)["run_id"] for x in fake.lrange(f"qstudio:queue:{kind}", 0, -1) + fake.lrange(f"qstudio:queue:{kind}:priority", 0, -1)]


# -- BT-04 / AV-3: a worker crash ------------------------------------------------------------------


def test_bt04_a_job_taken_by_a_worker_that_died_is_requeued_once(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    store, api, a, b, run_id = setup(tmp_path, fake, graph)
    job = a.jobs.take(["sim"], timeout_s=0)
    assert job is not None and job["run_id"] == run_id
    # Worker A is killed (SIGKILL, OOM) before it starts the run: no ack, no heartbeat.
    clock.advance(LEASE + 1)
    reap(api)
    assert queued_ids(fake) == [run_id], "the job a dead worker took is back on its queue (before the fix BRPOP had dropped it)"
    again = b.jobs.take(["sim"], timeout_s=0)
    assert again is not None and again["run_id"] == run_id and again.get("attempt") == 2
    b.execute(run_id)
    b.jobs.ack(again)  # type: ignore[attr-defined]
    assert store.get(run_id)["status"] == "succeeded"
    reap(api)
    assert queued_ids(fake) == [] and b.jobs.take(["sim"], timeout_s=0) is None, "requeued exactly once"


def test_bt04_a_running_run_whose_worker_died_is_requeued_and_finishes(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    store, api, a, b, run_id = setup(tmp_path, fake, graph)
    assert a.jobs.take(["sim"], timeout_s=0) is not None
    # A starts the run (execute's first step) and is killed mid-run.
    assert store.transition(run_id, ("queued",), status="running", started=time.time())
    clock.advance(LEASE + 1)
    reap(api)
    rec = store.get(run_id)
    assert rec["status"] == "queued", f"a simulator run whose worker died is requeued, not left {rec['status']!r}"
    assert any(e.get("type") == "requeued" and "worker stopped" in e.get("message", "") for e in rec["events"])
    job = b.jobs.take(["sim"], timeout_s=0)
    assert job is not None and job["run_id"] == run_id
    b.execute(run_id)
    b.jobs.ack(job)  # type: ignore[attr-defined]
    assert store.get(run_id)["status"] == "succeeded" and active(store) == 0


def test_bt04_after_max_attempts_the_run_is_dead_lettered_failed_and_its_slot_released(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_QUEUE_MAX_ATTEMPTS", "2")
    store, api, a, b, run_id = setup(tmp_path, fake, graph)
    for worker in (a, b):  # two deliveries, each worker killed mid-run
        assert worker.jobs.take(["sim"], timeout_s=0) is not None
        store.transition(run_id, ("queued",), status="running", started=time.time())
        clock.advance(LEASE + 1)
        reap(api)
    rec = store.get(run_id)
    assert rec["status"] == "failed", f"after the last attempt the run is failed, not left {rec['status']!r}"
    assert "worker stopped" in rec["error"].lower() and "2 attempt" in rec["error"]
    assert active(store) == 0, "the run no longer holds a concurrency slot"
    assert queued_ids(fake) == []
    dead = [json.loads(x) for x in fake.lrange("qstudio:queue:dead", 0, -1)]
    assert [d["run_id"] for d in dead] == [run_id] and dead[0]["attempt"] == 2


def test_bt04_a_hardware_run_whose_worker_died_is_failed_not_resubmitted(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    store, api, a, b, run_id = setup(tmp_path, fake, graph, backends=["ibm_runtime"])
    assert a.jobs.take(["qpu"], timeout_s=0) is not None
    store.transition(run_id, ("queued",), status="running", started=time.time())
    clock.advance(LEASE + 1)
    reaped = reap(api)
    rec = store.get(run_id)
    assert rec["status"] == "failed", f"a QPU run is never resubmitted blindly; it was left {rec['status']!r}"
    assert "worker stopped" in rec["error"].lower() and "hardware" in rec["error"].lower()
    assert queued_ids(fake, "qpu") == [] and b.jobs.take(["qpu"], timeout_s=0) is None
    assert active(store) == 0
    assert run_id in reaped["failed"]


def test_bt04_a_hardware_run_that_never_started_is_requeued(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    """Nothing reached the provider (the row is still queued): delivering it again is safe."""
    store, api, a, b, run_id = setup(tmp_path, fake, graph, backends=["ibm_runtime"])
    assert a.jobs.take(["qpu"], timeout_s=0) is not None
    clock.advance(LEASE + 1)
    reap(api)
    assert store.get(run_id)["status"] == "queued" and queued_ids(fake, "qpu") == [run_id]


def test_bt04_cancel_works_on_an_orphaned_run(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    store, api, a, b, run_id = setup(tmp_path, fake, graph)
    assert a.jobs.take(["sim"], timeout_s=0) is not None
    store.transition(run_id, ("queued",), status="running", started=time.time())
    clock.advance(LEASE + 1)  # the worker died; no reaper pass yet
    assert api.cancel(run_id) == "cancelled", "before the fix cancel only set a flag no live worker reads"
    rec = store.get(run_id)
    assert rec["status"] == "cancelled" and "worker" in rec["error"].lower()
    assert active(store) == 0
    reap(api)  # the dead worker's processing entry is cleaned up, not requeued
    assert store.get(run_id)["status"] == "cancelled" and queued_ids(fake) == []


def test_bt04_no_duplicate_execution_while_the_lease_is_live(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    """A slow run whose worker keeps beating is never reaped, requeued or cancelled as an orphan."""
    store, api, a, b, run_id = setup(tmp_path, fake, graph)
    job = a.jobs.take(["sim"], timeout_s=0)
    assert job is not None
    store.transition(run_id, ("queued",), status="running", started=time.time())
    for _ in range(5):  # 5 x 20 s = 100 s, more than three leases, with a heartbeat every 20 s
        clock.advance(LEASE * 2 / 3)
        assert a.jobs.beat(run_id) is True  # type: ignore[attr-defined]
        reap(api)
    assert store.get(run_id)["status"] == "running"
    assert b.jobs.take(["sim"], timeout_s=0) is None and queued_ids(fake) == []
    assert api.cancel(run_id) == "running" and api.jobs.cancelled(run_id), "a live run is cancelled through its flag"


def test_bt04_a_worker_whose_lease_was_reaped_does_not_overwrite_the_run(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    """A worker that stalled past its lease (the run was requeued meanwhile) finds the lease lost and writes nothing."""
    store, api, a, b, run_id = setup(tmp_path, fake, graph)
    assert a.jobs.take(["sim"], timeout_s=0) is not None

    def stall(final: dict[str, Any], result: Any, status: str) -> list[dict[str, Any]]:
        # While A finishes, its lease expires and the reaper requeues the run.
        clock.advance(LEASE + 1)
        reap(api)
        assert store.get(run_id)["status"] == "queued"
        if hasattr(a.jobs, "beat") and not a.jobs.beat(run_id):
            a.lease_lost(run_id)  # type: ignore[attr-defined]  (the heartbeat thread's call)
        return []

    a.on_finished = stall
    a.execute(run_id)
    assert store.get(run_id)["status"] == "queued", "the late worker overwrote a run that was requeued"


def test_worker_heartbeat_is_its_liveness_record_and_readiness(fake: FakeRedis, clock: Clock) -> None:
    from qstudio_api.jobs import worker_ready  # type: ignore[attr-defined]

    jobs = redis_jobs(fake, "worker-a")
    jobs.beat(None)  # type: ignore[attr-defined]
    record = json.loads(fake.get("qstudio:worker:worker-a"))
    assert record["worker"] == "worker-a" and record["run_id"] is None and "worker-a" in fake.smembers("qstudio:workers")
    ok, checks = worker_ready(jobs, last_beat=clock.now, now=clock.now + 1)
    assert ok, checks
    ok, checks = worker_ready(jobs, last_beat=clock.now, now=clock.now + LEASE + 1)
    assert not ok and any(c["name"] == "heartbeat" and not c["ok"] for c in checks)


# -- no worker at all: the run says so instead of "Queued" forever ---------------------------------------------------


def queued_event(store: SqliteStore, run_id: str) -> dict[str, Any]:
    return next(e for e in store.get(run_id)["events"] if e["type"] == "queued")


def test_a_run_queued_with_no_worker_running_says_so(tmp_path: Path, fake: FakeRedis, graph: Any) -> None:
    store, api, _a, _b, run_id = setup(tmp_path, fake, graph)
    assert api.jobs.live_workers("sim") == 0
    e = queued_event(store, run_id)
    assert e["no_worker"] is True
    assert "worker is running" in e["message"]


def test_a_live_worker_counts_only_while_its_heartbeat_is_fresh(tmp_path: Path, fake: FakeRedis, clock: Clock, graph: Any) -> None:
    store = SqliteStore(str(tmp_path / "runs.db"))
    worker = redis_jobs(fake, "worker-a")
    worker.kinds = ["sim", "loop", "sweep"]
    worker.beat(None)
    api = RunService(store, redis_jobs(fake, "api"))
    assert api.jobs.live_workers("sim") == 1 and api.jobs.live_workers("qpu") == 0
    run_id = api.start(get_build_factory().build(graph("grover_builtin")), RunConfig(backends=["aer_shots"]), org_id="o", use_cache=False)
    assert "no_worker" not in queued_event(store, run_id)
    clock.advance(LEASE + 1)  # the worker stopped beating (crashed, scaled to zero)
    assert api.jobs.live_workers("sim") == 0


def test_the_no_worker_message_names_the_service_in_plain_words(tmp_path: Path, fake: FakeRedis, graph: Any) -> None:
    store, _api, _a, _b, run_id = setup(tmp_path, fake, graph)
    msg = queued_event(store, run_id)["message"]
    assert msg.startswith("No simulator worker is running") and "worker-sim" in msg and len(msg) < 140


def test_health_lists_live_workers_by_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from qstudio_api import main

    assert TestClient(main.app).get("/health").json()["workers"] is None  # the local pool: no worker services
    monkeypatch.setattr(main.runs.jobs, "live_workers", lambda kind: {"sim": 2}.get(kind, 0))
    assert TestClient(main.app).get("/health").json()["workers"] == {"sim": 2, "qpu": 0, "loop": 0, "sweep": 0}
