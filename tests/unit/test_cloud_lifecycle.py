"""Cloud mode (Phase 1.12 M3): /healthz and /readyz, process roles, PORT, graceful shutdown on SIGTERM."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOOP_THREADS = ("qstudio-recharge", "qstudio-retention", "trash-purge", "qstudio-backup", "qstudio-ledger-check")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def child_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update({"QSTUDIO_DB": str(tmp_path / "runs.db"), "QSTUDIO_OBJECTS_DIR": str(tmp_path / "objects"), **extra})
    return env


def test_healthz_and_readyz() -> None:
    from fastapi.testclient import TestClient

    from qstudio_api import lifecycle, main

    lifecycle.draining.clear()  # another test's TestClient context may have run the shutdown handler
    c = TestClient(main.app)
    assert c.get("/healthz").json() == {"ok": True, "role": "all"}
    r = c.get("/readyz")
    assert r.status_code == 200, r.json()
    assert {x["name"] for x in r.json()["checks"]} >= {"database", "schema"}
    assert c.get("/health").json()["ok"] is True  # the frozen endpoint is unchanged
    lifecycle.draining.set()
    try:
        r = c.get("/readyz")
        assert r.status_code == 503 and any(x["name"] == "draining" for x in r.json()["checks"])
        assert c.get("/healthz").status_code == 200  # liveness never depends on draining
    finally:
        lifecycle.draining.clear()


def test_readyz_names_what_is_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from qstudio_api import main, migrate

    monkeypatch.setattr(main.lifecycle.draining, "is_set", lambda: False)
    monkeypatch.setattr(migrate, "status", lambda store: {"at_head": False, "behind": ["core"], "schema": {"core": {"applied": 3, "head": 18}}})
    r = TestClient(main.app).get("/readyz")
    assert r.status_code == 503
    [schema] = [x for x in r.json()["checks"] if x["name"] == "schema"]
    assert "core 3/18" in schema["detail"] and "qstudio migrate" in schema["detail"]


PROBE = "import threading, json, sys; import {module} as m; print(json.dumps(sorted(t.name for t in threading.enumerate())))"


@pytest.mark.parametrize(("role", "module", "loops"), [("all", "qstudio_api.main", True), ("api", "qstudio_api.main", False), ("scheduler", "qstudio_api.scheduler", True)])
def test_roles_split_the_background_loops(tmp_path: Path, role: str, module: str, loops: bool) -> None:
    res = subprocess.run([sys.executable, "-c", PROBE.format(module=module)], env=child_env(tmp_path, QSTUDIO_ROLE=role), capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert res.returncode == 0, res.stderr[-2000:]
    names = json.loads(res.stdout.strip().splitlines()[-1])
    running = [n for n in LOOP_THREADS if n in names]
    assert running == (list(LOOP_THREADS) if loops else []), names


def test_scheduler_serves_only_health(tmp_path: Path) -> None:
    code = (
        "from fastapi.testclient import TestClient; from qstudio_api import scheduler; c = TestClient(scheduler.app); "
        "print(c.get('/healthz').status_code, c.get('/readyz').status_code, c.get('/runs').status_code, c.get('/openapi.json').status_code)"
    )
    res = subprocess.run([sys.executable, "-c", code], env=child_env(tmp_path), capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert res.returncode == 0, res.stderr[-2000:]
    assert res.stdout.split()[-4:] == ["200", "200", "404", "404"]


def test_listen_socket_is_dual_stack() -> None:
    from qstudio_api.start import listen_socket

    port = free_port()
    sock = listen_socket("::", port)
    try:
        sock.listen()
        with socket.create_connection(("127.0.0.1", port), timeout=2):  # IPv4 reaches the "::" socket
            pass
    finally:
        sock.close()


def test_worker_health_server() -> None:
    from qstudio_api.lifecycle import serve_health

    port = free_port()
    serve_health(port, ready=lambda: (False, [{"name": "queue", "ok": False}]), host="::")
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
                assert json.loads(r.read())["ok"] is True
            break
        except OSError:
            time.sleep(0.05)
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=2)
    assert info.value.code == 503


def test_start_listens_on_port_with_the_draining_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    from qstudio_api import start

    from qstudio_api import settings, telemetry

    seen: dict[str, Any] = {}
    # Deterministic whatever another test left in the process: development, no logging changes, no settings check.
    monkeypatch.setenv("QSTUDIO_ENV", "development")
    monkeypatch.setenv("QSTUDIO_ROLE", "all")
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.setattr(settings, "enforce", lambda role="api", env=None: [])
    monkeypatch.setattr(telemetry, "setup", lambda service: False)
    monkeypatch.setattr(uvicorn, "run", lambda target, **kw: seen.update(target=target, **kw))
    monkeypatch.setattr(start, "schema_problem", lambda: None)
    bound: list[tuple[str, int]] = []
    monkeypatch.setattr(start, "listen_socket", lambda host, port: (bound.append((host, port)), socket.socket())[1])
    monkeypatch.setenv("PORT", "8123")
    monkeypatch.setenv("RAILWAY_DEPLOYMENT_DRAINING_SECONDS", "45")
    monkeypatch.delenv("QSTUDIO_HOST", raising=False)
    assert start.main(["api"]) == 0
    assert seen["target"] == "qstudio_api.main:app" and bound[-1] == ("::", 8123) and "fd" in seen
    assert seen["timeout_graceful_shutdown"] == 45 and seen["proxy_headers"] is True
    assert start.main(["scheduler"]) == 0
    assert seen["target"] == "qstudio_api.scheduler:app" and seen["workers"] == 1


def test_start_refuses_bad_settings_and_a_schema_behind(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("QSTUDIO_")}
    bad = subprocess.run([sys.executable, "-m", "qstudio_api.start", "api"], env={**env, "QSTUDIO_ENV": "production"}, capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert bad.returncode == 2 and "refuses to start" in bad.stderr
    from qstudio_api import start

    old = dict(os.environ)
    os.environ.update({"QSTUDIO_ENV": "production", "QSTUDIO_DB": str(tmp_path / "behind.db")})
    os.environ.pop("QSTUDIO_DATABASE_URL", None)
    try:
        problem = start.schema_problem()
    finally:
        os.environ.clear()
        os.environ.update(old)
    assert problem and "qstudio migrate" in problem and "core" in problem


SLOW_SERVER = r"""
import asyncio, sys
from qstudio_api import main, start

@main.app.get("/__test_slow")
async def slow() -> dict:
    await asyncio.sleep(2.0)
    return {"done": True}

sys.exit(start.main(["api"]))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM")
def test_sigterm_finishes_the_request_in_flight(tmp_path: Path) -> None:
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-c", SLOW_SERVER],
        env=child_env(tmp_path, PORT=str(port), QSTUDIO_HOST="127.0.0.1", RAILWAY_DEPLOYMENT_DRAINING_SECONDS="20"),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=ROOT,
    )
    try:
        for _ in range(600):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1).read()
                break
            except OSError:
                if proc.poll() is not None:
                    pytest.fail(proc.stdout.read() if proc.stdout else "server exited")
                time.sleep(0.2)
        result: dict[str, Any] = {}

        def call() -> None:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/__test_slow", timeout=30) as r:
                result.update(json.loads(r.read()))

        t = threading.Thread(target=call)
        t.start()
        time.sleep(0.5)  # the request is in flight
        proc.send_signal(signal.SIGTERM)
        t.join(30)
        assert result == {"done": True}
        # uvicorn re-raises SIGTERM once it has shut down cleanly: the exit status is "terminated by SIGTERM".
        assert proc.wait(30) in (0, -signal.SIGTERM)
        out = proc.stdout.read() if proc.stdout else ""
        assert "Application shutdown complete" in out and "Finished server process" in out
    finally:
        if proc.poll() is None:
            proc.kill()
