"""Run the API on this machine so deployed instances can reach it: ``qstudio serve``.

Instance containers call the API back (usage metering, datasets, artifacts).
A plain ``uvicorn --port 8000`` listens on 127.0.0.1 only, which containers
cannot reach, and ``--host 0.0.0.0`` would expose a development API (often
with sign-in off) to the whole network. This listens on loopback for the
browser and also on the host's address on the ``qstudio-instances`` Docker
network, which only this machine and its containers can reach.

    uv run qstudio serve                 # 127.0.0.1:8000 + the instances gateway
    uv run python -m qstudio_api.serve --port 8001
"""

from __future__ import annotations

import argparse
import logging
import qstudio_config
import socket
import sys

log = logging.getLogger("qstudio.serve")


def listen_addresses(host: str, port: int, gateway: str | None) -> list[tuple[str, int]]:
    """Where to listen: ``host`` and, unless that already covers it, the instances gateway."""
    out = [(host, port)]
    if gateway and host not in ("0.0.0.0", "::", gateway):
        out.append((gateway, port))
    return out


def instances_gateway() -> tuple[str | None, str | None]:
    """The host's address on the instances network (created if missing), or why there is none."""
    try:
        from .instances.control import config
        from .instances.drivers import LocalDockerDriver

        cfg = config()
        if cfg.get("driver", "local-docker") != "local-docker":
            return None, f"driver is {cfg.get('driver')!r}"
        return LocalDockerDriver(cfg.get("network", "qstudio-instances")).gateway(), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def bind(host: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.set_inheritable(True)
    return sock


def serve(host: str = "127.0.0.1", port: int = 8000, gateway: str | None = None, *, detect: bool = True, log_level: str = "info") -> None:
    import uvicorn

    from .instances import control

    reason = None
    if gateway is None and detect:
        gateway, reason = instances_gateway()
    addrs = listen_addresses(host, port, gateway)
    sockets = []
    for h, p in addrs:
        try:
            sockets.append(bind(h, p))
        except OSError as exc:
            sys.exit(f"qstudio serve: cannot listen on {h}:{p} ({exc}). Is another API running? `qstudio doctor` lists the ports in use.")
    if len(addrs) > 1:
        control._gateway_listener[:] = [f"{addrs[1][0]}:{port}"]
    for h, p in addrs:
        print(f"qstudio serve: listening on http://{h}:{p}", file=sys.stderr)
    if len(addrs) == 1 and host in ("127.0.0.1", "localhost", "::1"):
        print(f"qstudio serve: not listening on the instances network ({reason}); deployed instances will not reach this API. `qstudio doctor` explains.", file=sys.stderr)
    control._api_port[:] = [port]
    keepalive = qstudio_config.environ.get("QSTUDIO_HTTP_KEEPALIVE_S", "").strip()
    concurrency = qstudio_config.environ.get("QSTUDIO_HTTP_LIMIT_CONCURRENCY", "").strip()
    config = uvicorn.Config(
        "qstudio_api.main:app",
        log_level=log_level,
        proxy_headers=True,
        timeout_keep_alive=int(keepalive) if keepalive.isdigit() else 5,
        limit_concurrency=int(concurrency) if concurrency.isdigit() and int(concurrency) > 0 else None,
    )
    uvicorn.Server(config).run(sockets=sockets)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="qstudio serve", description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default="127.0.0.1", help="the browser-facing address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--gateway", default=None, help="the instances-network address to also listen on (default: detected)")
    ap.add_argument("--no-gateway", action="store_true", help="listen on --host only")
    ap.add_argument("--log-level", default="info")
    a = ap.parse_args(argv)
    serve(a.host, a.port, a.gateway, detect=not a.no_gateway, log_level=a.log_level)


if __name__ == "__main__":
    main()
