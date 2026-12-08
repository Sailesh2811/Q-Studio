"""Deployment health: every reason a deploy failed on a real laptop, checked before it happens.

``qstudio doctor`` (CLI), ``GET /v1/deploy/health`` (API) and the
Deployment health page show the same checks. Each one says pass, warn or
fail, what it found, and the fix. The failures behind each check are written
up in docs/deploy/DEPLOY_DIAGNOSIS.md.

Checks never change anything; ``qstudio doctor`` only reads.
"""

from __future__ import annotations

import ipaddress
import json
import os
import qstudio_config
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

PASS, WARN, FAIL, SKIP = "pass", "warn", "fail", "skip"


@dataclass
class Check:
    id: str
    title: str
    status: str
    detail: str
    fix: str | None = None
    ms: float = 0.0


class Context:
    """What the checks share: the Docker client (once), the driver, and where they run."""

    def __init__(self, instances: Any = None, api_port: int | None = None) -> None:
        self.instances = instances
        self.api_port = api_port
        self._docker: Any = None
        self._docker_error: str | None = None
        self.in_container = Path("/.dockerenv").exists()

    def docker(self) -> Any:
        if self._docker is None and self._docker_error is None:
            try:
                from .docker_client import docker_client

                self._docker = docker_client()
            except Exception as exc:
                self._docker_error = f"{type(exc).__name__}: {exc}"
        return self._docker

    def driver(self) -> Any:
        if self.instances is not None:
            return self.instances.driver
        from .instances.control import config
        from .instances.drivers import driver_name, make_driver

        cfg = config()
        return make_driver(driver_name(cfg), cfg.get("network", "qstudio-instances"))


# -- Docker ---------------------------------------------------------------------------------------


def check_docker(ctx: Context) -> Check:
    client = ctx.docker()
    if client is None:
        err = ctx._docker_error or "no answer"
        if "Permission denied" in err:
            return Check("docker", "Docker Engine", FAIL, f"The Docker socket refused this process: {err}", "Add your user to the docker group (then log in again), or in compose set DOCKER_GID in .env to `getent group docker | cut -d: -f3`.")
        return Check("docker", "Docker Engine", FAIL, f"No Docker daemon answered: {err}", "Start Docker Engine: `sudo systemctl start docker`.")
    v = client.version()
    return Check("docker", "Docker Engine", PASS, f"Docker {v.get('Version')} ({v.get('Os')}/{v.get('Arch')}) at {client.api.base_url}")


def docker_config() -> tuple[Path, dict[str, Any]]:
    path = Path(qstudio_config.environ.get("DOCKER_CONFIG") or Path.home() / ".docker") / "config.json"
    try:
        return path, json.loads(path.read_text())
    except (OSError, ValueError):
        return path, {}


def check_docker_context(ctx: Context) -> Check:
    if ctx.in_container:
        return Check("docker_context", "Docker CLI context", SKIP, "Runs in a container: the CLI context is the host's concern.")
    path, cfg = docker_config()
    current = qstudio_config.environ.get("DOCKER_CONTEXT") or cfg.get("currentContext")
    if qstudio_config.environ.get("DOCKER_HOST") or not current or current == "default":
        return Check("docker_context", "Docker CLI context", PASS, f"docker commands use {qstudio_config.environ.get('DOCKER_HOST') or 'the default context'}")
    meta_dir = path.parent / "contexts" / "meta"
    endpoint = None
    for meta in meta_dir.glob("*/meta.json") if meta_dir.is_dir() else []:
        try:
            doc = json.loads(meta.read_text())
        except ValueError:
            continue
        if doc.get("Name") == current:
            endpoint = ((doc.get("Endpoints") or {}).get("docker") or {}).get("Host")
    if endpoint and endpoint.startswith("unix://") and not _socket_answers(endpoint.removeprefix("unix://")):
        return Check(
            "docker_context",
            "Docker CLI context",
            WARN,
            f"The current context {current!r} points at {endpoint}, where no daemon answers, so every `docker` and `docker compose` command fails (the API itself falls back to /var/run/docker.sock).",
            "`docker context use default` (or start the daemon that context names).",
        )
    return Check("docker_context", "Docker CLI context", PASS, f"context {current!r} ({endpoint or 'unknown endpoint'})")


def _socket_answers(path: str) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        s.connect(path)
        return True
    except OSError:
        return False
    finally:
        s.close()


def check_credentials_helper(ctx: Context) -> Check:
    if ctx.in_container:
        return Check("docker_credentials", "Docker credential helper", SKIP, "Runs in a container.")
    path, cfg = docker_config()
    helper = cfg.get("credsStore")
    if not helper:
        return Check("docker_credentials", "Docker credential helper", PASS, "no credsStore configured")
    binary = f"docker-credential-{helper}"
    if shutil.which(binary):
        return Check("docker_credentials", "Docker credential helper", PASS, f"{binary} is installed")
    return Check(
        "docker_credentials",
        "Docker credential helper",
        WARN,
        f"{path} sets credsStore {helper!r} but {binary} is not installed, so `docker compose build` fails with \"error getting credentials\".",
        f"Remove the \"credsStore\": \"{helper}\" line from {path} (a Docker Desktop leftover), or install {binary}.",
    )


def check_base_image(ctx: Context) -> Check:
    try:
        driver = ctx.driver()
    except Exception as exc:
        return Check("base_image", "Instance base image", FAIL, f"{type(exc).__name__}: {exc}")
    ok, reason = driver.available()
    if not ok:
        return Check("base_image", "Instance base image", FAIL, reason or "unavailable", "See the fix in the message; `docker compose build api` builds it too.")
    image = getattr(driver, "base_image", "?")
    stale = ctx.instances.base_image_stale() if ctx.instances is not None else None
    if stale:
        return Check("base_image", "Instance base image", WARN, stale, "docker build -f deploy/api.Dockerfile -t qstudio-api:dev .")
    return Check("base_image", "Instance base image", PASS, f"{image} is present" + ("" if ctx.instances is None else " and matches this API's sources (or the API runs from the image)"))


def check_network(ctx: Context) -> Check:
    client = ctx.docker()
    if client is None:
        return Check("network", "Instances network", SKIP, "Docker is not reachable.")
    from .instances.control import config

    name = config().get("network", "qstudio-instances")
    nets = [n for n in client.networks.list(names=[name]) if n.name == name]
    if not nets:
        return Check("network", "Instances network", PASS, f"{name} does not exist yet; the first deploy (or `qstudio serve`) creates it")
    subnets = [c.get("Subnet") for c in (nets[0].attrs.get("IPAM") or {}).get("Config") or [] if c.get("Subnet")]
    overlaps = [(s, addr) for s in subnets for addr in host_addresses() if _overlaps(s, addr)]
    if overlaps:
        s, addr = overlaps[0]
        return Check(
            "network",
            "Instances network",
            WARN,
            f"{name} uses {s}, which overlaps this machine's {addr}: hosts on that LAN range are unreachable from instances, and replies to them may be misrouted.",
            f"With no instances running: `docker network rm {name}`; the next deploy recreates it on a free range (Docker skips ranges in use at that moment).",
        )
    return Check("network", "Instances network", PASS, f"{name} on {', '.join(subnets) or 'unknown subnet'}")


#: Docker's built-in ``default-address-pools``: 172.17-31.x.x as /16 networks, then 192.168.x.x as /20 networks.
DEFAULT_POOLS: list[tuple[str, int]] = [*((f"172.{n}.0.0/16", 16) for n in range(17, 32)), ("192.168.0.0/16", 20)]
DAEMON_JSON = Path("/etc/docker/daemon.json")


def address_pools(path: Path = DAEMON_JSON) -> list[tuple[str, int]]:
    """The daemon's ``default-address-pools`` (base, size) from daemon.json, else Docker's defaults."""
    try:
        pools = json.loads(path.read_text()).get("default-address-pools") or []
        out = [(str(p["base"]), int(p["size"])) for p in pools]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return list(DEFAULT_POOLS)
    return out or list(DEFAULT_POOLS)


def pool_capacity(pools: list[tuple[str, int]]) -> int:
    """How many networks the pools hold: 2^(size − prefix) per pool."""
    return sum(2 ** max(0, size - ipaddress.ip_network(base, strict=False).prefixlen) for base, size in pools)


def check_address_pools(ctx: Context) -> Check:
    """Every bridge network takes a subnet from the pools; when none is left, every network create fails."""
    title = "Docker address pools"
    client = ctx.docker()
    if client is None:
        return Check("address_pools", title, SKIP, "Docker is not reachable.")
    pools = address_pools()
    bases = [ipaddress.ip_network(b, strict=False) for b, _ in pools]
    capacity = pool_capacity(pools)
    used = project = function = 0
    for net in client.networks.list(greedy=False):
        subnets = [c.get("Subnet") for c in (net.attrs.get("IPAM") or {}).get("Config") or [] if c.get("Subnet")]
        nets4 = [ipaddress.ip_network(s, strict=False) for s in subnets if ":" not in s]
        if not any(n.subnet_of(b) for n in nets4 for b in bases if n.version == b.version):  # type: ignore[arg-type]
            continue
        used += 1
        project += net.name.startswith("qsn-")
        function += net.name.startswith("qsf-")
    source = "daemon.json" if pools != DEFAULT_POOLS else "Docker's defaults"
    detail = f"{used} of {capacity} address pools used ({source}); {project + function} by qstudio ({project} project, {function} function)"
    fix = (
        "`docker network prune` removes networks no container uses (the platform removes a project's network once nothing in it is left); "
        "or add ranges with default-address-pools in /etc/docker/daemon.json and restart Docker."
    )
    if used >= capacity:
        return Check("address_pools", title, FAIL, detail + ": the next network create fails (all predefined address pools have been fully subnetted)", fix)
    if used >= 0.75 * capacity:
        return Check("address_pools", title, WARN, detail, fix)
    return Check("address_pools", title, PASS, detail)


def host_addresses() -> list[str]:
    """This machine's IPv4 networks other than Docker's own bridges (``ip -j addr``; empty if unavailable)."""
    try:
        out = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, timeout=3, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    nets = []
    for iface in json.loads(out or "[]"):
        name = iface.get("ifname", "")
        if name == "lo" or name.startswith(("docker", "br-", "veth")):
            continue
        for a in iface.get("addr_info", []):
            nets.append(f"{a['local']}/{a['prefixlen']}")
    return nets


def _overlaps(subnet: str, iface: str) -> bool:
    try:
        return ipaddress.ip_network(subnet, strict=False).overlaps(ipaddress.ip_interface(iface).network)
    except ValueError:
        return False


def check_control_url(ctx: Context) -> Check:
    if ctx.instances is None:
        return Check("control_url", "Instances reach the API", SKIP, "The API is not running here; `qstudio doctor` asks the running API for this check.")
    from .instances import control

    url = control.control_url()
    probe = getattr(ctx.instances.driver, "probe", None)
    if probe is None:
        return Check("control_url", "Instances reach the API", SKIP, f"the {ctx.instances.driver.name} driver cannot probe")
    ok, error = probe(url)
    if ok:
        return Check("control_url", "Instances reach the API", PASS, f"a container on the instances network reached {url}")
    return Check(
        "control_url",
        "Instances reach the API",
        FAIL,
        f"A container on the instances network could not reach {url} ({error}). Deploys will fail.",
        "Start the API with `qstudio serve` (listens on 127.0.0.1 and the instances network), use docker compose, or set QSTUDIO_CONTROL_URL. If a firewall blocks the Docker bridge, allow it: `sudo ufw allow in on <bridge> to any port 8000`.",
    )


# -- the machine ------------------------------------------------------------------------------------


def check_ports(ctx: Context) -> Check:
    if ctx.instances is not None:
        return Check("ports", "Ports", PASS, f"this API listens on port {ctx.api_port or 'its own port'}")
    # What `qstudio serve` and docker compose publish on 127.0.0.1 (compose's variables move them).
    wanted = {
        8000: "API (`qstudio serve --port`)",
        int(qstudio_config.environ.get("QSTUDIO_PORT", "8080")): "compose web (QSTUDIO_PORT)",
        int(qstudio_config.environ.get("S3_PORT", "9000")): "compose object store (S3_PORT)",
        5432: "compose Postgres",
        6379: "compose Redis",
    }
    busy = [f"{p} ({what})" for p, what in wanted.items() if not _bindable(p)]
    if busy:
        return Check("ports", "Ports", WARN, f"in use: {', '.join(busy)}", "If that is not this platform, find it with `ss -ltnp | grep <port>` and stop it, or move ours (the variable in brackets, in .env).")
    return Check("ports", "Ports", PASS, f"free: {', '.join(str(p) for p in wanted)}")


def _bindable(port: int) -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def check_disk(ctx: Context) -> Check:
    client = ctx.docker()
    root = "/"
    if client is not None and not ctx.in_container:
        root = client.info().get("DockerRootDir") or "/"
        while not os.path.exists(root):
            root = os.path.dirname(root)
    try:
        free = shutil.disk_usage(root).free
    except OSError as exc:
        return Check("disk", "Disk space", WARN, f"cannot read {root}: {exc}")
    gb = free / 1e9
    if gb < 3:
        return Check("disk", "Disk space", FAIL, f"{gb:.1f} GB free on {root}; an instance image is about 2 GB", "`docker image prune` and remove old instances.")
    if gb < 10:
        return Check("disk", "Disk space", WARN, f"{gb:.1f} GB free on {root}", "`docker image prune` frees space taken by old builds.")
    return Check("disk", "Disk space", PASS, f"{gb:.0f} GB free on {root}")


def check_memory_cpu(ctx: Context) -> Check:
    from .instances.control import config

    small = config()["sizes"].get("small", {})
    need_mb = int(small.get("memory_mb", 768))
    avail_mb = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                avail_mb = int(line.split()[1]) // 1024
    except OSError:
        pass
    cpus = os.cpu_count() or 1
    client = ctx.docker()
    if client is not None:
        info = client.info()
        cpus = int(info.get("NCPU") or cpus)
    if avail_mb is None:
        return Check("resources", "Memory and CPU", SKIP, f"{cpus} CPUs; available memory unknown on this OS")
    detail = f"{avail_mb} MB available, {cpus} CPUs; a small instance needs {need_mb} MB and {small.get('cpus')} CPU"
    if avail_mb < need_mb:
        return Check("resources", "Memory and CPU", FAIL, detail, "Stop other instances or programs; a deploy would be refused or killed.")
    if avail_mb < 3 * need_mb:
        return Check("resources", "Memory and CPU", WARN, detail, "Room for few replicas; sleep idle instances.")
    return Check("resources", "Memory and CPU", PASS, detail)


def check_capacity(ctx: Context) -> Check:
    if ctx.instances is None:
        return Check("capacity", "Replica cap", SKIP, "Needs the running API.")
    cap = ctx.instances.capacity()
    if not cap.get("available"):
        return Check("capacity", "Replica cap", SKIP, cap.get("reason") or "driver unavailable")
    running, limit = int(cap.get("instances_running") or 0), int(cap["limit"])
    if running >= limit:
        return Check("capacity", "Replica cap", FAIL, f"{running} of {limit} replicas running: new deploys are refused", "Sleep or scale down an instance, or raise max_running_instances in config/instances.yaml.")
    return Check("capacity", "Replica cap", PASS, f"{running} of {limit} replicas running")


def check_localhost_names(ctx: Context) -> Check:
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo("doctor-check.localhost", 80)}
    except OSError as exc:
        return Check("localhost_names", "*.localhost names", WARN, f"doctor-check.localhost does not resolve here ({exc})", "Use the path URLs (http://localhost:8080/i/<id>/), which always work; or add `*.localhost` to your resolver.")
    loop = all(ipaddress.ip_address(a.split("%")[0]).is_loopback for a in addrs)
    if not loop:
        return Check("localhost_names", "*.localhost names", WARN, f"doctor-check.localhost resolves to {', '.join(sorted(addrs))}, not this machine", "Use the path URLs (/i/<id>/).")
    return Check("localhost_names", "*.localhost names", PASS, f"resolve to this machine ({', '.join(sorted(addrs))}); path URLs /i/<id>/ work too")


def check_registry(ctx: Context) -> tuple[Check, float | None]:
    """Docker Hub answers (builds pull base images), and its clock (for the skew check)."""
    import httpx

    try:
        r = httpx.get("https://registry-1.docker.io/v2/", timeout=4)
    except httpx.HTTPError as exc:
        return Check("registry", "Image registry", WARN, f"registry-1.docker.io did not answer ({type(exc).__name__}: {exc})", "Building images needs it (deploys of built images do not). Check the network or a proxy (HTTPS_PROXY)."), None
    remote = None
    if r.headers.get("date"):
        remote = parsedate_to_datetime(r.headers["date"]).timestamp()
    return Check("registry", "Image registry", PASS, f"registry-1.docker.io answered (HTTP {r.status_code})"), remote


def check_clock(ctx: Context, remote: float | None) -> Check:
    now = time.time()
    refs = []
    if remote is not None:
        refs.append(("registry-1.docker.io", remote))
    client = ctx.docker()
    if client is not None:
        daemon = docker_time(client.info().get("SystemTime"))
        if daemon is not None:
            refs.append(("the Docker daemon", daemon))
    if not refs:
        return Check("clock", "Clock", SKIP, "no reference clock answered")
    worst = max(refs, key=lambda r: abs(now - r[1]))
    skew = now - worst[1]
    detail = f"{abs(skew):.1f} s {'ahead of' if skew > 0 else 'behind'} {worst[0]}"
    if abs(skew) > 60:
        return Check("clock", "Clock", FAIL, detail, "Sign-in tokens, webhook signatures and TLS fail with a skewed clock: `sudo timedatectl set-ntp true`.")
    if abs(skew) > 5:
        return Check("clock", "Clock", WARN, detail, "`sudo timedatectl set-ntp true`.")
    return Check("clock", "Clock", PASS, detail)


def docker_time(text: str | None) -> float | None:
    """Docker's SystemTime (RFC 3339 with nanoseconds) as a Unix time."""
    if not text:
        return None
    from datetime import datetime

    m = re.match(r"^(.{19})(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$", text)
    if m is None:
        return None
    try:
        base = datetime.fromisoformat(m.group(1) + (m.group(3).replace("Z", "+00:00")))
    except ValueError:
        return None
    return base.timestamp() + float("0." + (m.group(2) or "0"))


CHECKS: list[Callable[[Context], Check]] = [
    check_docker,
    check_docker_context,
    check_credentials_helper,
    check_base_image,
    check_network,
    check_address_pools,
    check_control_url,
    check_capacity,
    check_ports,
    check_disk,
    check_memory_cpu,
    check_localhost_names,
]


def check_railway(ctx: Context, network: bool = True) -> Check:
    """Only with the railway driver: its settings, the token kind, and Studio's Railway project and environment (reads only)."""
    status, detail, fix = ctx.driver().doctor(network=network)
    return Check("railway", "Railway driver", status, detail, fix)


def run(instances: Any = None, api_port: int | None = None, *, network: bool = True) -> dict[str, Any]:
    """All checks; ``network=False`` skips the ones that go to the internet."""
    ctx = Context(instances, api_port)
    out: list[Check] = []
    for fn in CHECKS:
        t0 = time.perf_counter()
        try:
            c = fn(ctx)
        except Exception as exc:
            c = Check(fn.__name__.removeprefix("check_"), fn.__name__.removeprefix("check_").replace("_", " "), FAIL, f"the check itself failed: {type(exc).__name__}: {exc}")
        c.ms = round((time.perf_counter() - t0) * 1000, 1)
        out.append(c)
    try:
        railway = getattr(ctx.driver(), "name", None) == "railway"
    except Exception:
        railway = False
    if railway:
        t0 = time.perf_counter()
        try:
            rc = check_railway(ctx, network)
        except Exception as exc:
            rc = Check("railway", "Railway driver", FAIL, f"the check itself failed: {type(exc).__name__}: {exc}")
        rc.ms = round((time.perf_counter() - t0) * 1000, 1)
        out.append(rc)
    remote = None
    if network:
        t0 = time.perf_counter()
        reg, remote = check_registry(ctx)
        reg.ms = round((time.perf_counter() - t0) * 1000, 1)
        out.append(reg)
    out.append(check_clock(ctx, remote))
    worst = FAIL if any(c.status == FAIL for c in out) else WARN if any(c.status == WARN for c in out) else PASS
    return {"status": worst, "checked_at": time.time(), "where": "api" if instances is not None else "local", "checks": [asdict(c) for c in out]}
