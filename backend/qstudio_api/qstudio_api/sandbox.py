"""Run user Qiskit code in an isolated container, to import what the parser can't.

The static importer (``importers.py``) reads a fixed subset of Qiskit without
running it. Code outside that subset — helper functions, library circuits,
arbitrary Python — can be imported only by running it, and it runs only here:
a throwaway container of ``QSTUDIO_SANDBOX_IMAGE`` (``deploy/sandbox``) with

* no network (``--network none``), no Linux capabilities, no privilege gain,
* a read-only root filesystem and a 16 MB ``/tmp``, as user ``nobody``,
* 1 CPU, ``QSTUDIO_SANDBOX_MEMORY`` (512m), 128 processes, and a wall-clock
  limit of ``QSTUDIO_SANDBOX_TIMEOUT`` seconds (20), after which it is killed.

The container prints the circuit as OpenQASM 3; the API parses that text into
circuit-block ops like any QASM import. Docker is reached through the SDK (the
same client as instances, so a mounted socket is enough; no CLI needed). The
sandbox is off unless Docker is reachable and the image exists, and
``QSTUDIO_SANDBOX=off`` turns it off.
"""

from __future__ import annotations

import json
import qstudio_config
import socket
import uuid
from typing import Any

from .docker_client import docker_client

MAX_SOURCE = 200_000
MAX_OUTPUT = 4_000_000


class SandboxError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def image() -> str:
    return qstudio_config.environ.get("QSTUDIO_SANDBOX_IMAGE", "qstudio-sandbox:latest")


def status() -> dict[str, Any]:
    """Whether code import in a sandbox is available here, and why not if it isn't."""
    from .closed import production

    if production():
        return {"available": False, "reason": "The code-import sandbox is not in this release."}
    if qstudio_config.environ.get("QSTUDIO_SANDBOX", "auto").lower() in ("off", "0", "false"):
        return {"available": False, "reason": "Turned off (QSTUDIO_SANDBOX=off)."}
    try:
        client = docker_client()
    except Exception as exc:
        return {"available": False, "reason": f"Docker is not reachable from the API ({type(exc).__name__}). Mount the Docker socket (docker-compose.yml does), or set DOCKER_HOST."}
    try:
        client.images.get(image())
    except Exception:
        return {"available": False, "reason": f"Image {image()} is not built (docker build -t {image()} deploy/sandbox)."}
    return {"available": True, "image": image()}


def run_qiskit(source: str, circuit_var: str = "qc") -> dict[str, Any]:
    """Execute the source in a sandbox; the circuit it builds, as OpenQASM 3."""
    if len(source) > MAX_SOURCE:
        raise SandboxError(f"Source is longer than {MAX_SOURCE} characters.")
    st = status()
    if not st["available"]:
        raise SandboxError(f"The code sandbox is not available: {st['reason']}", 503)
    timeout = float(qstudio_config.environ.get("QSTUDIO_SANDBOX_TIMEOUT", "20"))
    memory = qstudio_config.environ.get("QSTUDIO_SANDBOX_MEMORY", "512m")
    api = docker_client().api
    host = api.create_host_config(
        network_mode="none",
        nano_cpus=1_000_000_000,
        mem_limit=memory,
        memswap_limit=memory,
        pids_limit=128,
        read_only=True,
        tmpfs={"/tmp": "size=16m"},
        cap_drop=["ALL"],
        security_opt=["no-new-privileges"],
    )
    container = api.create_container(
        image(),
        name=f"qstudio-sbx-{uuid.uuid4().hex[:12]}",
        stdin_open=True,
        user="65534:65534",
        environment={"QSTUDIO_CIRCUIT_VAR": circuit_var},
        host_config=host,
        labels={"qstudio.sandbox": "1"},
    )
    try:
        stdin = api.attach_socket(container, params={"stdin": 1, "stream": 1})
        api.start(container)
        raw = getattr(stdin, "_sock", stdin)
        raw.sendall(source.encode())
        raw.shutdown(socket.SHUT_WR)
        stdin.close()
        try:
            code = int(api.wait(container, timeout=timeout)["StatusCode"])
        except Exception as exc:  # the wait timed out: stop it
            api.kill(container)
            raise SandboxError(f"The code ran longer than {timeout:g} s and was stopped.") from exc
        out = api.logs(container, stdout=True, stderr=False).decode(errors="replace")
        err = api.logs(container, stdout=False, stderr=True).decode(errors="replace")
        oom = bool(api.inspect_container(container)["State"].get("OOMKilled"))
    finally:
        api.remove_container(container, force=True)
    if code == 137 or oom:
        raise SandboxError("The code used more memory than the sandbox allows and was stopped.")
    line = out[-MAX_OUTPUT:].strip().splitlines()[-1:] if out.strip() else []
    if not line:
        raise SandboxError(f"The sandbox produced no result (exit {code}): {err.strip()[-500:]}")
    try:
        result = json.loads(line[0])
    except json.JSONDecodeError as exc:
        raise SandboxError("The sandbox output was not understood.") from exc
    if not result.get("ok"):
        raise SandboxError(f"The code failed in the sandbox: {result.get('error')}")
    return result
