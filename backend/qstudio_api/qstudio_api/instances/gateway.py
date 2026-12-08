"""The gateway in front of every instance.

Requests for ``<id>.localhost[:port]`` or ``/i/<id>/...`` reach the API (Caddy
sends them here) and are handled before normal routing:

1. the instance is looked up; unknown -> 404;
2. ``/v1/health``, ``/v1/schema``, ``/v1/version`` and the docs are open;
   everything else needs one of the instance's API keys (``Authorization:
   Bearer qsk_...`` or ``X-API-Key``), within its per-minute rate limit, and
   a workspace battery that is not empty;
3. a sleeping instance is woken — a browser opening the docs sees a
   "waking up" page that refreshes itself; an API client's request waits for
   the health check and carries ``X-Instance-Woke: true``;
4. the request goes to one of the replicas (round robin), streaming both
   ways (so server-sent events pass through), and is recorded for metrics.
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from ..batteries import BatteryError
from ..telemetry import gateway_span, record_gateway, tag_org
from .control import InstanceError, Instances, _api_port
from .drivers import DriverError, describe


def note_port(request: Request) -> None:
    """Remember the port this API listens on (for instance URLs and the control URL)."""
    if not _api_port:
        server = request.scope.get("server")
        if server and server[1]:
            _api_port.append(int(server[1]))

HOST = re.compile(r"^(?P<id>[a-z0-9][a-z0-9-]{0,40})\.localhost(:\d+)?$")
OPEN = ("/v1/health", "/v1/schema", "/v1/version", "/docs", "/openapi.json")
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length", "authorization", "x-api-key"}

WAKING_PAGE = """<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="2">
<title>Waking up · {id}</title><body style="font:15px system-ui;background:#242424;color:#ddd;display:grid;place-items:center;height:100vh;margin:0">
<div><p style="font-size:18px;margin:0 0 6px">Waking up <b>{id}</b>…</p>
<p style="color:#999;margin:0">It was asleep after being idle. This page refreshes until it answers.</p></div>"""


def target(request: Request) -> tuple[str, str, str] | None:
    """(instance id, path inside the instance, forwarded prefix) if this request is for an instance."""
    host = (request.headers.get("host") or "").lower()
    m = HOST.match(host)
    if m:
        return m.group("id"), request.url.path, ""
    path = request.url.path
    if path.startswith("/i/"):
        rest = path[3:]
        inst_id, _, inner = rest.partition("/")
        if inst_id:
            return inst_id, "/" + inner, f"/i/{inst_id}"
    return None


class Gateway:
    def __init__(self, instances: Instances) -> None:
        self.instances = instances
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=None, write=60, pool=10))

    async def handle(self, request: Request, inst_id: str, path: str, prefix: str) -> Response:
        # A span per forwarded request (Monitor's traces); the instance's own spans continue it.
        with gateway_span(request.headers, f"gateway {request.method} instance", {"qstudio.instance": inst_id, "http.request.method": request.method}) as (span, trace_headers):
            response = await self._handle(request, inst_id, path, prefix, trace_headers)
            span.set_attribute("http.response.status_code", response.status_code)
            return response

    async def _handle(self, request: Request, inst_id: str, path: str, prefix: str, trace_headers: dict[str, str]) -> Response:
        note_port(request)
        t0 = time.perf_counter()
        inst = self.instances.row(inst_id)
        if inst is None:
            return JSONResponse({"detail": f"no instance {inst_id!r}"}, status_code=404)
        tag_org(inst["org_id"])
        key_id: str | None = None
        status = 500
        try:
            if prefix and path == "/":
                return Response(status_code=307, headers={"Location": f"{prefix}/docs"})
            if path == "/":
                return Response(status_code=307, headers={"Location": "/docs"})
            if not path.startswith(OPEN):
                raw = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
                key = self.instances.verify_key(inst_id, raw) if raw else None
                if key is None:
                    status = 401
                    return JSONResponse({"detail": "a valid API key for this instance is required (Authorization: Bearer qsk_...)"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
                key_id = key["id"]
                allowed, remaining = self.instances.allow(key_id)
                if not allowed:
                    status = 429
                    return JSONResponse({"detail": "rate limit reached for this key; try again within a minute"}, status_code=429, headers={"Retry-After": "60"})
                if request.method == "POST":
                    self.instances.batteries.check_call(inst["org_id"])
            woke = False
            if inst["status"] in ("sleeping", "waking"):
                wants_page = "text/html" in request.headers.get("accept", "") and path.startswith("/docs")
                if wants_page:
                    import threading

                    threading.Thread(target=self.instances.wake, args=(inst_id,), daemon=True).start()
                    status = 503
                    return HTMLResponse(WAKING_PAGE.format(id=inst_id), status_code=503, headers={"Retry-After": "2"})
                import asyncio

                await asyncio.to_thread(self.instances.wake, inst_id)
                woke = True
            elif inst["status"] == "stopped":
                status = 503
                return JSONResponse({"detail": "instance is stopped: it was idle or its workspace battery ran out, and its deployment driver cannot sleep and wake it; deploy a version (or roll back) to start it again"}, status_code=503)
            elif inst["status"] != "live":
                status = 503
                return JSONResponse({"detail": f"instance is {inst['status']}"}, status_code=503)
            headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
            headers.update(trace_headers)
            headers["x-qstudio-instance-token"] = self.instances.token(inst_id)
            if key_id:
                headers["x-qstudio-key-id"] = key_id
            if prefix:
                headers["x-forwarded-prefix"] = prefix
            body = await request.body()
            query = f"?{request.url.query}" if request.url.query else ""
            # A job lives in the replica that ran it: ask each until one knows it.
            if path.startswith("/v1/jobs/") and path.count("/") >= 3:
                bases = self.instances.driver.endpoints(inst_id) or [self.instances.endpoint(inst_id)]
            else:
                bases = [self.instances.endpoint(inst_id)]
            upstream = None
            for base in bases:
                upstream = await self.client.send(self.client.build_request(request.method, f"{base}{path}{query}", headers=headers, content=body), stream=True)
                if upstream.status_code != 404 or base == bases[-1]:
                    break
                await upstream.aclose()
            assert upstream is not None
            status = upstream.status_code
            out_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP and k.lower() != "content-encoding"}
            if woke:
                out_headers["X-Instance-Woke"] = "true"
            out_headers["X-Instance"] = inst_id

            async def body_iter() -> Any:
                try:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
                finally:
                    await upstream.aclose()

            return StreamingResponse(body_iter(), status_code=upstream.status_code, headers=out_headers)
        except BatteryError as exc:
            status = exc.status
            return JSONResponse({"detail": exc.detail}, status_code=exc.status)
        except InstanceError as exc:
            status = exc.status
            return JSONResponse({"detail": exc.detail}, status_code=exc.status)
        except DriverError as exc:
            status = 502
            err = InstanceError(502, f"the instance could not be started: {exc}")
            return JSONResponse({"detail": err.detail}, status_code=502)
        except httpx.HTTPError as exc:
            status = 502
            return JSONResponse({"detail": f"instance did not answer: {describe(exc)}"}, status_code=502)
        finally:
            if not path.startswith(("/docs", "/openapi.json")):
                ms = (time.perf_counter() - t0) * 1000
                self.instances.record_request(inst_id, request.method, path, status, ms, key_id)
                record_gateway(ms, status, {"org": inst["org_id"], "env": inst.get("environment"), "resource": inst_id, "kind": "instance", "name": inst.get("name")})
