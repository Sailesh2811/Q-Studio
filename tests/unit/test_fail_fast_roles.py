"""Phase 2.5 M5: every service checks its settings before it does anything, with one clear message and a non-zero
exit: the API, the scheduler, both workers (start.py and ``python -m qstudio_api.worker``) and the release step
(``python -m qstudio_api.migrate``, Railway's pre-deploy command)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def bare_production(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Production with nothing configured: no database, Redis, bucket, keys or sign-in."""
    for k in list(os.environ):
        if k.startswith(("QSTUDIO_", "RAILWAY_")) or k in ("PORT", "DATABASE_URL", "REDIS_URL"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows ignores HOME
    # start.main writes QSTUDIO_ROLE into os.environ itself: set it here so monkeypatch restores it afterwards
    # (a leaked QSTUDIO_ROLE=api changed later tests' role).
    monkeypatch.setenv("QSTUDIO_ROLE", "all")
    return tmp_path


@pytest.mark.parametrize("role", ["api", "scheduler", "worker", "all"])
def test_start_refuses_bad_settings_for_every_role(role: str, bare_production: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from qstudio_api import start

    assert start.main([role]) == 2
    err = capsys.readouterr().err
    assert "refuses to start" in err and "QSTUDIO_DATABASE_URL" in err and "QSTUDIO_REDIS_URL" in err


def test_worker_module_refuses_bad_settings(bare_production: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from qstudio_api import worker

    assert worker.main(["--kinds", "sim"]) == 2
    assert "refuses to start" in capsys.readouterr().err


def test_migrate_refuses_bad_production_settings(bare_production: Path) -> None:
    """Before M5 the release step opened a SQLite file inside the container when QSTUDIO_DATABASE_URL was missing,
    migrated it and exited 0: the deploy went on to an API that then refused to start."""
    env = {k: v for k, v in os.environ.items()}
    env["QSTUDIO_HOME"] = str(bare_production / "qhome")
    res = subprocess.run([sys.executable, "-m", "qstudio_api.migrate"], env=env, capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert res.returncode == 2, (res.returncode, res.stdout[-500:], res.stderr[-1500:])
    assert "refuses to start" in res.stderr and "QSTUDIO_DATABASE_URL" in res.stderr
    assert not list(bare_production.rglob("*.db")), "no database file was created"


def test_drain_times_are_validated_against_the_platform_window() -> None:
    from qstudio_api.settings import validate

    def about(env: dict[str, str], name: str) -> list[str]:
        return [f"{p.severity}: {p.message}" for p in validate({"QSTUDIO_ENV": "production", **env}, role="worker") if p.name == name]

    assert about({"QSTUDIO_WORKER_DRAIN_S": "abc"}, "QSTUDIO_WORKER_DRAIN_S") and about({"QSTUDIO_WORKER_DRAIN_S": "abc"}, "QSTUDIO_WORKER_DRAIN_S")[0].startswith("error")
    late = about({"QSTUDIO_WORKER_DRAIN_S": "120", "RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "120"}, "QSTUDIO_WORKER_DRAIN_S")
    assert late and late[0].startswith("warning") and "not under" in late[0]
    assert about({"QSTUDIO_WORKER_DRAIN_S": "105", "RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "120"}, "QSTUDIO_WORKER_DRAIN_S") == []
    assert about({"QSTUDIO_SCHEDULER_DRAIN_S": "30", "RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "30"}, "QSTUDIO_SCHEDULER_DRAIN_S")
