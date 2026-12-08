"""Owner decision 2 (Phase 2.5, after M7): a platform-wide cap on queued runs with a fair share per org.

Rule (backpressure.py): the platform holds at most ``cap`` queued runs; one org at most
``max(per_org_floor, floor(share × (cap − queued by the other orgs)))``. Full: 429 ``queue_full`` with
``Retry-After``. Admission stays atomic (BT-10): the queued row is written in the transaction that counts.
"""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from qstudio_api import backpressure, ops
from qstudio_api.backpressure import QueueCap
from qstudio_api.main import app, runs, store

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[2]
GRAPH = {
    "schema": "qstudio-graph/v0.2",
    "name": "GHZ",
    "nodes": [{"id": "ghz", "type": "ghz", "params": {"n": 2}}, {"id": "m", "type": "measure", "params": {}}],
    "edges": [{"id": "ghz.out->m.in", "source": "ghz", "sourcePort": "out", "target": "m", "targetPort": "in", "kind": "measure"}],
}


def C(cap: int, floor: int = 2, share: float = 0.5) -> QueueCap:
    return QueueCap(cap=cap, per_org_floor=floor, share=share, retry_after_s=10, alert_ratio=0.8)


# -- the rule ----------------------------------------------------------------------------------------------------


def test_the_fair_share_rule() -> None:
    c = C(20)
    assert c.org_limit(0) == 10  # alone: half the queue
    assert c.org_limit(10) == 5  # another org holds 10: half of the 10 left
    assert c.org_limit(19) == 2  # nearly full: the floor still lets a small org in ...
    assert backpressure.decide(c, 20, 0) is not None  # ... until the platform cap itself is reached
    assert backpressure.decide(c, 19, 0) is None
    full = backpressure.decide(c, 20, 3)
    assert full is not None and full.detail["code"] == "queue_full" and full.detail["scope"] == "platform" and full.status == 429
    share = backpressure.decide(c, 12, 10)
    assert share is not None and share.detail["scope"] == "org" and "fair share" in share.detail["message"] and share.detail["retry_after_s"] == 10
    batch = backpressure.decide(c, 0, 0, new_runs=11)
    assert batch is not None and "at most 10" in batch.detail["message"]


def test_two_orgs_flooding_settle_at_a_third_each() -> None:
    c = C(30, floor=1)
    held = {"a": 0, "b": 0}
    for _ in range(100):
        for org in ("a", "b"):
            if backpressure.decide(c, sum(held.values()), held[org]) is None:
                held[org] += 1
    assert held == {"a": 10, "b": 10}  # neither takes every slot
    third = 0
    while backpressure.decide(c, sum(held.values()) + third, third) is None:
        third += 1
    assert third >= 5  # a third org still finds room


def test_the_config_is_read_and_can_be_overridden(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    doc = yaml.safe_load((ROOT / "config" / "slo.yaml").read_text())
    assert not backpressure.validate(doc)
    monkeypatch.delenv("QSTUDIO_QUEUE_CAP", raising=False)
    c = backpressure.load()
    assert c is not None and c.cap == doc["queue"]["cap"] and c.alert_ratio == 0.8
    monkeypatch.setenv("QSTUDIO_QUEUE_CAP", "7")
    assert backpressure.load().cap == 7  # type: ignore[union-attr]
    monkeypatch.setenv("QSTUDIO_QUEUE_CAP", "off")
    assert backpressure.load() is None
    bad = tmp_path / "slo.yaml"
    bad.write_text(yaml.safe_dump({"queue": {"cap": 0, "per_org_floor": 1, "share": 2, "retry_after_s": 10, "alert_ratio": 0.8}}))
    monkeypatch.setenv("QSTUDIO_SLO_CONFIG", str(bad))
    monkeypatch.delenv("QSTUDIO_QUEUE_CAP")
    with pytest.raises(ValueError, match="queue.cap"):
        backpressure.load()


# -- through the API -----------------------------------------------------------------------------------------------


@pytest.fixture
def capped(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Dev sign-in, Batteries off, queued runs stay queued (no worker takes them), an empty queue to start with."""
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setattr(runs.jobs, "submit", lambda *a, **k: None)
    store.execute("UPDATE runs SET status = 'cancelled' WHERE status = 'queued'")

    def set_cap(cap: int) -> None:
        monkeypatch.setenv("QSTUDIO_QUEUE_CAP", str(cap))

    yield set_cap
    store.execute("UPDATE runs SET status = 'cancelled' WHERE status = 'queued'")


def login() -> dict[str, str]:
    body = client.post("/auth/dev/login", json={"email": f"q-{uuid.uuid4().hex[:8]}@example.com"}).json()
    return {"Authorization": f"Bearer {body['token']}"}


def start(h: dict[str, str]) -> Any:
    return client.post("/runs", json={"graph": GRAPH, "backends": ["aer_shots"], "no_cache": True}, headers=h)


def queued(org_h: dict[str, str] | None = None) -> int:
    if org_h is None:
        return int(store.query("SELECT COUNT(*) AS n FROM runs WHERE status = 'queued'")[0]["n"])
    org = client.get("/me", headers=org_h).json()["org_id"]
    return int(store.query("SELECT COUNT(*) AS n FROM runs WHERE status = 'queued' AND org_id = ?", (org,))[0]["n"])


def test_per_org_cap_answers_429_with_retry_after(capped: Any) -> None:
    capped(10)  # alone: max(2, 0.5 x 10) = 5
    h = login()
    codes = [start(h).status_code for _ in range(5)]
    assert codes == [200] * 5
    r = start(h)
    assert r.status_code == 429 and r.headers["Retry-After"] == "10"
    d = r.json()["detail"]
    assert d["code"] == "queue_full" and d["scope"] == "org" and "Try again in about 10 s" in d["message"]
    assert queued(h) == 5  # nothing was queued past the share


def test_global_cap(capped: Any) -> None:
    capped(4)  # each org max(2, ...) ; two orgs fill it
    a, b, c = login(), login(), login()
    assert [start(a).status_code for _ in range(2)] == [200, 200]
    assert [start(b).status_code for _ in range(2)] == [200, 200]
    r = start(c)
    assert r.status_code == 429 and r.json()["detail"]["scope"] == "platform" and r.headers["Retry-After"] == "10"
    assert queued() == 4


def test_fairness_under_contention_two_orgs_flooding(capped: Any) -> None:
    capped(12)
    a, b = login(), login()
    out: dict[str, list[int]] = {"a": [], "b": []}

    def flood(name: str, h: dict[str, str]) -> None:
        for _ in range(12):
            out[name].append(start(h).status_code)

    ts = [threading.Thread(target=flood, args=(n, h)) for n, h in (("a", a), ("b", b))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(120)
    qa, qb = queued(a), queued(b)
    assert qa + qb <= 12
    assert qa <= 6 and qb <= 6, (qa, qb)  # neither took every slot (alone each could take 6)
    assert min(qa, qb) >= 3, (qa, qb)  # both got in
    assert 429 in out["a"] and 429 in out["b"]
    c = login()
    assert start(c).status_code == 200  # a third org still finds room


def test_recovery_when_the_queue_drains(capped: Any) -> None:
    capped(4)
    a, b = login(), login()
    for h in (a, a, b, b):
        assert start(h).status_code == 200
    late = login()
    assert start(late).status_code == 429
    store.execute("UPDATE runs SET status = 'running' WHERE status = 'queued'")  # workers took them
    assert start(late).status_code == 200
    store.execute("UPDATE runs SET status = 'succeeded' WHERE status = 'running'")


def test_admission_stays_atomic_at_the_last_slot(capped: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two orgs pass the early check together for the last slot; the write's transaction admits only one."""
    capped(3)
    a, b, c = login(), login(), login()
    assert [start(a).status_code for _ in range(2)] == [200, 200]  # 2 of 3 queued; one slot left
    barrier = threading.Barrier(2)
    real = backpressure.precheck

    def held(*args: Any, **kw: Any) -> None:
        real(*args, **kw)
        try:
            barrier.wait(timeout=3)
        except threading.BrokenBarrierError:
            pass

    monkeypatch.setattr(backpressure, "precheck", held)
    results: list[Any] = [None, None]

    def go(i: int, h: dict[str, str]) -> None:
        results[i] = start(h)

    ts = [threading.Thread(target=go, args=(i, h)) for i, h in enumerate((b, c))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    codes = sorted(r.status_code for r in results)
    assert queued() <= 3, f"{queued()} queued with a cap of 3"
    assert codes == [200, 429], [r.text for r in results]
    refused = next(r for r in results if r.status_code == 429)
    assert refused.json()["detail"]["code"] == "queue_full" and refused.headers.get("Retry-After") == "10"


def test_checked_runs_are_refused_at_once_too(capped: Any) -> None:
    capped(2)
    h = login()
    assert start(h).status_code == 200 and start(h).status_code == 200
    r = client.post("/runs", json={"graph": GRAPH, "backends": ["aer_shots"], "no_cache": True, "checks": True}, headers=login())
    assert r.status_code == 429 and r.json()["detail"]["code"] == "queue_full"


# -- the alert ------------------------------------------------------------------------------------------------------


def test_the_queue_near_full_alert_fires_at_80_percent(capped: Any) -> None:
    capped(10)
    alert = next(a for a in ops.load() if a.id == "queue-near-full")
    assert alert.threshold == 0.8 and alert.comparison == ">=" and alert.runbook == "docs/operations/runbooks/queue-full.md"
    src = ops.Sources(store, now=time.time)
    hs = [login() for _ in range(4)]
    for h in hs[:3]:
        start(h), start(h)
    assert ops.evaluate(alert, src).state == "ok"  # 6 / 10
    start(hs[3]), start(hs[3])
    r = ops.evaluate(alert, src)
    assert r.state == "breaching" and r.value == 0.8
