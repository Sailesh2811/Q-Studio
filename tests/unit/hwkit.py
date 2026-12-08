"""Fakes for the real-hardware path (Phase 2.5 M3): no provider is ever called.

* ``FakeQPU``: a billable "QPU" backend that is really Aer's shot simulator. It counts usage the way
  a vendor bills it (jobs, shots, seconds) and can fail after its first job, so the runner's metering
  and the server's caps are exercised end to end without a network.
* ``FakeJob`` / ``FakeSampler``: a recorded IBM Runtime job and the client-side Sampler that makes it.
  The job reports a status, finishes when told to (or never), records ``cancel()`` and reports QPU
  seconds; ``result()`` refuses to block without limit, so code that waits on it with no timeout fails
  the test instead of hanging the suite.
* ``register``: installs a fake backend under a name in the backend registry for one test.
"""

from __future__ import annotations

import itertools
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from qstudio_exec import base as exec_base
from qstudio_exec.aer import AerShots
from qstudio_exec.base import ConditionSet, RawResult


class FakeQPU(AerShots):
    """A billable QPU that is Aer underneath: every ``run`` or ``expectation`` call is one vendor job."""

    name = "fake_qpu"
    kind = "qpu"
    #: Fail every job after this many (None: never); the failure comes after the vendor accepted the job.
    fail_after: int | None = None
    #: QPU seconds the vendor reports per job.
    seconds_per_job: float = 3.0
    #: Every instance made, newest last (the runner makes its own).
    made: list[FakeQPU] = []

    def __init__(self) -> None:
        super().__init__()
        self._usage: dict[str, Any] = {"tasks": 0, "shots": 0, "seconds": None}
        self.jobs = 0
        FakeQPU.made.append(self)

    def requirements(self) -> ConditionSet:
        return ConditionSet(shots=100, noise=None, optimization_level=1, credentials_required=True, max_qubits=self.max_qubits)

    def billable(self) -> bool:
        return True

    def _job(self, shots: int) -> None:
        self.jobs += 1
        self._usage["tasks"] += 1
        self._usage["shots"] += shots
        self._usage["seconds"] = (self._usage["seconds"] or 0) + self.seconds_per_job
        if self.fail_after is not None and self.jobs > self.fail_after:
            raise RuntimeError("the provider lost the job after accepting it")

    def run(self, artifact: Any, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult:
        self._job(int(conditions.shots))
        return super().run(artifact, conditions, bindings)

    def expectation(self, artifact: Any, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]:
        for _ in observables:
            self._job(int(conditions.shots))
        return super().expectation(artifact, observables, bindings, conditions)

    def take_usage(self) -> dict[str, Any] | None:
        used, self._usage = self._usage, {"tasks": 0, "shots": 0, "seconds": None}
        if not used["tasks"]:
            return None
        return {**used, "billable": True}


def register(monkeypatch: pytest.MonkeyPatch, name: str, cls: type) -> None:
    """Make ``get_backend(name)`` return a fresh ``cls`` for this test only."""
    monkeypatch.setitem(exec_base._backend_classes(), name, SimpleNamespace(load=lambda: cls))


# -- IBM Runtime ------------------------------------------------------------------------------------------


class _Bits:
    def __init__(self, counts: dict[str, int]) -> None:
        self._counts = counts

    def get_counts(self) -> dict[str, int]:
        return dict(self._counts)


class _Pub:
    def __init__(self, circuit: Any, shots: int) -> None:
        regs = {reg.name: reg.size for reg in circuit.cregs} or {"meas": 1}
        self.data = SimpleNamespace(**{name: _Bits({"0" * size: shots}) for name, size in regs.items()})


class FakeJob:
    """One recorded IBM Runtime job. ``finish()`` makes it DONE; until then it is QUEUED."""

    _ids = itertools.count(1)

    def __init__(self, circuits: list[Any], shots: int, *, seconds: float = 2.5, done: bool = True, error: str | None = None) -> None:
        self.circuits, self.shots, self.seconds = circuits, shots, seconds
        self._id = f"fake-job-{next(self._ids)}"
        self._done = threading.Event()
        self._state = "QUEUED"
        self.cancel_calls = 0
        self.result_calls = 0
        self.error = error
        if done:
            self.finish()

    def finish(self) -> None:
        self._state = "ERROR" if self.error else "DONE"
        self._done.set()

    def job_id(self) -> str:
        return self._id

    def error_message(self) -> str | None:
        return self.error if self._state == "ERROR" else None

    def status(self) -> str:
        return self._state

    def done(self) -> bool:
        return self._state == "DONE"

    def in_final_state(self) -> bool:
        return self._state in ("DONE", "CANCELLED", "ERROR")

    def cancel(self) -> None:
        self.cancel_calls += 1
        self._state = "CANCELLED"
        self._done.set()

    def usage(self) -> float:
        return self.seconds if self._state == "DONE" else 0.0

    def result(self, timeout: float | None = None) -> list[_Pub]:
        self.result_calls += 1
        # Never block a test for long: code that waits here with no limit fails instead of hanging the suite.
        if not self._done.wait(min(timeout or 3.0, 3.0)):
            raise AssertionError("job.result() blocked on an unfinished job (no timeout, no cancel)")
        if self._state == "CANCELLED":
            raise RuntimeError("Job was cancelled")
        if self._state == "ERROR":
            raise RuntimeError(self.error or "job failed")
        return [_Pub(c, self.shots) for c in self.circuits]


class FakeSampler:
    """Stands in for ``qiskit_ibm_runtime.executor_sampler.Sampler``: every ``run`` makes a ``FakeJob``."""

    jobs: list[FakeJob] = []
    #: How the next jobs behave: ``done`` (finish at once), ``hold_after`` (jobs after this many never finish),
    #: ``error`` text, ``seconds`` reported, ``raise`` (an exception, or a list of them, ``run`` raises first),
    #: ``on_submit(job)`` called for each job made.
    behaviour: dict[str, Any] = {}

    def __init__(self, mode: Any = None, options: Any = None) -> None:
        self.mode, self.options = mode, options

    def run(self, circuits: list[Any], shots: int | None = None) -> FakeJob:
        raise_now = FakeSampler.behaviour.get("raise")
        if raise_now:
            exc = raise_now.pop(0) if isinstance(raise_now, list) else raise_now
            if isinstance(raise_now, list) and not raise_now:
                FakeSampler.behaviour.pop("raise")
            raise exc
        done = FakeSampler.behaviour.get("done", True)
        hold = FakeSampler.behaviour.get("hold_after")
        if hold is not None and len(FakeSampler.jobs) >= hold:
            done = False  # the first ``hold_after`` jobs finish; later ones wait in the provider's queue
        job = FakeJob(list(circuits), int(shots or 0), done=done, error=FakeSampler.behaviour.get("error"), seconds=FakeSampler.behaviour.get("seconds", 2.5))
        FakeSampler.jobs.append(job)
        hook = FakeSampler.behaviour.get("on_submit")
        if hook:
            hook(job)
        return job


@pytest.fixture
def fake_ibm(monkeypatch: pytest.MonkeyPatch) -> type[FakeSampler]:
    """IBM Runtime on recorded jobs: FakeManilaV2 for transpiling, ``FakeSampler`` for every job, billable."""
    from qiskit_ibm_runtime import executor_sampler

    from qstudio_exec.ibm import IBMRuntime

    FakeSampler.jobs, FakeSampler.behaviour = [], {}
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    monkeypatch.setattr(executor_sampler, "Sampler", FakeSampler)
    monkeypatch.setattr(IBMRuntime, "billable", lambda self: True)
    return FakeSampler


def approve(client: Any, body: dict[str, Any], headers: dict[str, str], drain: int | None) -> str:
    """A person's approval of a hardware run's estimate (the confirm button's request); returns its id."""
    r = client.post("/hardware/approvals", json={**body, "confirm_drain": drain}, headers={**headers, "X-QStudio-User-Action": "approve-hardware"})
    assert r.status_code == 200, r.text
    return str(r.json()["approval_id"])
