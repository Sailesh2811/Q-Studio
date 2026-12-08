"""Phase 2.5 M5: the scheduler's loop heartbeat and drain (SERVICES.md gap "no loop heartbeat on the scheduler").

A background loop that stops while the process stays up used to be invisible: ``/healthz`` and ``/readyz`` both
said ok. Now each loop pass beats (``lifecycle.loops``); the leader's ``/readyz`` names a loop without a recent
pass, and shutdown waits for passes in progress before giving the leader lock up.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_loop_without_a_recent_pass_is_named() -> None:
    from qstudio_api.lifecycle import LoopBeats

    clock = Clock()
    beats = LoopBeats(clock=clock, grace_s=60)
    beats.register("queue-reaper", 15)
    with beats.tick("recharge", 300):
        pass
    assert beats.check() is None
    clock.now += 2 * 15 + 61  # the reaper has not passed for longer than two intervals plus the grace
    problem = beats.check()
    assert problem is not None and "queue-reaper" in problem and "recharge" not in problem
    with beats.tick("queue-reaper", 15):
        pass
    assert beats.check() is None


def test_wait_idle_waits_for_a_pass_in_progress() -> None:
    from qstudio_api.lifecycle import LoopBeats

    beats = LoopBeats()
    started, release = threading.Event(), threading.Event()

    def slow() -> None:
        with beats.tick("trash-purge", 3600):
            started.set()
            release.wait(5)

    t = threading.Thread(target=slow, daemon=True)
    t.start()
    started.wait(5)
    assert beats.busy() == ["trash-purge"]
    assert beats.wait_idle(0.1) is False, "a pass in progress is not cut off silently"
    threading.Timer(0.2, release.set).start()
    assert beats.wait_idle(5) is True and beats.busy() == []
    t.join(5)


def test_scheduler_drain_seconds() -> None:
    from qstudio_api.lifecycle import scheduler_drain_seconds

    assert scheduler_drain_seconds({}) == 20.0
    assert scheduler_drain_seconds({"RAILWAY_DEPLOYMENT_DRAINING_SECONDS": "30"}) == 25.0
    assert scheduler_drain_seconds({"QSTUDIO_SCHEDULER_DRAIN_S": "7"}) == 7.0


PROBE = r"""
import json
from fastapi.testclient import TestClient
from qstudio_api import lifecycle, scheduler
c = TestClient(scheduler.app)
first = c.get('/readyz')
names = lifecycle.loops.names()
lifecycle.loops.grace_s = -10**9  # every loop is now overdue, as if its thread had died
second = c.get('/readyz')
print(json.dumps({"first": [first.status_code, first.json()], "names": names, "second": [second.status_code, second.json()]}))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="subprocess env")
def test_scheduler_readyz_reports_the_loop_heartbeat(tmp_path: Path) -> None:
    import json

    env = dict(os.environ)
    env.update({"QSTUDIO_DB": str(tmp_path / "runs.db"), "QSTUDIO_OBJECTS_DIR": str(tmp_path / "objects")})
    res = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert res.returncode == 0, res.stderr[-2000:]
    out = json.loads(res.stdout.strip().splitlines()[-1])
    status, body = out["first"]
    assert status == 200 and body["leader"] is True, body
    assert any(c["name"] == "loops" and c["ok"] for c in body["checks"]), body
    # Since M6 artifact policies run inside the retention loop; backups and the ledger check beat too.
    assert {"recharge", "retention", "trash-purge", "backup", "ledger-check"} <= set(out["names"]), out["names"]
    status, body = out["second"]
    assert status == 503, "a loop that stopped makes the leader not ready"
    [loops] = [c for c in body["checks"] if c["name"] == "loops"]
    assert not loops["ok"] and "recharge" in loops["detail"]


def test_draining_stops_new_passes() -> None:
    from qstudio_api import lifecycle

    lifecycle.draining.clear()
    try:
        assert lifecycle.drain_loops(0.5) is True
        assert lifecycle.draining.is_set()
    finally:
        lifecycle.draining.clear()
    time.sleep(0)
