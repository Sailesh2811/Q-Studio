"""Job queue and live run events, behind two small interfaces.

* ``LocalJobs`` (default): a thread pool in the API process; events and
  cancel flags in memory. Nothing to install.
* ``RedisJobs`` (``QSTUDIO_REDIS_URL``): runs are pushed to a Redis list per
  worker kind and executed by separate worker processes
  (``python -m qstudio_api.worker``), which scale horizontally. Events go to a
  Redis stream per run that the API relays to the browser with blocking reads
  (no tight polling); cancel flags are Redis keys.

**Reliable delivery (Phase 2.5 M1, BT-04 / AV-3).** A worker takes a job with ``LMOVE`` from the queue onto its
own processing list (``qstudio:processing:<worker>``), atomically: a job is always in exactly one list, never
only in a dead process's memory. Taking it also sets the run's lease (``qstudio:lease:<run>`` = the worker id,
expiring after ``QSTUDIO_QUEUE_LEASE_S``) and the worker's liveness record (``qstudio:worker:<worker>``, same
expiry). The worker's heartbeat renews both every third of the lease while it lives; ``ack`` removes the job
and the lease when the run ends. A worker that dies (SIGKILL, OOM, a lost host) stops renewing: its liveness
record expires, and the reaper (``RunService.reap_expired_leases``: the scheduler every
``QSTUDIO_QUEUE_REAP_INTERVAL`` seconds, and each worker at start) handles what it held, with the rule in
``runs.py`` (requeue with a bounded attempt count, else fail; a hardware run that started is never resubmitted).
Jobs over ``QSTUDIO_QUEUE_MAX_ATTEMPTS`` deliveries go to ``qstudio:queue:dead`` (dead letters).

Worker kinds keep slow work apart: ``sim`` (CPU simulators), ``qpu``
(hardware submission, which waits on vendor queues), ``loop`` (variational
loops) and ``sweep`` (parameter sweeps), each its own pool, so long work never
starves short runs. Building the graph is milliseconds and stays in the API.
"""

from __future__ import annotations

import json
import logging
import math
import os
import qstudio_config
import secrets
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol

#: Queues: short simulator runs, hardware runs, and variational loops (long; their own pool).
KINDS = ("sim", "qpu", "loop", "sweep")
#: Connections of the API's Redis client used from threads (submit, status, events without a wait).
SYNC_CONNECTIONS = 256
#: How long a caller waits for a free pool connection before failing.
POOL_WAIT_S = 30


def async_connections() -> int:
    """Connections of the event-loop client: one per open run log while it waits (``QSTUDIO_REDIS_MAX_CONNECTIONS``)."""
    return int(qstudio_config.environ.get("QSTUDIO_REDIS_MAX_CONNECTIONS", "1024"))


#: Events of a finished run stay in Redis this long (the store keeps them for good).
EVENTS_TTL_S = 3600
#: Dead letters: jobs delivered ``max_attempts()`` times without finishing.
DEAD_KEY = "qstudio:queue:dead"
#: Every worker id that took work (the reaper walks their processing lists).
WORKERS_KEY = "qstudio:workers"
#: How often an idle worker looks at its queues again when all were empty (seconds).
POLL_S = 0.2

log = logging.getLogger("qstudio.jobs")


def _env_float(name: str, default: float, low: float) -> float:
    """A number setting, at least ``low``; unreadable or non-finite (``inf``, ``nan``) falls back to ``default``."""
    try:
        value = float(qstudio_config.environ.get(name) or default)
    except ValueError:
        return default
    return max(low, value) if math.isfinite(value) else default


def redis_expiry(seconds: float) -> int:
    """A duration as a Redis expiry: whole seconds, rounded up (a lease never ends before the configured time), at
    least 1. redis-py takes only an int or a timedelta for ``ex`` (``DataError: ex must be datetime.timedelta or
    int`` for 120.0) and Redis only an integer for EXPIRE; the lease settings are floats for timing."""
    return max(1, math.ceil(seconds))


def lease_seconds() -> float:
    """How long a worker's lease lasts without a heartbeat (``QSTUDIO_QUEUE_LEASE_S``, default 120: the owner's
    choice, 2026-11-09, so a solver step that holds the interpreter for a while is not mistaken for a dead worker)."""
    return _env_float("QSTUDIO_QUEUE_LEASE_S", 120.0, 3.0)


def max_attempts() -> int:
    """Deliveries of one job before it is dead-lettered (``QSTUDIO_QUEUE_MAX_ATTEMPTS``, default 3)."""
    return int(_env_float("QSTUDIO_QUEUE_MAX_ATTEMPTS", 3, 1))


def reap_interval() -> float:
    """Seconds between the scheduler's passes of the queue reaper (``QSTUDIO_QUEUE_REAP_INTERVAL``, default 15)."""
    return _env_float("QSTUDIO_QUEUE_REAP_INTERVAL", 15.0, 1.0)


def new_worker_id() -> str:
    """Unique per process: host, pid and a random suffix (a restarted container may reuse both)."""
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"


class Jobs(Protocol):
    kind: str

    def submit(self, run_id: str, worker_kind: str, priority: bool = False) -> None: ...

    def ahead(self, worker_kind: str) -> int | None:
        """Runs of this kind waiting before a new one (None if the queue cannot tell)."""
        ...

    def live_workers(self, worker_kind: str) -> int | None:
        """Workers with a fresh heartbeat that take this kind (None: the queue runs its own, in this process)."""
        ...

    def add_event(self, run_id: str, event: dict[str, Any]) -> None: ...

    def events(self, run_id: str, after: str, block_ms: int) -> tuple[list[dict[str, Any]], str]: ...

    def finish(self, run_id: str) -> None: ...

    def cancel(self, run_id: str) -> None: ...

    def cancelled(self, run_id: str) -> bool: ...

    def pause(self, run_id: str) -> None: ...

    def paused(self, run_id: str) -> bool: ...

    def reset_events(self, run_id: str) -> None:
        """Forget a run's live events (a resumed run streams afresh)."""
        ...


class LocalJobs:
    """Thread pool in this process. ``execute(run_id)`` is set by the run service."""

    kind = "local"

    def __init__(self, workers: int = 2) -> None:
        self.execute: Callable[[str], None] = lambda run_id: None
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="qstudio-run")
        self._workers = workers
        self._waiting = 0
        self._running = 0
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._cancel: set[str] = set()
        self._pause: set[str] = set()
        self._cond = threading.Condition()

    def submit(self, run_id: str, worker_kind: str, priority: bool = False) -> None:
        with self._cond:
            self._waiting += 1

        def run() -> None:
            with self._cond:
                self._waiting -= 1
                self._running += 1
            try:
                self.execute(run_id)
            finally:
                with self._cond:
                    self._running -= 1

        self._pool.submit(run)

    def live_workers(self, worker_kind: str) -> int | None:
        return None  # the local pool is in this process: there is always a worker

    def ahead(self, worker_kind: str) -> int | None:
        with self._cond:
            # A new run waits only when every worker is taken; then everyone waiting is ahead.
            return self._waiting if self._waiting + self._running >= self._workers else 0

    def add_event(self, run_id: str, event: dict[str, Any]) -> None:
        with self._cond:
            self._events.setdefault(run_id, []).append(event)
            self._cond.notify_all()

    def events(self, run_id: str, after: str, block_ms: int) -> tuple[list[dict[str, Any]], str]:
        start = int(after or 0)
        with self._cond:
            if len(self._events.get(run_id, [])) <= start and block_ms:
                self._cond.wait(block_ms / 1000)
            got = list(self._events.get(run_id, [])[start:])
        return got, str(start + len(got))

    def finish(self, run_id: str) -> None:
        # Readers attached during the run finish from the store; free memory.
        def drop() -> None:
            time.sleep(30)
            with self._cond:
                self._events.pop(run_id, None)
                self._cancel.discard(run_id)
                self._pause.discard(run_id)

        threading.Thread(target=drop, daemon=True).start()

    def cancel(self, run_id: str) -> None:
        with self._cond:
            self._cancel.add(run_id)

    def cancelled(self, run_id: str) -> bool:
        return run_id in self._cancel

    def pause(self, run_id: str) -> None:
        with self._cond:
            self._pause.add(run_id)

    def paused(self, run_id: str) -> bool:
        return run_id in self._pause

    def reset_events(self, run_id: str) -> None:
        with self._cond:
            self._events.pop(run_id, None)
            self._cancel.discard(run_id)
            self._pause.discard(run_id)


class RedisJobs:
    kind = "redis"

    def __init__(self, url: str, *, client: Any = None, worker_id: str | None = None) -> None:
        """``client``: an already-connected client (tests pass an in-memory stand-in). ``worker_id``: this
        process's identity on the queue (its processing list and liveness record); one is made if not given."""
        self.url = url
        if client is None:
            import redis

            # Blocking pools: when every connection is busy a caller waits for one, rather
            # than failing with "Too many connections" (redis-py's default pool raises at 100).
            pool = redis.BlockingConnectionPool.from_url(url, decode_responses=True, max_connections=SYNC_CONNECTIONS, timeout=POOL_WAIT_S)
            client = redis.Redis(connection_pool=pool)
        self.redis: Any = client
        self.redis.ping()
        self._aredis: Any = None
        self.worker_id = worker_id or new_worker_id()
        self.kinds: list[str] = []

    @staticmethod
    def queue_key(worker_kind: str, priority: bool = False) -> str:
        return f"qstudio:queue:{worker_kind}" + (":priority" if priority else "")

    def submit(self, run_id: str, worker_kind: str, priority: bool = False) -> None:
        if worker_kind not in KINDS:
            raise ValueError(f"unknown worker kind {worker_kind!r}")
        job: dict[str, Any] = {"run_id": run_id, "enqueued": time.time(), "priority": priority, "kind": worker_kind, "attempt": 1}
        from .telemetry import current_request_id

        if rid := current_request_id():
            job["request_id"] = rid  # the worker's log lines for this run carry the request's id (Phase 2.5 M7)
        self.redis.lpush(self.queue_key(worker_kind, priority), json.dumps(job))

    def requeue(self, job: dict[str, Any], worker_kind: str) -> None:
        """Deliver a job again (the reaper): same run, the next attempt, at the head of its queue (it waited already)."""
        again = {k: v for k, v in job.items() if not k.startswith("_")}
        again.update(kind=worker_kind, attempt=int(job.get("attempt") or 1) + 1, requeued=time.time())
        # RPUSH: workers take from the right, so a redelivered job is next, not behind everything queued since.
        self.redis.rpush(self.queue_key(worker_kind, bool(job.get("priority"))), json.dumps(again))

    def dead_letter(self, job: dict[str, Any], reason: str) -> None:
        self.redis.lpush(DEAD_KEY, json.dumps({**{k: v for k, v in job.items() if not k.startswith("_")}, "reason": reason, "dead": time.time()}))

    def ahead(self, worker_kind: str) -> int | None:
        # Waiting jobs of this kind; how many are running is not tracked here.
        return int(self.redis.llen(self.queue_key(worker_kind))) + int(self.redis.llen(self.queue_key(worker_kind, True)))

    # -- reliable delivery (workers) ------------------------------------------------------------------
    def processing_key(self, worker_id: str | None = None) -> str:
        return f"qstudio:processing:{worker_id or self.worker_id}"

    @staticmethod
    def lease_key(run_id: str) -> str:
        return f"qstudio:lease:{run_id}"

    @staticmethod
    def worker_key(worker_id: str) -> str:
        return f"qstudio:worker:{worker_id}"

    def take(self, kinds: list[str], timeout_s: float = 5) -> dict[str, Any] | None:
        """For workers: the next job, priority queues first, moved atomically onto this worker's processing list.

        The job stays there until ``ack``; the run's lease names this worker. Waits up to ``timeout_s`` (0: one
        look). ``LMOVE`` takes one source list, so the queues are looked at in order every ``POLL_S`` seconds."""
        self.kinds = list(kinds)
        keys = [self.queue_key(k, True) for k in kinds] + [self.queue_key(k) for k in kinds]
        end = time.monotonic() + max(0.0, timeout_s)
        self.beat(None)  # the liveness record exists before a job can sit in our processing list
        while True:
            for key in keys:
                raw = self.redis.lmove(key, self.processing_key(), "RIGHT", "LEFT")
                if raw is None:
                    continue
                job = json.loads(raw)
                job["_raw"] = raw
                self.redis.set(self.lease_key(job["run_id"]), self.worker_id, ex=redis_expiry(lease_seconds()))
                return job
            if time.monotonic() >= end:
                return None
            time.sleep(min(POLL_S, max(0.0, end - time.monotonic())))

    def ack(self, job: dict[str, Any]) -> None:
        """The run ended (or was skipped): drop the job from this worker's processing list and its lease."""
        raw = job.get("_raw") or json.dumps({k: v for k, v in job.items() if not k.startswith("_")})
        self.redis.lrem(self.processing_key(), 1, raw)
        if self.redis.get(self.lease_key(job["run_id"])) == self.worker_id:
            self.redis.delete(self.lease_key(job["run_id"]))

    def beat(self, run_id: str | None) -> bool:
        """The heartbeat: renew this worker's liveness record and, with ``run_id``, the run's lease.

        False when the run's lease is no longer this worker's (it expired and the reaper handed the run on):
        the caller must stop the run and write nothing."""
        ttl = redis_expiry(lease_seconds())
        record = {"worker": self.worker_id, "kinds": self.kinds, "run_id": run_id, "beat": time.time(), "pid": os.getpid(), "host": socket.gethostname()}
        self.redis.set(self.worker_key(self.worker_id), json.dumps(record), ex=ttl)
        self.redis.sadd(WORKERS_KEY, self.worker_id)
        if run_id is None:
            return True
        if self.redis.get(self.lease_key(run_id)) != self.worker_id:
            return False
        # XX: renew only a lease that still exists (never resurrect one the reaper removed meanwhile).
        return bool(self.redis.set(self.lease_key(run_id), self.worker_id, ex=ttl, xx=True))

    def retire(self) -> None:
        """Clean stop: forget this worker (its processing list is empty after the last ack)."""
        if not self.redis.llen(self.processing_key()):
            self.redis.delete(self.worker_key(self.worker_id), self.processing_key())
            self.redis.srem(WORKERS_KEY, self.worker_id)

    def lease_owner(self, run_id: str) -> str | None:
        """The worker holding this run's live lease, or None (nobody: the run is orphaned)."""
        return self.redis.get(self.lease_key(run_id))

    def worker_alive(self, worker_id: str) -> bool:
        return bool(self.redis.exists(self.worker_key(worker_id)))

    def live_workers(self, worker_kind: str) -> int | None:
        """Workers whose liveness record (renewed by their heartbeat, expiring with the lease) is fresh and that take
        this kind. A worker that has not taken a job yet has no kinds recorded and counts for every kind."""
        n = 0
        for worker in self.redis.smembers(WORKERS_KEY):
            raw = self.redis.get(self.worker_key(worker))
            if not raw:
                continue
            try:
                kinds = json.loads(raw).get("kinds") or []
            except (ValueError, AttributeError):
                kinds = []
            n += not kinds or worker_kind in kinds
        return n

    def expired_jobs(self) -> list[tuple[str, str, dict[str, Any]]]:
        """``(worker, raw, job)`` for every job in the processing list of a worker whose liveness record expired."""
        out: list[tuple[str, str, dict[str, Any]]] = []
        for worker in sorted(self.redis.smembers(WORKERS_KEY)):
            if self.worker_alive(worker):
                continue
            items = self.redis.lrange(self.processing_key(worker), 0, -1)
            if not items:
                self.redis.srem(WORKERS_KEY, worker)
                continue
            for raw in items:
                try:
                    out.append((worker, raw, json.loads(raw)))
                except ValueError:
                    log.warning("queue: unreadable job dropped from %s: %r", worker, raw[:200])
                    self.redis.lrem(self.processing_key(worker), 1, raw)
        return out

    def claim_expired(self, worker: str, raw: str) -> bool:
        """Take one expired job off a dead worker's list; False if another reaper got it first (LREM is atomic)."""
        return bool(self.redis.lrem(self.processing_key(worker), 1, raw))

    def add_event(self, run_id: str, event: dict[str, Any]) -> None:
        self.redis.xadd(f"qstudio:events:{run_id}", {"e": json.dumps(event)}, maxlen=10000, approximate=True)

    def events(self, run_id: str, after: str, block_ms: int) -> tuple[list[dict[str, Any]], str]:
        key = f"qstudio:events:{run_id}"
        last = after or "0-0"
        if block_ms:
            got = self.redis.xread({key: last}, block=block_ms, count=500)
        else:
            got = self.redis.xread({key: last}, count=500)
        out: list[dict[str, Any]] = []
        for _stream, entries in got or []:
            for entry_id, fields in entries:
                out.append(json.loads(fields["e"]))
                last = entry_id
        return out, last

    async def aevents(self, run_id: str, after: str, block_ms: int) -> tuple[list[dict[str, Any]], str]:
        """``events`` for the event loop: a waiting reader holds no thread (one per WebSocket)."""
        if self._aredis is None:
            import redis.asyncio

            # Each open run log holds a connection while its read blocks: size the pool
            # for many sockets (QSTUDIO_REDIS_MAX_CONNECTIONS), and wait when it is full.
            pool = redis.asyncio.BlockingConnectionPool.from_url(self.url, decode_responses=True, max_connections=async_connections(), timeout=POOL_WAIT_S)
            self._aredis = redis.asyncio.Redis(connection_pool=pool)
        key = f"qstudio:events:{run_id}"
        last = after or "0-0"
        got = await self._aredis.xread({key: last}, block=block_ms or None, count=500)
        out: list[dict[str, Any]] = []
        for _stream, entries in got or []:
            for entry_id, fields in entries:
                out.append(json.loads(fields["e"]))
                last = entry_id
        return out, last

    def finish(self, run_id: str) -> None:
        self.redis.expire(f"qstudio:events:{run_id}", EVENTS_TTL_S)
        self.redis.delete(f"qstudio:cancel:{run_id}", f"qstudio:pause:{run_id}")

    def pause(self, run_id: str) -> None:
        self.redis.set(f"qstudio:pause:{run_id}", "1", ex=86400)

    def paused(self, run_id: str) -> bool:
        return bool(self.redis.exists(f"qstudio:pause:{run_id}"))

    def reset_events(self, run_id: str) -> None:
        self.redis.delete(f"qstudio:events:{run_id}", f"qstudio:cancel:{run_id}", f"qstudio:pause:{run_id}")

    def cancel(self, run_id: str) -> None:
        self.redis.set(f"qstudio:cancel:{run_id}", "1", ex=EVENTS_TTL_S)

    def cancelled(self, run_id: str) -> bool:
        return bool(self.redis.exists(f"qstudio:cancel:{run_id}"))

    def depth(self) -> dict[str, int]:
        return {k: int(self.redis.llen(self.queue_key(k))) + int(self.redis.llen(self.queue_key(k, True))) for k in KINDS}


class Heartbeat:
    """A worker's heartbeat thread: ``beat`` every third of the lease, for the run in hand (``run_id``) or none.

    ``on_lost(run_id)`` is called once when the run's lease is found taken (the worker stalled past it and the
    reaper handed the run on). ``last`` is the time of the last successful beat (the worker's readiness)."""

    def __init__(self, jobs: RedisJobs, on_lost: Callable[[str], None]) -> None:
        self.jobs = jobs
        self.on_lost = on_lost
        self.run_id: str | None = None
        self.last = 0.0
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, name="qstudio-worker-heartbeat", daemon=True)

    def start(self) -> Heartbeat:
        self.beat()
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def holding(self, run_id: str | None) -> None:
        with self._lock:
            self.run_id = run_id

    def beat(self) -> None:
        with self._lock:
            run_id = self.run_id
        try:
            held = self.jobs.beat(run_id)
        except Exception:  # noqa: BLE001 - Redis blips: the lease outlives a few missed beats
            log.exception("worker heartbeat failed")
            return
        self.last = time.time()
        if not held and run_id is not None:
            with self._lock:
                if self.run_id == run_id:
                    self.run_id = None
            log.error("worker: lease of run %s was lost (expired and reaped); stopping it without writing its outcome", run_id, extra={"run_id": run_id})
            self.on_lost(run_id)

    def _loop(self) -> None:
        while not self._stop.wait(lease_seconds() / 3):
            self.beat()


def worker_ready(jobs: RedisJobs, last_beat: float, now: float | None = None, draining: bool = False) -> tuple[bool, list[dict[str, Any]]]:
    """A worker's ``/readyz``: Redis answers, the heartbeat is fresh (within one lease), and it is not stopping."""
    now = now if now is not None else time.time()
    checks: list[dict[str, Any]] = []
    try:
        ok = bool(jobs.redis.ping())
        checks.append({"name": "queue", "ok": ok, "detail": "ok" if ok else "no PONG"})
    except Exception as exc:  # noqa: BLE001 - every failure is a reason
        checks.append({"name": "queue", "ok": False, "detail": f"{type(exc).__name__}"})
    age = now - last_beat
    fresh = last_beat > 0 and age <= lease_seconds()
    checks.append({"name": "heartbeat", "ok": fresh, "detail": f"last beat {age:.1f} s ago" if last_beat > 0 else "no beat yet"})
    if draining:
        checks.append({"name": "draining", "ok": False, "detail": "stopping after the run in hand (SIGTERM)"})
    return all(c["ok"] for c in checks), checks


def open_jobs() -> Jobs:
    url = qstudio_config.environ.get("QSTUDIO_REDIS_URL")
    return RedisJobs(url) if url else LocalJobs()
