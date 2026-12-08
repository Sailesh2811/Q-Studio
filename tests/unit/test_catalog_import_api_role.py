"""The curated dataset catalog (templates/datasets) reaches the marketplace on every deployment shape, for every
account and plan: the scheduler imports it as the leader, and so does a deployment with only the API service (role
``api``, no scheduler), once, under a database lock so two processes never import it twice."""

from __future__ import annotations

from typing import Any

import pytest

from qstudio_api import main
from qstudio_api.leader import Leadership


@pytest.mark.parametrize(
    ("role", "seed", "expected"),
    [("all", "on", "leader"), ("scheduler", "on", "leader"), ("api", "on", "start"), ("worker", "on", None), ("api", "off", None), ("scheduler", "off", None)],
)
def test_who_imports_the_catalog(role: str, seed: str, expected: str | None) -> None:
    assert main.catalog_import_mode(role, {"QSTUDIO_SEED_CATALOG": seed}) == expected


def test_one_process_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(main.marketplace, "sync_seeds", lambda: calls.append(1) or {"synced": 0, "updated": 0, "skipped": []})
    other = Leadership(main.store, main.CATALOG_LOCK, ttl_s=600)
    assert other.try_acquire()
    try:
        main._sync_catalog()  # another process is importing: this one leaves it alone
        assert calls == []
    finally:
        other.release()
    main._sync_catalog()
    assert calls == [1]
    assert Leadership(main.store, main.CATALOG_LOCK).holder_now() is None  # released after the import


def test_every_account_sees_the_curated_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """No plan gate: a fresh account on the default plan lists the curated datasets."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    main.marketplace.sync_seeds()
    client = TestClient(main.app)
    token = client.post("/auth/dev/login", json={"email": "catalog-reader@example.com"}).json()["token"]
    res = client.get("/v1/marketplace", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200, res.text
    body: Any = res.json()
    items = body["items"] if isinstance(body, dict) else body
    assert len(items) >= 20
