"""QSTUDIO_MIGRATE_ON_START=yes: the api applies pending migrations itself before serving (opt-in).

Found 2026-11-11: Railway's api deployment crashed on "admin_contract is at step 3, this code needs step 4" with no
output from its pre-deploy command in the deploy log. With the switch on the api runs `qstudio migrate` (the same
lock, the same pre-migrate backup and its refusal) as its first act, in the log people read; workers never migrate."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_api import migrate, start


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A start that stops short of serving: records whether migrate ran and whether uvicorn was reached."""
    seen: dict[str, Any] = {"migrate": [], "served": False}
    monkeypatch.delenv("QSTUDIO_IMAGE", raising=False)
    monkeypatch.setattr(migrate, "main", lambda argv=None: seen["migrate"].append(argv) or seen.get("code", 0))
    monkeypatch.setattr(start, "schema_problem", lambda: None)
    monkeypatch.setattr(start, "listen_socket", lambda host, port: type("S", (), {"fileno": lambda self: 3})())
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: seen.__setitem__("served", True))
    monkeypatch.setattr("qstudio_api.lifecycle.local_queue_problem", lambda env=None: None)
    return seen


@pytest.mark.parametrize("value", ["yes", "on", "true", "1"])
def test_the_api_migrates_first_when_switched_on(monkeypatch: pytest.MonkeyPatch, served: dict[str, Any], value: str) -> None:
    monkeypatch.setenv("QSTUDIO_MIGRATE_ON_START", value)
    assert start.main(["api"]) == 0
    assert served["migrate"] == [[]] and served["served"]


def test_a_failed_migration_stops_the_api_with_its_exit_code(monkeypatch: pytest.MonkeyPatch, served: dict[str, Any]) -> None:
    monkeypatch.setenv("QSTUDIO_MIGRATE_ON_START", "yes")
    served["code"] = 4  # the pre-migrate backup failed: nothing migrated
    assert start.main(["api"]) == 4
    assert not served["served"]


@pytest.mark.parametrize(("role", "value"), [("api", ""), ("api", "no"), ("worker", "yes"), ("scheduler", "yes")])
def test_otherwise_nothing_migrates_on_start(monkeypatch: pytest.MonkeyPatch, served: dict[str, Any], role: str, value: str) -> None:
    monkeypatch.setenv("QSTUDIO_MIGRATE_ON_START", value)
    if role == "worker":
        monkeypatch.setattr("qstudio_api.worker.main", lambda argv: 0)
    start.main([role])
    assert served["migrate"] == []
