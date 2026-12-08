"""Phase 2.5 M7: one correlation id from the API through the queue to the worker (and its provider log
lines), and the golden-signal and operations metrics added for M7 (OpenTelemetry's in-memory metric reader)."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis_fake import FakeRedis

from qstudio_api import telemetry
from qstudio_api.jobs import RedisJobs
from qstudio_api.runs import RunService
from qstudio_api.store import SqliteStore
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig


@pytest.fixture
def json_lines() -> Iterator[io.StringIO]:
    """Every log line, as the production JSON formatter writes it."""
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(telemetry.JsonFormatter())
    root = logging.getLogger()
    old = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        yield buf
    finally:
        root.removeHandler(handler)
        root.setLevel(old)


def _lines(buf: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(x) for x in buf.getvalue().splitlines() if x.startswith("{")]


@pytest.fixture
def reader() -> Iterator[Any]:
    import opentelemetry.metrics._internal as mi
    from opentelemetry import metrics
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    r = InMemoryMetricReader()
    mi._METER_PROVIDER = None
    mi._METER_PROVIDER_SET_ONCE._done = False
    metrics.set_meter_provider(MeterProvider(metric_readers=[r]))
    try:
        yield r
    finally:
        mi._METER_PROVIDER = None
        mi._METER_PROVIDER_SET_ONCE._done = False


def _points(reader: Any) -> dict[str, list[Any]]:
    seen: dict[str, list[Any]] = {}
    data = reader.get_metrics_data()
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                seen.setdefault(m.name, []).extend(m.data.data_points)
    return seen


# -- the request id ----------------------------------------------------------------------------------------------


def test_every_response_carries_a_request_id_and_a_safe_incoming_one_is_kept() -> None:
    from qstudio_api.main import app

    c = TestClient(app)
    fresh = c.get("/healthz").headers["X-Request-Id"]
    assert len(fresh) == 32
    assert c.get("/healthz", headers={"X-Request-Id": "edge-abc12345"}).headers["X-Request-Id"] == "edge-abc12345"
    forged = c.get("/healthz", headers={"X-Request-Id": "x\"; DROP TABLE runs; --"}).headers["X-Request-Id"]
    assert forged != "x\"; DROP TABLE runs; --" and len(forged) == 32  # never echoed into logs as given
    assert c.get("/nope-404").headers["X-Request-Id"]


def test_the_request_id_follows_a_run_from_the_api_through_the_queue_to_the_worker(tmp_path: Path, graph: Any, json_lines: io.StringIO) -> None:
    from qstudio_api.worker import Drain, _work

    fake = FakeRedis()
    store = SqliteStore(str(tmp_path / "runs.db"))
    api = RunService(store, RedisJobs("redis://fake", client=fake, worker_id="api"))
    worker = RunService(store, RedisJobs("redis://fake", client=fake, worker_id="worker-a"))
    ir = get_build_factory().build(graph("grover_builtin"))
    with telemetry.correlate("req-0123456789"):  # what RequestIdMiddleware sets for the API request
        run_id = api.start(ir, RunConfig(backends=["aer_shots"]), org_id="o", use_cache=False)
    job = worker.jobs.take(["sim"], timeout_s=0)
    assert job is not None and job["request_id"] == "req-0123456789"
    assert next(e for e in store.get(run_id)["events"] if e["type"] == "queued")["request_id"] == "req-0123456789"
    assert telemetry.current_request_id() is None  # nothing leaks into the worker's own context

    class Beat:
        def holding(self, _run: Any) -> None:
            pass

    # Exactly what the worker's main loop does with a taken job (worker.py).
    with telemetry.correlate(job.get("request_id"), run_id):
        _work(worker, worker.jobs, job, Beat(), Drain(worker, 30))
    assert store.get(run_id)["status"] == "succeeded"
    lines = [x for x in _lines(json_lines) if x.get("run_id") == run_id]
    msgs = {x["msg"] for x in lines}
    assert f"worker: run {run_id} (attempt 1)" in msgs and f"run {run_id} started" in msgs and f"worker: run {run_id} succeeded" in msgs
    assert lines and all(x.get("request_id") == "req-0123456789" for x in lines), lines


def test_a_run_started_over_http_carries_the_request_id_into_its_execution(json_lines: io.StringIO) -> None:
    from test_sweeps import rotations

    from qstudio_api.main import app, runs

    c = TestClient(app)
    r = c.post("/runs", json={"graph": rotations().to_json(), "no_cache": True}, headers={"X-Request-Id": "click-run-42abc"})
    assert r.headers["X-Request-Id"] == "click-run-42abc"
    rid = r.json()["run_id"]
    assert runs.wait(rid, 60)["status"] == "succeeded"
    lines = [x for x in _lines(json_lines) if x.get("run_id") == rid]
    assert any(x["msg"] == f"run {rid} started" for x in lines)
    assert all(x.get("request_id") == "click-run-42abc" for x in lines)




# -- metrics -----------------------------------------------------------------------------------------------------


def test_run_start_latency_queue_wait_and_failure_cause_are_recorded(tmp_path: Path, graph: Any, reader: Any) -> None:
    fake = FakeRedis()
    store = SqliteStore(str(tmp_path / "runs.db"))
    api = RunService(store, RedisJobs("redis://fake", client=fake, worker_id="api"))
    worker = RunService(store, RedisJobs("redis://fake", client=fake, worker_id="worker-a"))
    ir = get_build_factory().build(graph("grover_builtin"))
    ids = [api.start(ir, RunConfig(backends=["aer_shots"]), org_id="o", use_cache=False) for _ in range(2)]
    for _ in ids:
        job = worker.jobs.take(["sim"], timeout_s=0)
        worker.execute(job["run_id"])
    seen = _points(reader)
    starts = {p.attributes["start"]: p.count for p in seen["qstudio.run.start_latency"]}
    assert starts == {"cold": 1, "warm": 1}
    assert {p.attributes["pool"] for p in seen["qstudio.queue.wait"]} == {"sim"}
    assert {(p.attributes["status"], p.attributes["cause"]) for p in seen["qstudio.runs"]} == {("succeeded", "none")}
    # A run whose worker died three times: dead-lettered, failed with cause worker_lost, reaped counted.
    monkey_id = api.start(ir, RunConfig(backends=["aer_shots"]), org_id="o", use_cache=False)
    job = worker.jobs.take(["sim"], timeout_s=0)
    assert worker.recover({**job, "attempt": 3}) == "failed"
    seen = _points(reader)
    assert any(p.attributes["cause"] == "worker_lost" for p in seen["qstudio.runs"])
    assert sum(p.value for p in seen["qstudio.queue.dead_lettered"]) == 1
    assert store.get(monkey_id)["status"] == "failed"


def test_reaper_breaker_auth_rate_limit_approval_and_spend_metrics(tmp_path: Path, reader: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api.batteries import Batteries
    from qstudio_api.resilience import CircuitBreaker, breaker_states

    b = CircuitBreaker("model API", failures=2, reset_s=30)
    assert ("model API", 0.0) in [(a["breaker"], v) for v, a in breaker_states()]
    b.failure()
    b.failure()
    assert ("model API", 2.0) in [(a["breaker"], v) for v, a in breaker_states()]
    telemetry.register_gauge_source("qstudio.queue.depth", lambda: [(7.0, {"queue": "sim"})])
    Batteries(SqliteStore(str(tmp_path / "b.db"))).write("o-1", -2500, "drain", meta={"feature": "sweep"})
    seen = _points(reader)
    assert any(p.attributes["breaker"] == "model API" and p.value == 2 for p in seen["qstudio.breaker.state"])
    assert sum(p.value for p in seen["qstudio.breaker.opened"]) == 1
    assert [(p.attributes["queue"], p.value) for p in seen["qstudio.queue.depth"]] == [("sim", 7.0)]
    assert any(p.attributes["feature"] == "sweep" and p.value == 2500 for p in seen["qstudio.batteries.metered"])


def test_rate_limit_hits_and_auth_failures_are_counted(reader: Any) -> None:
    import asyncio

    asyncio.run(_rate_limit_scenario(reader))


async def _rate_limit_scenario(reader: Any) -> None:
    from qstudio_api.hardening import Config, Hardening

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 401, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    cfg = Config.from_env({"QSTUDIO_RATE_LIMITS": "on", "QSTUDIO_RATE_LIMIT_AUTH_FAILURES": "ip=5/300", "QSTUDIO_RATE_LIMIT_STORE": "memory"})
    h = Hardening(app, config=cfg)
    sent: list[int] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    async def send(m: dict[str, Any]) -> None:
        if m["type"] == "http.response.start":
            sent.append(m["status"])

    scope = {"type": "http", "path": "/v1/me", "method": "GET", "headers": [(b"authorization", b"Bearer bad-token-123456")], "client": ("203.0.113.9", 1)}
    for _ in range(30):
        await h(scope, receive, send)
    seen = _points(reader)
    assert 429 in sent and 401 in sent
    assert sum(p.value for p in seen["qstudio.auth.failures"] if p.attributes["reason"] == "invalid") == sent.count(401)
    assert sum(p.value for p in seen["qstudio.ratelimit.hits"]) == sent.count(429)
