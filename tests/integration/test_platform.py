"""Phase 1.5 M5 against the real services: Postgres, Redis and S3 (RustFS).

Run with the compose infrastructure up and:

  QSTUDIO_IT_DATABASE_URL=postgresql://qstudio:...@127.0.0.1:5432/qstudio
  QSTUDIO_IT_REDIS_URL=redis://:...@127.0.0.1:6379/1   # not the workers' database
  QSTUDIO_IT_S3_ENDPOINT=http://127.0.0.1:9000 QSTUDIO_IT_S3_ACCESS_KEY=... QSTUDIO_IT_S3_SECRET_KEY=...
  uv run pytest -m integration

Each test uses its own database and bucket. Use a Redis database the compose
workers do not serve (they would take the test's jobs).
"""

from __future__ import annotations

import base64
import os
import secrets
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from qstudio_api.cache import ResultCache
from qstudio_api.jobs import RedisJobs
from qstudio_api.objects import S3ObjectStore
from qstudio_api.runs import RunService
from qstudio_api.store import SCHEMA_VERSION, PostgresStore
from qstudio_api.vault import Vault
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig

pytestmark = pytest.mark.integration

DB = os.environ.get("QSTUDIO_IT_DATABASE_URL")
REDIS = os.environ.get("QSTUDIO_IT_REDIS_URL")
S3 = os.environ.get("QSTUDIO_IT_S3_ENDPOINT")
needs = pytest.mark.skipif(not (DB and REDIS and S3), reason="set QSTUDIO_IT_DATABASE_URL, QSTUDIO_IT_REDIS_URL and QSTUDIO_IT_S3_ENDPOINT")


@pytest.fixture
def pg() -> Iterator[PostgresStore]:
    import psycopg

    name = f"qstudio_it_{uuid.uuid4().hex[:10]}"
    admin = psycopg.connect(DB, autocommit=True)
    admin.execute(f"CREATE DATABASE {name}")
    url = DB.rsplit("/", 1)[0] + f"/{name}"
    try:
        yield PostgresStore(url)
    finally:
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        admin.close()


@pytest.fixture
def s3() -> S3ObjectStore:
    return S3ObjectStore(S3, f"qstudio-it-{uuid.uuid4().hex[:10]}", os.environ.get("QSTUDIO_IT_S3_ACCESS_KEY"), os.environ.get("QSTUDIO_IT_S3_SECRET_KEY"))


@needs
def test_postgres_store(pg: PostgresStore) -> None:
    assert pg._version() == SCHEMA_VERSION
    pg.create({"id": "r1", "created": 1.0, "status": "queued", "ir_hash": "h", "org_id": "o", "graph": {"nodes": [1]}, "backends": ["aer_shots"]})
    assert pg.transition("r1", ("queued",), status="running", started=2.0)
    assert not pg.transition("r1", ("queued",), status="running")  # claimed once only
    pg.update("r1", status="succeeded", result={"x": 1.5})
    rec = pg.get("r1")
    assert rec["result"] == {"x": 1.5} and rec["graph"] == {"nodes": [1]} and rec["started"] == 2.0
    assert [r["id"] for r in pg.list(org_id="o")] == ["r1"]
    pg.set_meta("k", "100%")  # a literal % survives the placeholder translation
    assert pg.meta("k") == "100%"
    cache = ResultCache(pg)
    cache.remember("o", "key", "r1")
    cache.remember("o", "key", "r1")  # idempotent
    assert cache.lookup("o", "key")["id"] == "r1" and cache.lookup("p", "key") is None


@needs
def test_postgres_vault(pg: PostgresStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_SECRET_KEY", base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
    v = Vault(pg)
    v.put("o", "TOKEN", "one")
    v.put("o", "TOKEN", "two")  # upsert
    assert v.values("o") == {"TOKEN": "two"} and v.values("p") == {}
    assert [r["name"] for r in v.names("o")] == ["TOKEN"]
    assert "two" not in pg.query("SELECT ciphertext FROM secrets")[0]["ciphertext"]


@needs
def test_redis_queue_and_stream() -> None:
    jobs = RedisJobs(REDIS)
    run_id = f"it-{uuid.uuid4().hex}"
    jobs.submit(run_id, "sim")
    assert jobs.take(["qpu"], timeout_s=1) is None
    job = jobs.take(["sim", "qpu"], timeout_s=1)
    assert job["run_id"] == run_id
    # Reliable delivery (BT-04): the job sits on this worker's processing list under its lease until acked.
    assert jobs.redis.lrange(jobs.processing_key(), 0, -1) == [job["_raw"]] and jobs.lease_owner(run_id) == jobs.worker_id
    jobs.ack(job)
    assert jobs.redis.llen(jobs.processing_key()) == 0 and jobs.lease_owner(run_id) is None
    got, cursor = jobs.events(run_id, "", 0)
    assert got == []
    # A blocking read wakes as soon as an event is added from elsewhere.
    threading.Timer(0.3, lambda: jobs.add_event(run_id, {"type": "a"})).start()
    t0 = time.perf_counter()
    got, cursor = jobs.events(run_id, cursor, 5000)
    assert [e["type"] for e in got] == ["a"] and time.perf_counter() - t0 < 3
    jobs.add_event(run_id, {"type": "b"})
    assert [e["type"] for e in jobs.events(run_id, cursor, 0)[0]] == ["b"]
    assert not jobs.cancelled(run_id)
    jobs.cancel(run_id)
    assert jobs.cancelled(run_id)
    jobs.finish(run_id)
    assert not jobs.cancelled(run_id) and jobs.redis.ttl(f"qstudio:events:{run_id}") > 0


@needs
def test_s3_objects(s3: S3ObjectStore) -> None:
    s3.put("results/o/r.json", b'{"a":1}')
    assert s3.get("results/o/r.json") == b'{"a":1}'
    s3.delete("results/o/r.json")
    with pytest.raises(Exception):
        s3.get("results/o/r.json")
    with pytest.raises(ValueError):
        s3.put("../escape", b"x")


@needs
def test_run_through_redis_worker_with_offload_and_cache(pg: PostgresStore, s3: S3ObjectStore, graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """API side queues; a worker (here: this thread) takes, executes, offloads to S3; the second run is a cache hit."""
    monkeypatch.setenv("QSTUDIO_RESULT_INLINE_MAX", "500")
    api = RunService(pg, RedisJobs(REDIS), s3)
    worker = RunService(pg, RedisJobs(REDIS), s3)
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = api.start(ir, RunConfig(backends=["aer_shots"]), org_id="o")
    job = worker.jobs.take(["sim"], timeout_s=5)
    assert job is not None and job["run_id"] == run_id
    worker.execute(run_id)
    worker.jobs.ack(job)
    rec = api.wait(run_id, 60)
    assert rec["status"] == "succeeded"
    row = pg.get(run_id)
    assert row["result_ref"] == f"results/o/{run_id}.json" and row["result"]["offloaded"]
    assert rec["result"]["stages"][0]["artifact"]["qasm3"].startswith("OPENQASM 3")
    assert s3.get(row["result_ref"]).startswith(b"{")
    hit = api.start(ir, RunConfig(backends=["aer_shots"]), org_id="o")
    hit_rec = api.get(hit)
    assert hit_rec["cached_from"] == run_id and hit_rec["result"] == rec["result"]
    events, _ = api.jobs.events(run_id, "", 0)
    assert [e["type"] for e in events][:3] == ["queued", "running", "run_start"] and events[-1] == {"type": "status", "status": "succeeded"}


@needs
def test_redis_reliable_queue_requeues_a_dead_workers_run(pg: PostgresStore, s3: S3ObjectStore, graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """BT-04 against a real Redis: worker A takes a run and dies mid-run (no heartbeat, no ack); once its lease
    expires the reaper requeues the run, worker B finishes it, and nothing is delivered a third time.
    The unit tests run the same paths on an in-memory stand-in (tests/unit/test_run_queue_reliability.py)."""
    monkeypatch.setenv("QSTUDIO_QUEUE_LEASE_S", "3")
    api = RunService(pg, RedisJobs(REDIS), s3)
    a = RunService(pg, RedisJobs(REDIS), s3)
    b = RunService(pg, RedisJobs(REDIS), s3)
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = api.start(ir, RunConfig(backends=["aer_shots"]), org_id="o", use_cache=False)
    assert a.jobs.take(["sim"], timeout_s=5)["run_id"] == run_id
    assert pg.transition(run_id, ("queued",), status="running", started=time.time())
    assert api.reap_expired_leases()["requeued"] == []  # the lease is live: nothing is touched
    time.sleep(3.5)
    assert api.reap_expired_leases()["requeued"] == [run_id]
    job = b.jobs.take(["sim"], timeout_s=5)
    assert job["run_id"] == run_id and job["attempt"] == 2
    b.execute(run_id)
    b.jobs.ack(job)
    assert pg.get(run_id)["status"] == "succeeded"
    assert b.jobs.take(["sim"], timeout_s=1) is None


@needs
def test_redis_cancel_of_an_orphaned_run(pg: PostgresStore, s3: S3ObjectStore, graph: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_QUEUE_LEASE_S", "3")
    api = RunService(pg, RedisJobs(REDIS), s3)
    a = RunService(pg, RedisJobs(REDIS), s3)
    ir = get_build_factory().build(graph("grover_builtin"))
    run_id = api.start(ir, RunConfig(backends=["aer_shots"]), org_id="o", use_cache=False)
    assert a.jobs.take(["sim"], timeout_s=5)["run_id"] == run_id
    pg.transition(run_id, ("queued",), status="running", started=time.time())
    assert api.cancel(run_id) == "running"  # live lease: the flag is set for the worker
    time.sleep(3.5)
    assert api.cancel(run_id) == "cancelled"
    api.reap_expired_leases()
    assert pg.get(run_id)["status"] == "cancelled"


@needs
def test_postgres_battery_ledger(pg: PostgresStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api import batteries as bat

    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    bat.config.cache_clear()
    b = bat.Batteries(pg)
    pg.execute("INSERT INTO orgs (id, name, personal, created) VALUES (?, ?, ?, ?)", ("o", "O", 1, time.time()))
    b.ensure_recharged("o")
    b.ensure_recharged("o")
    assert b.level("o") == 10_000_000
    b.write("o", -2_500_000, "drain", run_id="r1", backend="aer_shots", stage="s0", meta={"engine": "quantum"})
    assert b.level("o") == 7_500_000 and b.drained(["r1"]) == {"r1": 2_500_000}
    start, end = b.period("o")
    # Two processes opening the next period at once: one wins, nothing doubles.
    threads = [threading.Thread(target=b.ensure_recharged, args=("o", end + 5)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [r["reason"] for r in b.ledger("o")].count("recharge") == 2
    assert b.level("o") == 17_500_000
    b.set_budget("o", None, 0.000001)
    b._alerts("o", None)
    assert [a["threshold"] for a in b.alerts("o", "u")] == [50, 80, 100]


@needs
def test_redis_async_event_reads() -> None:
    """The WebSocket relay reads events on the event loop (no thread per socket)."""
    import asyncio

    jobs = RedisJobs(REDIS)
    run_id = f"it-{uuid.uuid4().hex}"

    async def scenario() -> tuple[list[dict[str, Any]], float]:
        loop = asyncio.get_running_loop()
        loop.call_later(0.3, lambda: jobs.add_event(run_id, {"type": "a"}))
        t0 = time.perf_counter()
        got, cursor = await jobs.aevents(run_id, "", 5000)
        assert (await jobs.aevents(run_id, cursor, 0))[0] == []
        return got, time.perf_counter() - t0

    got, waited = asyncio.run(scenario())
    assert [e["type"] for e in got] == ["a"] and 0.2 < waited < 3
