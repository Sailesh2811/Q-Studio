"""Phase 2.5 M1, BT-16 / AV-4: one active scheduler.

The background loops run in one process only: a leader lock (a row in ``meta``, renewed); a second replica stays
on standby and takes over when the leader's lock expires.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from qstudio_api.store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
LEASE = 30.0


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_bt16_two_schedulers_in_process_only_one_runs_the_sweeps(tmp_path: Path) -> None:
    clock = Clock()
    from qstudio_api.leader import Leadership  # type: ignore[import-not-found]

    store = SqliteStore(str(tmp_path / "runs.db"))
    ran: list[str] = []
    lost: list[str] = []
    one = Leadership(store, "scheduler", holder="one", ttl_s=LEASE, clock=clock, on_lost=lambda: lost.append("one"))
    two = Leadership(store, "scheduler", holder="two", ttl_s=LEASE, clock=clock, on_lost=lambda: lost.append("two"))
    assert one.step(lambda: ran.append("one")) is True
    assert two.step(lambda: ran.append("two")) is False
    for _ in range(4):  # the leader renews; the standby keeps waiting
        clock.advance(LEASE / 3)
        assert one.step(lambda: ran.append("one")) and not two.step(lambda: ran.append("two"))
    assert ran == ["one"], "the sweeps started once, in one process"
    clock.advance(LEASE + 1)  # one is killed: no renewal; its lock expires
    assert two.step(lambda: ran.append("two")) is True
    assert ran == ["one", "two"]
    assert one.step(lambda: ran.append("one")) is False and lost == ["one"], "the old leader finds its lock taken and stops"
    two.release()
    assert store.meta("leader:scheduler") is None


SCHEDULER_PROBE = (
    "import json, sys, threading, time; import qstudio_api.scheduler; "
    "print(json.dumps(sorted(t.name for t in threading.enumerate())), flush=True); sys.stdin.read()"
)
LOOP_THREADS = ("qstudio-recharge", "qstudio-retention", "trash-purge", "qstudio-backup", "qstudio-ledger-check")


def test_bt16_a_second_scheduler_replica_stays_idle(tmp_path: Path) -> None:
    env = {**os.environ, "QSTUDIO_DB": str(tmp_path / "runs.db"), "QSTUDIO_OBJECTS_DIR": str(tmp_path / "objects"), "QSTUDIO_ROLE": "scheduler"}
    first = subprocess.Popen([sys.executable, "-c", SCHEDULER_PROBE], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT)
    try:
        assert first.stdout is not None
        names_first = json.loads(first.stdout.readline())
        second = subprocess.run([sys.executable, "-c", SCHEDULER_PROBE], env=env, input="", capture_output=True, text=True, timeout=300, cwd=ROOT)
        assert second.returncode == 0, second.stderr[-2000:]
        names_second = json.loads(second.stdout.strip().splitlines()[-1])
    finally:
        first.kill()
        first.wait(30)
    assert [n for n in LOOP_THREADS if n in names_first] == list(LOOP_THREADS)
    assert [n for n in LOOP_THREADS if n in names_second] == [], f"a second scheduler replica ran the sweeps too: {names_second}"
