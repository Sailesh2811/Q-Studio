"""Owner decision 4 (Phase 2.5, after M7): a metrics alert whose series names were never seen in the metrics store is
"unverified", never "ok"; /api/health counts them; `qstudio alerts verify-metrics --metrics-url URL` confirms each
alert's series and labels after warm-up and records pass/fail per alert in meta (ops:alerts:metrics_verified)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api import ops
from qstudio_api.store import SqliteStore


@pytest.fixture
def store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(str(tmp_path / "m.db"))


def _metrics_alerts() -> list[ops.Alert]:
    return [a for a in ops.load() if a.source == "metrics"]


def test_an_unverified_metrics_alert_is_never_ok(store: SqliteStore) -> None:
    src = ops.Sources(store)
    alerts = _metrics_alerts()
    assert alerts
    for value in (0.0, None):  # below its threshold, or no data
        for r in ops.evaluate_all(src, alerts, metrics=lambda expr, v=value: v):
            assert r.state == "unverified", (r.alert.id, value, r.state)
    # A breach still breaches (the series exists if it has a value): an unverified alert is never silenced.
    r = ops.evaluate_all(src, alerts[:1], metrics=lambda expr: 1e12)[0]
    assert r.state == "breaching" and r.detail.get("unverified") is True
    # Probe and external alerts are not affected.
    assert all(r.state != "unverified" for r in ops.evaluate_all(src, [a for a in ops.load() if a.source != "metrics"], metrics=lambda e: 0.0))


def test_once_verified_it_is_judged_normally(store: SqliteStore) -> None:
    alerts = _metrics_alerts()
    ops.record_verification(store, {a.id: {"ok": True} for a in alerts}, url="http://vm", now=5.0)
    assert {r.state for r in ops.evaluate_all(ops.Sources(store), alerts, metrics=lambda e: 0.0)} == {"ok"}
    ops.record_verification(store, {alerts[0].id: {"ok": False, "detail": "no series"}}, url="http://vm", now=6.0)
    states = {r.alert.id: r.state for r in ops.evaluate_all(ops.Sources(store), alerts, metrics=lambda e: 0.0)}
    assert states[alerts[0].id] == "unverified" and all(states[a.id] == "ok" for a in alerts[1:])


def test_the_evaluator_never_resolves_on_unverified(store: SqliteStore) -> None:
    a = _metrics_alerts()[0]
    sent: list[dict[str, Any]] = []
    value = [1e12]
    ev = ops.Evaluator(store, alerts=[a], now=lambda: 10_000.0, metrics=lambda e: value[0], send=lambda b: (sent.append(b), (True, "ok"))[1])
    ev.tick()
    ev.tick()
    if a.for_s:
        ev.now = lambda: 10_000.0 + a.for_s + 1
        ev.tick()
    assert [b["state"] for b in sent] == ["firing"]
    value[0] = 0.0
    ev.tick()  # unverified, not ok: no resolution
    assert [b["state"] for b in sent] == ["firing"]
    assert json.loads(store.meta(ops.META_STATE))[a.id]["state"] == "firing"


def test_health_counts_the_unverified_alerts(store: SqliteStore) -> None:
    n = len(_metrics_alerts())
    assert ops.unverified_count(store) == n
    ops.record_verification(store, {a.id: {"ok": True} for a in _metrics_alerts()[:2]}, url="http://vm", now=1.0)
    assert ops.unverified_count(store) == n - 2
    from qstudio_api.main import app

    ds = TestClient(app).get("/health").json()["data_safety"]
    assert isinstance(ds["alerts_unverified"], int) and ds["alerts_unverified"] >= 0
    assert "alerts_unverified" not in ds["alerts"]  # a count, not an alert condition (a go/no-go item instead)


class FakeVM:
    """A VictoriaMetrics /api/v1/query that knows some series (name -> label names)."""

    def __init__(self, series: dict[str, set[str]]) -> None:
        self.series = series
        self.queries: list[str] = []

    def get(self, url: str, params: dict[str, str], timeout: float) -> Any:
        q = params["query"]
        self.queries.append(q)
        result: list[dict[str, Any]] = []
        m = re.fullmatch(r'count\(\{__name__="([^"]+)"(?:, ([a-z_]+)!="")?\}\)', q)
        if m:
            name, label = m[1], m[2]
            if name in self.series and (label is None or label in self.series[name]):
                result = [{"metric": {}, "value": [0, "3"]}]
        body = {"status": "success", "data": {"resultType": "vector", "result": result}}

        class R:
            status_code = 200

            def raise_for_status(self) -> None:
                pass

            def json(self) -> Any:
                return body

        return R()


def _all_series() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for a in _metrics_alerts():
        for name, labels in ops.series_in(str(a.expr)):
            out.setdefault(name, set()).update(labels)
    return out


def test_series_are_read_from_the_expressions() -> None:
    got = dict(ops.series_in('histogram_quantile(0.95, sum by (le) (rate({__name__="qstudio.http.duration_bucket", http_request_method="GET"}[5m])))'))
    assert got == {"qstudio.http.duration_bucket": {"http_request_method", "le"}}
    assert dict(ops.series_in('max({__name__="qstudio.breaker.state"})')) == {"qstudio.breaker.state": set()}


def test_verify_metrics_passes_when_every_series_exists_and_records_it(store: SqliteStore, capsys: pytest.CaptureFixture[str]) -> None:
    vm = FakeVM(_all_series())
    code = ops.main(["alerts", "verify-metrics", "--metrics-url", "http://vm:8428"], sources=ops.Sources(store), client=vm)
    out = capsys.readouterr().out
    assert code == 0, out
    rec = json.loads(store.meta(ops.META_METRICS_VERIFIED))
    assert rec["url"] == "http://vm:8428" and set(rec["alerts"]) == {a.id for a in _metrics_alerts()}
    assert all(v["ok"] for v in rec["alerts"].values())
    assert ops.unverified_count(store) == 0 and "pass" in out


def test_verify_metrics_fails_an_alert_whose_series_or_label_is_missing(store: SqliteStore, capsys: pytest.CaptureFixture[str]) -> None:
    series = _all_series()
    series.pop("qstudio.queue.reaped")  # never emitted (no reap yet), or a different name in the store
    series["qstudio.http.duration_count"].discard("http_response_status_code")  # the label is named differently
    vm = FakeVM(series)
    code = ops.main(["alerts", "verify-metrics", "--metrics-url", "http://vm:8428", "--json"], sources=ops.Sources(store), client=vm)
    rows = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert code == 1
    assert not rows["worker-lease-reaps"]["ok"] and "qstudio.queue.reaped" in rows["worker-lease-reaps"]["detail"]
    assert not rows["api-error-spike"]["ok"] and "http_response_status_code" in rows["api-error-spike"]["detail"]
    assert rows["auth-failure-spike"]["ok"]
    rec = json.loads(store.meta(ops.META_METRICS_VERIFIED))["alerts"]
    assert rec["worker-lease-reaps"]["ok"] is False
    assert ops.unverified_count(store) == 2


def test_verify_metrics_needs_a_url(store: SqliteStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QSTUDIO_METRICS_URL", raising=False)
    assert ops.main(["alerts", "verify-metrics"], sources=ops.Sources(store)) == 2
