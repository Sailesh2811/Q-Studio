"""Phase 2.5 M5: resilience of outbound calls and of requests that move Batteries.

* a circuit breaker on Supabase's Auth server: a dead dependency fails fast instead of
  every request waiting for its timeout;
* bounded retries with backoff and jitter, only on idempotent reads (the JWKS ``GET``);
* explicit timeouts on the bucket client and the OIDC key client;
* ``Idempotency-Key`` on gifts and boosts: a retried or double-clicked request moves Batteries once.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import pytest

from qstudio_api.resilience import CircuitBreaker, CircuitOpen, backoff, retry


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


# -- the breaker and retry helpers ---------------------------------------------------------------------------


def test_breaker_opens_after_consecutive_failures_and_half_opens_after_the_reset() -> None:
    clock = Clock()
    b = CircuitBreaker("dep", failures=3, reset_s=30, clock=clock)

    def boom() -> None:
        raise ConnectionError("down")

    for _ in range(3):
        with pytest.raises(ConnectionError):
            b.call(boom)
    with pytest.raises(CircuitOpen) as info:
        b.call(lambda: "never sent")
    assert 29 <= info.value.retry_after <= 30
    clock.now += 31
    assert b.allow() is True and b.allow() is False, "one trial call while half open"
    b.failure()
    assert b.state == "open", "a failed trial opens it again"
    clock.now += 31
    assert b.call(lambda: "ok") == "ok" and b.state == "closed"


def test_breaker_counts_a_client_error_as_the_dependency_being_up() -> None:
    b = CircuitBreaker("dep", failures=1)

    def bad_request() -> None:
        raise ValueError("400")

    with pytest.raises(ValueError):
        b.call(bad_request, is_failure=lambda exc: not isinstance(exc, ValueError))
    assert b.state == "closed"


def test_retry_is_bounded_and_waits_with_jitter() -> None:
    waits: list[float] = []
    calls = {"n": 0}

    def flaky() -> str:
        calls["n"] += 1
        raise TimeoutError("slow")

    with pytest.raises(TimeoutError):
        retry(flaky, attempts=3, base_s=0.2, cap_s=1.0, retry_on=(TimeoutError,), sleep=waits.append, rand=lambda: 0.5)
    assert calls["n"] == 3 and waits == [0.1, 0.2]
    assert backoff(10, 0.2, 1.0, rand=lambda: 0.999) < 1.0, "capped"
    with pytest.raises(KeyError):  # not retryable: raised at once
        retry(lambda: {}["x"], attempts=5, retry_on=(TimeoutError,), sleep=waits.append)
    assert len(waits) == 2


# -- Supabase: the Auth server and the signing keys -----------------------------------------------------------






# -- timeouts on the clients ----------------------------------------------------------------------------------


def test_bucket_client_has_timeouts_and_bounded_jittered_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    import boto3

    from qstudio_api import objects

    seen: dict[str, Any] = {}

    class Client:
        def head_bucket(self, **k: Any) -> None:
            return None

    def fake_client(*a: Any, **k: Any) -> Client:
        seen.update(k)
        return Client()

    monkeypatch.setattr(boto3, "client", fake_client)
    objects.S3ObjectStore("https://bucket.example", "b", "ak", "sk")
    cfg = seen["config"]
    assert cfg.connect_timeout <= 10 and cfg.read_timeout <= 60, "botocore's defaults are 60 s each"
    assert cfg.retries == {"max_attempts": 3, "mode": "standard"}




# -- Idempotency-Key on requests that move Batteries ----------------------------------------------------------


@pytest.fixture
def batteries_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    from qstudio_api import batteries as bat

    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    bat.config.cache_clear()
    yield
    bat.config.cache_clear()


def _login(client: Any) -> tuple[dict[str, str], dict[str, Any]]:
    body = client.post("/auth/dev/login", json={"email": f"u-{uuid.uuid4().hex[:8]}@example.com"}).json()
    h = {"Authorization": f"Bearer {body['token']}"}
    return h, client.get("/me", headers=h).json()


def _level(client: Any, h: dict[str, str], org: str | None = None) -> float:
    return float(client.get("/batteries", headers={**h, **({"X-Qstudio-Org": org} if org else {})}).json()["level"])


def test_a_repeated_gift_with_the_same_key_moves_batteries_once(batteries_on: Any) -> None:
    from fastapi.testclient import TestClient

    from qstudio_api.main import app

    client = TestClient(app)
    ha, _ada = _login(client)
    hb, bob = _login(client)
    before_a, before_b = _level(client, ha), _level(client, hb)
    body = {"to_email": bob["user"]["email"], "amount": 1.5, "note": "retry me"}
    key = {"Idempotency-Key": f"gift-{uuid.uuid4().hex}"}
    first = client.post("/batteries/gifts", json=body, headers={**ha, **key})
    again = client.post("/batteries/gifts", json=body, headers={**ha, **key})
    assert first.status_code == 200 and again.status_code == 200, (first.text, again.text)
    assert again.json()["id"] == first.json()["id"] and again.json()["replayed"] is True
    assert _level(client, ha) == pytest.approx(before_a - 1.5), "a retried gift was charged twice"
    assert _level(client, hb) == pytest.approx(before_b + 1.5)
    other = client.post("/batteries/gifts", json={**body, "amount": 2.0}, headers={**ha, **key})
    assert other.status_code == 422 and other.json()["detail"]["code"] == "idempotency_key_reused"
    # Without a key the request behaves as before (each one is a new gift).
    assert client.post("/batteries/gifts", json=body, headers=ha).json()["id"] != first.json()["id"]


def test_a_failed_gift_gives_its_key_back(batteries_on: Any) -> None:
    from fastapi.testclient import TestClient

    from qstudio_api.main import app

    client = TestClient(app)
    ha, _ = _login(client)
    hb, bob = _login(client)
    key = {"Idempotency-Key": f"gift-{uuid.uuid4().hex}"}
    too_much = client.post("/batteries/gifts", json={"to_email": bob["user"]["email"], "amount": 10_000}, headers={**ha, **key})
    assert too_much.status_code == 402
    ok = client.post("/batteries/gifts", json={"to_email": bob["user"]["email"], "amount": 10_000}, headers={**ha, **key})
    assert ok.status_code == 402, "the same request is evaluated again, not answered from a failed first try"


def test_a_repeated_boost_with_the_same_key_moves_batteries_once(batteries_on: Any) -> None:
    from fastapi.testclient import TestClient

    from qstudio_api.main import app

    client = TestClient(app)
    ha, _ = _login(client)
    team = client.post("/orgs", json={"name": f"Team {uuid.uuid4().hex[:4]}"}, headers=ha).json()
    before = _level(client, ha)
    key = {"Idempotency-Key": f"boost-{uuid.uuid4().hex}"}
    first = client.post("/batteries/boosts", json={"to_org": team["id"], "amount": 1.0}, headers={**ha, **key})
    again = client.post("/batteries/boosts", json={"to_org": team["id"], "amount": 1.0}, headers={**ha, **key})
    assert first.status_code == 200 and again.status_code == 200, (first.text, again.text)
    assert again.json()["id"] == first.json()["id"]
    assert _level(client, ha) == pytest.approx(before - 1.0)


# -- bounded in-memory caches ---------------------------------------------------------------------------------


def test_account_status_cache_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """One entry per user who ever signed in used to stay for the life of the process."""
    from qstudio_api import auth

    monkeypatch.setattr(auth, "_status_cache", {})
    monkeypatch.setattr(auth, "STATUS_CACHE_MAX", 50, raising=False)
    monkeypatch.setattr(auth, "auth_mode", lambda: "dev")

    class Accounts(auth.Accounts):
        def __init__(self) -> None:
            pass

        def status_of(self, user_id: str) -> dict[str, Any]:
            return {"status": "active", "reason": None, "changed": None, "purge_after": None}

    acc = Accounts()
    for i in range(500):
        acc.require_active(f"user-{i}")
    assert len(auth._status_cache) <= 50


# -- AV-10: rate limits when the shared counter store fails ---------------------------------------------------


def test_rate_limits_fall_back_to_this_process_when_redis_fails() -> None:
    """Before M5 a Redis outage turned every rate limit off (each request counted 0): sign-in brute force and
    expensive endpoints were unlimited until Redis answered. Now each process keeps counting on its own."""
    from qstudio_api.hardening import Config, Hardening

    mw = Hardening(lambda *a: None, config=Config.from_env({}))

    class Down:
        async def hit(self, *a: Any, **k: Any) -> int:
            raise ConnectionError("redis is down")

    mw.counters = Down()  # type: ignore[assignment]
    counts = [asyncio.run(mw._count("auth:ip:1.2.3.4:60", 60, 1000.0)) for _ in range(5)]
    assert counts == [1, 2, 3, 4, 5]
