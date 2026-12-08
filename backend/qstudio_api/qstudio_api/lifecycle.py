"""Process role, liveness and readiness, and draining (cloud mode, Phase 1.12).

**Role** (``QSTUDIO_ROLE``): one image runs as any of

* ``all`` (default, the laptop): HTTP and every background loop in one process, as before;
* ``api``: HTTP only. Stateless, so it scales to N replicas;
* ``scheduler``: every background loop (Batteries recharge, instance ticks, the platform
  reconciler and event relay, Storage/Monitor/Functions jobs, retention and Trash sweeps,
  catalog sync, the queue and hardware reapers) and only ``/healthz`` and ``/readyz`` over HTTP.
  Only the process holding the scheduler's leader lock runs them (leader.py, BT-16): a second
  replica stays on standby and takes over when the leader's lock expires;
* ``worker``: ``python -m qstudio_api.worker`` (run queues), with ``/healthz`` on ``PORT`` when set.

**Health**: ``/healthz`` answers while the process lives (no dependency is touched);
``/readyz`` checks the database, the schema (at the code's head), the queue and the
object store, and answers 503 with the reasons, or while the process drains after SIGTERM.
"""

from __future__ import annotations

import logging
import qstudio_config
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from .settings import ROLES

log = logging.getLogger("qstudio.lifecycle")

#: Set on SIGTERM / shutdown: /readyz answers 503 and loops may stop taking new work.
draining = threading.Event()


class LoopBeats:
    """The scheduler's loop heartbeat (Phase 2.5 M5, SERVICES.md gap "no loop heartbeat").

    Each background loop wraps one pass in ``with loops.tick(name, interval_s):``. The registry keeps when each
    loop last finished a pass and whether one is in progress, so the scheduler's ``/readyz`` names a loop that
    stopped while the process stayed up (a pass that never ends, a thread that died), and its shutdown waits for
    the passes in progress (``wait_idle``) instead of cutting them off. A loop is stale when its last pass ended
    longer ago than ``2 x interval + grace`` (or, before its first pass, since it was registered)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, grace_s: float = 60.0) -> None:
        self.clock = clock
        self.grace_s = grace_s
        self._lock = threading.Condition()
        self._loops: dict[str, dict[str, Any]] = {}

    def register(self, name: str, interval_s: float) -> None:
        with self._lock:
            self._loops.setdefault(name, {"interval": float(interval_s), "last": self.clock(), "busy": 0, "passes": 0})

    @contextmanager
    def tick(self, name: str, interval_s: float) -> Iterator[None]:
        self.register(name, interval_s)
        with self._lock:
            self._loops[name]["busy"] += 1
            self._loops[name]["interval"] = float(interval_s)
        try:
            yield
        finally:
            with self._lock:
                loop = self._loops[name]
                loop["busy"] -= 1
                loop["last"] = self.clock()
                loop["passes"] += 1
                self._lock.notify_all()

    def ages(self) -> dict[str, float]:
        """Seconds since each loop last finished a pass (``qstudio.scheduler.loop_age``, Phase 2.5 M7)."""
        now = self.clock()
        with self._lock:
            return {n: round(max(0.0, now - lp["last"]), 1) for n, lp in self._loops.items()}

    def stale(self) -> list[str]:
        now = self.clock()
        with self._lock:
            return sorted(n for n, lp in self._loops.items() if now - lp["last"] > 2 * lp["interval"] + self.grace_s)

    def check(self) -> str | None:
        """None when every registered loop beat recently; else which did not (``/readyz``)."""
        late = self.stale()
        if not late:
            return None
        now = self.clock()
        with self._lock:
            return "no recent pass: " + ", ".join(f"{n} ({now - self._loops[n]['last']:.0f} s ago)" for n in late)

    def busy(self) -> list[str]:
        with self._lock:
            return sorted(n for n, lp in self._loops.items() if lp["busy"] > 0)

    def wait_idle(self, timeout_s: float) -> bool:
        """Shutdown: wait up to ``timeout_s`` for the passes in progress to end. True if none is left."""
        end = time.monotonic() + max(0.0, timeout_s)
        with self._lock:
            while any(lp["busy"] > 0 for lp in self._loops.values()):
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._lock.wait(min(left, 0.5))
            return True

    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._loops)


#: The process's background loops (role ``all`` or ``scheduler``, leader only).
loops = LoopBeats()


def scheduler_drain_seconds(env: Any = None) -> float:
    """How long the scheduler waits on shutdown for loop passes in progress (``QSTUDIO_SCHEDULER_DRAIN_S``).
    Default: the platform's drain window less 5 s (``RAILWAY_DEPLOYMENT_DRAINING_SECONDS``), else 20 s."""
    env = qstudio_config.environ if env is None else env
    raw = (env.get("QSTUDIO_SCHEDULER_DRAIN_S") or "").strip()
    try:
        if raw:
            return max(0.0, float(raw))
    except ValueError:
        pass
    platform = (env.get("RAILWAY_DEPLOYMENT_DRAINING_SECONDS") or "").strip()
    return max(1.0, float(platform) - 5.0) if platform.isdigit() else 20.0


def drain_loops(timeout_s: float | None = None) -> bool:
    """Scheduler shutdown: stop starting passes (``draining``) and wait for the ones in progress."""
    draining.set()
    timeout = scheduler_drain_seconds() if timeout_s is None else timeout_s
    idle = loops.wait_idle(timeout)
    if not idle:
        log.warning("draining: loop passes still running after %g s: %s (cut off; each pass is a database transaction)", timeout, ", ".join(loops.busy()))
    return idle


def role() -> str:
    value = (qstudio_config.environ.get("QSTUDIO_ROLE") or "all").strip().lower()
    if value not in ROLES:
        raise SystemExit(f"QSTUDIO_ROLE must be one of {', '.join(ROLES)} (got {value!r})")
    return value


def runs_loops() -> bool:
    """Whether this process runs the background loops (role ``all`` or ``scheduler``)."""
    return role() in ("all", "scheduler")


def serves_api() -> bool:
    return role() in ("all", "api")


def local_queue_problem(env: Any = None) -> str | None:
    """BT-17: several API processes (``WEB_CONCURRENCY`` > 1) need the shared Redis queue.

    Without ``QSTUDIO_REDIS_URL`` each process runs its own thread pool: its queue, cancel flags and "runs I am
    executing" are private, so one process would fail at start, or cancel as orphans, runs another is executing.
    Refused at start (``start.py`` and ``main.py``) with this message, rather than tracking an owner per process."""
    env = qstudio_config.environ if env is None else env
    raw = (env.get("WEB_CONCURRENCY") or "").strip()
    processes = int(raw) if raw.isdigit() else 1
    if processes <= 1 or (env.get("QSTUDIO_REDIS_URL") or "").strip():
        return None
    return (
        f"qstudio: WEB_CONCURRENCY={processes} needs QSTUDIO_REDIS_URL. Without Redis each API process runs runs in its own "
        "thread pool and would cancel or reap the runs of the others. Set WEB_CONCURRENCY=1, or set QSTUDIO_REDIS_URL and "
        "start workers (python -m qstudio_api.start worker)."
    )


def _timed(name: str, fn: Callable[[], str | None]) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        problem = fn()
    except Exception as exc:  # noqa: BLE001 - every failure is a reason, never a crash
        from .telemetry import redact

        problem = redact(f"{type(exc).__name__}: {str(exc)[:200]}")
    return {"name": name, "ok": problem is None, "detail": problem or "ok", "ms": round((time.perf_counter() - t0) * 1000, 1)}


def readiness(store: Any, jobs: Any = None, objects: Any = None) -> tuple[bool, list[dict[str, Any]]]:
    """(ready, checks): database reachable, schema at head, queue answers, object store answers."""
    from . import migrate

    def db() -> str | None:
        store.query("SELECT 1 AS one")
        return None

    def schema() -> str | None:
        st = migrate.status(store)
        if st["at_head"]:
            return None
        return "behind: " + ", ".join(f"{k} {st['schema'][k]['applied']}/{st['schema'][k]['head']}" for k in st["behind"]) + " (run `qstudio migrate`)"

    checks = [_timed("database", db), _timed("schema", schema)]
    if jobs is not None and getattr(jobs, "kind", None) == "redis":
        checks.append(_timed("queue", lambda: None if jobs.redis.ping() else "no PONG"))
    if objects is not None and getattr(objects, "kind", None) == "s3":
        checks.append(_timed("objects", lambda: objects.client.head_bucket(Bucket=objects.bucket) and None))
    if draining.is_set():
        checks.append({"name": "draining", "ok": False, "detail": "shutting down (SIGTERM)", "ms": 0.0})
    return all(c["ok"] for c in checks), checks


def serve_health(port: int, ready: Callable[[], tuple[bool, list[dict[str, Any]]]] | None = None, host: str = "::") -> threading.Thread:
    """A tiny HTTP server for a process without one (worker): /healthz, and /readyz if ``ready`` is given."""
    import json
    import socket
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if self.path.split("?")[0] == "/healthz":
                code, body = 200, {"ok": True, "role": role()}
            elif self.path.split("?")[0] == "/readyz" and ready is not None:
                ok, checks = ready()
                code, body = (200 if ok else 503), {"ok": ok, "checks": checks}
            else:
                code, body = 404, {"detail": "not found"}
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:  # health probes are not worth a log line each
            return

    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        daemon_threads = True

        def server_bind(self) -> None:
            if self.address_family == socket.AF_INET6:  # dual stack: IPv4 probes reach "::" too
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            super().server_bind()

    server = Server((host, port), Handler)
    t = threading.Thread(target=server.serve_forever, name="health-server", daemon=True)
    t.start()
    log.info("health: /healthz on %s port %d", host, port)
    return t
