"""Run worker: ``python -m qstudio_api.worker --kinds sim,qpu``.

Takes runs from the Redis queues (``QSTUDIO_REDIS_URL``) and executes them
against the shared store and object storage. Start as many as you need; each
run is claimed atomically, so two workers never execute the same run. Runs
stay queued while no worker is up. Stops cleanly on SIGTERM after the run in
hand (it stops taking new runs at once). With ``PORT`` set it answers
``/healthz`` (the process lives) and ``/readyz`` (Redis answers, the heartbeat
is fresh, not stopping) there. With ``QSTUDIO_ENV=production`` it checks the
settings first (settings.py) and refuses a database schema that is behind the code.

Reliable delivery (jobs.py): a taken job sits on this worker's processing list
under a lease that a heartbeat thread renews; the job is acknowledged when the
run ends. At start the worker runs the queue reaper once, so jobs of a worker
that died are requeued or failed (runs.py ``recover``) even before the
scheduler's next pass.
"""

from __future__ import annotations

import argparse
import logging
import qstudio_config
import signal
import sys
import threading
from collections.abc import Callable
from typing import Any

from .jobs import KINDS, Heartbeat, RedisJobs
from .runs import RunService
from .store import open_store
from .telemetry import correlate, setup

log = logging.getLogger("qstudio.worker")


def drain_seconds(env: Any = None) -> float:
    """How long a worker may finish the run in hand after SIGTERM before it hands it back (``QSTUDIO_WORKER_DRAIN_S``).

    Default: the platform's drain window less 10 s (``RAILWAY_DEPLOYMENT_DRAINING_SECONDS``, which Railway sets
    from the service's ``drainingSeconds``), so the hand-back is done before the platform kills the process;
    20 s when neither is set (compose ``stop_grace_period`` is 60 s for workers)."""
    env = qstudio_config.environ if env is None else env
    raw = (env.get("QSTUDIO_WORKER_DRAIN_S") or "").strip()
    try:
        if raw:
            return max(0.0, float(raw))
    except ValueError:
        pass
    platform = (env.get("RAILWAY_DEPLOYMENT_DRAINING_SECONDS") or "").strip()
    if platform.isdigit():
        return max(5.0, float(platform) - 10.0)
    return 20.0


class Drain:
    """Graceful shutdown of a worker (Phase 2.5 M5): on SIGTERM take no new run; the run in hand finishes within
    ``deadline_s`` or is handed back (``RunService.hand_back``: a simulator run is delivered again at once, a
    hardware run that started is failed, never resubmitted), so a deploy never waits for a lease to expire."""

    def __init__(self, runs: Any, deadline_s: float, *, timer: Callable[[float, Callable[[], None]], Any] | None = None) -> None:
        self.runs = runs
        self.deadline_s = float(deadline_s)
        self.stopping = threading.Event()
        self.job: dict[str, Any] | None = None
        self.handed_back: str | None = None
        self._lock = threading.Lock()
        self._timer = timer or self._thread_timer

    @staticmethod
    def _thread_timer(seconds: float, fn: Callable[[], None]) -> Any:
        t = threading.Timer(seconds, fn)
        t.daemon = True
        t.name = "qstudio-worker-drain"
        t.start()
        return t

    def holding(self, job: dict[str, Any] | None) -> None:
        with self._lock:
            self.job = job

    def begin(self, signum: int = signal.SIGTERM) -> None:
        if self.stopping.is_set():
            return
        self.stopping.set()
        with self._lock:
            busy = self.job is not None
        log.info("worker: stopping (signal %s); %s", signum, f"the run in hand has {self.deadline_s:g} s to finish" if busy else "no run in hand")
        self._timer(self.deadline_s, self.expire)

    def expire(self) -> str | None:
        """The drain time is over: hand back the run still in hand (if any)."""
        with self._lock:
            job = self.job
        if job is None:
            return None
        try:
            self.handed_back = self.runs.hand_back(job)
        except Exception:  # noqa: BLE001 - the reaper settles it once the lease expires
            log.exception("worker: could not hand back run %s; the queue reaper will settle it", job.get("run_id"))
            self.handed_back = "error"
        return self.handed_back


def readiness(jobs: Any, last_beat: float, store: Any, objects: Any, draining: bool) -> tuple[bool, list[dict[str, Any]]]:
    """A worker's ``/readyz``: the queue answers and the heartbeat is fresh (``jobs.worker_ready``), and, like the
    API's, the database answers, its schema is at the code's head and the object store answers (lifecycle.py)."""
    from .jobs import worker_ready
    from .lifecycle import readiness as dependencies

    ok_q, checks_q = worker_ready(jobs, last_beat, draining=draining)
    ok_d, checks_d = dependencies(store, None, objects)
    return ok_q and ok_d, checks_q + checks_d


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qstudio-worker", description=__doc__.splitlines()[0])
    parser.add_argument("--kinds", default="sim,qpu,loop,sweep", help="queues to take from: sim, qpu, loop, sweep (default: all four)")
    args = parser.parse_args(argv)
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    if not kinds or any(k not in KINDS for k in kinds):
        parser.error(f"--kinds must be a comma list of {', '.join(KINDS)}")
    from .settings import SettingsError, enforce

    try:
        enforce("worker")  # production: one message listing every missing or invalid setting
    except SettingsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    url = qstudio_config.environ.get("QSTUDIO_REDIS_URL")
    if not url:
        print("qstudio-worker: set QSTUDIO_REDIS_URL (without Redis the API runs jobs itself).", file=sys.stderr)
        return 2
    setup("qstudio-worker")
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    jobs = RedisJobs(url)
    from .store import SchemaAheadError, SchemaBehindError

    try:
        store = open_store()  # production: never migrates; a schema behind (or ahead of) the code is refused
    except (SchemaBehindError, SchemaAheadError) as exc:
        print(str(exc), file=sys.stderr)
        return 3
    from .settings import check_database, format_problems

    if problems := check_database(store):
        print(format_problems(problems), file=sys.stderr)
        return 2
    from .secret_keys import enforce as enforce_secret_key

    enforce_secret_key(store, "qstudio-worker")  # fails closed on a changed QSTUDIO_SECRET_KEY
    runs = RunService(store, jobs)
    try:
        # Jobs of workers that died (expired leases): requeued or failed (runs.py ``recover``) before taking new work.
        runs.reap_expired_leases()
    except Exception:  # noqa: BLE001 - the scheduler reaps too; never block a worker from starting
        log.exception("queue reaper at worker start failed")
    try:
        # Provider jobs a crashed worker left behind (hardware.py): charged if finished, cancelled if not.
        runs.reconcile_hardware()
    except Exception:  # noqa: BLE001 - the reaper also runs on the scheduler; never block a worker from starting
        log.exception("hardware reconciliation at worker start failed")
    # Dataset rows for Table edges, read from the same blob store as the API's.
    from .blobs import Blobs
    from .datasets import Datasets

    blobs = Blobs(runs.objects, store)
    runs.table_loader = Datasets(store, blobs, runs.batteries.storage_limits).table_by_sha
    # Finished runs save their artifacts here, in the worker, like on the API.
    from .artifacts import Artifacts, hooks
    from .batteries import enabled as batteries_enabled
    from .vault import VaultError

    def secret_values(org_id: str) -> list[str]:
        try:
            return list(runs.vault.values(org_id).values())
        except VaultError:
            return []

    artifacts = Artifacts(store, blobs, runs.batteries.storage_limits, secret_values)
    runs.on_finished, runs.on_cached = hooks(artifacts, (lambda run_id: runs.batteries.drained([run_id]).get(run_id)) if batteries_enabled() else None)
    from .post import with_post

    runs.on_finished = with_post(runs.on_finished, store)  # stage S8 (post.py)
    if {"sim", "sweep"} & set(kinds):
        # The NumPy solvers run on this (main) thread: keep glibc from trimming and re-faulting the heap every
        # step (2-2.5x on 64²-256², measured in Phase 2.0 M9; qstudio_physics.allocator).
        from qstudio_physics.allocator import tune_allocator

        log.info("worker: solver heap settings %s", "applied" if tune_allocator() else "not available (not glibc)")
    if {"sim", "loop", "sweep"} & set(kinds):
        # MENOS calibrates itself on first use: pay that here, not on a user's first run.
        from qstudio_exec.menos_backend import warm

        warm()
    drain = Drain(runs, drain_seconds())

    def stop(signum: int, _frame: object) -> None:
        drain.begin(signum)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    jobs.kinds = list(kinds)
    # The lease heartbeat, also this worker's liveness record (qstudio:worker:<id>) and its readiness.
    heartbeat = Heartbeat(jobs, runs.lease_lost).start()
    port = (qstudio_config.environ.get("PORT") or "").strip()
    if port.isdigit():
        from .lifecycle import serve_health

        serve_health(int(port), ready=lambda: readiness(jobs, heartbeat.last, runs.store, runs.objects, drain.stopping.is_set()), host=qstudio_config.environ.get("QSTUDIO_HOST") or "::")
    log.info("worker %s: taking %s runs (store %s, objects %s; drain %g s)", jobs.worker_id, ",".join(kinds), type(runs.store).__name__, runs.objects.kind, drain.deadline_s)
    while not drain.stopping.is_set():
        job = jobs.take(kinds, timeout_s=2)
        if job is None:
            continue
        run_id = job["run_id"]
        if drain.stopping.is_set():  # taken while SIGTERM arrived: give it straight back, never start it
            runs.hand_back(job)
            break
        with correlate(job.get("request_id"), run_id):  # every line of this run carries the request id (M7)
            _work(runs, jobs, job, heartbeat, drain)
    heartbeat.stop()
    try:
        jobs.retire()
    except Exception:  # noqa: BLE001 - its liveness record expires on its own
        log.exception("worker: could not retire from the queue")
    return 0


def _work(runs: Any, jobs: Any, job: dict[str, Any], heartbeat: Any, drain: Drain) -> None:
    """One taken job: execute the run, acknowledge it, log its outcome."""
    run_id = job["run_id"]
    log.info("worker: run %s (attempt %s)", run_id, job.get("attempt", 1), extra={"run_id": run_id})
    heartbeat.holding(run_id)
    drain.holding(job)
    try:
        runs.execute(run_id)
    except Exception:  # the store or object storage failed; the reaper settles the row once its lease is gone
        log.exception("worker: run %s could not be executed", run_id, extra={"run_id": run_id})
        return
    finally:
        drain.holding(None)
        heartbeat.holding(None)
        try:
            jobs.ack(job)
        except Exception:  # noqa: BLE001 - an unacknowledged job of a live worker is only reaped once it dies
            log.exception("worker: run %s could not be acknowledged", run_id, extra={"run_id": run_id})
    rec = runs.store.get(run_id)
    if rec is None:
        log.warning("worker: run %s is not in the store; skipped", run_id, extra={"run_id": run_id})
        return
    # org_id: Monitor files this line under the run's org (its run logs, searchable by run_id).
    log.info("worker: run %s %s", run_id, rec["status"], extra={"run_id": run_id, "status": rec["status"], "org_id": rec.get("org_id")})


if __name__ == "__main__":
    raise SystemExit(main())
