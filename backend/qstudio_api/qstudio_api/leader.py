"""One active scheduler: a leader lock in the database (Phase 2.5 M1, BT-16 / AV-4).

The background loops (Batteries recharge, retention and Trash sweeps, instance ticks, the queue and hardware
reapers, the platform reconciler and event relay, account policy, catalog sync) must run in one process. The
replica count used to be the only guard. Now the process that runs them (role ``scheduler``, or ``all`` on a
laptop) first takes the lock ``leader:<name>`` in the ``meta`` table: a value ``{"holder", "expires"}`` changed
only by a compare-and-set ``UPDATE … WHERE value = <what was read>`` (atomic on SQLite and PostgreSQL; no schema
change). The leader renews it every third of ``ttl_s``; a second replica stays on standby, looks again at the
same rate, and takes over once the leader's lock has expired (the leader died or lost the database).

A leader that finds its lock taken (it stalled past the TTL and another replica took over) cannot stop the
threads it started, so ``on_lost`` defaults to ending the process: the platform restarts it, as a standby.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("qstudio.leader")

#: Seconds a leader's lock lasts without renewal.
DEFAULT_TTL_S = 30.0
#: Exit status of a process that lost its leadership (on_lost's default).
LOST_EXIT = 75


def _exit_lost() -> None:
    log.critical("leader: the scheduler lock was taken by another replica; exiting so this process restarts as a standby")
    logging.shutdown()
    os._exit(LOST_EXIT)


class Leadership:
    def __init__(
        self,
        store: Any,
        name: str = "scheduler",
        *,
        holder: str | None = None,
        ttl_s: float = DEFAULT_TTL_S,
        clock: Callable[[], float] = time.time,
        on_lost: Callable[[], None] | None = None,
    ) -> None:
        self.store = store
        self.key = f"leader:{name}"
        self.holder = holder or f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
        self.ttl_s = float(ttl_s)
        self.clock = clock
        self.on_lost = on_lost or _exit_lost
        self.leading = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- the lock ----------------------------------------------------------------------------------
    def _value(self) -> str:
        return json.dumps({"holder": self.holder, "expires": self.clock() + self.ttl_s}, separators=(",", ":"))

    def try_acquire(self) -> bool:
        """Take or renew the lock: True if this process holds it now."""
        current = self.store.meta(self.key)
        if current is None:
            mine = self._value()
            self.store.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING", (self.key, mine))
            return self.store.meta(self.key) == mine
        try:
            held = json.loads(current)
            holder, expires = str(held["holder"]), float(held["expires"])
        except (ValueError, KeyError, TypeError):
            holder, expires = "", 0.0  # unreadable: treat as expired
        if holder != self.holder and expires > self.clock():
            return False
        return self.store.count("UPDATE meta SET value = ? WHERE key = ? AND value = ?", (self._value(), self.key, current)) == 1

    def holder_now(self) -> str | None:
        current = self.store.meta(self.key)
        if current is None:
            return None
        try:
            held = json.loads(current)
            return str(held["holder"]) if float(held["expires"]) > self.clock() else None
        except (ValueError, KeyError, TypeError):
            return None

    def release(self) -> None:
        """Give the lock up (clean shutdown), so a standby takes over at its next look instead of after the TTL."""
        current = self.store.meta(self.key)
        if current is not None:
            try:
                mine = json.loads(current).get("holder") == self.holder
            except ValueError:
                mine = False
            if mine:
                self.store.count("DELETE FROM meta WHERE key = ? AND value = ?", (self.key, current))
        self.leading = False

    # -- the loop ----------------------------------------------------------------------------------
    def step(self, on_elected: Callable[[], None]) -> bool:
        """One look: acquire or renew. Calls ``on_elected`` once, when this process becomes the leader, and
        ``on_lost`` when a leader finds the lock taken. True while leading."""
        try:
            held = self.try_acquire()
        except Exception:  # noqa: BLE001 - the database is unreachable: keep what we believe, retry next look
            log.exception("leader: could not reach the lock")
            return self.leading
        if held and not self.leading:
            self.leading = True
            log.info("leader: %s leads %s", self.holder, self.key)
            on_elected()
        elif not held and self.leading:
            self.leading = False
            self.on_lost()
        return self.leading

    def run(self, on_elected: Callable[[], None]) -> bool:
        """Look once now (a leader starts its loops before this returns), then keep looking in a daemon thread.
        True if this process leads now; False on standby (``on_elected`` runs later, when it takes over)."""
        leading = self.step(on_elected)
        if not leading:
            log.info("leader: %s is on standby (%s held by %s)", self.holder, self.key, self.holder_now())

        def loop() -> None:
            while not self._stop.wait(self.ttl_s / 3):
                self.step(on_elected)

        self._thread = threading.Thread(target=loop, name="qstudio-leader", daemon=True)
        self._thread.start()
        return leading

    def stop(self) -> None:
        self._stop.set()
        self.release()
