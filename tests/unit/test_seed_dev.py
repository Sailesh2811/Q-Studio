"""seed-dev (Phase 1.9 M8): demo data for development only, removable, refused in production."""

from __future__ import annotations

import pytest

from qstudio_api import seed_dev
from qstudio_api.main import store


def test_refused_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    assert seed_dev.main(["--artifacts", "1"]) == 2
    with pytest.raises(seed_dev.Refused):
        seed_dev.seed(artifacts=1)


def test_seeds_through_the_services_and_removes_exactly_that(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_ENV", "development")
    before = store.query("SELECT COUNT(*) AS n FROM artifacts", ())[0]["n"]
    made = seed_dev.seed(org="seed-test", projects=1, artifacts=30, listings=5)
    assert made == {"projects": 1, "workflows": 4, "artifacts": 30, "listings": 5}
    assert store.query("SELECT COUNT(*) AS n FROM artifacts", ())[0]["n"] == before + 30
    gone = seed_dev.remove(org="seed-test")
    assert gone["artifacts"] == 30 and gone["projects"] == 1 and gone["listings"] == 5
    assert store.query("SELECT COUNT(*) AS n FROM artifacts", ())[0]["n"] == before
    assert not store.query("SELECT 1 FROM projects WHERE org_id = 'seed-test'", ())
