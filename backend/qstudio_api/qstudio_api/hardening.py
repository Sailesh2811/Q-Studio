"""Production hardening of the API (Phase 1.12 M4): security headers, request-body limits, rate limits.

One pure-ASGI middleware, outermost, configured from the environment (docs/release/HARDENING.md):

* **Security headers** on every API response that does not carry its own (``setdefault``):
  ``X-Content-Type-Options: nosniff``, ``X-Frame-Options: DENY``, ``Referrer-Policy: no-referrer``,
  ``Permissions-Policy`` (no camera, microphone, geolocation, payment, USB), a ``Content-Security-Policy``
  for JSON (``default-src 'none'; frame-ancestors 'none'``; the interactive ``/docs`` and ``/redoc``
  pages only get ``frame-ancestors``), and ``Strict-Transport-Security`` with ``QSTUDIO_ENV=production``.
  Responses of the gateways (deployed instances ``/i/…`` and ``<id>.localhost``, Compute services
  ``/s/…``, Storage's ``/s3``) belong to the customer's workload and are passed through untouched.
* **Request-body limits** per route class: ``QSTUDIO_MAX_BODY_MB`` (default 16) for the JSON API,
  ``QSTUDIO_MAX_UPLOAD_BODY_MB`` (default 64) for upload parts and function bundles. A larger
  ``Content-Length``, or a streamed body that grows past it, gets 413. Gateways, ``/s3`` and the
  instances' ``/internal/`` callbacks keep their own limits (instance gateway, S3 part limits).
* **Rate limits** (fixed one-window counters), per client IP and per credential (a hash of the bearer
  token or API key, never the token), for the classes in ``CLASSES``: sign-in, run submission, deploys
  the multiphysics checks and frame exports; plus failed sign-ins (401 on a request
  that carried a credential) per IP. Over the limit: 429 with ``Retry-After``. Counters live in
  Redis/Valkey when ``QSTUDIO_REDIS_URL`` is set (shared by every API replica), else in memory
  (one process: laptop and tests). ``QSTUDIO_RATE_LIMITS=off`` turns them off. If Redis fails the
  request is let through (logged): an outage of the counter store must not take the API down.

The client IP is the TCP peer, or, when the peer is a trusted proxy (``QSTUDIO_TRUSTED_PROXIES``,
default loopback and private ranges: our Caddy on the laptop and on Railway's private network), the
right-most address of ``X-Forwarded-For`` that is not itself trusted.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import qstudio_config
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("qstudio.hardening")

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]

MB = 1024 * 1024
GATEWAY_PREFIXES = ("/i/", "/s/", "/s3", "/internal/")
DOCS_PATHS = ("/docs", "/redoc")
UPLOAD_ROUTES = (re.compile(r"^/v1/uploads/[^/]+/parts/[^/]+$"), re.compile(r"^/v1/platform/functions/bundles$"))

API_CSP = "default-src 'none'; frame-ancestors 'none'"
PERMISSIONS = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"

#: (class, method, path pattern). The API's own paths (Caddy strips /api).
CLASSES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("auth", "POST", re.compile(r"^/auth/")),
    ("cli", "POST", re.compile(r"^/cli/device(/token)?$")),
    ("runs", "POST", re.compile(r"^/runs(/data-sweep)?$")),
    ("runs", "POST", re.compile(r"^/runs/[^/]+/(rerun|resume)$")),
    ("runs", "POST", re.compile(r"^/verify$")),
    ("runs", "POST", re.compile(r"^/v1/platform/compute/jobs/[^/]+/runs$")),
    ("deploy", "POST", re.compile(r"^/v1/instances/[^/]+/(deployments|promote|rollback)$")),
    ("deploy", "POST", re.compile(r"^/v1/artifacts/[^/]+/deploy$")),
    ("deploy", "POST", re.compile(r"^/v1/platform/apply$")),
    ("deploy", "POST", re.compile(r"^/v1/platform/(compute/services|functions)/.+/rollback$")),
    # Phase 2.0 M9: the solver-side checks and the frame exports cost CPU per request (M9 security review).
    ("multiphysics", "POST", re.compile(r"^/v1/multiphysics/(validate|estimate)$")),
    ("multiphysics", "GET", re.compile(r"^/v1/runs/[^/]+/frames/export$")),
)

#: Defaults: "<dimension>=<requests>/<seconds>", comma-separated. Generous for a person, tight for a script.
DEFAULT_LIMITS = {
    "auth": "ip=30/60",
    "auth_failures": "ip=60/300",
    "cli": "ip=60/60",
    "runs": "ip=600/60,principal=300/60",
    "deploy": "ip=120/60,principal=60/60",
    "multiphysics": "ip=600/60,principal=300/60",
}
LIMIT_VARS = {
    "auth": "QSTUDIO_RATE_LIMIT_AUTH",
    "auth_failures": "QSTUDIO_RATE_LIMIT_AUTH_FAILURES",
    "cli": "QSTUDIO_RATE_LIMIT_CLI",
    "runs": "QSTUDIO_RATE_LIMIT_RUNS",
    "deploy": "QSTUDIO_RATE_LIMIT_DEPLOY",
    "multiphysics": "QSTUDIO_RATE_LIMIT_MULTIPHYSICS",
}

_PRIVATE = ("127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "fe80::/10")


def _on(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() not in ("0", "off", "false", "no")


def _mb(env: Mapping[str, str], name: str, default: float) -> int:
    raw = (env.get(name) or "").strip()
    try:
        return int(float(raw) * MB) if raw else int(default * MB)
    except ValueError:
        return int(default * MB)


def parse_limits(text: str) -> dict[str, tuple[int, int]]:
    """``ip=30/60,principal=10/60`` -> {"ip": (30, 60), "principal": (10, 60)}; raises ValueError."""
    out: dict[str, tuple[int, int]] = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        dim, _, rule = part.partition("=")
        count, _, window = rule.partition("/")
        if dim.strip() not in ("ip", "principal") or not count.strip().isdigit() or not window.strip().isdigit() or int(window) <= 0:
            raise ValueError(f"rate limit {part!r}: expected ip=<requests>/<seconds> or principal=<requests>/<seconds>")
        out[dim.strip()] = (int(count), int(window))
    return out


@dataclass
class Config:
    production: bool = False
    hsts: str = ""
    max_body: int = 16 * MB
    max_upload_body: int = 64 * MB
    rate_limits: bool = True
    limits: dict[str, dict[str, tuple[int, int]]] = field(default_factory=dict)
    store: str = "memory"
    redis_url: str = ""
    trusted: tuple[Any, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Config:
        e = qstudio_config.environ if env is None else env
        production = (e.get("QSTUDIO_ENV") or "").strip().lower() == "production"
        max_age = (e.get("QSTUDIO_HSTS_MAX_AGE") or "31536000").strip()
        limits = {}
        for name, var in LIMIT_VARS.items():
            try:
                limits[name] = parse_limits(e.get(var) or DEFAULT_LIMITS[name])
            except ValueError as exc:
                log.error("%s: %s; using the default %s", var, exc, DEFAULT_LIMITS[name])
                limits[name] = parse_limits(DEFAULT_LIMITS[name])
        redis_url = (e.get("QSTUDIO_REDIS_URL") or (e.get("REDIS_URL") if production else "") or "").strip()
        store = (e.get("QSTUDIO_RATE_LIMIT_STORE") or "auto").strip().lower()
        if store == "auto":
            store = "redis" if redis_url else "memory"
        trusted = tuple(ipaddress.ip_network(n.strip(), strict=False) for n in (e.get("QSTUDIO_TRUSTED_PROXIES") or ",".join(_PRIVATE)).split(",") if n.strip())
        return cls(
            production=production,
            hsts=f"max-age={int(max_age)}" if production and max_age.isdigit() and int(max_age) > 0 else "",
            max_body=_mb(e, "QSTUDIO_MAX_BODY_MB", 16),
            max_upload_body=_mb(e, "QSTUDIO_MAX_UPLOAD_BODY_MB", 64),
            rate_limits=_on(e.get("QSTUDIO_RATE_LIMITS"), True),
            limits=limits,
            store=store,
            redis_url=redis_url,
            trusted=trusted,
        )


# -- counters ------------------------------------------------------------------------------------------------


class MemoryCounters:
    """Fixed windows in this process (laptop, tests, a single API process)."""

    def __init__(self) -> None:
        self._counts: dict[str, tuple[int, int]] = {}
        self._swept = 0.0

    async def hit(self, key: str, window: int, now: float, add: int = 1) -> int:
        slot = int(now // window)
        prev_slot, count = self._counts.get(key, (slot, 0))
        count = count + add if prev_slot == slot else add
        self._counts[key] = (slot, count)
        if now - self._swept > 60:
            self._swept = now
            # Drop windows that ended (keys carry their window length).
            self._counts = {k: v for k, v in self._counts.items() if v[0] >= int(now // int(k.rsplit(":", 1)[1])) - 1}
        return count


class RedisCounters:
    """Fixed windows in Redis/Valkey, shared by every API replica: INCR + EXPIRE per window."""

    def __init__(self, url: str) -> None:
        import redis.asyncio

        self.redis: Any = redis.asyncio.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    async def hit(self, key: str, window: int, now: float, add: int = 1) -> int:
        slot = int(now // window)
        k = f"qstudio:rl:{key}:{slot}"
        pipe = self.redis.pipeline(transaction=False)
        pipe.incrby(k, add)
        pipe.expire(k, window + 1)
        count, _ = await pipe.execute()
        return int(count)


# -- the middleware --------------------------------------------------------------------------------------------


class _TooLarge(Exception):
    pass


class Hardening:
    def __init__(self, app: Any, *, is_gateway: Callable[[Scope], bool] | None = None, config: Config | None = None) -> None:
        self.app = app
        self.is_gateway = is_gateway or (lambda scope: False)
        self.configure(config)

    def configure(self, config: Config | None = None) -> None:
        """(Re)read the configuration; tests pass one, the API reads the environment once at start."""
        self.config = config or Config.from_env()
        self.counters: MemoryCounters | RedisCounters = MemoryCounters()
        if self.config.rate_limits and self.config.store == "redis" and self.config.redis_url:
            try:
                self.counters = RedisCounters(self.config.redis_url)
            except Exception as exc:  # noqa: BLE001 - no redis package or a bad URL: in-memory, said once
                log.warning("rate limits: Redis unavailable (%s); counting in this process only", type(exc).__name__)
        self._redis_warned = 0.0
        #: Risk AV-10 (Phase 2.5 M5): while the shared counter store fails, count in this process instead of not at
        #: all, so a Redis outage weakens the limits (per replica) rather than turning them off.
        self._fallback = MemoryCounters()

    # -- helpers -----------------------------------------------------------------------------------------------
    def client_ip(self, scope: Scope) -> str:
        peer = (scope.get("client") or ("", 0))[0] or ""
        chain = [peer]
        for name, value in scope.get("headers") or ():
            if name == b"x-forwarded-for":
                chain = [p.strip() for p in value.decode("latin-1").split(",") if p.strip()] + chain
        # Walk from the peer back through trusted proxies; the first untrusted hop is the client.
        for hop in reversed(chain):
            if not self._trusted(hop):
                return hop
        return chain[0] if chain else ""

    def _trusted(self, address: str) -> bool:
        try:
            ip = ipaddress.ip_address(address.strip("[]"))
        except ValueError:
            return False
        return any(ip in net for net in self.config.trusted)

    @staticmethod
    def credential(scope: Scope) -> str | None:
        """A short hash of the caller's credential (bearer token, API key or WebSocket token); never the value."""
        for name, value in scope.get("headers") or ():
            if name in (b"authorization", b"x-api-key", b"project-access-token") and value:
                return hashlib.sha256(value.strip()).hexdigest()[:24]
        qs = scope.get("query_string") or b""
        m = re.search(rb"(?:^|&)token=([^&]+)", qs)
        return hashlib.sha256(b"Bearer " + m.group(1)).hexdigest()[:24] if m else None

    @staticmethod
    def route_class(method: str, path: str) -> str | None:
        for cls, m, pattern in CLASSES:
            if method == m and pattern.match(path):
                return cls
        return None

    def body_limit(self, path: str) -> int | None:
        if path.startswith(GATEWAY_PREFIXES):
            return None
        if any(p.match(path) for p in UPLOAD_ROUTES):
            return self.config.max_upload_body
        return self.config.max_body

    async def _count(self, key: str, window: int, now: float, add: int = 1) -> int:
        try:
            return await self.counters.hit(key, window, now, add)
        except Exception as exc:  # noqa: BLE001 - the counter store must not take the API down: count here instead
            if now - self._redis_warned > 60:
                self._redis_warned = now
                log.warning("rate limits: counter store failed (%s); counting in this process until it answers", type(exc).__name__)
            return await self._fallback.hit(key, window, now, add)

    async def over_limit(self, cls: str, ip: str, credential: str | None, now: float) -> int | None:
        """Count this request; the seconds until the window resets if any of its limits is exceeded."""
        retry: int | None = None
        for dim, (count, window) in self.config.limits.get(cls, {}).items():
            who = ip if dim == "ip" else credential
            if not who:
                continue
            n = await self._count(f"{cls}:{dim}:{who}:{window}", window, now)
            if n > count:
                wait = max(1, int(window - now % window + 0.999))
                retry = max(retry or 0, wait)
        return retry

    async def auth_blocked(self, ip: str, now: float) -> int | None:
        rule = self.config.limits.get("auth_failures", {}).get("ip")
        if not rule or not ip:
            return None
        count, window = rule
        n = await self._count(f"auth_failures:ip:{ip}:{window}", window, now, add=0)
        return max(1, int(window - now % window + 0.999)) if n >= count else None

    def security_headers(self, path: str) -> list[tuple[bytes, bytes]]:
        csp = "frame-ancestors 'none'" if path.startswith(DOCS_PATHS) else API_CSP
        out = [
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
            (b"permissions-policy", PERMISSIONS.encode()),
            (b"content-security-policy", csp.encode()),
        ]
        if self.config.hsts:
            out.append((b"strict-transport-security", self.config.hsts.encode()))
        return out

    async def _reply(self, send: Send, status: int, detail: str, path: str, extra: list[tuple[bytes, bytes]] | None = None) -> None:
        body = json.dumps({"detail": detail}).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *(extra or []), *self.security_headers(path)]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    # -- ASGI --------------------------------------------------------------------------------------------------
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET")
        if path.startswith(GATEWAY_PREFIXES) or self.is_gateway(scope):
            await self.app(scope, receive, send)  # the customer's workload: its own headers and limits
            return
        cfg = self.config
        now = time.time()
        ip = self.client_ip(scope)
        cred = self.credential(scope)
        if cfg.rate_limits:
            wait = await self.auth_blocked(ip, now) if cred else None
            blocked_class = "auth_failures" if wait is not None else None
            if wait is None:
                cls = self.route_class(method, path)
                wait = await self.over_limit(cls, ip, cred, now) if cls else None
                blocked_class = cls
            if wait is not None:
                from .telemetry import auth_failures, ratelimit_hits

                ratelimit_hits.add(1, {"class": blocked_class or "unknown"})
                if blocked_class == "auth_failures":
                    auth_failures.add(1, {"reason": "blocked"})
                await self._reply(send, 429, f"too many requests; retry in {wait} s", path, [(b"retry-after", str(wait).encode())])
                return
        limit = self.body_limit(path)
        if limit is not None:
            for name, value in scope.get("headers") or ():
                if name == b"content-length" and value.isdigit() and int(value) > limit:
                    await self._reply(send, 413, f"the request body is larger than {limit // MB} MB", path)
                    return
        received = 0
        started = False

        async def counted_receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if limit is not None and message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    raise _TooLarge()
            return message

        extra = self.security_headers(path)

        async def guarded_send(message: dict[str, Any]) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                have = {k.lower() for k, _ in message.get("headers") or ()}
                message = {**message, "headers": [*(message.get("headers") or ()), *(h for h in extra if h[0] not in have)]}
                if message.get("status") == 401 and cred:
                    from .telemetry import auth_failures

                    auth_failures.add(1, {"reason": "invalid"})
                if message.get("status") == 401 and cred and cfg.rate_limits:
                    rule = cfg.limits.get("auth_failures", {}).get("ip")
                    if rule and ip:
                        await self._count(f"auth_failures:ip:{ip}:{rule[1]}", rule[1], now)
            await send(message)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except _TooLarge:
            if started:
                raise
            await self._reply(send, 413, f"the request body is larger than {(limit or 0) // MB} MB", path)


def install(app: Any, is_gateway: Callable[[Scope], bool] | None = None) -> None:
    """Add the middleware (outermost) to a FastAPI/Starlette app."""
    app.add_middleware(Hardening, is_gateway=is_gateway)


#: CORS for the API: exact origins from QSTUDIO_CORS_ORIGINS (settings.py validates them in production);
#: methods and headers are what the web app sends; no credentials (auth is a bearer header, not a cookie).
CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]
CORS_HEADERS = ["Authorization", "Content-Type", "Accept", "X-Qstudio-Org", "traceparent", "tracestate", "X-Request-Id"]
CORS_EXPOSE = ["X-Request-Id", "X-Trace-Id", "Retry-After", "Content-Disposition", "X-Batteries-Used", "X-Job-Id", "X-Cache"]


def cors_origins(env: Mapping[str, str] | None = None) -> list[str]:
    e = qstudio_config.environ if env is None else env
    return [o.strip() for o in (e.get("QSTUDIO_CORS_ORIGINS") or "http://localhost:3000").split(",") if o.strip() and o.strip() != "*"]
