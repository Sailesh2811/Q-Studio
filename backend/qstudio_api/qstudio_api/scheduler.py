"""``QSTUDIO_ROLE=scheduler``: every background loop of the platform, and only ``/healthz`` and ``/readyz`` over HTTP.

Importing ``qstudio_api.main`` with this role builds the same services as the API
and starts the loops there (lifecycle.py lists them); this module then serves only
the two health endpoints, so the scheduler is never a second public API
(``python -m qstudio_api.start scheduler``). Only the replica holding the
leader lock runs the loops (leader.py, BT-16); another replica stays on
standby and takes over when the leader's lock expires. ``/healthz`` says which.
"""

from __future__ import annotations

import qstudio_config
import time
from typing import Any

from fastapi import FastAPI, Response

qstudio_config.environ["QSTUDIO_ROLE"] = "scheduler"

from . import lifecycle  # noqa: E402
from . import main as _main  # noqa: E402  (starts the loops)

app = FastAPI(title="Qaulium Studio · scheduler", version=_main.app.version, docs_url=None, redoc_url=None, openapi_url=None)


def _leading() -> bool:
    lead = _main.leadership
    return bool(lead and lead.leading)


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {"ok": True, "role": "scheduler", "leader": _leading()}


@app.get("/readyz")
def readyz(response: Response) -> dict[str, Any]:
    """The API's checks (database, schema, queue, objects, draining) and, on the leader, the loop heartbeat: every
    background loop finished a pass recently (lifecycle.LoopBeats). A standby runs no loops, so it has none."""
    ok, checks = lifecycle.readiness(_main.store, _main.runs.jobs, _main.runs.objects)
    if _leading():
        t0 = time.perf_counter()
        problem = lifecycle.loops.check()
        checks.append({"name": "loops", "ok": problem is None, "detail": problem or f"{len(lifecycle.loops.names())} loop(s) beating", "ms": round((time.perf_counter() - t0) * 1000, 1)})
        ok = ok and problem is None
    if not ok:
        response.status_code = 503
    return {"ok": ok, "role": "scheduler", "leader": _leading(), "checks": checks}


def _shutdown() -> None:
    """SIGTERM: start no new loop pass, wait for the passes in progress (``QSTUDIO_SCHEDULER_DRAIN_S``), then give
    the leader lock up so a standby takes over at once, not after the TTL."""
    lifecycle.drain_loops()
    if _main.leadership is not None:
        _main.leadership.stop()


app.router.add_event_handler("shutdown", _shutdown)
