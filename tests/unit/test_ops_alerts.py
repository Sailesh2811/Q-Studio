"""Phase 2.5 M7: the operations alert catalogue (config/alerts.yaml), its probes, the evaluator and delivery,
the runbooks, the scheduler's health entry and the production settings for alert delivery."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import pytest
from redis_fake import FakeRedis

from qstudio_api import backup, ledger_check, ops, settings
from qstudio_api.batteries import Batteries
from qstudio_api.jobs import RedisJobs
from qstudio_api.lifecycle import LoopBeats
from qstudio_api.store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
RUNBOOKS = ROOT / "docs" / "operations" / "runbooks"
#: Runbooks that are not one alert's: the index, and the M6 disaster-recovery runbook (linked by key-compromise.md).
NOT_ALERT_RUNBOOKS = {"README.md", "disaster-recovery.md"}


@pytest.fixture
def store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(str(tmp_path / "ops.db"))


def _alert(**kw: Any) -> ops.Alert:
    base = {"id": "t", "severity": "warning", "summary": "s", "source": "probe", "comparison": ">", "threshold": 5.0, "for_s": 0.0, "runbook": "docs/operations/runbooks/queue-backlog.md", "probe": "queue_depth_max"}
    return ops.Alert(**{**base, **kw})


# -- the catalogue and the runbooks ------------------------------------------------------------------------------


def test_the_catalogue_is_valid_and_covers_the_m7_list() -> None:
    alerts = ops.load()
    ids = {a.id for a in alerts}
    # The alerts the M7 brief lists: outage, error spike, queue backlog/oldest job, spend (QPU, model), ledger drift,
    # backup stale and failed, certificate expiry, key rotation, auth anomalies, provider degradation, scheduler
    # loop stalled, worker lease reaps / dead letters.
    assert ids >= {
        "api-down", "api-error-spike", "queue-backlog", "queue-oldest-job", "qpu-spend-spike", "ledger-drift",
        "backup-stale", "backup-failed", "tls-certificate-expiry", "key-rotation-due", "auth-failure-spike", "provider-breaker-open",
        "scheduler-loop-stalled", "worker-lease-reaps", "dead-letters",
    }
    for a in alerts:
        assert a.severity in ops.SEVERITIES and a.source in ops.SOURCES and a.runbook and a.for_s >= 0


def test_every_alert_has_a_runbook_that_names_it_and_every_runbook_names_its_alerts() -> None:
    alerts = ops.load()
    by_runbook: dict[str, set[str]] = {}
    for a in alerts:
        path = ROOT / a.runbook
        assert path.is_file(), f"{a.id}: runbook {a.runbook} does not exist"
        by_runbook.setdefault(path.name, set()).add(a.id)
    ids = {a.id for a in alerts}
    files = sorted(p.name for p in RUNBOOKS.glob("*.md"))
    for name in files:
        text = (RUNBOOKS / name).read_text()
        if name in NOT_ALERT_RUNBOOKS:
            continue
        head = text.splitlines()[:6]
        alerts_line = next((line for line in head if line.startswith("Alerts:")), None)
        assert alerts_line, f"{name}: no 'Alerts:' line under the title"
        named = set(re.findall(r"`([a-z0-9-]+)`", alerts_line))
        assert named <= ids, f"{name} names unknown alert(s): {sorted(named - ids)}"
        assert named == by_runbook.get(name, set()), f"{name}: Alerts line {sorted(named)} but the catalogue points {sorted(by_runbook.get(name, set()))} here"
        assert any(line.startswith("Last exercised:") for line in head), f"{name}: no 'Last exercised:' line"
        for section in ("## Symptoms", "## Checks", "## Fix", "## Verify", "## Escalate"):
            assert section in text, f"{name}: no {section!r} section"
    # The common incidents of the M7 brief each have a runbook.
    for name in ("api-down", "scheduler-down", "worker-stuck", "queue-backlog", "spend-spike", "ledger-drift", "backup-stale", "backup-failed",
                 "provider-outage", "auth-anomaly", "disk-full", "bad-deploy", "key-compromise"):
        assert f"{name}.md" in files
    assert "disaster-recovery.md" in (RUNBOOKS / "key-compromise.md").read_text()


def test_a_broken_catalogue_or_override_is_refused(tmp_path: Path) -> None:
    assert ops.validate({"alerts": [{"id": "x", "severity": "loud", "source": "probe", "probe": "nope", "comparison": "=", "threshold": "a", "for_s": 0, "summary": "", "runbook": "x.md"}]})
    with pytest.raises(ValueError, match="unknown alert"):
        ops.load(env={"QSTUDIO_ALERT_THRESHOLDS": "no-such-alert=3"})
    assert {a.id: a.threshold for a in ops.load(env={"QSTUDIO_ALERT_THRESHOLDS": "queue-backlog=100"})}["queue-backlog"] == 100


# -- probes ------------------------------------------------------------------------------------------------------


def test_backup_probes_fire_when_stale_or_failed(store: SqliteStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QSTUDIO_BACKUP_DIR", str(tmp_path / "b"))
    monkeypatch.setenv("QSTUDIO_BACKUP_KEY", "x" * 44)
    now = time.time()
    src = ops.Sources(store, now=lambda: now)
    assert ops.p_backup_age_h(src) is None  # configured, never backed up: the 30-minute startup grace (decision 6)
    assert ops.p_backup_age_h(ops.Sources(store, now=lambda: now + 31 * 60)) == 9999.0  # then stale
    store.set_meta(backup.META_LAST, json.dumps({"id": "b1", "finished": now - 9 * 3600}))
    store.set_meta(backup.META_ATTEMPT, json.dumps({"ok": False, "ts": now - 60, "error": "bucket unreachable"}))
    res = {r.alert.id: r for r in ops.evaluate_all(src, only=None) if r.alert.id in ("backup-stale", "backup-failed")}
    assert res["backup-stale"].state == "breaching" and res["backup-stale"].value == 9.0
    assert res["backup-failed"].state == "breaching" and res["backup-failed"].detail["error"] == "bucket unreachable"
    store.set_meta(backup.META_LAST, json.dumps({"id": "b2", "finished": now - 600}))
    store.set_meta(backup.META_ATTEMPT, json.dumps({"ok": True, "ts": now - 600}))
    assert {r.alert.id: r.state for r in ops.evaluate_all(src) if r.alert.id.startswith("backup")} == {"backup-stale": "ok", "backup-failed": "ok"}


def test_ledger_drift_probe_fires_on_injected_drift(store: SqliteStore) -> None:
    t0 = time.time() - 5 * 3600
    bat = Batteries(store)
    store.execute("INSERT INTO battery_periods (org_id, start, done) VALUES (?, ?, ?)", ("o-a", t0, t0))
    bat.write("o-a", 50_000_000, "recharge", meta={"plan": "free", "period_start": t0}, ts=t0)
    bat.write("o-a", -100_000, "drain", run_id="r-1", ts=t0 + 60)
    src = ops.Sources(store)
    assert ops.p_ledger_drift_findings(src) is None  # never checked
    assert ledger_check.reconcile(store)["ok"]
    assert ops.p_ledger_drift_findings(src) == 0.0
    store.execute("UPDATE battery_ledger SET delta = delta - 1 WHERE run_id = 'r-1'")
    assert not ledger_check.reconcile(store)["ok"]
    assert ops.evaluate(next(a for a in ops.load() if a.id == "ledger-drift"), src).state == "breaching"


def test_queue_probes_read_depth_age_workers_and_dead_letters(store: SqliteStore) -> None:
    now = [1_000_000.0]
    fake = FakeRedis(clock=lambda: now[0])
    api = RedisJobs("redis://fake", client=fake, worker_id="api-1")
    for i in range(3):
        fake.lpush("qstudio:queue:sim", json.dumps({"run_id": f"r{i}", "enqueued": now[0] - 900 + i, "kind": "sim", "attempt": 1}))
    src = ops.Sources(store, api, now=lambda: now[0])
    assert ops.p_queue_depth_max(src) == 3.0
    assert ops.p_queue_oldest_age_s(src) == 900.0
    assert ops.p_sim_workers_missing(src) == 1.0  # nobody takes the sim queue
    worker = RedisJobs("redis://fake", client=fake, worker_id="w-1")
    worker.kinds = ["sim", "loop", "sweep"]
    worker.beat(None)
    assert ops.p_sim_workers_missing(src) == 0.0
    assert ops.p_dead_letters_24h(src) == 0.0
    worker.dead_letter({"run_id": "r9", "kind": "sim", "attempt": 3}, "delivered 3 attempt(s)")
    fake._data["qstudio:queue:dead"][0] = json.dumps({**json.loads(fake._data["qstudio:queue:dead"][0]), "dead": now[0] - 10})
    assert ops.p_dead_letters_24h(src) == 1.0
    assert ops.dead_letters(src)[0]["run_id"] == "r9"
    from qstudio_api.jobs import lease_seconds

    advance = lease_seconds() + 1
    now[0] += advance  # the worker's liveness record expires (one lease; 120 s by default)
    assert ops.p_sim_workers_missing(src) == 1.0
    snap = ops.queue_snapshot(src)
    assert snap["queues"]["sim"] == {"depth": 3, "oldest_age_s": 900.0 + advance} and snap["dead_letters"] == 1




def test_scheduler_loop_and_key_rotation_probes(store: SqliteStore, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    loops = LoopBeats(clock=lambda: clock[0], grace_s=60)
    with loops.tick("backup", 300):
        pass
    src = ops.Sources(store, loops=loops)
    assert ops.p_scheduler_loops_stalled(src) == 0.0
    clock[0] += 2 * 300 + 61
    assert ops.p_scheduler_loops_stalled(src) == 1.0 and src.detail["stalled"] == ["backup"]
    assert ops.p_scheduler_loops_stalled(ops.Sources(store)) is None  # a CLI shell has no loops: no data
    assert ops.p_key_rotation_age_days(src) is None
    monkeypatch.setenv("QSTUDIO_KEY_ROTATED_ON", "QSTUDIO_SECRET_KEY=2026-01-01,GROQ_API_KEY=2026-10-01")
    days = ops.p_key_rotation_age_days(ops.Sources(store, now=lambda: 1_793_491_200.0))  # 2026-11-01 UTC
    assert days == 304.0


def test_metrics_alerts_query_the_metrics_store() -> None:
    class Client:
        def __init__(self, body: dict[str, Any]) -> None:
            self.body, self.calls = body, []

        def get(self, url: str, params: Any, timeout: float) -> Any:
            self.calls.append((url, params))
            body = self.body

            class R:
                def raise_for_status(self) -> None:
                    pass

                def json(self) -> Any:
                    return body

            return R()

    c = Client({"data": {"result": [{"value": [0, "0.02"]}, {"value": [0, "0.09"]}]}})
    assert ops.metrics_query("x", url="http://vm:8428", client=c) == 0.09 and c.calls[0][0] == "http://vm:8428/api/v1/query"
    assert ops.metrics_query("x", url="http://vm:8428", client=Client({"data": {"result": []}})) is None
    assert ops.metrics_query("x", url="") is None


# -- the evaluator and delivery ---------------------------------------------------------------------------------


def test_an_alert_fires_after_its_duration_is_delivered_once_and_resolves(store: SqliteStore) -> None:
    now = [1000.0]
    depth = [10.0]
    sent: list[dict[str, Any]] = []
    ok = [False]

    def send(body: dict[str, Any]) -> tuple[bool, str]:
        sent.append(body)
        return ok[0], "answered 200" if ok[0] else "ConnectError"

    ops.PROBES["_test_depth"] = lambda src: depth[0]
    try:
        a = _alert(id="queue-backlog", probe="_test_depth", for_s=120)
        ev = ops.Evaluator(store, alerts=[a], now=lambda: now[0], send=send)
        assert ev.tick() == [] and json.loads(store.meta(ops.META_STATE))["queue-backlog"]["state"] == "pending"
        now[0] += 60
        assert ev.tick() == []
        now[0] += 61
        out = ev.tick()  # fires; the webhook is down: not delivered, tried again next pass
        assert [b["state"] for b in out] == ["firing"] and not out[0]["delivered"]
        ok[0] = True
        now[0] += 60
        out = ev.tick()
        assert [b["state"] for b in out] == ["firing"] and out[0]["delivered"] and out[0]["alert"] == "queue-backlog"
        assert "Runbook: docs/operations/runbooks/queue-backlog.md" in out[0]["text"]
        now[0] += 60
        assert ev.tick() == []  # still firing: no second page
        ops.PROBES["_test_depth"] = lambda src: None
        assert ev.tick() == []  # no data never resolves a firing alert
        assert json.loads(store.meta(ops.META_STATE))["queue-backlog"]["state"] == "firing"
        ops.PROBES["_test_depth"] = lambda src: 1.0
        out = ev.tick()
        assert [b["state"] for b in out] == ["resolved"]
        assert json.loads(store.meta(ops.META_STATE))["queue-backlog"]["state"] == "ok"
        assert json.loads(store.meta(ops.META_LAST_EVAL))["ts"] == now[0]
    finally:
        ops.PROBES.pop("_test_depth", None)


def test_the_webhook_is_signed_and_verifiable() -> None:
    import hashlib
    import hmac

    def verify_signature(secret: str, body: bytes, header: str, now: float, tolerance_s: float) -> bool:
        parts = dict(p.split("=", 1) for p in header.split(","))
        good = hmac.new(secret.encode(), f"{parts['t']}.".encode() + body, hashlib.sha256).hexdigest()
        return abs(now - int(parts["t"])) <= tolerance_s and hmac.compare_digest(good, parts["v1"])

    got: dict[str, Any] = {}

    def post(url: str, content: str, headers: dict[str, str], timeout: float) -> Any:
        got.update(url=url, content=content, headers=headers)

        class R:
            status_code = 204

        return R()

    res = ops.Result(_alert(id="backup-stale", severity="critical", threshold=8), "breaching", 9.5)
    ok, why = ops.deliver(ops.payload(res, "firing", 1_700_000_000), url="https://hooks.example/abc", secret="s" * 40, post=post)
    assert ok and why == "answered 204"
    assert verify_signature("s" * 40, got["content"].encode(), got["headers"]["X-Qstudio-Signature"], now=1_700_000_000 + 1, tolerance_s=10**10)
    body = json.loads(got["content"])
    assert body["alert"] == "backup-stale" and body["state"] == "firing" and body["severity"] == "critical" and body["value"] == 9.5
    assert ops.deliver(body, url="", secret="")[0] is False


def test_the_cli_check_exits_1_when_an_alert_breaches(store: SqliteStore, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QSTUDIO_BACKUP_DIR", str(tmp_path / "b"))
    monkeypatch.setenv("QSTUDIO_BACKUP_KEY", "x" * 44)
    backup.mark_started(store, time.time() - 3600)  # a deploy an hour old that never backed up: past the grace
    src = ops.Sources(store)
    assert ops.main(["alerts", "check", "--only", "backup-stale"], sources=src) == 1
    assert "breaching" in capsys.readouterr().out
    store.set_meta(backup.META_LAST, json.dumps({"id": "b2", "finished": time.time()}))
    assert ops.main(["alerts", "check", "--only", "backup-stale", "--json"], sources=src) == 0
    assert json.loads(capsys.readouterr().out)[0]["state"] == "ok"
    assert ops.main(["queue", "status"], sources=src) == 0 and "source: database" in capsys.readouterr().out
    assert ops.main(["alerts", "list"], sources=src) == 0 and "api-down" in capsys.readouterr().out


# -- /health and the production settings --------------------------------------------------------------------------


def test_scheduler_health_reports_a_dead_scheduler(store: SqliteStore) -> None:
    now = 10_000.0
    assert "alert" not in ops.scheduler_health(store, now)  # no scheduler ever ran here
    store.set_meta("leader:scheduler", json.dumps({"holder": "h", "expires": now + 20}))
    store.set_meta(ops.META_LAST_EVAL, json.dumps({"ts": now - 30}))
    assert "alert" not in ops.scheduler_health(store, now)
    assert ops.scheduler_health(store, now + 100)["alert"] == "scheduler_down"  # lock expired 80 s ago
    store.set_meta("leader:scheduler", json.dumps({"holder": "h", "expires": now + 10_000}))
    assert ops.scheduler_health(store, now + 400)["alert"] == "scheduler_down"  # the alerts loop stopped


def test_health_lists_the_scheduler_entry() -> None:
    from fastapi.testclient import TestClient

    from qstudio_api.main import app

    ds = TestClient(app).get("/health").json()["data_safety"]
    assert "scheduler" in ds and "leader" in ds["scheduler"]


def _prod(**extra: str) -> dict[str, str]:
    return {"QSTUDIO_ENV": "production", "QSTUDIO_ROLE": "scheduler", **extra}


def _problems(env: dict[str, str], role: str = "scheduler") -> dict[str, str]:
    return {name: sev for name, _msg, _fix, sev in settings.alert_problems(env, role)}


def test_production_refuses_no_webhook_and_a_bad_one() -> None:
    # Owner decision 1 (was a warning in M7): see test_alert_delivery_required.py for the override.
    assert _problems(_prod()) == {"QSTUDIO_ALERT_WEBHOOK_URL": settings.ERROR}
    assert _problems(_prod(), role="api") == {}
    assert _problems(_prod(QSTUDIO_ALERT_WEBHOOK_URL="http://hooks.example/x")) == {"QSTUDIO_ALERT_WEBHOOK_URL": settings.ERROR, "QSTUDIO_ALERT_WEBHOOK_SECRET": settings.WARNING}
    assert _problems(_prod(QSTUDIO_ALERT_WEBHOOK_URL="https://hooks.example/x", QSTUDIO_ALERT_WEBHOOK_SECRET="k" * 48)) == {}
    assert _problems(_prod(QSTUDIO_ALERTS="off")) == {"QSTUDIO_ALERTS": settings.ERROR}
    assert _problems(_prod(QSTUDIO_ALERT_WEBHOOK_URL="https://hooks.example/x", QSTUDIO_ALERT_WEBHOOK_SECRET="k" * 48, QSTUDIO_ALERT_THRESHOLDS="queue-backlog=x", QSTUDIO_KEY_ROTATED_ON="A=yesterday")) == {
        "QSTUDIO_ALERT_THRESHOLDS": settings.ERROR, "QSTUDIO_KEY_ROTATED_ON": settings.ERROR}
