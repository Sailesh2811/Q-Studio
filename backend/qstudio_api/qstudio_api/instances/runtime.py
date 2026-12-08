"""The API an instance serves: ``uvicorn qstudio_api.instances.runtime:app``.

Runs inside each instance container. It holds one deployed workflow version
(``/instance/bundle.json``, baked into the image) and runs it on request:

  POST /v1/run                  synchronous; past ``sync_timeout_s`` it answers 202 with a job
  POST /v1/jobs                 -> 202 {job_id}; optional ``webhook_url`` (HMAC-signed callback),
                                optional ``sweep`` (a parameter sweep; its job is kept by the
                                platform, so it outlives this instance's sleep or restart)
  GET  /v1/jobs/{id}            status, outputs, batteries used
  GET  /v1/jobs/{id}/events     server-sent events: the run's log as it happens
  DELETE /v1/jobs/{id}          cancel
  GET  /v1/health, /v1/schema, /v1/version, /docs (OpenAPI from the workflow)

It is reached only through the platform gateway, which checks API keys,
rate limits and wakes sleeping instances; the gateway proves itself with the
instance token. Every stage's drain is written to the platform's battery
ledger through the control plane before the result is returned, and an
identical deterministic request is answered from this replica's cache
(``X-Cache: hit``, 0 batteries).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import qstudio_config
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from qstudio_build import IRDocument, get_build_factory
from qstudio_exec import RunCancelled, RunConfig, RunError, Runner, environment_versions

from ..cache import cache_key
from ..buildinfo import running_source
from . import bundlevar
from .interface import InputError, apply_inputs, input_schema, output_schema, outputs_of

CACHE_ENTRIES = 256
#: A running sweep reports progress to the platform at most this often...
PROGRESS_S = 5.0
#: ...so one not heard from for this long has stopped with its replica.
STALE_S = 60.0
#: This replica, in a sweep job's record.
REPLICA = qstudio_config.environ.get("HOSTNAME") or uuid.uuid4().hex[:12]


class ControlPointCache:
    """The org's sweep point cache, kept by the platform (it outlives this replica)."""

    def __init__(self, inst: Instance) -> None:
        self.inst = inst

    def get_many(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for i in range(0, len(keys), 5000):
            got = self.inst._control("POST", "sweep-points/get", {"keys": keys[i : i + 5000]}) or {}
            out.update(got.get("items") or {})
        return out

    def put_many(self, items: dict[str, dict[str, Any]]) -> None:
        self.inst._control("POST", "sweep-points/put", {"items": items})


def _partial(runner: Runner | None, ir: IRDocument, config: RunConfig, inputs: dict[str, Any] | None) -> tuple[Any, ...] | None:
    """What a job that stopped early had finished (from its runner), for incomplete artifacts."""
    if runner is None or not hasattr(runner, "completed_stages"):
        return None
    return (ir, runner.partial(), config, inputs or {})


def _bundle() -> dict[str, Any]:
    # Drivers without per-version images (railway) pass the bundle in variables (bundlevar.py).
    from_vars = bundlevar.from_env(qstudio_config.environ)
    if from_vars is not None:
        return from_vars
    return json.loads(Path(qstudio_config.environ.get("QSTUDIO_INSTANCE_BUNDLE", "/instance/bundle.json")).read_text())


class RunBody(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict, description="{node: {param: value}}; see GET /v1/schema")
    shots: int | None = Field(default=None, ge=1, le=1_000_000)
    seed: int | None = None
    webhook_url: str | None = Field(default=None, description="POST /v1/jobs only: called when the job ends, signed with HMAC-SHA256")
    sweep: dict[str, Any] | None = Field(
        default=None,
        description="POST /v1/jobs only: {params: {'node.symbol[i]': {grid|list|range}}, sample?: {n, seed}}; the result has one entry per point",
    )


@dataclass
class Job:
    id: str
    key_id: str | None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    status: str = "queued"  # queued | running | succeeded | failed | cancelled
    outputs: dict[str, Any] | None = None
    error: str | None = None
    cached: bool = False
    batteries_micro: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    cancel: bool = False
    reported: float = 0.0
    webhook: dict[str, Any] | None = None
    #: A sweep job: its spec while it runs, then its points (and progress).
    sweep: dict[str, Any] | None = None
    progress: dict[str, Any] | None = None
    #: What the platform saved from this job (its results, plots, code, report).
    artifact_ids: list[str] | None = None
    done: threading.Event = field(default_factory=threading.Event)

    def view(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "status": self.status,
            "outputs": self.outputs,
            "error": self.error,
            "cached": self.cached,
            "batteries_used": self.batteries_micro / 1_000_000,
            "created": self.created,
            "started": self.started,
            "finished": self.finished,
            "webhook": self.webhook,
            "artifact_ids": self.artifact_ids,
            **({"sweep": self.sweep, "progress": self.progress} if self.sweep is not None else {}),
        }


class Instance:
    def __init__(self, bundle: dict[str, Any], env: Mapping[str, str] | None = None, http: Any = None) -> None:
        env = qstudio_config.environ if env is None else env
        self.bundle = bundle
        self.id = bundle["instance_id"]
        self.graph = bundle["graph"]
        self.token = env.get("QSTUDIO_INSTANCE_TOKEN", "")
        self.control = env.get("QSTUDIO_CONTROL_URL", "http://api:8000").rstrip("/")
        self.webhook_secret = env.get("QSTUDIO_WEBHOOK_SECRET", "")
        names = [n for n in env.get("QSTUDIO_INSTANCE_VARIABLES", "").split(",") if n]
        self.credentials = {n: env[n] for n in names if n in env}
        #: The deployment this replica was started for (a rollback reuses an older image).
        self.deployment = env.get("QSTUDIO_DEPLOYMENT", bundle.get("deployment_id"))
        limit = env.get("QSTUDIO_MAX_SIM_QUBITS")
        self.max_sim_qubits = int(limit) if limit else None
        self.jobs: dict[str, Job] = {}
        self.cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=int(bundle.get("max_jobs", 2)), thread_name_prefix="instance-job")
        self.http = http or httpx.Client(timeout=15)
        #: Dataset tables by checksum: fetched from the platform, or sent inline with a request.
        self.tables: OrderedDict[str, Any] = OrderedDict()

    # -- control plane ------------------------------------------------------------------------
    def report(self, body: dict[str, Any]) -> int:
        """Record usage in the battery ledger (3 tries); the amount drained."""
        last: Exception | None = None
        for attempt in range(3):
            try:
                r = self.http.post(f"{self.control}/internal/instances/{self.id}/usage", json=body, headers={"X-Qstudio-Instance-Token": self.token})
                r.raise_for_status()
                return int(r.json()["micro"])
            except Exception as exc:  # retried, then the job fails: no unmetered compute
                last = exc
                time.sleep(0.2 * (attempt + 1))
        raise RunError(f"could not record usage with the platform: {last}")

    def _control(self, method: str, path: str, body: Any = None) -> Any:
        """A call to the platform (3 tries); the parsed answer, or None for 404."""
        last: Exception | None = None
        for attempt in range(3):
            try:
                r = self.http.request(method, f"{self.control}/internal/instances/{self.id}/{path}", json=body, headers={"X-Qstudio-Instance-Token": self.token})
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                return r.json()
            except Exception as exc:
                last = exc
                time.sleep(0.2 * (attempt + 1))
        raise RunError(f"could not reach the platform: {last}")

    def _control_bytes(self, path: str) -> bytes:
        last: Exception | None = None
        for attempt in range(3):
            try:
                r = self.http.request("GET", f"{self.control}/internal/instances/{self.id}/{path}", headers={"X-Qstudio-Instance-Token": self.token})
                r.raise_for_status()
                return bytes(r.content)
            except Exception as exc:
                last = exc
                time.sleep(0.2 * (attempt + 1))
        raise RunError(f"could not read a dataset table from the platform: {last}")

    # -- datasets ------------------------------------------------------------------------------
    def load_table(self, table_sha256: str) -> Any:
        """A dataset version's rows by checksum (kept here once read; the platform checks the org)."""
        import io

        import pyarrow.parquet as pq

        with self.lock:
            if table_sha256 in self.tables:
                self.tables.move_to_end(table_sha256)
                return self.tables[table_sha256]
        table = pq.read_table(io.BytesIO(self._control_bytes(f"tables/{table_sha256}")))
        self._keep(table_sha256, table)
        return table

    def _keep(self, sha: str, table: Any) -> None:
        with self.lock:
            self.tables[sha] = table
            while len(self.tables) > 16:
                self.tables.popitem(last=False)

    def resolve_datasets(self, graph: dict[str, Any]) -> dict[str, Any]:
        """Pin the Dataset nodes a request changed: inline rows here, stored versions by asking the platform."""
        import hashlib
        import io

        import pyarrow as pa
        import pyarrow.parquet as pq

        from ..datasets.metadata import describe

        for node in graph.get("nodes", []):
            p = node.get("params") or {}
            if node.get("type") != "dataset" or p.get("resolved"):
                continue
            if p.get("inline_rows") is not None:
                rows = p.pop("inline_rows")
                try:
                    table = pa.Table.from_pylist(rows)
                except (pa.ArrowInvalid, pa.ArrowTypeError) as exc:
                    raise HTTPException(422, {"errors": [{"code": "inputs", "message": f"inputs.{node['id']}.rows: {exc}"}]}) from exc
                buf = io.BytesIO()
                pq.write_table(table, buf, compression="zstd")
                sha = hashlib.sha256(buf.getvalue()).hexdigest()
                self._keep(sha, table)
                keep = ("name", "kind", "type", "distinct", "length")
                p["resolved"] = {
                    "dataset_id": "inline",
                    "version": 0,
                    "latest": False,
                    "sha256": hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
                    "table_sha256": sha,
                    "rows": table.num_rows,
                    "columns": [{k: c[k] for k in keep if k in c} for c in describe(table)["columns"]],
                }
            elif p.get("dataset_id"):
                got = self._control("GET", f"datasets/resolve?dataset={p['dataset_id']}&version={p.get('version') or 'latest'}")
                p["resolved"] = got or {"error": f"Dataset {p['dataset_id']}@{p.get('version')} is not available to this instance."}
        return graph

    def save_artifacts(self, job: Job, ir: IRDocument, result: dict[str, Any] | None, config: RunConfig, inputs: dict[str, Any]) -> None:
        """Hand the finished job's results to the platform's artifact store; keep the ids it returns."""
        body = {
            "job_id": job.id,
            "status": job.status,
            "error": job.error,
            "ir": ir.data,
            "result": result,
            "inputs": inputs,
            "conditions": config.conditions,
            "versions": environment_versions(),
            "created": job.created,
            "started": job.started,
            "finished": job.finished,
            "micro": job.batteries_micro,
            "deployment": self.deployment,
        }
        try:
            got = self._control("POST", "artifacts", json.loads(json.dumps(body, default=lambda v: v.descriptor() if hasattr(v, "descriptor") else (v.tolist() if hasattr(v, "tolist") else str(v)))))
            job.artifact_ids = list((got or {}).get("artifact_ids") or [])
        except RunError as exc:
            job.events.append({"type": "warning", "message": f"the platform did not save this job's artifacts: {exc}"})

    def persist(self, job: Job) -> None:
        """Keep a sweep job's record with the platform (it outlives this replica)."""
        self._control("PUT", f"jobs/{job.id}", {**job.view(), "replica": REPLICA})

    def stored_job(self, job_id: str) -> dict[str, Any] | None:
        doc = self._control("GET", f"jobs/{job_id}")
        if doc is None:
            return None
        if doc.get("status") in ("queued", "running") and time.time() - float(doc.get("saved", 0)) > STALE_S:
            # Its replica stopped reporting: it slept, restarted or was replaced mid-sweep.
            doc = {
                **doc,
                "status": "interrupted",
                "error": "The instance stopped while this sweep ran (sleep, restart or a new deployment). "
                "Submit it again: points already computed are reused, not recomputed.",
            }
        return doc

    # -- running ---------------------------------------------------------------------------------
    def config(self, body: RunBody) -> RunConfig:
        backend = self.bundle["backend"]
        cond = dict((self.bundle.get("conditions") or {}).get(backend, {}))
        if body.shots is not None:
            cond["shots"] = body.shots
        if body.seed is not None:
            cond["seed"] = body.seed
        return RunConfig(
            backends=[backend],
            conditions={backend: cond},
            credentials=self.credentials,
            max_sim_qubits=self.max_sim_qubits,
            sweep=body.sweep or None,
            point_cache=ControlPointCache(self) if body.sweep else None,
            load_table=self.load_table,
        )

    def prepare(self, body: RunBody) -> tuple[IRDocument, RunConfig]:
        try:
            graph = apply_inputs(self.graph, body.inputs)
        except InputError as exc:
            raise HTTPException(422, {"errors": [{"code": "inputs", "message": str(exc)}]}) from exc
        try:
            graph = self.resolve_datasets(graph)
        except RunError as exc:
            raise HTTPException(503, f"the dataset could not be resolved with the platform: {exc}") from exc
        factory = get_build_factory()
        check = getattr(factory, "check", None)
        if check is not None:
            ir, errors, _ = check(graph)
            if ir is None:
                raise HTTPException(422, {"errors": [e.to_json() for e in errors]})
        else:
            ir = factory.build(graph)
        config = self.config(body)
        if config.sweep:
            from qstudio_exec.sweep import SweepError, plan

            try:
                plan(ir.data, config.sweep)
            except SweepError as exc:
                raise HTTPException(422, {"errors": [{"code": "sweep", "message": str(exc)}]}) from exc
        return ir, config

    def submit(self, body: RunBody, key_id: str | None) -> Job:
        ir, config = self.prepare(body)
        job = Job(id=f"job-{uuid.uuid4().hex[:16]}", key_id=key_id)
        if body.webhook_url:
            job.webhook = {"url": body.webhook_url, "delivered": None}
        if config.sweep:
            job.sweep = {"spec": config.sweep}
            try:
                self.persist(job)
            except RunError as exc:
                raise HTTPException(503, f"the sweep job could not be recorded with the platform, so it was not started: {exc}") from exc
        with self.lock:
            self.jobs[job.id] = job
            # Keep memory bounded: forget the oldest finished jobs.
            if len(self.jobs) > 2000:
                for jid in [j.id for j in self.jobs.values() if j.finished][:500]:
                    self.jobs.pop(jid, None)
        self.pool.submit(self._execute, job, ir, config, body.inputs)
        return job

    def _execute(self, job: Job, ir: IRDocument, config: RunConfig, inputs: dict[str, Any] | None = None) -> None:
        job.started = time.time()
        queue_ms = round((job.started - job.created) * 1000, 2)
        if job.cancel:
            self._finish(job, "cancelled", error="Cancelled before it started.")
            return
        job.status = "running"
        if job.sweep is not None:
            self._report_progress(job, force=True)
        key = cache_key(ir, config)
        runner: Runner | None = None
        try:
            hit = self.cache.get(key) if key else None
            if hit is not None:
                self.report({"job_id": job.id, "key_id": job.key_id, "cached": True, "queue_ms": queue_ms, "ir_hash": ir.content_hash})
                job.cached = True
                if job.sweep is not None:
                    job.sweep = {"spec": config.sweep, **next(s["sweep"] for s in hit["stages"] if s.get("sweep"))}
                job.events.append({"t": 0.0, "type": "cache_hit", "message": "Served from this instance's cache: identical inputs, conditions, seed and versions.", "drained": 0})
                self._finish(job, "succeeded", outputs=outputs_of(hit), save=(ir, hit, config, inputs or {}))
                return

            first = [True]

            def meter(stage: dict[str, Any], backend: Any, usage: dict[str, Any] | None) -> dict[str, Any]:
                # Queue wait is reported once per job, with its first stage.
                queue = queue_ms if first[0] else None
                first[0] = False
                micro = self.report(
                    {
                        "job_id": job.id,
                        "key_id": job.key_id,
                        "cached": False,
                        "queue_ms": queue,
                        "ir_hash": ir.content_hash,
                        "stage": {k: stage.get(k) for k in ("id", "engine", "backend", "elapsed_ms")},
                        "kind": backend.kind if backend else None,
                        "usage": usage,
                    }
                )
                job.batteries_micro += micro
                return {"type": "drain", "stage": stage.get("id"), "micro": micro, "total_micro": job.batteries_micro, "batteries": micro / 1e6, "total": job.batteries_micro / 1e6}

            def emit(event: dict[str, Any]) -> None:
                job.events.append(event)
                if event.get("type") == "sweep_point":
                    job.progress = {"done": event.get("done"), "total": event.get("total"), "cached": event.get("cached")}
                    self._report_progress(job)

            runner = Runner(ir, config, emit=emit, should_cancel=lambda: job.cancel, meter=meter)
            result = runner.run()
            if job.sweep is not None:
                job.sweep = {"spec": config.sweep, **next(s["sweep"] for s in result["stages"] if s.get("sweep"))}
            if key:
                with self.lock:
                    self.cache[key] = result
                    self.cache.move_to_end(key)
                    while len(self.cache) > CACHE_ENTRIES:
                        self.cache.popitem(last=False)
            self._finish(job, "succeeded", outputs=outputs_of(result), save=(ir, result, config, inputs or {}))
        except RunCancelled:
            self._finish(job, "cancelled", error="Cancelled while running.", save=_partial(runner, ir, config, inputs))
        except RunError as exc:
            self._finish(job, "failed", error=str(exc), save=_partial(runner, ir, config, inputs))
        except Exception as exc:
            self._finish(job, "failed", error=f"{type(exc).__name__}: {exc}", save=_partial(runner, ir, config, inputs))

    def _report_progress(self, job: Job, force: bool = False) -> None:
        """A running sweep's heartbeat, at most every ``PROGRESS_S`` seconds (best effort)."""
        now = time.time()
        if not force and now - job.reported < PROGRESS_S:
            return
        job.reported = now
        try:
            self.persist(job)
        except RunError:
            pass  # the final record is retried at the end

    def _finish(self, job: Job, status: str, outputs: dict[str, Any] | None = None, error: str | None = None, save: tuple[Any, ...] | None = None) -> None:
        job.status, job.outputs, job.error, job.finished = status, outputs, error, time.time()
        if save is not None and job.sweep is None:
            # Saved before the job is marked done, so its answer carries the artifact ids.
            self.save_artifacts(job, *save)
        if job.sweep is not None:
            try:
                self.persist(job)
            except RunError as exc:
                job.events.append({"type": "warning", "message": f"the result could not be kept by the platform; it is held by this replica only: {exc}"})
        job.events.append({"type": "status", "status": status})
        job.done.set()
        if job.webhook:
            threading.Thread(target=self._deliver, args=(job,), daemon=True).start()

    def _deliver(self, job: Job) -> None:
        assert job.webhook is not None
        body = json.dumps({"event": "job.finished", "instance": self.id, **{k: v for k, v in job.view().items() if k != "webhook"}}, separators=(",", ":"))
        for attempt in range(3):
            ts = str(int(time.time()))
            sig = hmac.new(self.webhook_secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
            try:
                r = self.http.post(job.webhook["url"], content=body, headers={"content-type": "application/json", "X-Qstudio-Signature": f"t={ts},v1={sig}"})
                job.webhook["delivered"] = {"status": r.status_code, "attempts": attempt + 1}
                if r.status_code < 500:
                    return
            except Exception as exc:
                job.webhook["delivered"] = {"error": str(exc), "attempts": attempt + 1}
            time.sleep(1.5 * (attempt + 1))


def create_app(bundle: dict[str, Any] | None = None, env: Mapping[str, str] | None = None, http: Any = None) -> FastAPI:
    inst = Instance(bundle or _bundle(), env, http)
    b = inst.bundle
    app = FastAPI(
        title=f"{b['name']} · Qaulium Studio instance",
        version=str(b["version"]),
        description=f"Workflow **{b['name']}** (version {b['version']}, IR {b['ir_hash'][:19]}…) on `{b['backend']}`. "
        "Send your API key as `Authorization: Bearer <key>`. Every call drains batteries; see `X-Batteries-Used`.",
    )
    app.state.instance = inst
    # Traces (Monitor): spans continue the gateway's traceparent; exported only when the platform passes
    # OTEL_EXPORTER_OTLP_ENDPOINT (QSTUDIO_INSTANCE_OTLP_ENDPOINT on the API).
    from ..telemetry import instrument, setup

    setup("qstudio-instance")
    instrument(app)

    @app.middleware("http")
    async def gateway_only(request: Request, call_next: Any) -> Any:
        # Path prefix (/i/<id>/) from the gateway, so /docs finds its schema.
        prefix = request.headers.get("x-forwarded-prefix")
        if prefix:
            request.scope["root_path"] = prefix
        open_paths = ("/v1/health", "/docs", "/openapi.json", "/v1/schema", "/v1/version")
        if not request.url.path.startswith(open_paths) and not hmac.compare_digest(request.headers.get("x-qstudio-instance-token", ""), inst.token):
            return JSONResponse({"detail": "reach this instance through the platform gateway"}, status_code=403)
        return await call_next(request)

    def usage_headers(job: Job) -> dict[str, str]:
        return {"X-Batteries-Used": f"{job.batteries_micro / 1e6:.6f}", "X-Cache": "hit" if job.cached else "miss", "X-Job-Id": job.id}

    @app.get("/v1/health")
    def health(control: bool = False) -> dict[str, Any]:
        running = sum(1 for j in inst.jobs.values() if j.status == "running")
        queued = sum(1 for j in inst.jobs.values() if j.status == "queued")
        out: dict[str, Any] = {"ok": True, "instance": inst.id, "version": b["version"], "jobs_running": running, "jobs_queued": queued, "source": running_source()}
        if control:
            # Asked at deploy time: can this replica meter its runs?
            out["control"] = inst.control
            try:
                inst.http.get(f"{inst.control}/health", timeout=3).raise_for_status()
                out["control_ok"] = True
            except Exception as exc:
                out.update(control_ok=False, control_error=f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)
        return out

    @app.get("/v1/schema")
    def schema() -> dict[str, Any]:
        return {
            "inputs": input_schema(inst.graph),
            "outputs": output_schema(b["ir"]),
            "options": {"shots": {"type": "integer", "minimum": 1}, "seed": {"type": ["integer", "null"]}},
            "backend": b["backend"],
        }

    @app.get("/v1/version")
    def version() -> dict[str, Any]:
        return {"instance": inst.id, "version": b["version"], "built_for": b["deployment_id"], "deployment": inst.deployment, "ir_hash": b["ir_hash"], "environment": b.get("environment"), "packages": environment_versions()}

    @app.post("/v1/run")
    async def run(body: RunBody, request: Request) -> JSONResponse:
        job = inst.submit(body, request.headers.get("x-qstudio-key-id"))
        timeout = float(b.get("sync_timeout_s", 30))
        finished = await asyncio.to_thread(job.done.wait, timeout)
        if not finished:
            return JSONResponse({**job.view(), "note": f"Still running after {timeout:g} s; poll GET /v1/jobs/{job.id}."}, status_code=202, headers=usage_headers(job))
        status = 200 if job.status == "succeeded" else 500 if job.status == "failed" else 409
        return JSONResponse(job.view(), status_code=status, headers=usage_headers(job))

    @app.post("/v1/jobs", status_code=202)
    def create_job(body: RunBody, request: Request) -> JSONResponse:
        job = inst.submit(body, request.headers.get("x-qstudio-key-id"))
        return JSONResponse(job.view(), status_code=202, headers={"Location": f"v1/jobs/{job.id}", "X-Job-Id": job.id})

    def get_job(job_id: str) -> Job:
        job = inst.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "unknown job (a run job is kept by the replica that ran it, in memory; sweep jobs are kept by the platform)")
        return job

    @app.get("/v1/jobs/{job_id}")
    def job_status(job_id: str) -> JSONResponse:
        job = inst.jobs.get(job_id)
        if job is None:
            # Not on this replica: a sweep job is kept by the platform (after a sleep or restart too).
            try:
                doc = inst.stored_job(job_id)
            except RunError as exc:
                raise HTTPException(503, f"could not look the job up with the platform: {exc}") from exc
            if doc is None:
                raise HTTPException(404, "unknown job (a run job is kept by the replica that ran it, in memory; sweep jobs are kept by the platform)")
            return JSONResponse({k: v for k, v in doc.items() if k not in ("saved", "replica")}, headers={"X-Job-Id": job_id, "X-Batteries-Used": f"{doc.get('batteries_used', 0):.6f}"})
        return JSONResponse(job.view(), headers=usage_headers(job))

    @app.delete("/v1/jobs/{job_id}")
    def cancel(job_id: str) -> dict[str, Any]:
        job = get_job(job_id)
        if job.status in ("queued", "running"):
            job.cancel = True
        return {"job_id": job_id, "status": job.status, "cancel_requested": job.cancel}

    @app.get("/v1/jobs/{job_id}/events")
    async def events(job_id: str) -> StreamingResponse:
        job = get_job(job_id)

        async def stream() -> Any:
            sent = 0
            while True:
                batch = job.events[sent:]
                for e in batch:
                    yield f"event: {e.get('type', 'log')}\ndata: {json.dumps(e)}\n\n"
                sent += len(batch)
                if job.done.is_set() and sent >= len(job.events):
                    return
                await asyncio.to_thread(job.done.wait, 0.25)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        from fastapi.openapi.utils import get_openapi

        spec = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
        spec["components"]["schemas"]["WorkflowInputs"] = input_schema(inst.graph)
        spec["components"]["schemas"]["WorkflowOutputs"] = output_schema(b["ir"])
        body = spec["components"]["schemas"].get("RunBody")
        if body:
            body["properties"]["inputs"] = {"$ref": "#/components/schemas/WorkflowInputs"}
        spec["components"]["schemas"]["JobResult"] = {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "status": {"enum": ["queued", "running", "succeeded", "failed", "cancelled"]},
                "outputs": {"$ref": "#/components/schemas/WorkflowOutputs"},
                "error": {"type": ["string", "null"]},
                "cached": {"type": "boolean"},
                "batteries_used": {"type": "number"},
            },
        }
        for path in ("/v1/run", "/v1/jobs/{job_id}"):
            for op in spec["paths"].get(path, {}).values():
                op.setdefault("responses", {})["200"] = {"description": "The job", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/JobResult"}}}}
        spec["components"]["securitySchemes"] = {"apiKey": {"type": "http", "scheme": "bearer"}}
        spec["security"] = [{"apiKey": []}]
        app.openapi_schema = spec
        return spec

    app.openapi = openapi  # type: ignore[method-assign]
    return app


if qstudio_config.environ.get("QSTUDIO_INSTANCE_BUNDLE") or qstudio_config.environ.get(bundlevar.B64_VAR) or Path("/instance/bundle.json").exists():
    app = create_app()
