"""OpenTelemetry traces and metrics, and structured logs. Off unless configured.

* ``OTEL_EXPORTER_OTLP_ENDPOINT`` (e.g. ``http://otel-collector:4318``) turns
  on OTLP/HTTP export of traces and metrics; the standard ``OTEL_*`` variables
  apply. Without it the OpenTelemetry API stays a no-op and nothing leaves
  the process.
* ``QSTUDIO_LOG_JSON=1`` writes logs as one JSON object per line on stdout, with the
  trace and span ids of the current span. On by default with
  ``QSTUDIO_ENV=production`` (``QSTUDIO_LOG_JSON=0`` turns it off). JSON lines
  are redacted: ``Authorization``/``Project-Access-Token`` values, ``token=``
  and similar query values, URL passwords, and the value of every declared
  secret setting (settings.py) become ``[redacted]``.

What is recorded: a span per API request (method, route, status) and per run
and stage (``qstudio.run``, ``qstudio.stage``, from ``qstudio_exec``), the
histograms ``qstudio.http.duration``, ``qstudio.stage.duration``,
``qstudio.queue.wait`` (by worker pool) and ``qstudio.loop.iteration.duration``
(ms), ``qstudio.sweep.points_per_second``, and the counters ``qstudio.runs``
(by status and cache hit), ``qstudio.compile.cache`` (hit or miss),
``qstudio.sweep.points`` (computed, cached, resumed) and
``qstudio.batteries.drained`` (millionths, by feature). Never graph contents,
results or secrets.

Monitor (Phase 1.11 M6) adds: the W3C trace context is **extracted** from
incoming requests (``traceparent``), so a span started by the edge proxy or
a gateway continues here, and every traced response carries ``X-Trace-Id``;
``gateway_span`` starts the span of a request the service or instance
gateway forwards and gives the headers that carry it on; ``carrier`` /
``attach_carrier`` move it across the run queue to a worker. Metrics with an
``org`` label: ``qs_gateway_request_duration_ms`` (per service/instance,
``record_gateway``), ``qstudio.runs`` (``record_run``: org, backend, engine),
``qstudio.queue.wait`` and ``qstudio.batteries.drained`` (org). Requests to
``/health`` and to Monitor's own ingest are not traced (the ingest would
otherwise trace itself forever).
"""

from __future__ import annotations

import json
import logging
import qstudio_config
import re
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import metrics, trace
from opentelemetry.propagate import extract, inject

_configured = False
tracer = trace.get_tracer("qstudio.api")
meter = metrics.get_meter("qstudio.api")
http_ms = meter.create_histogram("qstudio.http.duration", unit="ms", description="API request duration")
runs_counter = meter.create_counter("qstudio.runs", description="Runs finished, by status")
queue_wait_ms = meter.create_histogram("qstudio.queue.wait", unit="ms", description="Time a run waited in its worker pool's queue, by pool")
drained = meter.create_counter("qstudio.batteries.drained", unit="1e-6 batteries", description="Batteries drained, by feature (simulation, loop, sweep, qpu, instance)")
gateway_ms = meter.create_histogram("qs_gateway_request_duration_ms", unit="ms", description="Requests through the service and instance gateways, by resource and status class")
#: Paths that are not traced: health probes, and Monitor's ingest (it would trace its own span uploads).
UNTRACED = ("/health", "/v1/platform/monitor/ingest")
#: The server span of the request being handled (``tag_org`` marks it even from inside a child span).
_request_span: ContextVar[Any] = ContextVar("qstudio_request_span", default=None)
#: The correlation id of the request (or of the run a worker executes for it): ``X-Request-Id`` (Phase 2.5 M7).
request_id_var: ContextVar[str | None] = ContextVar("qstudio_request_id", default=None)
#: The run a worker (or the checks thread) is working on; JSON log lines carry it.
run_id_var: ContextVar[str | None] = ContextVar("qstudio_run_id", default=None)


#: Credentials that may appear in a log line (a request line, a header dump, an exception message).
_REDACT = (
    (re.compile(r"(?i)\b(authorization|proxy-authorization)(\"?\s*[:=]\s*\"?)(bearer |basic |token )?[^\s\"',;]+"), r"\1\2\3[redacted]"),
    (re.compile(r"(?i)\b(project-access-token|x-api-key|x-qstudio-key|cookie)(\"?\s*[:=]\s*\"?)[^\s\"',;]+"), r"\1\2[redacted]"),
    (re.compile(r"(?i)([?&](?:token|access_token|id_token|refresh_token|code|key|api_key|secret|password|x-amz-signature|x-amz-credential|signature)=)[^&\s\"'#]+"), r"\1[redacted]"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{12,}"), r"\1[redacted]"),
    (re.compile(r"(://[^:/\s@\"']+:)[^@\s/\"']+@"), r"\1[redacted]@"),
)
_secrets: list[str] | None = None


def redact(text: str) -> str:
    """``text`` without credentials: header and query values, URL passwords, and declared secret values."""
    global _secrets
    if _secrets is None:
        try:
            from .settings import secret_values

            _secrets = sorted(set(secret_values()), key=len, reverse=True)
        except Exception:  # noqa: BLE001 - redaction must never stop logging
            _secrets = []
    for value in _secrets:
        if value in text:
            text = text.replace(value, "[redacted]")
    for pattern, repl in _REDACT:
        text = pattern.sub(repl, text)
    return text


def json_logs_on() -> bool:
    value = qstudio_config.environ.get("QSTUDIO_LOG_JSON", "").strip().lower()
    if value:
        return value in ("1", "true", "yes", "on")
    return (qstudio_config.environ.get("QSTUDIO_ENV") or "").strip().lower() == "production"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(self._format(record))

    def _format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": round(record.created, 3),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            out["trace_id"] = f"{ctx.trace_id:032x}"
            out["span_id"] = f"{ctx.span_id:016x}"
        for key in ("run_id", "org_id", "status", "worker_kind", "event", "alert"):
            if hasattr(record, key):
                out[key] = getattr(record, key)
        # The correlation ids of the request or run this line belongs to (Phase 2.5 M7).
        rid = request_id_var.get()
        if rid and "request_id" not in out:
            out["request_id"] = rid
        run = run_id_var.get()
        if run and "run_id" not in out:
            out["run_id"] = run
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out)


class RedactFilter(logging.Filter):
    """Redacts a record's message and arguments in place (uvicorn's text access log prints ``?token=``)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if record.args:
                args = record.args if isinstance(record.args, tuple) else (record.args,)
                record.args = tuple(redact(a) if isinstance(a, str) else a for a in args)
            if isinstance(record.msg, str):
                record.msg = redact(record.msg)
        except Exception:  # noqa: BLE001 - redaction must never stop logging
            pass
        return True


def redact_server_logs() -> None:
    """Text logs too: uvicorn's access and connection lines carry the request URI (WebSocket ``?token=``)."""
    for name in ("uvicorn.access", "uvicorn.error", "uvicorn"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactFilter) for f in logger.filters):
            logger.addFilter(RedactFilter())


def setup(service: str) -> bool:
    """Configure logging and (if an endpoint is set) OTLP export. True if exporting."""
    global _configured
    redact_server_logs()
    if _configured:
        return bool(qstudio_config.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"))
    _configured = True
    if json_logs_on():
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        root = logging.getLogger()
        root.handlers[:] = [handler]
        root.setLevel(qstudio_config.environ.get("QSTUDIO_LOG_LEVEL", "INFO").upper())
        # Libraries that log every step at INFO (a transpiler pass, an HTTP call).
        for noisy in ("qiskit", "httpx", "stevedore"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    if not qstudio_config.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    resource = Resource.create({"service.name": qstudio_config.environ.get("OTEL_SERVICE_NAME", service)})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())]))
    logging.getLogger(__name__).info("telemetry: exporting to %s", qstudio_config.environ["OTEL_EXPORTER_OTLP_ENDPOINT"])
    return True


def instrument(app: Any) -> None:
    """A span and a duration sample per HTTP request (route template, not the raw path); continues an incoming ``traceparent``."""

    @app.middleware("http")
    async def _otel(request: Any, call_next: Any) -> Any:
        if request.url.path.startswith(UNTRACED):
            return await call_next(request)
        t0 = time.perf_counter()
        parent = extract(request.headers)
        with tracer.start_as_current_span(f"{request.method} {request.url.path}", context=parent, kind=trace.SpanKind.SERVER) as span:
            token = _request_span.set(span)
            try:
                response = await call_next(request)
            finally:
                _request_span.reset(token)
            route = getattr(request.scope.get("route"), "path", request.url.path)
            span.update_name(f"{request.method} {route}")
            span.set_attribute("http.request.method", request.method)
            span.set_attribute("http.route", route)
            span.set_attribute("http.response.status_code", response.status_code)
            if response.status_code >= 500:
                span.set_status(trace.Status(trace.StatusCode.ERROR))
            http_ms.record((time.perf_counter() - t0) * 1000, {"http.route": route, "http.request.method": request.method, "http.response.status_code": response.status_code})
            ctx = span.get_span_context()
            if ctx.is_valid:
                response.headers["X-Trace-Id"] = f"{ctx.trace_id:032x}"
            return response


def trace_id() -> str | None:
    """The current trace id (hex), if a span is recording."""
    ctx = trace.get_current_span().get_span_context()
    return f"{ctx.trace_id:032x}" if ctx.is_valid else None


def tag_org(org_id: str | None) -> None:
    """Mark the current span with the org it serves (Monitor shows a trace to the org of any of its spans)."""
    if org_id:
        trace.get_current_span().set_attribute("qstudio.org", org_id)
        server = _request_span.get()
        if server is not None:
            server.set_attribute("qstudio.org", org_id)


@contextmanager
def gateway_span(headers: Mapping[str, str], name: str, attributes: dict[str, Any]) -> Iterator[tuple[Any, dict[str, str]]]:
    """A server span for a request a gateway forwards, continuing the caller's ``traceparent``.

    Yields the span and the headers (``traceparent``, ``tracestate``) to send upstream so the
    workload's own spans become its children.
    """
    with tracer.start_as_current_span(name, context=extract(headers), kind=trace.SpanKind.SERVER, attributes={k: v for k, v in attributes.items() if v is not None}) as span:
        out: dict[str, str] = {}
        inject(out)
        yield span, out


def carrier() -> dict[str, str]:
    """The current trace context as W3C headers (to store with queued work)."""
    out: dict[str, str] = {}
    inject(out)
    return out


@contextmanager
def attach_carrier(headers: Mapping[str, str] | None) -> Iterator[None]:
    """Make the trace context of ``headers`` current (a worker continuing the request that queued the run)."""
    token = otel_context.attach(extract(dict(headers or {})))
    try:
        yield
    finally:
        otel_context.detach(token)


def status_class(status: int) -> str:
    return f"{status // 100}xx" if 100 <= status < 600 else "other"


def record_gateway(ms: float, status: int, labels: Mapping[str, str | None]) -> None:
    """One request through a gateway: ``labels`` are the resource's (org, project, env, resource, kind, name)."""
    gateway_ms.record(ms, {**{k: v for k, v in labels.items() if v}, "code": status_class(status)})


def run_labels(record: Mapping[str, Any], events: list[dict[str, Any]] | None = None) -> dict[str, str]:
    """Org, backend and the engine that executed a run (an engine fallback names the engine that really ran)."""
    backends = record.get("backends") or (record.get("config") or {}).get("backends") or []
    backend = str(backends[0]) if backends else "unknown"
    engine = backend
    for e in events or record.get("events") or []:
        if isinstance(e, dict) and e.get("type") == "engine_fallback" and e.get("engine"):
            engine = str(e["engine"])
    return {"org": str(record.get("org_id") or "_system"), "backend": backend, "engine": engine}


def record_run(record: Mapping[str, Any], status: str, cached: bool, events: list[dict[str, Any]] | None = None, error: str | None = None) -> None:
    """One finished run; ``cause`` (M7) says coarsely why one did not succeed (``failure_cause``)."""
    runs_counter.add(1, {"status": status, "cached": cached, "cause": failure_cause(error, status), **run_labels(record, events)})


# -- data safety (Phase 2.5 M6): backups, the ledger check, retention ------------------------------------------

backup_runs = meter.create_counter("qstudio.backup.runs", description="Backups taken by the scheduler or the CLI, by result (ok, failed)")
backup_duration_s = meter.create_histogram("qstudio.backup.duration", unit="s", description="Seconds one backup took (database and objects)")
ledger_drift = meter.create_counter("qstudio.ledger.drift", description="Batteries ledger reconciliation findings, by kind (tampered, level_mismatch, period_without_recharge)")
retention_deleted = meter.create_counter("qstudio.retention.deleted", description="Rows or objects removed by the retention jobs, by job")
#: The finish time of the last successful backup this process knows of (the age gauge reads it).
_last_backup: dict[str, float | None] = {"finished": None}


def note_backup(finished: float | None, ok: bool | None, duration_s: float | None) -> None:
    """A backup finished (``ok``) or failed; ``ok=None`` only primes the age gauge at start."""
    if finished is not None:
        _last_backup["finished"] = finished
    if ok is not None:
        backup_runs.add(1, {"result": "ok" if ok else "failed"})
    if duration_s is not None:
        backup_duration_s.record(duration_s)


def _backup_age(_options: Any) -> Iterator[Any]:
    from opentelemetry.metrics import Observation

    finished = _last_backup["finished"]
    if finished is not None:
        yield Observation(max(0.0, time.time() - finished))


backup_age = meter.create_observable_gauge("qstudio.backup.age", callbacks=[_backup_age], unit="s", description="Seconds since the last successful backup (alert: over QSTUDIO_BACKUP_ALERT_HOURS)")


# -- correlation ids (Phase 2.5 M7) ---------------------------------------------------------------------------
#
# Every API request gets a request id: the caller's ``X-Request-Id`` when it is a plain token (8-128 of
# ``A-Za-z0-9._:-``; anything else is replaced, never echoed), else a new one. It is answered in ``X-Request-Id``,
# written on every JSON log line of the request (``request_id``), stored with the queued run (the ``queued``
# event and the queue job) and made current again by the worker that executes the run, so one id follows a click
# from the API through the queue to the worker, its provider calls (IBM jobs, logged per job).
# ``run_id`` is current on the worker for the whole run.

REQUEST_ID_HEADER = "X-Request-Id"
_REQUEST_ID_OK = re.compile(r"[A-Za-z0-9._:-]{8,128}")


def new_request_id() -> str:
    return uuid.uuid4().hex


def clean_request_id(value: str | None) -> str:
    """The caller's id when it is a plain token, else a new one (a header is never trusted to be safe to log)."""
    value = (value or "").strip()
    return value if _REQUEST_ID_OK.fullmatch(value) else new_request_id()


def current_request_id() -> str | None:
    return request_id_var.get()


@contextmanager
def correlate(request_id: str | None = None, run_id: str | None = None) -> Iterator[None]:
    """Make ``request_id`` / ``run_id`` current for the log lines (and queued jobs) of this block."""
    tokens = []
    if request_id:
        tokens.append((request_id_var, request_id_var.set(request_id)))
    if run_id:
        tokens.append((run_id_var, run_id_var.set(run_id)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


class RequestIdMiddleware:
    """Pure ASGI, outermost: sets the request id for everything inside (rate-limit answers included)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        incoming = None
        for name, value in scope.get("headers") or ():
            if name == b"x-request-id":
                incoming = value.decode("latin-1")
                break
        rid = clean_request_id(incoming)
        token = request_id_var.set(rid)
        header = (b"x-request-id", rid.encode())

        async def tagged_send(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = [h for h in message.get("headers") or () if h[0].lower() != b"x-request-id"]
                message = {**message, "headers": [*headers, header]}
            await send(message)

        try:
            await self.app(scope, receive, tagged_send)
        finally:
            request_id_var.reset(token)


# -- golden signals and operations metrics (Phase 2.5 M7) -----------------------------------------------------
#
# Added only where nothing measured it before. Observable gauges read a snapshot function a process registers
# (the scheduler registers the queue's; every process its own breakers and loops), so a process that has no
# queue reports nothing rather than zeros.

run_start_ms = meter.create_histogram("qstudio.run.start_latency", unit="ms", description="Run start latency: the run was created (Run clicked) to its execution starting on a worker, by pool and start (cold: the worker's first run, warm: later runs)")
queue_reaped = meter.create_counter("qstudio.queue.reaped", description="Jobs the queue reaper took back from workers whose lease expired, by outcome (requeued, failed, dropped)")
queue_dead_lettered = meter.create_counter("qstudio.queue.dead_lettered", description="Jobs moved to the dead letters after QSTUDIO_QUEUE_MAX_ATTEMPTS deliveries, by kind")
breaker_opened = meter.create_counter("qstudio.breaker.opened", description="Circuit breakers that opened, by breaker")
auth_failures = meter.create_counter("qstudio.auth.failures", description="Rejected credentials: 401 on a request that carried one (invalid), or a sign-in blocked by the failed-sign-in limit (blocked), by reason")
ratelimit_hits = meter.create_counter("qstudio.ratelimit.hits", description="Requests answered 429 by the API's rate limits, by class")
approvals = meter.create_counter("qstudio.approvals", description="Approvals, by kind (hardware) and action (created, used, refused)")
qpu_seconds = meter.create_counter("qstudio.hardware.qpu_seconds", unit="s", description="QPU seconds of finished provider jobs, as the provider reports them, by backend")
hardware_jobs = meter.create_counter("qstudio.hardware.jobs", description="Provider (hardware) jobs, by status (submitted, done, failed, cancelled, ...)")
metered = meter.create_counter("qstudio.batteries.metered", unit="1e-6 batteries", description="Batteries usage metered by drain rows, charged or not (beta: billing.charge false), by feature and charged")

#: Snapshot providers for the observable gauges: name → callable returning [(value, attributes)].
_gauges: dict[str, Callable[[], list[tuple[float, dict[str, Any]]]]] = {}


def register_gauge_source(name: str, fn: Callable[[], list[tuple[float, dict[str, Any]]]]) -> None:
    """``fn`` is called at export time (every OTLP interval); its failures are logged, never raised."""
    _gauges[name] = fn


def _observe(name: str) -> Callable[[Any], Iterator[Any]]:
    def callback(_options: Any) -> Iterator[Any]:
        from opentelemetry.metrics import Observation

        fn = _gauges.get(name)
        if fn is None:
            return
        try:
            points = fn()
        except Exception:  # noqa: BLE001 - a gauge never breaks the export
            logging.getLogger(__name__).debug("gauge %s failed", name, exc_info=True)
            return
        for value, attrs in points:
            yield Observation(value, attrs)

    return callback


for _name, _unit, _desc in (
    ("qstudio.queue.depth", "1", "Jobs waiting per queue (kind, priority), read by the scheduler"),
    ("qstudio.queue.oldest_age", "s", "Seconds the oldest waiting job of each queue has waited"),
    ("qstudio.queue.dead_letters", "1", "Jobs in the dead-letter list"),
    ("qstudio.workers", "1", "Live workers by kind and state (busy: a run in hand, idle); saturation = busy / (busy + idle)"),
    ("qstudio.scheduler.loop_age", "s", "Seconds since each scheduler loop last finished a pass (leader only)"),
    ("qstudio.breaker.state", "1", "Circuit breaker state per breaker and process: 0 closed, 1 half open, 2 open"),
):
    meter.create_observable_gauge(_name, callbacks=[_observe(_name)], unit=_unit, description=_desc)


def failure_cause(error: str | None, status: str) -> str:
    """Why a run did not succeed, coarsely, for ``qstudio.runs`` (``cause``): never the message itself."""
    if status in ("succeeded", "paused"):
        return "none"
    if status == "cancelled":
        return "cancelled"
    if status == "blocked":
        return "blocked"
    text = (error or "").lower()
    if "worker stopped" in text or "worker shut down" in text or "attempt(s), the most allowed" in text:
        return "worker_lost"
    if "timed out" in text or "timeout" in text or "time budget" in text:
        return "timeout"
    if "ibm" in text or "provider" in text or "qpu" in text or "hardware" in text:
        return "provider"
    if "could not be saved" in text or "secrets" in text:
        return "platform"
    if text.startswith(("runerror", "valueerror")) or "qubit" in text or "limit" in text or "invalid" in text:
        return "user"
    return "error"
