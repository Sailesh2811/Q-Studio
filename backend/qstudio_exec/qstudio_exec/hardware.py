"""Real-hardware safety around every provider job (Phase 2.5 M3, docs/guide/backends.md "Real hardware").

A QPU adapter asks a ``HardwareControl`` before, during and after each vendor job:

* **admit** (before submitting): the global and tenant kill switches, then the server's caps — shots per
  job, jobs per run, QPU seconds per run, and what is left of the user's, the org's and the platform's
  daily QPU seconds. A refusal is a ``HardwareRefused`` with a typed ``code``; a variational loop is
  stopped at the job that would cross a cap, not after the run.
* **submit**: the job's idempotency key (run, attempt, stage, sequence) is recorded *before* the job is
  sent, and the provider's job id the moment it is accepted (before any waiting), so a crash can never
  lose it. A key that already has a job id is never submitted again: the job is adopted (or refused).
  Only a rate-limited submission, where the provider created no job, is retried, a bounded number of
  times with exponential backoff and jitter.
* **wait**: the result is polled with a deadline. A cancelled run or a kill switch cancels the job at
  the provider (``job.cancel()``); so does the deadline, which then fails the stage with a clear reason.
* **finish**: the job's outcome and QPU seconds are recorded, and the run's totals move on.

Provider failures are typed (``ProviderError.code``): ``auth_expired``, ``rate_limited``, ``maintenance``,
``provider_outage``, ``result_timeout``, ``job_failed``, ``partial_results``, with a message a person can act on.

This module knows nothing of the API: the recorder, the switches and the daily totals are callables the
API hands in (``qstudio_api.hardware``). Without a control, an adapter gets ``HardwareControl()``: no caps,
but cancellation and the result deadline still apply.
"""

from __future__ import annotations

import logging
import qstudio_config
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .runner import RunCancelled, RunError

log = logging.getLogger("qstudio.hardware")

#: Provider job states that end the wait (IBM reports strings; its local fake devices a ``JobStatus`` enum).
FINAL = {"DONE": "DONE", "COMPLETED": "DONE", "CANCELLED": "CANCELLED", "ERROR": "ERROR", "FAILED": "ERROR"}


def environment() -> str:
    return (qstudio_config.environ.get("QSTUDIO_ENV") or "development").strip().lower()


def platform_keys_allowed() -> bool:
    """Whether a provider key in the backend's own environment may be used: development only. In production
    (and staging) the platform holds no shared hardware key; each organization brings its own (MON-1)."""
    return environment() == "development"


def _flag(name: str) -> bool | None:
    v = (qstudio_config.environ.get(name) or "").strip().lower()
    if v in ("1", "on", "true", "yes"):
        return True
    if v in ("0", "off", "false", "no"):
        return False
    return None


def hardware_enabled() -> bool:
    """``QSTUDIO_HARDWARE_ENABLED``: real-QPU runs at all. Default on in development, off everywhere else."""
    flag = _flag("QSTUDIO_HARDWARE_ENABLED")
    return flag if flag is not None else environment() == "development"


def env_kill_switch() -> bool:
    """``QSTUDIO_HARDWARE_KILL=on``: the platform-wide kill switch set in the environment (the database one is the API's)."""
    return bool(_flag("QSTUDIO_HARDWARE_KILL"))


def disabled_reason() -> str | None:
    """Why real hardware cannot be used on this server now (the flag, or the environment's kill switch), or None."""
    if not hardware_enabled():
        return "Real-hardware (QPU) runs are turned off on this server (QSTUDIO_HARDWARE_ENABLED is off). Use a simulator."
    if env_kill_switch():
        return "Real-hardware (QPU) runs are stopped by the platform's kill switch (QSTUDIO_HARDWARE_KILL). Use a simulator."
    return None


@dataclass(frozen=True)
class Caps:
    """The server's limits for one run's provider jobs (``config/hardware.yaml``); None means no limit."""

    max_shots_per_job: int | None = None
    max_jobs_per_run: int | None = None
    max_qpu_seconds_per_run: float | None = None
    #: How long one job may take, queue included, before it is cancelled at the provider.
    result_timeout_s: float = 3600.0
    #: The longest pause between two status polls (polls start fast and back off to this).
    poll_interval_s: float = 5.0
    #: Retries of a rate-limited submission (no job was created), with exponential backoff and jitter.
    submit_retries: int = 3
    backoff_base_s: float = 2.0
    backoff_max_s: float = 60.0


class HardwareRefused(RunError):
    """A provider job the server refused to submit (or stopped): a cap, a kill switch, a duplicate."""

    def __init__(self, code: str, message: str, stage: str | None = None, **detail: Any) -> None:
        super().__init__(message, stage)
        self.code = code
        self.detail = {"code": code, "message": message, **detail}


class ProviderError(RunError):
    """The provider failed a job or a request, typed so the person sees what happened and what to do."""

    def __init__(self, code: str, message: str, stage: str | None = None) -> None:
        super().__init__(message, stage)
        self.code = code


#: (code, words in the provider's error that identify it, the message shown); first match wins.
_KINDS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("auth_expired", ("401", "403", "unauthorized", "not authorized", "invalid token", "token expired", "expired token", "invalid api key", "forbidden", "login failed"),
     "IBM Quantum refused this organization's API key (expired, revoked or wrong). An org admin must store a valid key as the org secret QISKIT_IBM_TOKEN."),
    ("rate_limited", ("429", "rate limit", "too many requests", "throttl"),
     "IBM Quantum is limiting how fast jobs are submitted. Try again in a few minutes."),
    ("maintenance", ("not operational", "maintenance", "is paused", "offline", "backend is not available", "not accepting jobs"),
     "The IBM device is not operational (maintenance or calibration). Try again later or pick another device."),
    ("provider_outage", ("502", "503", "504", "500", "service unavailable", "bad gateway", "gateway timeout", "connection", "timed out", "temporarily unavailable", "name resolution"),
     "IBM Quantum could not be reached (a provider outage). Nothing more was submitted; try again later."),
)


def classify(exc: BaseException | str) -> tuple[str, str]:
    """(code, message for people) for a provider error; ``job_failed`` when it is none of the known kinds."""
    text = str(exc)
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    low = f"{status or ''} {type(exc).__name__ if not isinstance(exc, str) else ''} {text}".lower()
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return "provider_outage", _KINDS[3][2]
    for code, words, message in _KINDS:
        if any(w in low for w in words):
            return code, message
    return "job_failed", f"The provider failed the job: {text[:300]}"


class JobRecorder(Protocol):
    """Where provider jobs are recorded (the API's ``hardware_jobs`` table); every call is one write."""

    def begin(self, key: str, info: dict[str, Any]) -> str | None:
        """Record a job about to be submitted; returns the provider job id already recorded under ``key``, if any."""
        ...

    def submitted(self, key: str, provider_job_id: str) -> None: ...

    def finished(self, key: str, status: str, seconds: float | None, error: str | None) -> None: ...


@dataclass
class Ticket:
    """One provider job: its idempotency key and what it was admitted for."""

    key: str
    stage: str | None
    backend: str
    circuits: int
    shots: int
    est_seconds: float
    provider_job_id: str | None = None
    adopted: bool = False
    #: DONE, CANCELLED, ERROR, TIMEOUT, SUBMIT_FAILED once known.
    state: str | None = None
    seconds: float | None = None


def job_state(job: Any) -> str:
    """The job's state as an upper-case word (``DONE`` for a job object with no status)."""
    status = getattr(job, "status", None)
    if not callable(status):
        return "DONE"
    st = status()
    return str(getattr(st, "name", st)).upper()


def job_seconds(job: Any) -> float | None:
    """QPU seconds the provider reports for the job (None when it reports none)."""
    usage = getattr(job, "usage", None)
    if not callable(usage):
        return None
    try:
        value = float(usage())
    except Exception:  # noqa: BLE001 - not reported for this job (local fake devices, or not finished)
        return None
    return value


@dataclass
class HardwareControl:
    """The server's side of one run's provider jobs (see the module docstring)."""

    caps: Caps = field(default_factory=Caps)
    recorder: JobRecorder | None = None
    run_id: str | None = None
    #: Which execution of the run this is (a resume is a new attempt; keys never collide across attempts).
    attempt: int = 1
    #: () -> (code, message) when a kill switch is on (global, then the tenant's), else None. Read before
    #: every job and on every poll, so a switch takes effect at the next job boundary.
    kill: Callable[[], tuple[str, str] | None] | None = None
    #: (est_seconds) -> (code, message) when a daily cap (user, org, platform) has less left than this job needs.
    daily: Callable[[float], tuple[str, str] | None] | None = None
    #: (circuits, shots per circuit) -> estimated QPU seconds of one job (the vendor's published formula).
    job_seconds: Callable[[int, int], float] | None = None
    #: Jobs and QPU seconds this run used in earlier attempts (a resumed loop counts them against its caps).
    prior_jobs: int = 0
    prior_seconds: float = 0.0
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    #: Set by the runner: the run's cancel flag, and the stage being executed.
    should_cancel: Callable[[], bool] = lambda: False
    stage: str | None = None
    jobs: int = 0
    seconds: float = 0.0
    _seq: dict[str, int] = field(default_factory=dict)

    # -- before a job ------------------------------------------------------------------------------------------
    def stop_reason(self) -> tuple[str, str] | None:
        """Why jobs must stop now: the run was cancelled, or a kill switch is on."""
        if self.should_cancel():
            return "cancelled", "the run was cancelled"
        return self.kill() if self.kill is not None else None

    def estimate(self, circuits: int, shots: int) -> float:
        return float(self.job_seconds(circuits, shots)) if self.job_seconds is not None else 0.0

    def admit(self, backend: str, circuits: int, shots: int) -> Ticket:
        """A ticket for one job, or ``HardwareRefused`` (or ``RunCancelled``) naming the limit it would cross."""
        stop = self.stop_reason()
        if stop is not None:
            if stop[0] == "cancelled":
                raise RunCancelled("cancelled before the next QPU job", self.stage)
            raise HardwareRefused(stop[0], stop[1], self.stage)
        caps, est = self.caps, self.estimate(circuits, shots)
        used_jobs, used_seconds = self.prior_jobs + self.jobs, self.prior_seconds + self.seconds
        if caps.max_shots_per_job is not None and shots > caps.max_shots_per_job:
            raise HardwareRefused("cap_shots_per_job", f"{shots} shots per circuit is over the server's cap of {caps.max_shots_per_job} shots per QPU job. Lower the shots.", self.stage, cap=caps.max_shots_per_job, needed=shots)
        if caps.max_jobs_per_run is not None and used_jobs + 1 > caps.max_jobs_per_run:
            raise HardwareRefused("cap_jobs_per_run", f"This run reached the server's cap of {caps.max_jobs_per_run} QPU jobs per run and was stopped; the jobs already run are charged.", self.stage, cap=caps.max_jobs_per_run, used=used_jobs)
        if caps.max_qpu_seconds_per_run is not None and used_seconds + est > caps.max_qpu_seconds_per_run:
            raise HardwareRefused("cap_qpu_seconds_per_run", f"The next QPU job (~{est:.1f} s) would take this run past the server's cap of {caps.max_qpu_seconds_per_run:g} QPU seconds per run ({used_seconds:.1f} s used); it was stopped, and the jobs already run are charged.", self.stage, cap=caps.max_qpu_seconds_per_run, used=round(used_seconds, 3))
        if self.daily is not None:
            over = self.daily(est)
            if over is not None:
                raise HardwareRefused(over[0], over[1], self.stage)
        stage = self.stage or "-"
        seq = self._seq.get(stage, 0) + 1
        self._seq[stage] = seq
        key = f"{self.run_id or 'local'}:{self.attempt}:{stage}:{seq}"
        return Ticket(key, self.stage, backend, circuits, shots, est)

    # -- submitting ---------------------------------------------------------------------------------------------
    def submit(self, ticket: Ticket, send: Callable[[], Any], retrieve: Callable[[str], Any] | None = None) -> Any:
        """Send the job once (idempotent by ``ticket.key``) and record its id before returning it."""
        info = {"run_id": self.run_id, "stage": ticket.stage, "backend": ticket.backend, "circuits": ticket.circuits, "shots": ticket.shots, "est_seconds": ticket.est_seconds}
        existing = self.recorder.begin(ticket.key, info) if self.recorder is not None else None
        if existing:
            if retrieve is None:
                raise HardwareRefused("duplicate_submission", f"This job was already submitted (provider job {existing}); it is not submitted again.", self.stage, provider_job_id=existing)
            ticket.provider_job_id, ticket.adopted = existing, True
            self.jobs += 1
            log.info("hardware.job_adopted", extra={"key": ticket.key, "provider_job_id": existing})
            return retrieve(existing)
        caps = self.caps
        for attempt in range(caps.submit_retries + 1):
            try:
                job = send()
                break
            except Exception as exc:  # noqa: BLE001 - every provider error is classified below
                code, message = classify(exc)
                if code == "rate_limited" and attempt < caps.submit_retries:
                    # The provider created no job: wait (exponential, jittered) and send again, a bounded number of times.
                    delay = min(caps.backoff_max_s, caps.backoff_base_s * (2**attempt)) * (0.5 + random.random() / 2)  # noqa: S311 - jitter, not security
                    log.warning("hardware.submit_rate_limited", extra={"key": ticket.key, "attempt": attempt + 1, "delay_s": round(delay, 2)})
                    self.sleep(delay)
                    stop = self.stop_reason()
                    if stop is not None:
                        self._finish(ticket, "SUBMIT_FAILED", None, stop[1])
                        if stop[0] == "cancelled":
                            raise RunCancelled("cancelled while waiting to resubmit a rate-limited job", self.stage) from exc
                        raise HardwareRefused(stop[0], stop[1], self.stage) from exc
                    continue
                self._finish(ticket, "SUBMIT_FAILED", None, f"{code}: {exc}"[:500])
                raise ProviderError(code, message, self.stage) from exc
        self.jobs += 1
        job_id = getattr(job, "job_id", None)
        ticket.provider_job_id = str(job_id() if callable(job_id) else job_id or "") or None
        if self.recorder is not None and ticket.provider_job_id:
            self.recorder.submitted(ticket.key, ticket.provider_job_id)
        return job

    # -- waiting ------------------------------------------------------------------------------------------------
    def _cancel(self, ticket: Ticket, job: Any, state: str, why: str) -> None:
        try:
            job.cancel()
        except Exception as exc:  # noqa: BLE001 - a job that already ended cannot be cancelled; say so and go on
            log.warning("hardware.cancel_failed", extra={"key": ticket.key, "provider_job_id": ticket.provider_job_id, "error": str(exc)[:200]})
        seconds = job_seconds(job)
        self._finish(ticket, state, seconds if seconds else None, why)

    def wait(self, ticket: Ticket, job: Any) -> Any:
        """The job's result, polling with a deadline; cancels the job at the provider on cancel, kill or timeout."""
        deadline = self.clock() + self.caps.result_timeout_s
        pause = min(0.05, self.caps.poll_interval_s)
        while True:
            state = FINAL.get(job_state(job))
            if state is not None:
                break
            stop = self.stop_reason()
            if stop is not None:
                self._cancel(ticket, job, "CANCELLED", stop[1])
                if stop[0] == "cancelled":
                    raise RunCancelled(f"cancelled; QPU job {ticket.provider_job_id} was cancelled at the provider", self.stage)
                raise HardwareRefused(stop[0], f"{stop[1]} QPU job {ticket.provider_job_id} was cancelled at the provider.", self.stage)
            if self.clock() >= deadline:
                self._cancel(ticket, job, "TIMEOUT", "result timeout")
                raise ProviderError("result_timeout", f"QPU job {ticket.provider_job_id} timed out: no result within {self.caps.result_timeout_s:g} s (queue included); it was cancelled at the provider.", self.stage)
            self.sleep(pause)
            pause = min(pause * 2, self.caps.poll_interval_s)
        seconds = job_seconds(job)
        if state == "CANCELLED":
            self._finish(ticket, "CANCELLED", seconds or None, "cancelled at the provider")
            raise ProviderError("job_failed", f"QPU job {ticket.provider_job_id} was cancelled at the provider (not by Studio).", self.stage)
        if state == "ERROR":
            detail = getattr(job, "error_message", None)
            text = (detail() if callable(detail) else detail) or "the provider reported an error"
            code, message = classify(str(text))
            self._finish(ticket, "ERROR", seconds or None, str(text)[:500])
            raise ProviderError(code, message, self.stage)
        try:
            result = job.result()
        except Exception as exc:  # noqa: BLE001 - a finished job whose results cannot be read: partial results
            self._finish(ticket, "ERROR", seconds or None, str(exc)[:500])
            raise ProviderError("partial_results", f"QPU job {ticket.provider_job_id} finished but its results could not be read ({str(exc)[:200]}); the job is charged as the provider reports it.", self.stage) from exc
        self._finish(ticket, "DONE", seconds, None)
        return result

    # -- after ----------------------------------------------------------------------------------------------------
    def _finish(self, ticket: Ticket, state: str, seconds: float | None, error: str | None) -> None:
        if ticket.state is not None:
            return
        ticket.state, ticket.seconds = state, seconds
        if state == "DONE" or seconds:
            # A finished job the provider reports no time for counts at its estimate (it was not free).
            self.seconds += float(seconds) if seconds else ticket.est_seconds
        if self.recorder is not None:
            self.recorder.finished(ticket.key, state.lower(), seconds, error)

    def billed(self, ticket: Ticket) -> bool:
        """Whether the vendor bills this job: it finished, or it reports QPU time before it stopped."""
        return ticket.state == "DONE" or bool(ticket.seconds)
