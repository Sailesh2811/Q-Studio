"""Production hardening (Phase 1.12 M4): security headers, CORS, body limits, rate limits, query tokens, edge config."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from qstudio_api import hardening
from qstudio_api.hardening import Config, Hardening, parse_limits


def _app(env: dict[str, str] | None = None, gateway: Any = None) -> tuple[TestClient, None]:
    app = FastAPI()

    @app.get("/v1/thing")
    def thing() -> dict[str, Any]:
        return {"ok": True}

    @app.post("/runs")
    async def runs(request: Request) -> dict[str, Any]:
        return {"bytes": len(await request.body())}

    @app.post("/v1/assistant/chat")
    def chat() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/v1/assistant/starters")
    def starters() -> dict[str, Any]:
        return {"ok": True}

    @app.put("/v1/uploads/{uid}/parts/{n}")
    async def part(uid: str, n: int, request: Request) -> dict[str, Any]:
        return {"bytes": len(await request.body())}

    @app.post("/auth/dev/login")
    def login() -> dict[str, Any]:
        return {"token": "t"}

    @app.get("/v1/me")
    def me(request: Request) -> dict[str, Any]:
        if request.headers.get("authorization") != "Bearer good":
            raise HTTPException(401, "bad token")
        return {"me": 1}

    @app.get("/i/{rest:path}")
    def instance(rest: str) -> dict[str, Any]:
        return {"instance": rest}

    @app.get("/docs-like")
    def plain() -> dict[str, Any]:
        return {}

    cfg = Config.from_env({"QSTUDIO_RATE_LIMIT_STORE": "memory", **(env or {})})
    app.add_middleware(Hardening, config=cfg, is_gateway=gateway)
    return TestClient(app), None


def test_security_headers_on_api_responses() -> None:
    client, _ = _app()
    r = client.get("/v1/thing")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert "camera=()" in r.headers["permissions-policy"]
    assert "strict-transport-security" not in r.headers  # not outside production


def test_hsts_only_in_production() -> None:
    client, _ = _app({"QSTUDIO_ENV": "production"})
    assert client.get("/v1/thing").headers["strict-transport-security"] == "max-age=31536000"
    client, _ = _app({"QSTUDIO_ENV": "production", "QSTUDIO_HSTS_MAX_AGE": "0"})
    assert "strict-transport-security" not in client.get("/v1/thing").headers


def test_gateway_responses_are_the_workloads_own() -> None:
    client, _ = _app()
    r = client.get("/i/abc/v1/run")
    assert "content-security-policy" not in r.headers and "x-frame-options" not in r.headers
    host_gateway, _ = _app(gateway=lambda scope: any(k == b"host" and v.startswith(b"abc.localhost") for k, v in scope["headers"]))
    assert "x-frame-options" not in host_gateway.get("/v1/thing", headers={"host": "abc.localhost"}).headers
    assert "x-frame-options" in host_gateway.get("/v1/thing").headers


def test_body_limits_per_route_class() -> None:
    client, _ = _app({"QSTUDIO_MAX_BODY_MB": "1", "QSTUDIO_MAX_UPLOAD_BODY_MB": "2"})
    one_and_half = b"x" * (1024 * 1024 + 512 * 1024)
    assert client.post("/runs", content=b"x" * 1000).status_code == 200
    r = client.post("/runs", content=one_and_half)
    assert r.status_code == 413 and "larger than 1 MB" in r.json()["detail"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.put("/v1/uploads/u/parts/1", content=one_and_half).status_code == 200  # uploads: their own limit
    assert client.put("/v1/uploads/u/parts/1", content=b"x" * (3 * 1024 * 1024)).status_code == 413


def test_streamed_body_without_length_is_cut_at_the_limit() -> None:
    client, _ = _app({"QSTUDIO_MAX_BODY_MB": "1"})

    def chunks() -> Any:
        for _ in range(3):
            yield b"x" * (600 * 1024)

    r = client.post("/runs", content=chunks())
    assert r.status_code == 413


def test_rate_limit_per_ip_answers_429_with_retry_after() -> None:
    client, _ = _app({"QSTUDIO_RATE_LIMIT_AUTH": "ip=3/60"})
    codes = [client.post("/auth/dev/login").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    r = client.post("/auth/dev/login")
    assert r.status_code == 429
    assert 1 <= int(r.headers["retry-after"]) <= 60
    assert client.get("/v1/thing").status_code == 200  # other classes are not affected


def test_rate_limit_per_credential_and_per_ip_are_separate() -> None:
    client, _ = _app({"QSTUDIO_RATE_LIMIT_RUNS": "ip=100/60,principal=2/60"})
    a = {"authorization": "Bearer alice"}
    b = {"authorization": "Bearer bob"}
    assert [client.post("/runs", headers=a).status_code for _ in range(3)] == [200, 200, 429]
    assert client.post("/runs", headers=b).status_code == 200  # another key, same IP




def test_rate_limits_off() -> None:
    client, _ = _app({"QSTUDIO_RATE_LIMITS": "off", "QSTUDIO_RATE_LIMIT_AUTH": "ip=1/60"})
    assert {client.post("/auth/dev/login").status_code for _ in range(4)} == {200}


def test_failed_credentials_lock_out_the_ip_for_the_window() -> None:
    client, _ = _app({"QSTUDIO_RATE_LIMIT_AUTH_FAILURES": "ip=3/300"})
    for _ in range(3):
        assert client.get("/v1/me", headers={"authorization": "Bearer guess"}).status_code == 401
    r = client.get("/v1/me", headers={"authorization": "Bearer good"})
    assert r.status_code == 429 and "retry-after" in r.headers
    # A request without any credential (not signed in yet) is not a failed guess and is not blocked.
    assert client.get("/v1/me").status_code == 401


def test_client_ip_trusts_only_proxies() -> None:
    mw = Hardening(lambda *a: None, config=Config.from_env({}))
    scope = {"client": ("10.0.0.5", 1), "headers": [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.9")]}
    assert mw.client_ip(scope) == "203.0.113.9"  # right-most untrusted hop; the left one is client-supplied
    assert mw.client_ip({"client": ("198.51.100.1", 1), "headers": [(b"x-forwarded-for", b"203.0.113.9")]}) == "198.51.100.1"
    strict = Hardening(lambda *a: None, config=Config.from_env({"QSTUDIO_TRUSTED_PROXIES": "127.0.0.1/32"}))
    assert strict.client_ip(scope) == "10.0.0.5"


def test_limit_syntax() -> None:
    assert parse_limits("ip=30/60, principal=5/10") == {"ip": (30, 60), "principal": (5, 10)}
    for bad in ("ip=30", "user=1/60", "ip=x/60", "ip=1/0"):
        with pytest.raises(ValueError):
            parse_limits(bad)
    assert Config.from_env({"QSTUDIO_RATE_LIMIT_RUNS": "nonsense"}).limits["runs"] == parse_limits(hardening.DEFAULT_LIMITS["runs"])


def test_credential_is_hashed_never_kept() -> None:
    key = Hardening.credential({"headers": [(b"authorization", b"Bearer s3cret-token")], "query_string": b""})
    assert key and "s3cret" not in key
    assert Hardening.credential({"headers": [], "query_string": b"token=s3cret-token"}) == key


# -- the real API ----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def api() -> TestClient:
    from qstudio_api.main import app

    return TestClient(app)


def test_the_api_sends_the_headers_and_strict_cors(api: TestClient) -> None:
    r = api.get("/health")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["content-security-policy"].startswith("default-src 'none'")
    pre = api.options("/runs", headers={"origin": "http://localhost:3000", "access-control-request-method": "POST", "access-control-request-headers": "authorization,content-type"})
    assert pre.status_code == 200
    assert "*" not in pre.headers["access-control-allow-methods"] and "POST" in pre.headers["access-control-allow-methods"]
    assert "*" not in pre.headers.get("access-control-allow-headers", "")
    assert "access-control-allow-credentials" not in pre.headers
    evil = api.options("/runs", headers={"origin": "https://evil.example", "access-control-request-method": "POST"})
    assert evil.headers.get("access-control-allow-origin") != "https://evil.example"
    odd = api.options("/runs", headers={"origin": "http://localhost:3000", "access-control-request-method": "POST", "access-control-request-headers": "x-made-up"})
    assert odd.status_code == 400


def test_a_query_token_authenticates_websockets_only(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """``?token=`` exists because browsers cannot set headers on a WebSocket; on HTTP it would leak into logs and Referer."""
    from qstudio_api import auth

    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    login = api.post("/auth/dev/login", json={"email": "qt@example.test"})
    if login.status_code != 200:
        pytest.skip(f"dev sign-in unavailable: {login.status_code}")
    token = login.json()["token"]
    assert api.get("/me", headers={"authorization": f"Bearer {token}"}).status_code == 200
    assert api.get(f"/me?token={token}").status_code == 401
    assert auth._token_from({}, {"token": token}) == token  # the WebSocket path still reads it


# -- secrets never in logs or responses: the cloud settings too (test_security.py covers sealed secrets) --------


def test_declared_secret_settings_never_reach_responses_or_logs(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every ``secret=True`` setting (Railway token, S3/Redis/DB credentials, OIDC, SMTP, provider keys …)."""
    from qstudio_api import settings, telemetry

    values = {}
    for s in settings.SETTINGS:
        if s.secret and s.name not in ("QSTUDIO_SECRET_KEY", "QSTUDIO_SECRET_KEY_PREVIOUS", "QSTUDIO_DATABASE_URL", "DATABASE_URL", "QSTUDIO_REDIS_URL", "REDIS_URL"):
            values[s.name] = f"m4-{s.name.lower()}-0123456789abcdef"
            monkeypatch.setenv(s.name, values[s.name])
    assert "QSTUDIO_RAILWAY_TOKEN" in values
    monkeypatch.setattr(telemetry, "_secrets", None)
    for path in ("/health", "/healthz", "/readyz", "/auth/config", "/backends"):
        body = api.get(path).text
        for name, value in values.items():
            assert value not in body, f"{name} in {path}"
    line = " ".join(f"{n}={v}" for n, v in values.items())
    redacted = telemetry.redact(line)
    for name, value in values.items():
        assert value not in redacted, name
    monkeypatch.setattr(telemetry, "_secrets", None)


def test_uvicorn_text_logs_redact_the_websocket_token(caplog: pytest.LogCaptureFixture) -> None:
    """The laptop's plain-text uvicorn lines (access and WebSocket accept) never show ``token=`` values."""
    import logging

    from qstudio_api import telemetry

    telemetry.redact_server_logs()
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        logging.getLogger("uvicorn.error").info('%s - "WebSocket %s" [accepted]', "127.0.0.1:1", "/runs/r/log?token=eyJhbGciOi.secret.sig")
        logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", "/me?token=abc123secret&x=1", "1.1", 200)
    text = caplog.text
    assert "eyJhbGciOi" not in text and "abc123secret" not in text
    assert "token=[redacted]" in text



def test_the_multiphysics_checks_and_exports_are_rate_limited() -> None:
    """Phase 2.0 M9 security review: validate/estimate run the solver's parser (estimate also a timing run, once per
    process), and an export renders frames, so each costs CPU; the frame reads the Simulation window streams do not
    count."""
    app = FastAPI()

    @app.post("/v1/multiphysics/validate")
    def validate() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/v1/runs/{rid}/frames/export")
    def export(rid: str) -> dict[str, Any]:
        return {"ok": True}

    @app.get("/v1/runs/{rid}/frames/range")
    def frame_range(rid: str) -> dict[str, Any]:
        return {"ok": True}

    cfg = Config.from_env({"QSTUDIO_RATE_LIMIT_STORE": "memory", "QSTUDIO_RATE_LIMIT_MULTIPHYSICS": "ip=2/60"})
    app.add_middleware(Hardening, config=cfg)
    client = TestClient(app)
    assert [client.post("/v1/multiphysics/validate").status_code for _ in range(3)] == [200, 200, 429]
    # one class: the export shares the counter
    assert client.get("/v1/runs/r1/frames/export").status_code == 429
    assert [client.get("/v1/runs/r1/frames/range").status_code for _ in range(3)] == [200, 200, 200]
    assert Hardening.route_class("GET", "/v1/multiphysics/catalog") is None
