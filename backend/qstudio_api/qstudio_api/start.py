"""One entry point for every cloud service: ``python -m qstudio_api.start [all|api|scheduler|worker] [worker args]``.

* the role comes from the argument, else ``QSTUDIO_ROLE`` (default ``all``);
* production settings are checked first: one message lists every problem (settings.py);
* production never migrates here: a schema behind the code stops the start with the command to run;
* HTTP roles listen on ``[::]:$PORT`` (``QSTUDIO_HOST`` overrides the address; ``PORT`` defaults to 8000),
  and on SIGTERM finish in-flight requests within ``RAILWAY_DEPLOYMENT_DRAINING_SECONDS`` (default 30);
* ``worker`` runs ``qstudio_api.worker`` with the remaining arguments (``--kinds sim,loop,sweep``)
  and, when ``PORT`` is set, answers ``/healthz`` on it.

Logs are JSON on stdout in production (``QSTUDIO_LOG_JSON``), with secrets redacted (telemetry.py).
"""

from __future__ import annotations

import qstudio_config
import socket
import sys
from typing import Any

from .settings import ROLES


def _int(name: str, default: int) -> int:
    value = (qstudio_config.environ.get(name) or "").strip()
    return int(value) if value.isdigit() else default


def migrate_on_start(env: Any = None) -> bool:
    """``QSTUDIO_MIGRATE_ON_START=yes`` on the api service: apply pending migrations before serving (default off:
    production migrates in the release step, the api's pre-deploy command). Workers and the scheduler never do."""
    env = qstudio_config.environ if env is None else env
    return str(env.get("QSTUDIO_MIGRATE_ON_START") or "").strip().lower() in ("1", "yes", "on", "true")


def schema_problem() -> str | None:
    """Production only: why the schema cannot be used (behind the code), else None."""
    if (qstudio_config.environ.get("QSTUDIO_ENV") or "").strip().lower() != "production":
        return None
    from . import migrate
    from .store import behind_message

    st = migrate.status(migrate.open_unmigrated())
    if st["at_head"]:
        return None
    first = st["behind"][0]
    return behind_message(", ".join(st["behind"]), st["schema"][first]["applied"], st["schema"][first]["head"])


def listen_socket(host: str, port: int) -> socket.socket:
    """The listening socket. ``::`` is dual stack (IPv4 and IPv6): uvicorn's own ``--host ::`` would be
    IPv6-only (asyncio sets IPV6_V6ONLY), which a healthcheck on 127.0.0.1 or an IPv4 private network
    cannot reach. Without IPv6 in the kernel it falls back to 0.0.0.0."""
    if host == "::":
        try:
            sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError:
            host = "0.0.0.0"
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("::", port))
            sock.set_inheritable(True)
            return sock
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.set_inheritable(True)
    return sock


#: The role each Railway image (deploy/railway/<image>.Dockerfile, ENV QSTUDIO_IMAGE) starts as.
IMAGE_ROLES = {"api": "api", "scheduler": "scheduler", "worker-sim": "worker", "worker-qpu": "worker"}


def image_role_problem(role: str, env: Any = None) -> str | None:
    """A Railway image started as another role, or None. The usual cause: a service's Custom Start Command copied
    from the api service (``python -m qstudio_api.start api``) on the worker service, which then serves a second API
    while every run waits for a worker. QSTUDIO_IMAGE is set by the image itself, never by service variables."""
    env = qstudio_config.environ if env is None else env
    image = (env.get("QSTUDIO_IMAGE") or "").strip()
    expected = IMAGE_ROLES.get(image)
    if expected is None or expected == role:
        return None
    return (
        f"qstudio start: this is the {image} image (deploy/railway/{image}.Dockerfile), which runs as '{expected}', "
        f"but it was started as '{role}'. On Railway, open this service's Settings > Deploy and clear the Custom Start "
        f"Command (the image runs the right one), or set it to `python -m qstudio_api.start {expected}`. If this service "
        f"should be the {role}, set its Dockerfile path to the {role} image instead."
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    role = args.pop(0) if args and args[0] in ROLES else (qstudio_config.environ.get("QSTUDIO_ROLE") or "all").strip().lower()
    if role not in ROLES:
        print(f"qstudio start: role must be one of {', '.join(ROLES)} (got {role!r})", file=sys.stderr)
        return 2
    if problem := image_role_problem(role):
        print(problem, file=sys.stderr)
        return 2
    qstudio_config.environ["QSTUDIO_ROLE"] = role
    from .telemetry import setup

    setup({"scheduler": "qstudio-scheduler", "worker": "qstudio-worker"}.get(role, "qstudio-api"))
    from .settings import SettingsError, enforce

    try:
        enforce(role)
    except SettingsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if role == "api" and migrate_on_start():
        # Opt-in (QSTUDIO_MIGRATE_ON_START): `qstudio migrate` as this process's first act, in the deploy log people
        # read, for a platform whose pre-deploy step did not run. The same lock (replicas wait their turn), the same
        # pre-migrate backup and its refusal; a failure stops the api here with migrate's exit code.
        from . import migrate as migrate_mod

        if code := migrate_mod.main([]):
            return code
    try:
        problem = schema_problem()
    except Exception as exc:  # noqa: BLE001 - the database is unreachable: say so in one line
        print(f"qstudio start: cannot read the database schema: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    if problem:
        print(problem, file=sys.stderr)
        return 3
    if role == "api":
        from .lifecycle import local_queue_problem

        if problem := local_queue_problem():
            print(problem, file=sys.stderr)  # BT-17: several processes, each with a private run queue
            return 2
    if role == "worker":
        from .worker import main as worker_main

        return worker_main(args)
    import uvicorn

    target = "qstudio_api.scheduler:app" if role == "scheduler" else "qstudio_api.main:app"
    json_logs = (qstudio_config.environ.get("QSTUDIO_LOG_JSON") or "").lower() in ("1", "true", "yes", "on") or (
        not qstudio_config.environ.get("QSTUDIO_LOG_JSON") and (qstudio_config.environ.get("QSTUDIO_ENV") or "").strip().lower() == "production"
    )
    sock = listen_socket(qstudio_config.environ.get("QSTUDIO_HOST") or "::", _int("PORT", 8000))
    uvicorn.run(
        target,
        fd=sock.fileno(),
        proxy_headers=True,
        timeout_graceful_shutdown=_int("RAILWAY_DEPLOYMENT_DRAINING_SECONDS", 30),
        # Hardening (HARDENING.md): idle keep-alive connections close after QSTUDIO_HTTP_KEEPALIVE_S; above
        # QSTUDIO_HTTP_LIMIT_CONCURRENCY open connections and tasks new requests get 503 instead of piling up.
        timeout_keep_alive=_int("QSTUDIO_HTTP_KEEPALIVE_S", 5),
        limit_concurrency=_int("QSTUDIO_HTTP_LIMIT_CONCURRENCY", 0) or None,
        workers=_int("WEB_CONCURRENCY", 1) if role == "api" else 1,
        # JSON logs: uvicorn's own loggers propagate to the root handler (one format, redacted).
        log_config=None if json_logs else uvicorn.config.LOGGING_CONFIG,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
