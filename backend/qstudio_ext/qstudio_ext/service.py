"""The supervisor of the extensions' service processes (``host.py``): start on demand, call, restart, give up.

* A process starts the first time one of its extension's service commands runs (lazy activation), or at
  start-up for an extension that declares ``onStartup``.
* A call that takes longer than its timeout ends the process (a hang); a process that exits takes its
  pending calls with it, each answered with the reason. The next call starts a fresh process.
* An extension whose process fails ``MAX_FAILURES`` times within ``FAILURE_WINDOW_S`` is marked
  ``crashed`` in the store and not started again until the person enables it again or updates it; the
  interface then offers to disable it or report it. Nothing an extension does reaches the server process.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from .manifest import Manifest

log = logging.getLogger("qstudio.extensions")

DEFAULT_TIMEOUT_S = 120.0
ACTIVATE_TIMEOUT_S = 60.0
MAX_FAILURES = 3
FAILURE_WINDOW_S = 600.0


class ServiceError(RuntimeError):
    """A service call that did not produce a value; ``code``: error | timeout | stopped | crashed | refused."""

    def __init__(self, code: str, message: str, logs: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.logs = logs or []


class _Process:
    def __init__(self, ext_id: str, folder: Path, data: Path, manifest: Manifest, granted: list[str], on_exit: Callable[[_Process, int | None], None]) -> None:
        py = (manifest.raw.get("python") or {}).get("path", "")
        cmd = [sys.executable, "-m", "qstudio_ext.host", "--dir", str(folder), "--id", ext_id, "--data", str(data), "--python", py, "--granted", ",".join(granted)]
        self.ext_id = ext_id
        self.proc = subprocess.Popen(cmd, cwd=str(folder), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        self._next = 0
        self._pending: dict[int, Future[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._on_exit = on_exit
        self.killed = False
        self.stderr: list[str] = []
        threading.Thread(target=self._read, name=f"ext-{ext_id}-out", daemon=True).start()
        threading.Thread(target=self._drain_err, name=f"ext-{ext_id}-err", daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            fut = self._pending.pop(msg.get("id"), None)
            if fut is not None and not fut.done():
                fut.set_result(msg)
        code = self.proc.wait()
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(ServiceError("stopped", f"the extension's process stopped (exit code {code}): {' '.join(self.stderr[-3:])[-600:]}"))
        self._pending.clear()
        self._on_exit(self, code)

    def _drain_err(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stderr.append(line.rstrip())
            del self.stderr[:-200]
            log.info("extension %s: %s", self.ext_id, line.rstrip()[:500])

    def request(self, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        with self._lock:
            self._next += 1
            rid = self._next
            fut: Future[dict[str, Any]] = Future()
            self._pending[rid] = fut
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.write(json.dumps({**payload, "id": rid}) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._pending.pop(rid, None)
                raise ServiceError("stopped", f"the extension's process is not running: {exc}") from exc
        try:
            return fut.result(timeout=timeout)
        except TimeoutError:
            self._pending.pop(rid, None)
            raise ServiceError("timeout", f"no answer within {timeout:g} s: the process was stopped") from None

    def alive(self) -> bool:
        return not self.killed and self.proc.poll() is None

    def kill(self) -> None:
        self.killed = True
        if self.proc.poll() is None:
            self.proc.kill()


class Supervisor:
    def __init__(self, store: Any, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self.store = store
        self.timeout_s = timeout_s
        self._procs: dict[str, _Process] = {}
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._expected_exit: set[int] = set()

    # -- processes ----------------------------------------------------------------------------------------

    def _on_exit(self, process: _Process, code: int | None) -> None:
        with self._lock:
            if id(process) in self._expected_exit:
                self._expected_exit.discard(id(process))
                return
            if self._procs.get(process.ext_id) is process:
                self._procs.pop(process.ext_id, None)
        self._failed(process.ext_id, f"its process stopped (exit code {code})")

    def _failed(self, ext_id: str, why: str) -> None:
        now = time.time()
        recent = [t for t in self._failures.get(ext_id, []) if now - t < FAILURE_WINDOW_S] + [now]
        self._failures[ext_id] = recent
        log.warning("extension %s: %s (%d in %d min)", ext_id, why, len(recent), FAILURE_WINDOW_S // 60)
        if len(recent) >= MAX_FAILURES:
            self.store.set_status(ext_id, "crashed", f"{why}; it failed {len(recent)} times in {int(FAILURE_WINDOW_S // 60)} minutes and is not started again until you enable or update it")

    def _process(self, ext_id: str) -> _Process:
        with self._lock:
            p = self._procs.get(ext_id)
            if p is not None and p.alive():
                return p
            info = self.store.installed().get(ext_id)
            if info is None:
                raise ServiceError("refused", f"{ext_id} is not installed")
            if not info.get("enabled", True):
                raise ServiceError("refused", f"{ext_id} is disabled")
            if info.get("status") == "crashed":
                raise ServiceError("crashed", f"{ext_id} is stopped: {info.get('problem')}")
            manifest = self.store.manifest(ext_id)
            p = _Process(ext_id, self.store.folder(ext_id), self.store.data_folder(ext_id), manifest, list(info.get("granted", [])), self._on_exit)
            self._procs[ext_id] = p
            return p

    def stop(self, ext_id: str) -> None:
        with self._lock:
            p = self._procs.pop(ext_id, None)
            if p is not None:
                self._expected_exit.add(id(p))
                p.kill()

    def stop_all(self) -> None:
        for ext_id in list(self._procs):
            self.stop(ext_id)

    def running(self) -> dict[str, int]:
        return {i: p.proc.pid for i, p in self._procs.items() if p.alive()}

    def reset_failures(self, ext_id: str) -> None:
        self._failures.pop(ext_id, None)

    # -- calls ----------------------------------------------------------------------------------------

    def call(self, ext_id: str, function: str, payload: Any = None, *, timeout_s: float | None = None) -> dict[str, Any]:
        """Run ``function`` of ``ext_id`` with ``payload``; ``{"value", "logs", "ms"}`` or ServiceError."""
        t = time.perf_counter()
        p = self._process(ext_id)
        try:
            reply = p.request({"method": "call", "function": function, "payload": payload}, timeout_s or self.timeout_s)
        except ServiceError as exc:
            if exc.code == "timeout":
                self.stop(ext_id)  # an expected exit: counted once, here
                self._failed(ext_id, f"{function} did not answer in time")
            raise
        if not reply.get("ok"):
            raise ServiceError("error", str(reply.get("error")), reply.get("logs"))
        return {"value": reply.get("value"), "logs": reply.get("logs") or [], "ms": round((time.perf_counter() - t) * 1000, 1)}

    def activate_check(self, ext_id: str, folder: Path, manifest: Manifest, granted: list[str] | None = None) -> None:
        """Start a throwaway process for ``folder`` and activate it (import its service modules, run
        ``python.activate``). Raises when it fails: the store then keeps the previous version."""
        py = manifest.raw.get("python")
        if not py:
            return
        modules = sorted({c["run"]["function"] for c in manifest.contributes.get("commands", []) if c["run"]["kind"] == "service"})
        data = self.store.data_folder(ext_id)
        holder: dict[str, Any] = {}
        p = _Process(ext_id, folder, data, manifest, list(granted if granted is not None else manifest.permissions), lambda *_: None)
        try:
            reply = p.request({"method": "activate", "modules": modules, "function": py.get("activate")}, ACTIVATE_TIMEOUT_S)
            holder.update(reply)
        finally:
            p.kill()
        if not holder.get("ok"):
            raise RuntimeError(str(holder.get("error")))
