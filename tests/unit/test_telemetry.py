"""Phase 1.5 M5: telemetry is off by default; logs can be structured JSON."""

from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from qstudio_api import telemetry
from qstudio_api.main import app
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig, Runner


def test_json_log_lines_carry_the_trace() -> None:
    fmt = telemetry.JsonFormatter()
    record = logging.LogRecord("qstudio.worker", logging.INFO, __file__, 1, "run %s done", ("r1",), None)
    record.run_id = "r1"
    out = json.loads(fmt.format(record))
    assert out["msg"] == "run r1 done" and out["run_id"] == "r1" and "trace_id" not in out
    provider = TracerProvider()
    with provider.get_tracer("t").start_as_current_span("s"):
        out = json.loads(fmt.format(record))
    assert len(out["trace_id"]) == 32 and len(out["span_id"]) == 16


def test_spans_for_requests_runs_and_stages(graph) -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace._TRACER_PROVIDER = None  # allow setting it once in this process
    trace._TRACER_PROVIDER_SET_ONCE._done = False
    trace.set_tracer_provider(provider)
    try:
        TestClient(app).get("/backends")
        Runner(get_build_factory().build(graph("two_stage_bridge")), RunConfig(backends=["aer_shots"])).run()
        names = [s.name for s in exporter.get_finished_spans()]
        assert "GET /backends" in names and "qstudio.run" in names and names.count("qstudio.stage") == 2
        stage = next(s for s in exporter.get_finished_spans() if s.name == "qstudio.stage")
        assert stage.attributes["qstudio.backend"] == "aer_shots"
    finally:
        trace._TRACER_PROVIDER = None
        trace._TRACER_PROVIDER_SET_ONCE._done = False


def test_the_phase_16_metrics_are_recorded(tmp_path) -> None:  # noqa: ANN001
    """Loop latency, queue wait per pool, compile-cache hits, sweep points, drain per feature (M11)."""
    import opentelemetry.metrics._internal as mi
    from opentelemetry import metrics
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from test_loops import h2
    from test_sweeps import SWEEP, rotations

    from qstudio_api.batteries import Batteries
    from qstudio_api.main import runs
    from qstudio_api.store import SqliteStore
    from qstudio_compile import compilers as cc

    reader = InMemoryMetricReader()
    mi._METER_PROVIDER = None
    mi._METER_PROVIDER_SET_ONCE._done = False
    metrics.set_meter_provider(MeterProvider(metric_readers=[reader]))
    try:
        cc.clear_cache()
        Runner(get_build_factory().build(h2(max_iters=5)), RunConfig(backends=["menos"])).run()
        Runner(get_build_factory().build(rotations().to_json()), RunConfig(backends=["menos"], sweep=SWEEP)).run()
        Runner(get_build_factory().build(rotations().to_json()), RunConfig(backends=["menos"], sweep=SWEEP)).run()  # compiles from the cache
        rid = TestClient(app).post("/runs", json={"graph": rotations().to_json(), "no_cache": True}).json()["run_id"]
        runs.wait(rid, 60)
        Batteries(SqliteStore(str(tmp_path / "b.db"))).write("o-1", -2500, "drain", meta={"feature": "sweep"})
        seen: dict[str, list] = {}
        for rm in reader.get_metrics_data().resource_metrics:
            for sm in rm.scope_metrics:
                for m in sm.metrics:
                    seen.setdefault(m.name, []).extend(m.data.data_points)
        assert seen["qstudio.loop.iteration.duration"][0].count >= 5
        assert {p.attributes["result"] for p in seen["qstudio.compile.cache"]} >= {"hit", "miss"}
        assert sum(p.value for p in seen["qstudio.sweep.points"] if p.attributes["source"] == "computed") >= 10
        assert seen["qstudio.sweep.points_per_second"][0].count >= 1
        assert {p.attributes["pool"] for p in seen["qstudio.queue.wait"]} >= {"sim"}
        assert any(p.attributes["feature"] == "sweep" and p.value == 2500 for p in seen["qstudio.batteries.drained"])
    finally:
        mi._METER_PROVIDER = None
        mi._METER_PROVIDER_SET_ONCE._done = False
