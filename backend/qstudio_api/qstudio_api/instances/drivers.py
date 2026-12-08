"""Where instances run: a ``DeploymentDriver``.

* ``local-docker`` (built): each instance is one or more Docker containers,
  one image per deployed version (the platform image plus the workflow
  bundle), managed through the Docker Engine API. Per-replica CPU, memory
  and process limits, a read-only root filesystem, no Linux capabilities.
* ``railway`` (``railway.py``): each instance is a Railway service from the
  published runtime image, over Railway's GraphQL API (production).
* ``kubernetes``: the same contract, not implemented yet — it says so.

The control plane never talks to Docker directly; swapping the driver is
how this scales out without changing the user-facing API.
"""

from __future__ import annotations

import io
import json
import qstudio_config
import tarfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ..docker_client import docker_client

LABEL = "qstudio.instance"


class DriverError(RuntimeError):
    pass


@dataclass
class Spec:
    """Everything a driver needs to start an instance's replicas."""

    instance_id: str
    deployment_id: str
    version: int
    image: str
    replicas: int
    cpus: float
    memory_mb: int
    env: dict[str, str]


class DeploymentDriver(Protocol):
    name: str

    def available(self) -> tuple[bool, str | None]: ...

    def probe(self, url: str) -> tuple[bool, str | None]: ...

    def build(self, instance_id: str, version: int, bundle: dict[str, Any], log: Callable[[str], None]) -> str: ...

    def deploy(self, spec: Spec, log: Callable[[str], None]) -> None: ...

    def rollback(self, spec: Spec, log: Callable[[str], None]) -> None: ...

    def scale(self, spec: Spec, log: Callable[[str], None]) -> None: ...

    def sleep(self, instance_id: str) -> None: ...

    def wake(self, instance_id: str, token: str, timeout_s: float) -> None: ...

    def stop(self, instance_id: str) -> None: ...

    def destroy(self, instance_id: str) -> None: ...

    def remove_image(self, image: str) -> None: ...

    def endpoints(self, instance_id: str) -> list[str]: ...

    def running(self) -> int: ...

    def logs(self, instance_id: str, tail: int = 200, follow: bool = False) -> Iterator[str]: ...

    def metrics(self, instance_id: str) -> list[dict[str, Any]]: ...

    def capacity(self) -> dict[str, Any]: ...

    def tunnel(self, instance_id: str, origin: str, host_header: str, on: bool) -> str | None: ...


def wait_healthy(url: str, token: str, timeout_s: float, control: bool = False) -> None:
    """Until the replica answers its health check; with ``control``, also that it reaches the API."""
    end = time.time() + timeout_s
    last = "no answer"
    while time.time() < end:
        try:
            r = httpx.get(f"{url}/v1/health", params={"control": 1} if control else None, headers={"X-Qstudio-Instance-Token": token}, timeout=6)
            if r.status_code == 200 and r.json().get("ok"):
                body = r.json()
                if control and "control" not in body:
                    raise DriverError(
                        "The instance base image is older than this API (its health check cannot report whether it "
                        "reaches the API). Rebuild it: docker build -f deploy/api.Dockerfile -t qstudio-api:dev . "
                        "(or docker compose build api)."
                    )
                if control and not body.get("control_ok"):
                    raise DriverError(unreachable(str(body.get("control")), str(body.get("control_error"))))
                return
            last = f"HTTP {r.status_code}"
        except httpx.HTTPError as exc:
            last = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        time.sleep(0.5)
    raise DriverError(f"replica at {url} did not become healthy in {timeout_s:g} s ({last})")


def unreachable(url: str, error: str) -> str:
    return (
        f"The instance cannot reach the platform API at {url} ({error}), so it could not meter its runs. "
        "Start the API with `qstudio serve` (it also listens on the instances network), use docker compose, "
        "or set QSTUDIO_CONTROL_URL to an address containers can reach."
    )


def describe(exc: BaseException) -> str:
    """The exception's class and message (never just the class: the message is the reason)."""
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


DOCKERFILE = """\
FROM {base}
COPY bundle.json /instance/bundle.json
ENV QSTUDIO_INSTANCE_BUNDLE=/instance/bundle.json HOME=/tmp
EXPOSE 8000
CMD ["uvicorn", "qstudio_api.instances.runtime:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
"""


class LocalDockerDriver:
    name = "local-docker"

    def __init__(self, network: str, base_image: str | None = None, tunnel_image: str | None = None) -> None:
        self.network = network
        self.base_image = base_image or qstudio_config.environ.get("QSTUDIO_INSTANCE_BASE", "qstudio-api:dev")
        self.tunnel_image = tunnel_image or qstudio_config.environ.get("QSTUDIO_TUNNEL_IMAGE", "cloudflare/cloudflared:2026.9.3")
        self._client: Any = None
        self._sources: dict[str, str | None] = {}

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = docker_client()
        return self._client

    def available(self) -> tuple[bool, str | None]:
        try:
            self.client.ping()
        except Exception as exc:
            reason = describe(exc)
            if "Permission denied" in reason or isinstance(exc, PermissionError):
                return False, (
                    f"Docker is not reachable from the API ({reason}): this process may not use the Docker socket. "
                    "In compose, set DOCKER_GID in .env to the socket's group (getent group docker | cut -d: -f3); "
                    "on the host, add your user to the docker group."
                )
            return False, f"Docker is not reachable from the API ({reason}). Start Docker Engine, mount the socket (docker-compose.yml does), or set DOCKER_HOST / DOCKER_CONTEXT."
        try:
            self.client.images.get(self.base_image)
        except Exception as exc:
            if type(exc).__name__ != "ImageNotFound":
                return False, f"Could not inspect the instance base image {self.base_image} ({describe(exc)})."
            return False, f"The instance base image {self.base_image} is missing: docker build -f deploy/api.Dockerfile -t {self.base_image} ."
        return True, None

    def gateway(self) -> str | None:
        """The host's address on the instances network (where `qstudio serve` listens for containers)."""
        cfg = (self._network().attrs.get("IPAM") or {}).get("Config") or []
        for entry in cfg:
            if entry.get("Gateway"):
                return str(entry["Gateway"])
        return None

    def image_source(self) -> str | None:
        """The source fingerprint baked into the base image (``None`` if it predates fingerprints)."""
        image = self.client.images.get(self.base_image)
        if image.id not in self._sources:
            try:
                out = self.client.containers.run(self.base_image, ["cat", "/opt/venv/SOURCE_HASH"], remove=True, stdout=True, stderr=False, network_disabled=True)
                self._sources[image.id] = out.decode().strip() or None
            except Exception:
                self._sources[image.id] = None
        return self._sources[image.id]

    def probe(self, url: str) -> tuple[bool, str | None]:
        """Can a container on the instances network reach ``url``/health? Runs the base image for a second."""
        script = (
            "import sys, urllib.request\n"
            "try:\n"
            f"    urllib.request.urlopen({url.rstrip('/') + '/health'!r}, timeout=4).read()\n"
            "except Exception as e:\n"
            "    print(f'{type(e).__name__}: {e}', file=sys.stderr); sys.exit(1)\n"
        )
        try:
            out = self.client.containers.run(
                self.base_image,
                ["python", "-c", script],
                network=self._network().name,
                extra_hosts={"host.docker.internal": "host-gateway"},
                remove=True,
                stdout=True,
                stderr=True,
                labels={"qstudio.role": "probe"},
                mem_limit="128m",
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
            )
        except Exception as exc:
            detail = getattr(exc, "stderr", None) or b""
            text = detail.decode(errors="replace").strip() if isinstance(detail, bytes) else str(detail)
            return False, (text.splitlines()[-1] if text else describe(exc))
        del out
        return True, None

    def _network(self) -> Any:
        nets = self.client.networks.list(names=[self.network])
        exact = [n for n in nets if n.name == self.network]
        return exact[0] if exact else self.client.networks.create(self.network, driver="bridge", labels={"qstudio": "instances"})

    def _containers(self, instance_id: str, all_: bool = True) -> list[Any]:
        return self.client.containers.list(all=all_, filters={"label": f"{LABEL}={instance_id}"})

    # -- images --------------------------------------------------------------------------------
    def build(self, instance_id: str, version: int, bundle: dict[str, Any], log: Callable[[str], None]) -> str:
        tag = f"qstudio-instance-{instance_id}:v{version}"
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for name, data in (("Dockerfile", DOCKERFILE.format(base=self.base_image).encode()), ("bundle.json", json.dumps(bundle).encode())):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(data))
        buf.seek(0)
        log(f"building {tag} from {self.base_image}")
        for chunk in self.client.api.build(fileobj=buf, custom_context=True, tag=tag, rm=True, decode=True, pull=False, labels={LABEL: instance_id, "qstudio.version": str(version)}):
            if "error" in chunk:
                raise DriverError(chunk["error"].strip())
            text = (chunk.get("stream") or chunk.get("status") or "").rstrip()
            if text:
                log(text)
        return tag

    # -- replicas ------------------------------------------------------------------------------
    def _start_replica(self, spec: Spec, index: int) -> tuple[Any, str]:
        net = self._network()
        name = f"qsi-{spec.instance_id}-v{spec.version}-r{index}-{int(time.time() * 1000) % 100000}"
        container = self.client.containers.run(
            spec.image,
            name=name,
            detach=True,
            labels={LABEL: spec.instance_id, "qstudio.deployment": spec.deployment_id, "qstudio.replica": str(index)},
            environment=spec.env,
            network=net.name,
            nano_cpus=int(spec.cpus * 1e9),
            mem_limit=f"{spec.memory_mb}m",
            memswap_limit=f"{spec.memory_mb}m",
            pids_limit=512,
            read_only=True,
            tmpfs={"/tmp": "size=128m"},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            extra_hosts={"host.docker.internal": "host-gateway"},
            restart_policy={"Name": "on-failure", "MaximumRetryCount": 3},
        )
        return container, self._address(container)

    def _address(self, container: Any) -> str:
        container.reload()
        ip = container.attrs["NetworkSettings"]["Networks"][self.network]["IPAddress"]
        return f"http://{ip}:8000"

    def deploy(self, spec: Spec, log: Callable[[str], None]) -> None:
        """Start the new replicas, wait until healthy, then retire the old ones (no gap)."""
        old = [c for c in self._containers(spec.instance_id) if c.labels.get("qstudio.deployment") != spec.deployment_id]
        new: list[Any] = []
        try:
            for i in range(spec.replicas):
                container, url = self._start_replica(spec, i)
                new.append(container)
                log(f"replica {i}: container {container.name} at {url}")
                wait_healthy(url, spec.env["QSTUDIO_INSTANCE_TOKEN"], 90, control=True)
                log(f"replica {i}: healthy")
        except Exception as exc:
            self._discard(new, log)
            raise DriverError(str(exc)) from exc
        for c in old:
            c.remove(force=True)
        if old:
            log(f"retired {len(old)} replica(s) of the previous deployment")

    @staticmethod
    def _discard(containers: list[Any], log: Callable[[str], None]) -> None:
        """Keep the failed replicas' last log lines in the build log, then remove them."""
        for c in containers:
            try:
                log(f"replica {c.name}: last log lines:\n" + c.logs(tail=30).decode(errors="replace"))
            except Exception as exc:
                log(f"replica {c.name}: its logs could not be read ({describe(exc)})")
            try:
                c.remove(force=True)
            except Exception as exc:
                log(f"replica {c.name}: could not be removed ({describe(exc)}); remove it with docker rm -f {c.name}")

    def rollback(self, spec: Spec, log: Callable[[str], None]) -> None:
        self.deploy(spec, log)

    def scale(self, spec: Spec, log: Callable[[str], None]) -> None:
        # Highest replica index first out (Compute drains exactly those before scaling down).
        current = sorted((c for c in self._containers(spec.instance_id) if c.labels.get("qstudio.deployment") == spec.deployment_id), key=lambda c: int(c.labels.get("qstudio.replica", "0") or 0))
        for c in current[spec.replicas :]:
            c.remove(force=True)
            log(f"removed replica {c.name}")
        for i in range(len(current), spec.replicas):
            container, url = self._start_replica(spec, i)
            try:
                wait_healthy(url, spec.env["QSTUDIO_INSTANCE_TOKEN"], 90, control=True)
            except Exception as exc:
                self._discard([container], log)
                raise DriverError(str(exc)) from exc
            log(f"added replica {container.name}")

    def sleep(self, instance_id: str) -> None:
        for c in self._containers(instance_id, all_=False):
            c.stop(timeout=10)

    def wake(self, instance_id: str, token: str, timeout_s: float) -> None:
        """Start the stopped replicas and wait for their health checks."""
        for c in self._containers(instance_id):
            if c.status != "running" and c.labels.get("qstudio.role") != "tunnel":
                c.start()
        for url in self.endpoints(instance_id):
            wait_healthy(url, token, timeout_s)

    def stop(self, instance_id: str) -> None:
        self.sleep(instance_id)

    def destroy(self, instance_id: str) -> None:
        """Remove the instance's containers (images are removed by the control plane)."""
        for c in self._containers(instance_id):
            c.remove(force=True)

    def remove_image(self, image: str) -> None:
        try:
            self.client.images.remove(image)
        except Exception as exc:
            if "No such image" not in str(exc):
                raise DriverError(f"could not remove {image}: {exc}") from exc

    def endpoints(self, instance_id: str) -> list[str]:
        out = []
        for c in self._containers(instance_id, all_=False):
            if c.labels.get("qstudio.role") == "tunnel":
                continue
            try:
                out.append(self._address(c))
            except KeyError:
                continue
        return out

    def running(self) -> int:
        return len([c for c in self.client.containers.list(filters={"label": LABEL}) if c.labels.get("qstudio.role") != "tunnel"])

    def replica_urls(self, instance_id: str) -> list[dict[str, Any]]:
        """Running replicas with their index, URL and container name (Compute drains and networks them)."""
        out = []
        for c in self._containers(instance_id, all_=False):
            if c.labels.get("qstudio.role") == "tunnel":
                continue
            try:
                out.append({"index": int(c.labels.get("qstudio.replica", "0") or 0), "url": self._address(c), "container": c.name})
            except KeyError:
                continue
        return sorted(out, key=lambda u: u["index"])

    # -- observability ---------------------------------------------------------------------------
    def logs(self, instance_id: str, tail: int = 200, follow: bool = False) -> Iterator[str]:
        containers = [c for c in self._containers(instance_id) if c.labels.get("qstudio.role") != "tunnel"]
        if not follow:
            lines: list[tuple[str, str]] = []
            for c in containers:
                for line in c.logs(tail=tail, timestamps=True).decode(errors="replace").splitlines():
                    stamp, _, text = line.partition(" ")
                    lines.append((stamp, f"[r{c.labels.get('qstudio.replica', '?')}] {text}"))
            for _, text in sorted(lines)[-tail:]:
                yield text
            return
        if not containers:
            return
        c = containers[0]
        for chunk in c.logs(stream=True, follow=True, tail=tail):
            yield f"[r{c.labels.get('qstudio.replica', '?')}] " + chunk.decode(errors="replace").rstrip("\n")

    def metrics(self, instance_id: str) -> list[dict[str, Any]]:
        """Live CPU and memory per running replica, from the Docker stats API."""
        out = []
        for c in self._containers(instance_id, all_=False):
            if c.labels.get("qstudio.role") == "tunnel":
                continue
            s = c.stats(stream=False)
            cpu = s["cpu_stats"]["cpu_usage"]["total_usage"] - s["precpu_stats"]["cpu_usage"]["total_usage"]
            system = s["cpu_stats"].get("system_cpu_usage", 0) - s["precpu_stats"].get("system_cpu_usage", 0)
            cpus = s["cpu_stats"].get("online_cpus") or 1
            mem = s.get("memory_stats", {})
            out.append(
                {
                    "replica": c.labels.get("qstudio.replica"),
                    "container": c.name,
                    "cpu_percent": round(100.0 * cpu / system * cpus, 2) if system > 0 else 0.0,
                    "memory_bytes": int(mem.get("usage", 0)) - int(mem.get("stats", {}).get("inactive_file", 0)),
                    "memory_limit": int(mem.get("limit", 0)),
                    "pids": int(s.get("pids_stats", {}).get("current", 0)),
                }
            )
        return out

    def capacity(self) -> dict[str, Any]:
        info = self.client.info()
        return {"cpus": info.get("NCPU"), "memory_bytes": info.get("MemTotal"), "containers_running": info.get("ContainersRunning"), "instances_running": self.running()}

    # -- public tunnel (opt-in only) -------------------------------------------------------------
    def tunnel(self, instance_id: str, origin: str, host_header: str, on: bool) -> str | None:
        name = f"qsi-{instance_id}-tunnel"
        for c in self.client.containers.list(all=True, filters={"name": name}):
            c.remove(force=True)
        if not on:
            return None
        c = self.client.containers.run(
            self.tunnel_image,
            command=["tunnel", "--no-autoupdate", "--url", origin, "--http-host-header", host_header],
            name=name,
            detach=True,
            network=self._network().name,
            labels={LABEL: instance_id, "qstudio.role": "tunnel"},
            extra_hosts={"host.docker.internal": "host-gateway"},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
        )
        end = time.time() + 45
        while time.time() < end:
            for line in c.logs().decode(errors="replace").splitlines():
                for word in line.split():
                    if word.startswith("https://") and word.rstrip("|").endswith(".trycloudflare.com"):
                        return word.rstrip("|")
            time.sleep(1)
        c.remove(force=True)
        raise DriverError("the tunnel did not report a public URL within 45 s")


class KubernetesDriver:
    """The same contract for a cluster. Not implemented: every call says so."""

    name = "kubernetes"
    REASON = "The kubernetes driver is an interface only in this phase; use local-docker."

    def available(self) -> tuple[bool, str | None]:
        return False, self.REASON

    def __getattr__(self, item: str) -> Any:
        def unavailable(*_a: Any, **_k: Any) -> Any:
            raise DriverError(self.REASON)

        return unavailable


class NoDriver:
    name = "none"

    def available(self) -> tuple[bool, str | None]:
        return False, "Deployment is turned off (instances.yaml driver: none)."

    def __getattr__(self, item: str) -> Any:
        def unavailable(*_a: Any, **_k: Any) -> Any:
            raise DriverError("Deployment is turned off.")

        return unavailable


DRIVERS = ("local-docker", "railway", "kubernetes", "none")


class DriverSelectionError(RuntimeError):
    """The configured driver may not run here (production refuses development-only drivers)."""


def driver_name(cfg: dict[str, Any], env: Any = None) -> str:
    """The instances driver: ``QSTUDIO_INSTANCES_DRIVER``, else the config's ``driver:``.

    With ``QSTUDIO_ENV=production`` (Phase 2.5, instances Closed until verified on staging):

    * ``local-docker`` is always refused (it needs the Docker socket, a development-only setup);
    * while instances are closed (``QSTUDIO_INSTANCES`` is not on, the default) the driver is ``none``, whatever is
      configured, so nothing of them runs and no Railway credentials are needed;
    * with ``QSTUDIO_INSTANCES=on`` only ``railway`` is accepted (config/instances.production.yaml).
    """
    from ..closed import instances_enabled

    e = qstudio_config.environ if env is None else env
    name = str(e.get("QSTUDIO_INSTANCES_DRIVER") or cfg.get("driver") or "").strip()
    if name == "kubernetes":
        # The Kubernetes drivers were removed with the deployment platform.
        raise DriverSelectionError("the kubernetes instances driver is not part of this edition: use local-docker or none")
    if (e.get("QSTUDIO_ENV") or "").strip().lower() != "production":
        return name or "local-docker"
    if name == "local-docker":
        raise DriverSelectionError(
            "QSTUDIO_ENV=production refuses the local-docker instances driver: it is development-only (it needs the Docker socket, "
            "which production hosts such as Railway do not give). Remove QSTUDIO_INSTANCES_DRIVER=local-docker; production uses "
            "driver: railway (config/instances.production.yaml), and only once QSTUDIO_INSTANCES=on."
        )
    if not instances_enabled(e):
        return "none"
    if not name:
        raise DriverSelectionError(
            "QSTUDIO_INSTANCES=on but no instances driver is configured. Set QSTUDIO_INSTANCES_CONFIG=config/instances.production.yaml "
            "(driver: railway) or QSTUDIO_INSTANCES_DRIVER=railway."
        )
    if name not in DRIVERS:
        raise DriverSelectionError(f"QSTUDIO_ENV=production but the instances driver {name!r} is unknown (one of {', '.join(DRIVERS)}).")
    if name != "railway":
        raise DriverSelectionError(
            f"QSTUDIO_INSTANCES=on in production accepts only the railway driver, not {name!r}. Set QSTUDIO_INSTANCES_DRIVER=railway "
            "(after verify-deploy passed on staging), or leave QSTUDIO_INSTANCES off."
        )
    return name


def make_driver(name: str, network: str) -> DeploymentDriver:
    if name == "local-docker":
        return LocalDockerDriver(network)
    if name == "kubernetes":
        return KubernetesDriver()  # type: ignore[return-value]
    return NoDriver()  # type: ignore[return-value]
