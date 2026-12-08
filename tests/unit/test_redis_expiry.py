"""Every Redis expiry the queue sends is a whole, positive number of seconds.

Production (2026-11-10): the worker crashed on its first poll: ``take()`` -> ``beat()`` ->
``redis.set(worker_key, record, ex=120.0)`` -> ``DataError: ex must be datetime.timedelta or int``. The lease
(``QSTUDIO_QUEUE_LEASE_S``) is a float for timing; redis-py takes only an int or a timedelta for ``ex``. These tests
use the real redis-py client (only its network call stubbed) as well as the stricter ``FakeRedis``.
"""

from __future__ import annotations

import json
import threading
from typing import Any

import pytest
import redis

from qstudio_api import jobs as jobs_mod
from qstudio_api.jobs import Heartbeat, RedisJobs, lease_seconds, redis_expiry
from redis_fake import FakeRedis


class RecordingRedis(redis.Redis):
    """The real redis-py client, argument checks included; only the round trip to a server is replaced."""

    def __init__(self) -> None:
        super().__init__(host="localhost", port=1)
        self.sent: list[tuple[Any, ...]] = []

    def execute_command(self, *args: Any, **options: Any) -> Any:
        self.sent.append(args)
        name = args[0]
        if name in ("GET", "LMOVE"):
            return None
        return 1 if name in ("SADD", "EXISTS", "DEL") else True


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(120.0, 120), (120, 120), (45.2, 46), (3.0, 3), (0.4, 1), (1e-9, 1)],
)
def test_redis_expiry_is_whole_positive_seconds_rounded_up(seconds: float, expected: int) -> None:
    got = redis_expiry(seconds)
    assert got == expected and type(got) is int  # rounded up: a lease never ends before the configured time


@pytest.mark.parametrize("raw", ["", "120", "45.5", "abc", "inf", "-inf", "nan", "-5", "0"])
def test_the_lease_setting_is_always_finite_and_at_least_three_seconds(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("QSTUDIO_QUEUE_LEASE_S", raw)
    value = lease_seconds()
    assert 3.0 <= value < float("inf")
    assert redis_expiry(value) >= 3


def test_heartbeat_registration_with_the_real_client_sends_an_integer_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QSTUDIO_QUEUE_LEASE_S", raising=False)  # the default, 120.0: the value that crashed
    client = RecordingRedis()
    jobs = RedisJobs("redis://unused", client=client, worker_id="w-real")
    assert jobs.beat(None) is True
    sets = [a for a in client.sent if a[0] == "SET"]
    assert sets and sets[0][1] == "qstudio:worker:w-real"
    ex = sets[0][sets[0].index("EX") + 1]
    assert ex == 120 and type(ex) is int


def test_take_and_lease_renewal_with_the_real_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_QUEUE_LEASE_S", "45.5")
    client = RecordingRedis()
    jobs = RedisJobs("redis://unused", client=client, worker_id="w-real")
    assert jobs.take(["sim", "loop", "sweep"], timeout_s=0) is None  # an empty queue: polls, no crash
    job_raw = json.dumps({"run_id": "r1", "kind": "sim"})
    client.execute_command = lambda *a, **k: (client.sent.append(a), job_raw if a[0] == "LMOVE" else ("w-real" if a[0] == "GET" else True))[1]  # type: ignore[method-assign]
    job = jobs.take(["sim"], timeout_s=0)
    assert job is not None and job["run_id"] == "r1"
    assert jobs.beat("r1") is True  # lease renewal (SET ... EX n XX)
    for args in (a for a in client.sent if a[0] == "SET"):
        ex = args[args.index("EX") + 1]
        assert ex == 46 and type(ex) is int


def test_a_registered_worker_is_live_and_the_api_reports_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QSTUDIO_QUEUE_LEASE_S", raising=False)
    fake = FakeRedis()
    worker = RedisJobs("redis://fake", client=fake, worker_id="worker-sim-1")
    assert worker.take(["sim", "loop", "sweep"], timeout_s=0) is None  # registers, then polls an empty queue
    assert 0 < fake.ttl("qstudio:worker:worker-sim-1") <= 120
    api = RedisJobs("redis://fake", client=fake, worker_id="api")
    assert api.live_workers("sim") == 1 and api.live_workers("loop") == 1 and api.live_workers("qpu") == 0

    from fastapi.testclient import TestClient

    from qstudio_api import main

    monkeypatch.setattr(main.runs, "jobs", api)
    assert TestClient(main.app).get("/health").json()["workers"] == {"sim": 1, "qpu": 0, "loop": 1, "sweep": 1}


def test_the_heartbeat_thread_keeps_the_worker_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker's background heartbeat renews its record every lease/3 without error, so it stays live."""
    monkeypatch.setenv("QSTUDIO_QUEUE_LEASE_S", "3")
    fake = FakeRedis()
    jobs = RedisJobs("redis://fake", client=fake, worker_id="w-hb")
    beats = threading.Event()
    real_beat = jobs.beat
    count = {"n": 0}

    def counting(run_id: str | None) -> bool:
        ok = real_beat(run_id)
        count["n"] += 1
        if count["n"] >= 2:
            beats.set()
        return ok

    monkeypatch.setattr(jobs, "beat", counting)
    monkeypatch.setattr(jobs_mod, "lease_seconds", lambda: 0.15)  # beat every 50 ms for the test
    hb = Heartbeat(jobs, lambda run_id: None).start()
    try:
        assert beats.wait(5), "the heartbeat thread stopped beating"
    finally:
        hb.stop()
    assert hb.last > 0 and fake.exists("qstudio:worker:w-hb")
