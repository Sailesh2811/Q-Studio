"""A suggested fix for each deploy failure seen in practice (docs/deploy/DEPLOY_DIAGNOSIS.md).

The error itself is always shown as it happened; the hint is the next step.
Matching is on the error text the driver and control plane produce, so a new
failure mode gets a hint by adding a row here (and a case to
tests/unit/test_deploy_m0.py).
"""

from __future__ import annotations

import re

HINTS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"cannot reach the platform API", re.I),
        "Instance containers call the API back to meter their runs. Start the API with `qstudio serve` "
        "(it also listens on the instances network), run the platform with docker compose, or set "
        "QSTUDIO_CONTROL_URL to an address containers can reach. `qstudio doctor` checks this.",
    ),
    (
        re.compile(r"base image .*(older|missing|stale)|older than this API", re.I),
        "Rebuild the instance base image from this checkout: "
        "`docker build -f deploy/api.Dockerfile -t qstudio-api:dev .` (or `docker compose build api`).",
    ),
    (
        re.compile(r"docker-credential-\w+|error getting credentials", re.I),
        "~/.docker/config.json names a credential helper that is not installed (often Docker Desktop's). "
        "Remove its \"credsStore\" line, or install the helper, then build again.",
    ),
    (
        re.compile(r"permission denied.*docker\.sock|docker\.sock.*permission denied|DOCKER_GID", re.I),
        "The API cannot use the Docker socket. In compose, set DOCKER_GID in .env to "
        "`getent group docker | cut -d: -f3`; on the host, add your user to the docker group.",
    ),
    (
        re.compile(r"Docker is not reachable|Cannot connect to the Docker daemon|daemon .* not running", re.I),
        "Start Docker Engine (`sudo systemctl start docker`). If `docker context ls` marks a context whose daemon "
        "is stopped (e.g. desktop-linux), switch with `docker context use default`.",
    ),
    (
        re.compile(r"replica\(s\) already running|at most \d+ \(instances\.yaml", re.I),
        "This machine's replica cap is reached. Put an idle instance to sleep, scale one down, or raise "
        "max_running_instances in config/instances.yaml if the machine has room (`qstudio doctor` shows it).",
    ),
    (
        re.compile(r"did not become healthy", re.I),
        "The replica started but did not answer its health check. Its last log lines are in the build log above; "
        "a larger size may help if it ran out of memory (exit 137).",
    ),
    (
        re.compile(r"port is already allocated|address already in use", re.I),
        "Another process holds that port. `qstudio doctor` lists the ports in use; stop it or change QSTUDIO_PORT.",
    ),
    (
        re.compile(r"address pools? have been fully subnetted|non-overlapping IPv4 address pool|no free address pool", re.I),
        "Docker has no address range left for another network (about 30 with its default address pools). "
        "`qstudio doctor` counts them; `docker network prune` removes networks no container uses (the platform "
        "also removes a project's network once nothing in it is left), or add ranges with default-address-pools "
        "in /etc/docker/daemon.json and restart Docker.",
    ),
    (
        re.compile(r"no space left on device", re.I),
        "The disk is full. Remove unused images (`docker image prune`) or old instances, then deploy again.",
    ),
    (
        re.compile(r"API restarted during", re.I),
        "The API stopped while this deployment ran. Deploy again; the previous version kept serving.",
    ),
    (
        re.compile(r"does not build", re.I),
        "The workflow has errors: open it on the canvas, fix the marked nodes, and deploy again.",
    ),
]


def hint_for(error: str | None) -> str | None:
    if not error:
        return None
    for pattern, hint in HINTS:
        if pattern.search(error):
            return hint
    return None
