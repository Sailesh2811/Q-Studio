"""Supervisor of the Node extension host (contract B).

Spawns ``node --permission ... vscode-host/host.js`` with stdio pipes and speaks newline-delimited JSON:
requests ``{id, method, params}`` get ``{id, result}`` or ``{id, error:{code, message}}``; messages without an
id are notifications.  Permission flags come from the paths and the *union* of granted permissions of the loaded
extensions: ``--allow-fs-read`` for the host, extensions and workspace, ``--allow-fs-write`` for the storage path
(and the workspace only with ``workspace.write``), ``--allow-child-process`` only with ``process``.  Node's
permission model has no network switch; ``network`` is enforced by the host's own ``vscode``/module layer, and
the supervisor passes the grants to the host through ``loadExtension``.

Crashes: the process is restarted on demand with exponential backoff inside a restart budget (default 5 per
10 minutes); loaded extensions are re-loaded after a restart.  When the budget is spent the state stays
``crashed`` and requests fail with ``RESTART_BUDGET_EXCEEDED`` until ``reset_budget()``.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("qstudio_ext.vsx.supervisor")


class HostError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def find_node(env: dict[str, str] | None = None) -> str:
    """The ``node`` binary: ``QSTUDIO_NODE`` (Electron-bundled fallback), then PATH.  Clear error if absent."""
    env = env if env is not None else os.environ  # type: ignore[assignment]
    override = env.get("QSTUDIO_NODE")
    if override:
        if Path(override).is_file():
            return override
        raise HostError("NODE_MISSING", f"QSTUDIO_NODE points to {override!r}, which is not a file")
    found = shutil.which("node")
    if found:
        return found
    raise HostError("NODE_MISSING", "node was not found on PATH; install Node 22+ or set QSTUDIO_NODE to a node binary")


def default_host_js() -> Path:
    here = Path(__file__).resolve()
    for p in here.parents:
        cand = p / "vscode-host" / "host.js"
        if cand.is_file():
            return cand
    return here.parents[4] / "vscode-host" / "host.js"


def build_node_args(host_js: Path, *, extension_roots: list[Path], workspace_root: Path | None,
                    storage_path: Path | None, permissions: set[str], max_heap_mb: int = 512,
                    extra_read: list[Path] | None = None) -> list[str]:
    """Arguments after the node binary (permission model flags, heap limit, entry file)."""
    args = ["--permission", f"--max-old-space-size={int(max_heap_mb)}"]
    reads = [Path(host_js).parent, *extension_roots, *(extra_read or [])]
    if workspace_root:
        reads.append(workspace_root)
    if storage_path:
        reads.append(storage_path)
    seen: list[str] = []
    for p in reads:
        s = str(Path(p).resolve())
        if s not in seen:
            seen.append(s)
    args += [f"--allow-fs-read={s}" for s in seen]
    writes = []
    if storage_path:
        writes.append(storage_path)
    if workspace_root and "workspace.write" in permissions:
        writes.append(workspace_root)
    args += [f"--allow-fs-write={Path(p).resolve()}" for p in writes]
    if "process" in permissions:
        args.append("--allow-child-process")
    args.append(str(host_js))
    return args


class HostSupervisor:
    def __init__(self, *, host_js: Path | None = None, node: str | None = None, workspace_root: Path | None = None,
                 storage_path: Path | None = None, extension_roots: list[Path] | None = None,
                 vscode_version: str = "1.100.0", locale: str = "en", max_heap_mb: int = 512,
                 request_timeout: float = 30.0, start_timeout: float = 15.0, restart_budget: int = 5,
                 budget_window: float = 600.0, backoff_base: float = 0.5, backoff_max: float = 30.0,
                 on_notification: Callable[[str, dict[str, Any]], None] | None = None,
                 node_args_override: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        self.host_js = Path(host_js) if host_js else default_host_js()
        self._node = node
        self.workspace_root, self.storage_path = workspace_root, storage_path
        self.extension_roots = extension_roots or []
        self.vscode_version, self.locale, self.max_heap_mb = vscode_version, locale, max_heap_mb
        self.request_timeout, self.start_timeout = request_timeout, start_timeout
        self.restart_budget, self.budget_window = restart_budget, budget_window
        self.backoff_base, self.backoff_max = backoff_base, backoff_max
        self.on_notification = on_notification
        self._node_args_override = node_args_override
        self._env = env
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._wlock = threading.Lock()
        self._plock = threading.Lock()  # guards _pending only; never held while waiting (reader thread takes it)
        self._pending: dict[int, tuple[threading.Event, list[Any]]] = {}
        self._next_id = 1
        self._stopping = False
        self._crashed = False
        self._crash_times: collections.deque[float] = collections.deque()
        self.restarts = 0
        self._loaded: dict[str, dict[str, Any]] = {}
        self._granted_union: set[str] = set()
        self.stderr_tail: collections.deque[str] = collections.deque(maxlen=200)
        self.init_result: dict[str, Any] | None = None
        self._psutil_proc: Any = None

    # ------------------------------------------------------------ state
    @property
    def pid(self) -> int | None:
        p = self._proc
        return p.pid if p and p.poll() is None else None

    @property
    def state(self) -> str:
        p = self._proc
        if p is not None and p.poll() is None:
            return "running"
        return "crashed" if self._crashed else "stopped"

    @property
    def loaded(self) -> list[str]:
        return sorted(self._loaded)

    def status(self) -> dict[str, Any]:
        mem = self.sample()
        return {"state": self.state, "pid": self.pid, "restarts": self.restarts, "memoryMb": mem.get("memoryMb"),
                "cpuPercent": mem.get("cpuPercent"), "loaded": self.loaded, "maxHeapMb": self.max_heap_mb}

    def sample(self) -> dict[str, Any]:
        """Memory (RSS, MB) and CPU percent of the host process; ``None`` values when unavailable."""
        pid = self.pid
        if pid is None:
            return {"memoryMb": None, "cpuPercent": None}
        try:
            import psutil
        except ImportError:
            return {"memoryMb": None, "cpuPercent": None}
        try:
            if self._psutil_proc is None or self._psutil_proc.pid != pid:
                self._psutil_proc = psutil.Process(pid)
                self._psutil_proc.cpu_percent(None)
            return {"memoryMb": round(self._psutil_proc.memory_info().rss / 1048576, 1),
                    "cpuPercent": self._psutil_proc.cpu_percent(None)}
        except psutil.Error as exc:
            log.warning("cannot sample host process %s: %s", pid, exc)
            return {"memoryMb": None, "cpuPercent": None}

    # ------------------------------------------------------------ process control
    def _command(self) -> list[str]:
        node = self._node or find_node(self._env)
        if not self.host_js.is_file():
            raise HostError("HOST_MISSING", f"host entry {self.host_js} does not exist")
        if self._node_args_override is not None:
            return [node, *self._node_args_override]
        return [node, *build_node_args(self.host_js, extension_roots=self.extension_roots,
                                       workspace_root=self.workspace_root, storage_path=self.storage_path,
                                       permissions=self._granted_union, max_heap_mb=self.max_heap_mb)]

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self.state == "running":
                return self.init_result or {}
            cmd = self._command()
            env = dict(os.environ if self._env is None else self._env)
            self._stopping = False
            try:
                self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                              env=env, cwd=str(self.host_js.parent))
            except OSError as exc:
                raise HostError("SPAWN_FAILED", f"cannot start {cmd[0]}: {exc}") from exc
            proc = self._proc
            self._crashed = False
            self._psutil_proc = None
            threading.Thread(target=self._read_stdout, args=(proc,), daemon=True, name="vsx-host-out").start()
            threading.Thread(target=self._read_stderr, args=(proc,), daemon=True, name="vsx-host-err").start()
        try:
            self.init_result = self._request("init", {
                "workspaceRoot": str(self.workspace_root) if self.workspace_root else None,
                "storagePath": str(self.storage_path) if self.storage_path else None,
                "vscodeVersion": self.vscode_version, "locale": self.locale}, self.start_timeout)
        except HostError:
            self._kill()
            raise
        return self.init_result or {}

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                self._proc = None
                return
            self._stopping = True
        try:
            self._request("shutdown", {}, timeout)
        except HostError as exc:
            log.warning("host did not acknowledge shutdown: %s", exc)
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self._kill()
        self._proc = None
        self._fail_pending("HOST_STOPPED", "the host was stopped")

    def _kill(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            self._stopping = True
            proc.kill()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                log.error("host pid %s did not exit after kill", proc.pid)
        self._fail_pending("HOST_STOPPED", "the host was killed")

    def restart(self) -> dict[str, Any]:
        self.stop()
        res = self.start()
        self._reload_loaded()
        return res

    def reset_budget(self) -> None:
        self._crash_times.clear()
        self._crashed = False

    def _reload_loaded(self) -> None:
        for params in list(self._loaded.values()):
            try:
                self._request("loadExtension", params, self.request_timeout)
            except HostError as exc:
                log.error("could not re-load %s after restart: %s", params.get("id"), exc)

    # ------------------------------------------------------------ IO
    def _read_stdout(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self.stderr_tail.append(f"[non-protocol stdout] {line[:500]}")
                continue
            if isinstance(msg, dict) and "id" in msg and msg["id"] is not None:
                with self._plock:
                    waiter = self._pending.pop(msg["id"], None)
                if waiter:
                    waiter[1].append(msg)
                    waiter[0].set()
            elif isinstance(msg, dict) and "method" in msg and self.on_notification:
                try:
                    self.on_notification(msg["method"], msg.get("params") or {})
                except Exception:
                    log.exception("notification handler failed for %s", msg.get("method"))
        # EOF: the process ended
        proc.wait()
        if proc is self._proc and not self._stopping:
            self._crashed = True
            self._crash_times.append(time.monotonic())
            log.error("extension host exited unexpectedly (code %s)", proc.returncode)
        self._fail_pending("HOST_CRASHED" if not self._stopping else "HOST_STOPPED",
                           f"the host exited (code {proc.returncode})")

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        assert proc.stderr is not None
        for raw in proc.stderr:
            self.stderr_tail.append(raw.decode("utf-8", "replace").rstrip())

    def _fail_pending(self, code: str, message: str) -> None:
        with self._plock:
            pend, self._pending = self._pending, {}
        for ev, box in pend.values():
            box.append({"error": {"code": code, "message": message}})
            ev.set()

    def _send(self, obj: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise HostError("HOST_NOT_RUNNING", "the extension host is not running")
        data = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._wlock:
                proc.stdin.write(data)
                proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise HostError("HOST_CRASHED", f"cannot write to the host: {exc}") from exc

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"method": method, "params": params or {}})

    def _request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        with self._plock:
            rid = self._next_id
            self._next_id += 1
            ev, box = threading.Event(), []
            self._pending[rid] = (ev, box)
        try:
            self._send({"id": rid, "method": method, "params": params})
        except HostError:
            self._pending.pop(rid, None)
            raise
        if not ev.wait(timeout):
            self._pending.pop(rid, None)
            raise HostError("TIMEOUT", f"{method} did not answer within {timeout}s")
        msg = box[0]
        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            raise HostError(str(err.get("code", "INTERNAL")), str(err.get("message", "")))
        return msg.get("result")

    def ensure_running(self) -> None:
        """Start the host, or restart it after a crash within the budget (with exponential backoff)."""
        with self._lock:
            if self.state == "running":
                return
            now = time.monotonic()
            while self._crash_times and now - self._crash_times[0] > self.budget_window:
                self._crash_times.popleft()
            if self._crashed:
                n = len(self._crash_times)
                if n > self.restart_budget:
                    raise HostError("RESTART_BUDGET_EXCEEDED",
                                    f"the host crashed {n} times in {self.budget_window:.0f}s; not restarting. "
                                    f"Last stderr: {' | '.join(list(self.stderr_tail)[-3:])}")
                time.sleep(min(self.backoff_base * (2 ** max(0, n - 1)), self.backoff_max))
                self.restarts += 1
                self.start()
                self._reload_loaded()
            else:
                self.start()

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        """Send a request, (re)starting the host when needed; returns the ``result``."""
        self.ensure_running()
        result = self._request(method, params or {}, timeout or self.request_timeout)
        return result

    # ------------------------------------------------------------ extension management
    def load_extension(self, ext_id: str, path: Path, manifest: dict[str, Any], granted: list[str]) -> dict[str, Any]:
        need = self._granted_union | set(granted)
        root = Path(path).resolve().parent.parent
        widened = need != self._granted_union or root not in self.extension_roots
        self._granted_union = need
        if root not in self.extension_roots:
            self.extension_roots.append(root)
        if widened and self.state == "running":
            self.stop()  # permission flags are fixed at spawn: restart with the wider set
            self.start()
            self._reload_loaded()
        params = {"id": ext_id, "path": str(path), "manifest": manifest, "granted": list(granted)}
        res = self.request("loadExtension", params)
        self._loaded[ext_id] = params
        return res

    def unload_extension(self, ext_id: str) -> None:
        if self.state == "running":
            self.request("unload", {"id": ext_id})
        self._loaded.pop(ext_id, None)
