"""Runs: queued, executed by workers, streamed live, persisted in the store.

``RunService.start`` records a run and either serves it from the result cache
(deterministic simulator runs only) or queues it on ``Jobs`` — the API's own
thread pool by default, Redis plus ``qstudio_api.worker`` processes when
``QSTUDIO_REDIS_URL`` is set. ``execute`` is the worker side: it loads the
stored IR and config, injects the org's secrets in memory, runs, offloads a
large result to object storage, and writes the outcome. Live events go
through ``Jobs`` (a Redis stream across processes); the full log is stored
with the run when it ends.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import traceback
from dataclasses import asdict, replace
from collections.abc import Callable
from typing import Any

from qstudio_build import IRDocument
from qstudio_compile.compilers import set_store as set_compile_store
from qstudio_exec import RunCancelled, RunConfig, RunError, RunPaused, Runner, environment_versions, get_backend

from .batteries import Batteries, enabled as batteries_enabled
from .cache import ResultCache, SqlStageCache, cache_key
from .jobs import Jobs, LocalJobs, open_jobs
from .objects import ObjectStore, inline_max, open_objects
from .store import SqlStore, uuid7
from .sweeps import SqlPointCache
from .telemetry import attach_carrier, carrier, correlate, current_request_id, queue_dead_lettered, queue_reaped, queue_wait_ms, record_run, run_start_ms, tag_org, tracer
from .vault import ProjectSecrets, Vault, VaultError

DONE = ("succeeded", "failed", "cancelled", "blocked")
#: Not running and not waiting: the live log has ended (a paused run can resume).
STOPPED = (*DONE, "paused")


def config_json(config: RunConfig) -> dict[str, Any]:
    """What is stored and queued: never the credentials."""
    runtime = ("credentials", "max_sim_qubits", "sim_limits", "point_cache", "stage_cache", "load_table", "describe_table", "field_store", "hardware")
    data = asdict(replace(config, credentials={}, point_cache=None, stage_cache=None, load_table=None, describe_table=None, field_store=None, hardware=None))
    for key in runtime:
        data.pop(key, None)
    return data


def config_from_json(data: dict[str, Any]) -> RunConfig:
    return RunConfig(
        backends=list(data.get("backends", ["aer_statevector"])),
        conditions=dict(data.get("conditions", {})),
        stage_backends=dict(data.get("stage_backends", {})),
        sweep=data.get("sweep") or None,
        stop_after=data.get("stop_after") or None,
        reuse_stages=bool(data.get("reuse_stages", True)),
    )


#: The queued message when no worker takes the run's kind (a worker service not deployed, misconfigured or down).
NO_WORKER = {
    "sim": "No simulator worker is running (Railway service worker-sim). The run starts when one is online.",
    "loop": "No loop worker is running (Railway service worker-sim). The run starts when one is online.",
    "sweep": "No sweep worker is running (Railway service worker-sim). The run starts when one is online.",
    "qpu": "No hardware worker is running (Railway service worker-qpu). The run starts when one is online.",
}


def worker_kind(config: RunConfig, ir: IRDocument | None = None) -> str:
    """``qpu`` when any backend is hardware (slow vendor queues); ``sweep`` for a parameter
    sweep and ``loop`` for a variational loop (long; each its own pool, so neither starves
    short runs); else ``sim``."""
    names = dict.fromkeys([*config.backends, *config.stage_backends.values()])
    if any(get_backend(n).kind == "qpu" for n in names):
        return "qpu"
    if config.sweep:
        return "sweep"
    if ir is not None and any(s.get("engine") == "hybrid" for s in ir.data.get("stages", [])):
        return "loop"
    return "sim"


def _plain(value: Any) -> Any:
    """numpy scalars and arrays in a result become plain JSON values."""
    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def _slim(result: dict[str, Any]) -> dict[str, Any]:
    """What stays in the row when a result is offloaded: per-stage timing and metadata."""
    keep = ("id", "backend", "elapsed_ms", "metadata", "conditions")
    return {"offloaded": True, "stages": [{k: s[k] for k in keep if k in s} for s in result.get("stages", [])]}


log = logging.getLogger("qstudio.runs")

#: Why a run ended when the process executing it went away.
ORPHAN_ERROR = "Interrupted: the server restarted before this run finished. Run it again."
#: Why a run ended when its worker stopped (Redis queues: the lease expired; reap_expired_leases).
WORKER_STOPPED = "Worker stopped: the worker running this run stopped (crash or forced restart) and its lease expired."
WORKER_SHUTDOWN = "Worker shut down: the worker running this run was stopped for a deploy or a restart and the run did not finish within its drain time (QSTUDIO_WORKER_DRAIN_S)."


class RunService:
    def __init__(self, store: SqlStore, jobs: Jobs | None = None, objects: ObjectStore | None = None, batteries: Batteries | None = None) -> None:
        self.store = store
        self.batteries = batteries or Batteries(store)
        self.jobs = jobs or open_jobs()
        self.objects = objects or open_objects()
        # Compiled circuits are shared through the same object storage (compile/<key>.qpy).
        set_compile_store(self.objects)
        self.vault = Vault(store)
        self.project_secrets = ProjectSecrets(store)
        from .hardware import HardwareGate

        #: Real-hardware switches, caps, approvals and job records (hardware.py), checked again here at execution.
        self.hardware = HardwareGate(store)
        #: Runs this process is executing right now (see ``cancel``).
        self._executing: set[str] = set()
        #: Runs whose lease this worker lost (it stalled past it; the reaper handed the run on): they stop and
        #: write nothing (Redis queues; ``lease_lost``).
        self._lease_lost: set[str] = set()
        #: Runs this process started executing (the first is a cold start: qstudio.run.start_latency).
        self._started_runs = 0
        self._start_lock = threading.Lock()
        self.cache = ResultCache(store)
        #: ``(org, table_sha256) -> pyarrow.Table``: dataset rows for Table edges (set by the API).
        #: ``(org, table_sha256, progress=None) -> pyarrow.Table``; progress(done, total) as bytes arrive.
        self.table_loader: Callable[..., Any] | None = None
        #: ``(org, table_sha256) -> (name, bytes)``, for progress reports.
        self.table_describer: Callable[[str, str], tuple[str, int] | None] | None = None
        #: ``org -> FieldStore``: where physics nodes store frames and fields (the org's artifact blobs; set by the API).
        self.field_store_for: Callable[[str], Any] | None = None
        #: ``(record, result, status) -> events``: saves a finished run's artifacts (set by the API);
        #: ``result`` is partial for a failed or cancelled run. Returns events to log.
        self.on_finished: Callable[[dict[str, Any], dict[str, Any] | None, str], list[dict[str, Any]]] | None = None
        #: ``(record, cached_from_run_id)``: a run served from the cache references the original's artifacts.
        self.on_cached: Callable[[dict[str, Any], str], None] | None = None
        if isinstance(self.jobs, LocalJobs):
            self.jobs.execute = self.execute

    # -- reading ----------------------------------------------------------------------------
    def result(self, rec: dict[str, Any]) -> dict[str, Any] | None:
        ref = rec.get("result_ref")
        return json.loads(self.objects.get(ref)) if ref else rec.get("result")

    def live_events(self, run_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        cursor = ""
        while True:
            got, cursor = self.jobs.events(run_id, cursor, 0)
            if not got:
                return [e for e in out if e.get("type") != "status"]
            out.extend(got)

    def get(self, run_id: str) -> dict[str, Any] | None:
        """The full record, the result loaded from object storage if offloaded, live events while running."""
        rec = self.store.get(run_id)
        if rec is None:
            return None
        if rec["status"] not in DONE:
            rec["events"] = self.live_events(run_id)
        rec["events"] = rec.get("events") or []
        if rec.get("result_ref"):
            rec["result"] = self.result(rec)
        if batteries_enabled():
            rec["drained_micro"] = self.batteries.drained([run_id]).get(run_id)
        return rec

    # -- starting -----------------------------------------------------------------------------
    def start(
        self,
        ir: IRDocument,
        config: RunConfig,
        *,
        graph: dict[str, Any] | None = None,
        workflow: dict[str, Any] | None = None,
        rerun_of: str | None = None,
        compare_id: str | None = None,
        org_id: str = "local",
        user_id: str = "local",
        use_cache: bool = True,
        checkpoint: dict[str, Any] | None = None,
        run_id: str | None = None,
        checks: dict[str, Any] | None = None,
    ) -> str:
        """Queue a run (or serve it from the cache). ``checkpoint``: loop states to resume from (by stage).

        ``run_id`` launches a record that already exists (a run whose checks just
        passed, see pipeline.py); its events so far are kept.
        """
        existing = self.store.get(run_id) if run_id else None
        run_id = run_id or uuid7()
        wf = workflow or {}
        key = cache_key(ir, config)
        record: dict[str, Any] = {
            "id": run_id,
            "created": existing["created"] if existing else time.time(),
            "status": "queued",
            "ir_hash": ir.content_hash,
            "graph_hash": ir.data.get("graph_hash"),
            "workflow_id": wf.get("id"),
            "workflow_name": wf.get("name") or (graph or {}).get("name"),
            "project_id": wf.get("project_id"),
            "backends": list(config.backends),
            "graph": graph,
            "ir": ir.data,
            "config": config_json(config),
            "versions": environment_versions(),
            "rerun_of": rerun_of,
            "compare_id": compare_id,
            "org_id": org_id,
            "user_id": user_id,
            "cache_key": key,
        }
        if checks is not None:
            record["checks"] = checks
        before = list((existing or {}).get("events") or [])

        def write(rec: dict[str, Any]) -> None:
            if existing:
                statement = self.store.update_statement(run_id, **{k: v for k, v in rec.items() if k != "id"})
            else:
                statement = self.store.create_statement(rec)
            if rec.get("status") == "queued":
                # It takes a concurrency slot: the plan's limit is checked again in the same transaction as
                # this write, under the org's lock, so two simultaneous starts cannot both take the last slot (BT-10).
                self.batteries.admit_write(org_id, run_id, statement)
            else:
                self.store.execute(*statement)

        if checkpoint:
            record["checkpoint"] = checkpoint
            use_cache = False
        hit = self.cache.lookup(org_id, key) if key and use_cache else None
        if hit is not None:
            now = time.time()
            event = {
                "t": 0.0,
                "type": "cache_hit",
                "message": f"Served from cache: identical IR, conditions, seeds and versions as run {hit['id']}. Nothing was recomputed.",
                "cached_from": hit["id"],
                "drained": 0,
            }
            write(
                {**record, "status": "succeeded", "started": now, "finished": now, "cached_from": hit["id"], "result": hit.get("result"), "result_ref": hit.get("result_ref"), "result_bytes": 0, "events": [*before, event]}
            )
            self.jobs.add_event(run_id, event)
            if existing:
                self.jobs.add_event(run_id, {"type": "status", "status": "succeeded"})
            if self.on_cached is not None:
                try:
                    self.on_cached({**record, "status": "succeeded"}, hit["id"])
                except Exception:  # noqa: S110 - artifacts are best effort; the cached run itself is served
                    pass
            self.batteries.record_cache_hit(org_id, user_id, run_id, hit["id"])
            record_run(record, "succeeded", True)
            return run_id
        kind = worker_kind(config, ir)
        ahead = self.jobs.ahead(kind)
        queued = {"t": 0.0, "type": "queued", "message": "Queued" + (f": {ahead} run(s) ahead" if ahead else ""), "position": ahead, "ts": time.time()}
        if self.jobs.live_workers(kind) == 0:
            # Redis queue and no worker heartbeat: say so, instead of a "Queued" that never moves.
            queued["no_worker"] = True
            queued["message"] = NO_WORKER.get(kind, NO_WORKER["sim"])
        request_id = current_request_id()
        if request_id:
            # The worker makes it current again: its log lines carry the request's id (Phase 2.5 M7).
            queued["request_id"] = request_id
        trace_ctx = carrier()
        if trace_ctx:
            # The worker continues this request's trace (W3C trace context, Monitor's traces).
            queued["trace"] = trace_ctx
        write({**record, "events": [*before, queued]})
        self.jobs.add_event(run_id, queued)
        self.jobs.submit(run_id, kind, priority=self.batteries.priority(org_id))
        return run_id

    def cancel(self, run_id: str) -> str:
        """Cancel a queued or running run; returns its status afterwards."""
        if self.store.transition(run_id, ("queued",), status="cancelled", finished=time.time(), error="Cancelled before it started."):
            self.jobs.add_event(run_id, {"type": "status", "status": "cancelled"})
            self.jobs.finish(run_id)
            return "cancelled"
        rec = self.store.get(run_id)
        if rec is not None and rec["status"] == "running":
            if self.jobs.kind == "local" and run_id not in self._executing:
                # No worker in this process holds it: it was interrupted (a restart) and
                # only the row says running. The local pool is the only pool there is.
                if self.store.transition(run_id, ("running",), status="cancelled", finished=time.time(), error=ORPHAN_ERROR):
                    self.jobs.add_event(run_id, {"type": "status", "status": "cancelled"})
                    self.jobs.finish(run_id)
                    return "cancelled"
            elif self.jobs.kind == "redis" and getattr(self.jobs, "lease_owner", None) is not None and self.jobs.lease_owner(run_id) is None:  # type: ignore[attr-defined]
                # No worker holds a live lease on it: the worker died (BT-04). Nothing will read a cancel flag,
                # so the row is ended here; its processing entry is cleaned up by the reaper.
                error = f"Cancelled. {WORKER_STOPPED}"
                event = {"t": 0.0, "type": "cancelled", "message": error}
                if self.store.transition(run_id, ("running",), status="cancelled", finished=time.time(), error=error, events=[*(rec.get("events") or []), event]):
                    self.jobs.add_event(run_id, event)
                    self.jobs.add_event(run_id, {"type": "status", "status": "cancelled"})
                    self.jobs.finish(run_id)
                    self._after_orphaned_hardware(run_id)
                    return "cancelled"
            else:
                self.jobs.cancel(run_id)  # the runner stops at its next event
        return rec["status"] if rec else "unknown"

    def reap_orphans(self) -> list[str]:
        """Fail the runs a previous process left queued or running.

        With the local thread pool every queued or running row at start-up is an
        orphan: the queue lived in the process that died, so nothing will ever
        pick the run up or finish it, and until now each one kept a concurrency
        slot for good ("6 run(s) already queued or running"). A queue shared by
        several workers (Redis) may have live owners, so nothing is touched there.
        Returns the ids reaped.
        """
        if self.jobs.kind != "local":
            return []
        reaped: list[str] = []
        for row in self.store.query("SELECT id FROM runs WHERE status IN ('queued', 'running')"):
            run_id = row["id"]
            rec = self.store.get(run_id)
            if rec is None:
                continue
            event = {"t": 0.0, "type": "status", "status": "failed", "message": ORPHAN_ERROR}
            if self.store.transition(run_id, ("queued", "running"), status="failed", finished=time.time(), error=ORPHAN_ERROR, events=[*(rec.get("events") or []), event]):
                reaped.append(run_id)
        if reaped:
            log.warning("reaped %d run(s) interrupted by an earlier restart", len(reaped))
        return reaped

    # -- reliable queue (Redis): expired leases ------------------------------------------------------
    def lease_lost(self, run_id: str) -> None:
        """Called by the worker's heartbeat: this worker no longer owns the run. It stops at its next event and
        writes nothing; whoever took the run over (or the reaper's verdict) stands."""
        self._lease_lost.add(run_id)

    def _is_hardware_started(self, run_id: str, rec: dict[str, Any], kind: str) -> bool:
        """A run that may have sent work to a provider: on the qpu queue, or with any ``hardware_jobs`` record."""
        if kind == "qpu":
            return True
        try:
            return bool(self.store.query("SELECT 1 AS one FROM hardware_jobs WHERE run_id = ? LIMIT 1", (run_id,)))
        except Exception:  # noqa: BLE001 - no hardware table (an old schema): no hardware work recorded
            return False

    def _kind_of(self, rec: dict[str, Any], job: dict[str, Any] | None) -> str:
        if job and job.get("kind") in ("sim", "qpu", "loop", "sweep"):
            return str(job["kind"])
        return worker_kind(config_from_json(rec.get("config") or {}), IRDocument(rec["ir"]))

    def _after_orphaned_hardware(self, run_id: str) -> None:
        """A hardware run ended without its worker: settle its provider jobs now (hardware.py ``reconcile``)."""
        try:
            if self.store.query("SELECT 1 AS one FROM hardware_jobs WHERE run_id = ? AND status IN ('submitting', 'submitted') LIMIT 1", (run_id,)):
                self.reconcile_hardware()
        except Exception:  # noqa: BLE001 - the scheduler's hardware reaper retries on its own schedule
            log.warning("hardware reconciliation after orphaned run %s failed; the scheduled reaper will retry", run_id)

    def recover(self, job: dict[str, Any], reason: str = WORKER_STOPPED) -> str:
        """What happens to a job whose worker's lease expired. Returns ``requeued``, ``failed`` or ``dropped``.

        The rule (SERVICES.md, worker-sim / worker-qpu):

        * the run already ended (succeeded, failed, cancelled, blocked, paused) or is gone: drop the job;
        * the run never started (still ``queued``): deliver it again; nothing has run;
        * the run started (``running``) on real hardware (the qpu queue, or any ``hardware_jobs`` record): **never**
          resubmitted. It fails with the reason; its provider jobs are settled by the hardware reaper from their
          ``hardware_jobs`` records (charged if finished, cancelled at the provider if not);
        * the run started on a simulator, loop or sweep worker: deliver it again. Simulators are deterministic and
          side-effect free; a loop resumes from its last checkpoint. Stages metered before the crash are metered
          again when they are recomputed (owner decision, docs/release/BUG_TRIAGE.md BT-04);
        * a job delivered ``QSTUDIO_QUEUE_MAX_ATTEMPTS`` times goes to the dead letters and the run fails.

        Failing a run releases its concurrency slot (``Batteries.check_start`` counts queued and running rows)."""
        from .jobs import max_attempts

        run_id = str(job["run_id"])
        rec = self.store.get(run_id)
        if rec is None or rec["status"] not in ("queued", "running"):
            return "dropped"
        kind = self._kind_of(rec, job)
        attempt = int(job.get("attempt") or 1)
        started = rec["status"] == "running"
        events = list(rec.get("events") or [])
        if started and self._is_hardware_started(run_id, rec, kind):
            error = f"{reason} The run was on real hardware, so it is not resubmitted automatically; its provider jobs are reconciled (charged if finished, cancelled if not). Run it again if you need the result."
            outcome = "failed"
        elif attempt >= max_attempts():
            error = f"{reason} It was delivered {attempt} attempt(s), the most allowed ({max_attempts()}); it was not retried again."
            outcome = "failed"
            dead = getattr(self.jobs, "dead_letter", None)
            if dead is not None:
                dead(job, error)
                queue_dead_lettered.add(1, {"kind": kind})
        else:
            message = f"Requeued: worker stopped {'during' if started else 'before'} the run (attempt {attempt + 1} of {max_attempts()})."
            event = {"t": 0.0, "type": "requeued", "message": message, "attempt": attempt + 1, "ts": time.time()}
            if not self.store.transition(run_id, ("queued", "running"), status="queued", started=None, events=[*events, event]):
                return "dropped"  # cancelled or finished meanwhile
            self.jobs.add_event(run_id, event)
            self.jobs.requeue(job, kind)  # type: ignore[attr-defined]
            log.warning("queue: run %s requeued after its worker stopped (attempt %d)", run_id, attempt + 1, extra={"run_id": run_id})
            return "requeued"
        event = {"t": 0.0, "type": "error", "message": error}
        if not self.store.transition(run_id, ("queued", "running"), status="failed", finished=time.time(), error=error, events=[*events, event]):
            return "dropped"
        self.jobs.add_event(run_id, event)
        self.jobs.add_event(run_id, {"type": "status", "status": "failed"})
        self.jobs.finish(run_id)
        log.warning("queue: run %s failed after its worker stopped: %s", run_id, error, extra={"run_id": run_id})
        record_run(rec, "failed", False, events, error)
        if started:
            self._after_orphaned_hardware(run_id)
        return outcome

    def hand_back(self, job: dict[str, Any], reason: str = WORKER_SHUTDOWN) -> str:
        """A draining worker gives back the run it holds (Phase 2.5 M5): its drain time ran out (worker.py ``Drain``).

        The run in hand is told its lease is lost (it stops at its next event and writes nothing), the job leaves
        this worker's processing list with one atomic ``LREM`` and its lease is dropped, then the reaper's rule
        decides (``recover``): a simulator, loop or sweep run is delivered again at once; a hardware run that
        started is failed, never resubmitted. ``dropped`` when the run ended or was acknowledged meanwhile."""
        run_id = str(job["run_id"])
        self.lease_lost(run_id)
        jobs: Any = self.jobs
        if jobs.kind != "redis":
            return "dropped"
        raw = job.get("_raw") or json.dumps({k: v for k, v in job.items() if not k.startswith("_")})
        if not jobs.claim_expired(jobs.worker_id, raw):
            return "dropped"  # acknowledged already: the run ended in time
        if jobs.lease_owner(run_id) == jobs.worker_id:
            jobs.redis.delete(jobs.lease_key(run_id))
        outcome = self.recover(job, reason)
        log.warning("worker %s: drain time over; run %s handed back (%s)", jobs.worker_id, run_id, outcome, extra={"run_id": run_id})
        return outcome

    def reap_expired_leases(self) -> dict[str, list[str]]:
        """The queue reaper (Redis): jobs of dead workers, and running rows no live lease holds. Run by the
        scheduler every ``QSTUDIO_QUEUE_REAP_INTERVAL`` seconds and by each worker at start; safe to run in
        several processes at once (each job is claimed with one atomic ``LREM``; each row moves with one
        conditional update). With the local thread pool it does nothing (``reap_orphans`` covers that)."""
        out: dict[str, list[str]] = {"requeued": [], "failed": [], "dropped": []}
        if self.jobs.kind != "redis":
            return out
        jobs: Any = self.jobs
        seen: set[str] = set()
        for worker, raw, job in jobs.expired_jobs():
            if not jobs.claim_expired(worker, raw):
                continue  # another reaper took it
            run_id = str(job.get("run_id"))
            seen.add(run_id)
            out[self.recover(job)].append(run_id)
        # A running row whose lease is gone but whose job is in no processing list (the worker acked after its
        # store write failed, or a reaper died between claim and requeue): the same rule, from the row.
        for row in self.store.query("SELECT id FROM runs WHERE status = 'running'"):
            run_id = row["id"]
            if run_id in seen or jobs.lease_owner(run_id) is not None:
                continue
            out[self.recover({"run_id": run_id, "attempt": max(1, len([e for e in (self.store.get(run_id) or {}).get("events") or [] if isinstance(e, dict) and e.get("type") == "requeued"]) + 1)})].append(run_id)
        for outcome, ids in out.items():
            if ids:
                queue_reaped.add(len(ids), {"outcome": outcome})
        if any(out[k] for k in ("requeued", "failed")):
            log.warning("queue reaper: %d requeued, %d failed", len(out["requeued"]), len(out["failed"]))
        return out

    def pause(self, run_id: str) -> str:
        """Ask a running loop to stop at its next iteration, keeping a checkpoint to resume from."""
        rec = self.store.get(run_id)
        if rec is None:
            return "unknown"
        if rec["status"] == "running":
            self.jobs.pause(run_id)
            return "pausing"
        return rec["status"]

    def resume(self, run_id: str) -> str:
        """Queue a paused (or cancelled, or failed) run again; loops continue from their checkpoints."""
        rec = self.store.get(run_id)
        if rec is None:
            return "unknown"
        if rec["status"] not in ("paused", "cancelled", "failed") or not rec.get("checkpoint"):
            raise RunError(f"run {run_id} is {rec['status']} and has no checkpoint to resume from")
        events = list(rec.get("events") or [])
        done = sorted(rec["checkpoint"])
        event = {"t": 0.0, "type": "resumed", "message": f"Resumed from the checkpoint of {', '.join(done)}."}
        if not self.store.transition(run_id, ("paused", "cancelled", "failed"), status="queued", error=None, events=[*events, event]):
            return self.store.get(run_id)["status"]  # type: ignore[index]
        self.jobs.reset_events(run_id)
        self.jobs.add_event(run_id, event)
        config = config_from_json(rec.get("config") or {})
        self.jobs.submit(run_id, worker_kind(config, IRDocument(rec["ir"])), priority=self.batteries.priority(rec["org_id"]))
        return "queued"

    # -- executing (worker side) --------------------------------------------------------------
    def execute(self, run_id: str) -> None:
        if not self.store.transition(run_id, ("queued",), status="running", started=time.time()):
            return  # cancelled while queued, or taken by another worker
        self._executing.add(run_id)
        rec = self.store.get(run_id) or {}
        queued = next((e for e in reversed(rec.get("events") or []) if isinstance(e, dict) and e.get("type") == "queued"), None) or {}
        try:
            with correlate(queued.get("request_id"), run_id), attach_carrier(queued.get("trace")), tracer.start_as_current_span("qstudio.worker.run", attributes={"qstudio.run_id": run_id}):
                tag_org(rec.get("org_id"))
                self._execute(run_id)
        finally:
            self._executing.discard(run_id)
            self._lease_lost.discard(run_id)

    def _execute(self, run_id: str) -> None:
        rec = self.store.get(run_id)
        assert rec is not None
        events: list[dict[str, Any]] = list(rec.get("events") or [])

        def emit(event: dict[str, Any]) -> None:
            events.append(event)
            self.jobs.add_event(run_id, event)

        if rec.get("started"):
            pool = worker_kind(config_from_json(rec.get("config") or {}), IRDocument(rec["ir"]))
            queued_at = next((float(e["ts"]) for e in reversed(events) if isinstance(e, dict) and e.get("type") in ("queued", "requeued") and e.get("ts")), rec["created"])
            # Queue wait: queued → taken (M7: from the queued time, so the checks before it are not counted here).
            queue_wait_ms.record(max(0.0, rec["started"] - queued_at) * 1000, {"pool": pool, "org": rec.get("org_id") or "_system"})
            # Run start: created (Run clicked) → execution starting; the worker's first run is "cold".
            with self._start_lock:
                start = "warm" if self._started_runs else "cold"
                self._started_runs += 1
            run_start_ms.record(max(0.0, rec["started"] - rec["created"]) * 1000, {"pool": pool, "start": start})
        emit({"t": 0.0, "type": "running", "message": f"Started after {max(0.0, rec['started'] - rec['created']):.2f} s in the queue" if rec.get("started") else "Started"})
        log.info("run %s started", run_id, extra={"event": "run.started", "run_id": run_id, "org_id": rec.get("org_id")})

        result: dict[str, Any] | None = None
        error: str | None = None
        runner: Runner | None = None
        hardware_run = False
        try:
            config = config_from_json(rec.get("config") or {})
            try:
                config.credentials = self.vault.values(rec["org_id"])
                if rec.get("project_id"):
                    # The project's own secrets win over the org's (only those available to its runs).
                    config.credentials.update(self.project_secrets.values(rec["org_id"], rec["project_id"]))
            except VaultError as exc:
                raise RunError(f"Could not load this org's secrets: {exc}") from exc
            from .hardware import hardware_backends

            if hardware_backends(config, config.credentials):
                # Real hardware: the switches, the org's own key and a recorded approval for this very execution,
                # checked here again whatever the API did; then every job goes through the run's control.
                config.hardware = self.hardware.check_execution(rec, config.credentials)
                hardware_run = True
            meter = None
            config.checkpoints = dict(rec.get("checkpoint") or {})
            config.point_cache = SqlPointCache(self.store, rec["org_id"])
            config.stage_cache = SqlStageCache(self.store, rec["org_id"])
            if self.table_loader is not None:
                org = rec["org_id"]
                loader = self.table_loader
                config.load_table = lambda sha, progress=None: loader(org, sha, progress)
                if self.table_describer is not None:
                    describe = self.table_describer
                    config.describe_table = lambda sha: describe(org, sha)
            if self.field_store_for is not None:
                config.field_store = self.field_store_for(rec["org_id"])
            if batteries_enabled():
                config.max_sim_qubits = int(self.batteries.perks(rec["org_id"])["sim_qubits"])
                config.sim_limits = self.batteries.sim_limits(rec["org_id"])
                config.sim_battery_rate = self.batteries.simulator_rate()

                def meter(stage: dict[str, Any], backend: Any, usage: dict[str, Any] | None) -> dict[str, Any] | None:
                    return self.batteries.meter(rec["org_id"], rec.get("user_id"), run_id, stage, backend.kind if backend else None, usage)

            checkpoints = dict(config.checkpoints)

            def save(stage: str, state: dict[str, Any]) -> None:
                checkpoints[stage] = state
                self.store.update(run_id, checkpoint=checkpoints)

            runner = Runner(
                IRDocument(rec["ir"]),
                config,
                emit=emit,
                should_cancel=lambda: run_id in self._lease_lost or self.jobs.cancelled(run_id),
                meter=meter,
                should_pause=lambda: self.jobs.paused(run_id),
                on_checkpoint=save,
            )
            result = runner.run()
            status = "succeeded"
        except RunPaused as exc:
            error = None
            emit({"type": "paused", "message": f"Paused: {exc}. Resume continues from the checkpoint.", "stage": exc.stage})
            status = "paused"
        except RunCancelled:
            error = "Cancelled while running."
            emit({"type": "cancelled", "message": error})
            status = "cancelled"
        except RunError as exc:
            error = str(exc)
            emit({"type": "error", "message": error, "stage": exc.stage})
            status = "failed"
        except Exception as exc:  # unexpected: keep the trace in the log
            error = f"{type(exc).__name__}: {exc}"
            emit({"type": "error", "message": error, "trace": traceback.format_exc(limit=5)})
            status = "failed"
        if hardware_run:
            try:
                rec_hw = self.hardware.reconcile_run(run_id)
                if rec_hw is not None:
                    # Estimated vs actual, recorded with the run (the approval holds the estimate, hardware_jobs the actuals).
                    emit({"type": "hardware", "message": f"QPU: {rec_hw['actual_jobs']} job(s), {rec_hw['actual_seconds']:g} s (estimated {rec_hw['estimated_jobs']} job(s), ~{rec_hw['estimated_seconds']} s)", **rec_hw})
            except Exception as exc:  # noqa: BLE001 - reconciliation is a report; it never changes the outcome
                log.warning("hardware reconciliation failed for run %s: %s", run_id, exc)
        # A run that stopped early still reports the stages it finished (saved as incomplete artifacts).
        partial = runner.partial() if result is None and status != "paused" and runner is not None and hasattr(runner, "completed_stages") else None
        fields: dict[str, Any] = {"status": status, "finished": time.time(), "error": error, "events": events, "result": result}
        if status == "succeeded":
            fields["checkpoint"] = None  # nothing left to resume
        if result is not None:
            result = json.loads(json.dumps(result, default=_plain))
            fields["result"] = result
            blob = json.dumps(result, separators=(",", ":")).encode()
            fields["result_bytes"] = len(blob)
            if len(blob) > inline_max():
                ref = f"results/{rec['org_id']}/{run_id}.json"
                self.objects.put(ref, blob)
                fields.update(result=_slim(result), result_ref=ref)
        if result is None and partial and _holds_stored_frames(partial):
            # A run that stopped on NaN/Inf kept the frames written before it (PLAN.md §7): its partial result
            # (marked "partial") stays on the record so the frame API and the Simulation window can reach them.
            fields["result"] = json.loads(json.dumps(partial, default=_plain))
        if run_id in self._lease_lost:
            log.warning("run %s: lease lost while running; outcome %s discarded", run_id, status, extra={"run_id": run_id})
            return
        if self.on_finished is not None and status != "paused":
            # Saved before the run is marked finished, so whoever sees it end finds its artifacts.
            try:
                saved = result if result is not None else (json.loads(json.dumps(partial, default=_plain)) if partial else None)
                checkpoint = self.store.get(run_id) or {}
                final = {**rec, **{k: v for k, v in fields.items() if k != "result"}, "checkpoint": checkpoint.get("checkpoint") if status != "succeeded" else None}
                for event in self.on_finished(final, saved, status):
                    emit(event)
            except Exception as exc:  # artifacts must never change a run's outcome
                emit({"type": "warning", "message": f"Artifacts were not saved: {type(exc).__name__}: {exc}"})
        if run_id in self._lease_lost:
            # This worker stalled past its lease and the reaper handed the run on (requeued or failed it): the
            # outcome here is stale. Write nothing, so a run is never finished twice or overwritten (BT-04).
            log.warning("run %s: lease lost while running; outcome %s discarded", run_id, status, extra={"run_id": run_id})
            return
        # Persist before announcing the end, so a reader that sees it finds the stored result.
        try:
            self.store.update(run_id, **fields)
        except Exception as exc:  # never leave a run "running" because its outcome could not be saved
            status, error = "failed", f"the run finished but its result could not be saved: {type(exc).__name__}: {exc}"
            self.store.update(run_id, status=status, finished=time.time(), error=error, result=None)
        if status == "succeeded" and rec.get("cache_key"):
            self.cache.remember(rec["org_id"], rec["cache_key"], run_id)

        record_run(rec, status, False, events, error)
        log.info("run %s %s", run_id, status, extra={"event": "run.finished", "run_id": run_id, "status": status, "org_id": rec.get("org_id")})
        self.jobs.add_event(run_id, {"type": "status", "status": status})
        self.jobs.finish(run_id)

    def reconcile_hardware(self) -> dict[str, list[str]]:
        """The orphan reaper for provider jobs (hardware.py ``reconcile``): on worker and API start, and on a schedule."""
        from .hardware import ledger_charge, provider_fetch

        return self.hardware.reconcile(provider_fetch(self.store), ledger_charge(self.batteries) if batteries_enabled() else None)

    def wait(self, run_id: str, timeout_s: float = 120) -> dict[str, Any] | None:
        """Block until a run ends (tests, CLI)."""
        end = time.time() + timeout_s
        while time.time() < end:
            rec = self.store.get(run_id)
            if rec is None or rec["status"] in STOPPED:
                return self.get(run_id)
            time.sleep(0.05)
        return self.get(run_id)


def _holds_stored_frames(result: dict[str, Any]) -> bool:
    """Does a (partial) result name stored simulation frames (a stored ``qstudio.field-ref/v1``)?"""
    for stage in result.get("stages") or []:
        for value in (stage.get("outputs") or {}).values():
            if isinstance(value, dict) and value.get("kind") == "qstudio.field-ref/v1" and value.get("stored"):
                return True
    return False
