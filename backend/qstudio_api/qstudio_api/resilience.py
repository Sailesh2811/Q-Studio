"""Small resilience helpers for outbound calls (Phase 2.5 M5): a circuit breaker and bounded retries with jitter.

**Circuit breaker.** After ``failures`` consecutive failures the breaker opens: calls fail at once (no network
wait) for ``reset_s`` seconds; then one trial call is let through (half open). Its success closes the breaker,
its failure opens it again. Used where a dead dependency would otherwise make every request wait for a timeout:
the identity provider's Auth server
(``supabase_auth.fetch_user``). Per process; nothing is shared between replicas.

**Retries.** ``retry`` repeats a call a bounded number of times with exponential backoff and full jitter
(``sleep = random(0, min(cap, base * 2**n))``). Only for idempotent calls (reads such as a JWKS ``GET``); a call
that may change something is never retried here.
"""

from __future__ import annotations

import logging
import random
import threading
import time
import weakref
from collections.abc import Callable
from typing import Any, TypeVar

log = logging.getLogger("qstudio.resilience")

T = TypeVar("T")

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"
#: The ``qstudio.breaker.state`` value of each state (Phase 2.5 M7; alert ``provider-breaker-open`` at 2).
STATE_VALUE = {CLOSED: 0, HALF_OPEN: 1, OPEN: 2}
#: Every breaker of this process, for the state gauge (weak: a breaker made by a test goes away with it).
_BREAKERS: weakref.WeakSet[CircuitBreaker] = weakref.WeakSet()


def breaker_states() -> list[tuple[float, dict[str, Any]]]:
    """``qstudio.breaker.state`` points: one per breaker name (the worst state when two share a name)."""
    worst: dict[str, int] = {}
    for b in list(_BREAKERS):
        worst[b.name] = max(worst.get(b.name, 0), STATE_VALUE[b.state])
    return [(float(v), {"breaker": name}) for name, v in sorted(worst.items())]


class CircuitOpen(Exception):
    """The breaker is open: the dependency failed repeatedly; try again after ``retry_after`` seconds."""

    def __init__(self, name: str, retry_after: float) -> None:
        super().__init__(f"{name} is unavailable (circuit open); retry in {max(1, round(retry_after))} s")
        self.name = name
        self.retry_after = retry_after


class CircuitBreaker:
    def __init__(self, name: str, failures: int = 5, reset_s: float = 30.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.name = name
        self.threshold = max(1, int(failures))
        self.reset_s = float(reset_s)
        self.clock = clock
        self.state = CLOSED
        self.failures = 0
        self.opened_at = 0.0
        self._trial = False
        self._lock = threading.Lock()
        _BREAKERS.add(self)
        _register_gauge()

    def retry_after(self) -> float:
        with self._lock:
            return max(0.0, self.opened_at + self.reset_s - self.clock()) if self.state == OPEN else 0.0

    def allow(self) -> bool:
        """May a call go out now? An open breaker lets one trial call through once ``reset_s`` has passed."""
        with self._lock:
            if self.state == CLOSED:
                return True
            if self.state == OPEN and self.clock() - self.opened_at >= self.reset_s:
                self.state, self._trial = HALF_OPEN, True
                return True
            if self.state == HALF_OPEN and not self._trial:
                self._trial = True
                return True
            return False

    def check(self) -> None:
        """Raise ``CircuitOpen`` unless a call may go out."""
        if not self.allow():
            raise CircuitOpen(self.name, self.retry_after())

    def success(self) -> None:
        with self._lock:
            if self.state != CLOSED:
                log.info("circuit %s closed again", self.name)
            self.state, self.failures, self._trial = CLOSED, 0, False

    def failure(self) -> None:
        with self._lock:
            self.failures += 1
            self._trial = False
            if self.state == HALF_OPEN or self.failures >= self.threshold:
                if self.state != OPEN:
                    log.warning("circuit %s opened after %d failure(s); calls fail fast for %g s", self.name, self.failures, self.reset_s, extra={"event": "breaker.opened"})
                    from .telemetry import breaker_opened

                    breaker_opened.add(1, {"breaker": self.name})
                self.state, self.opened_at = OPEN, self.clock()

    def call(self, fn: Callable[[], T], is_failure: Callable[[BaseException], bool] = lambda exc: True) -> T:
        """``fn()`` through the breaker. Exceptions for which ``is_failure`` is False (a 4xx answer: the dependency
        is up) count as a success and are re-raised."""
        self.check()
        try:
            out = fn()
        except BaseException as exc:
            if is_failure(exc):
                self.failure()
            else:
                self.success()
            raise
        self.success()
        return out


_gauge_registered = False


def _register_gauge() -> None:
    global _gauge_registered
    if not _gauge_registered:
        from .telemetry import register_gauge_source

        register_gauge_source("qstudio.breaker.state", breaker_states)
        _gauge_registered = True


def backoff(attempt: int, base_s: float = 0.2, cap_s: float = 2.0, rand: Callable[[], float] = random.random) -> float:
    """Full jitter: a random wait in ``[0, min(cap, base * 2**attempt))``."""
    return rand() * min(cap_s, base_s * (2**attempt))


def retry(
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base_s: float = 0.2,
    cap_s: float = 2.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    sleep: Callable[[float], Any] = time.sleep,
    rand: Callable[[], float] = random.random,
) -> T:
    """``fn()`` up to ``attempts`` times (idempotent calls only), with backoff and jitter between tries."""
    attempts = max(1, int(attempts))
    for n in range(attempts):
        try:
            return fn()
        except retry_on:
            if n == attempts - 1:
                raise
            sleep(backoff(n, base_s, cap_s, rand))
    raise AssertionError("unreachable")
