"""One way to reach Docker from the API, shared by instances and the code sandbox."""

from __future__ import annotations

import os
import threading
from typing import Any

_lock = threading.Lock()
_client: Any = None


def docker_client() -> Any:
    """A connected Docker SDK client (cached); raises if no daemon answers."""
    global _client
    with _lock:
        if _client is not None:
            return _client
        import docker

        try:
            client = docker.from_env(timeout=120)
            client.ping()
        except Exception:
            # The current Docker context may point at a daemon that is not running
            # (e.g. Docker Desktop stopped while Docker Engine runs): try the standard socket.
            if not os.path.exists("/var/run/docker.sock"):
                raise
            client = docker.DockerClient(base_url="unix:///var/run/docker.sock", timeout=120)
            client.ping()
        # Images used here are local (instances build FROM a local image, the sandbox
        # runs one) and never need registry credentials; don't let a credential helper
        # named in ~/.docker/config.json (e.g. Docker Desktop's, when it is not
        # installed) break a build.
        client.api._set_auth_headers = lambda headers: None
        _client = client
        return client
