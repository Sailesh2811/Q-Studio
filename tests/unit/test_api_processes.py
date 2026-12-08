"""Phase 2.5 M1, BT-17: several API processes (``WEB_CONCURRENCY`` > 1) without Redis are refused at start.

Each process would run its own thread pool, so one would fail at start, or cancel as orphans, the runs another is
executing (``runs.py`` ``reap_orphans`` and ``cancel``). With ``QSTUDIO_REDIS_URL`` the queue is shared: allowed.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_bt17_start_refuses_several_api_processes_without_redis(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import uvicorn

    from qstudio_api import settings, start, telemetry

    monkeypatch.setenv("QSTUDIO_ENV", "development")
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    monkeypatch.delenv("QSTUDIO_REDIS_URL", raising=False)
    monkeypatch.setattr(settings, "enforce", lambda role="api", env=None: [])
    monkeypatch.setattr(telemetry, "setup", lambda service: False)
    monkeypatch.setattr(start, "schema_problem", lambda: None)
    ran: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda target, **kw: ran.append(kw))
    monkeypatch.setattr(start, "listen_socket", lambda host, port: __import__("socket").socket())
    assert start.main(["api"]) == 2, "several API processes with private run queues were started"
    assert not ran
    assert "WEB_CONCURRENCY" in capsys.readouterr().err
    monkeypatch.setenv("QSTUDIO_REDIS_URL", "redis://:pw@redis:6379/0")  # with Redis the queue is shared: allowed
    assert start.main(["api"]) == 0 and ran[-1]["workers"] == 2


def test_bt17_the_api_module_refuses_several_processes_without_redis(tmp_path: Path) -> None:
    """``uvicorn --workers`` (reads WEB_CONCURRENCY) without start.py: each process refuses at import."""
    env = {**os.environ, "QSTUDIO_DB": str(tmp_path / "runs.db"), "QSTUDIO_OBJECTS_DIR": str(tmp_path / "objects"), "WEB_CONCURRENCY": "3", "QSTUDIO_ROLE": "api"}
    env.pop("QSTUDIO_REDIS_URL", None)
    res = subprocess.run([sys.executable, "-c", "import qstudio_api.main"], env=env, capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert res.returncode != 0, "the API imported with WEB_CONCURRENCY=3 and a private thread pool"
    assert "WEB_CONCURRENCY" in res.stderr and "QSTUDIO_REDIS_URL" in res.stderr
