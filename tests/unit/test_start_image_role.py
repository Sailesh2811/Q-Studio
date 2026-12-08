"""A Railway image runs only as its own role: a worker image started as the API (a Custom Start Command copied from
the api service) refuses to start and says what to fix, instead of serving a second API while runs wait forever."""

from __future__ import annotations

import pytest

from qstudio_api import start


@pytest.mark.parametrize(("image", "role"), [("api", "api"), ("scheduler", "scheduler"), ("worker-sim", "worker"), ("worker-qpu", "worker")])
def test_each_image_starts_as_its_own_role(image: str, role: str) -> None:
    assert start.image_role_problem(role, {"QSTUDIO_IMAGE": image}) is None


def test_a_worker_image_started_as_the_api_is_refused_with_the_fix() -> None:
    msg = start.image_role_problem("api", {"QSTUDIO_IMAGE": "worker-sim"})
    assert msg is not None
    assert "deploy/railway/worker-sim.Dockerfile" in msg and "'api'" in msg
    assert "Custom Start Command" in msg and "python -m qstudio_api.start worker" in msg


def test_outside_the_railway_images_any_role_may_start() -> None:
    assert start.image_role_problem("api", {}) is None
    assert start.image_role_problem("worker", {"QSTUDIO_IMAGE": ""}) is None


def test_main_refuses_before_doing_anything(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("QSTUDIO_IMAGE", "worker-sim")
    monkeypatch.setattr(start, "schema_problem", lambda: pytest.fail("must refuse before touching the database"))
    assert start.main(["api"]) == 2
    assert "worker-sim.Dockerfile" in capsys.readouterr().err
