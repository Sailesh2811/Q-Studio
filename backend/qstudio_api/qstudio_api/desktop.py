"""The desktop application's server: the built interface and the API on one loopback address.

The desktop shell (``desktop/``, Electron) starts this module with the bundled Python:

    python -m qstudio_api.desktop --port 51234 --static <folder with the built interface>

It listens on 127.0.0.1 only. The interface calls the API at ``/api/...`` (as in development, where the Vite
server forwards ``/api`` to the API): this module removes the ``/api`` prefix and hands the request to the
API, and serves every other path from the built interface (``index.html`` for the interface's own routes).
Responses carry a Content-Security-Policy that allows nothing outside this address.

The first line on standard output is ``QAULIUM_STUDIO_READY http://127.0.0.1:<port>`` once the API answers; the
shell waits for it.
"""

from __future__ import annotations

import argparse
import mimetypes
import sys
import threading
import time
from pathlib import Path
from typing import Any

#: Nothing outside this address: scripts, styles, fonts and requests are the app's own.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
    "img-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:; frame-src 'self' blob:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
HEADERS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
]
API_PREFIX = "/api"


class DesktopApp:
    """ASGI: ``/api/...`` to the API (prefix removed), everything else from the built interface."""

    def __init__(self, api: Any, static_dir: Path) -> None:
        self.api = api
        self.static_dir = static_dir.resolve()
        self.index = self.static_dir / "index.html"

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self.api(scope, receive, send)
            return
        path = scope.get("path", "/")
        if path == API_PREFIX or path.startswith(API_PREFIX + "/"):
            inner = dict(scope)
            inner["path"] = path[len(API_PREFIX):] or "/"
            inner["qaulium_prefix"] = API_PREFIX  # what was removed: for URLs the browser must use
            if "raw_path" in scope and scope["raw_path"]:
                inner["raw_path"] = scope["raw_path"][len(API_PREFIX):] or b"/"
            await self.api(inner, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        await self._static(path, scope, send)

    def _file_for(self, path: str) -> Path:
        rel = path.lstrip("/")
        if rel:
            candidate = (self.static_dir / rel).resolve()
            if candidate.is_file() and candidate.is_relative_to(self.static_dir):
                return candidate
        return self.index  # the interface's own routes (and unknown paths) load the app

    async def _static(self, path: str, scope: dict[str, Any], send: Any) -> None:
        if scope.get("method") not in ("GET", "HEAD"):
            await self._send(send, 405, b"method not allowed", b"text/plain; charset=utf-8")
            return
        file = self._file_for(path)
        if not file.is_file():
            await self._send(send, 500, b"the interface is missing from this installation", b"text/plain; charset=utf-8")
            return
        body = file.read_bytes()
        ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        # Hashed assets never change; index.html must be read again after an update.
        cache = b"public, max-age=31536000, immutable" if "/assets/" in path else b"no-cache"
        await self._send(send, 200, b"" if scope.get("method") == "HEAD" else body, ctype.encode(), cache=cache, length=len(body))

    @staticmethod
    async def _send(send: Any, status: int, body: bytes, ctype: bytes, *, cache: bytes = b"no-cache", length: int | None = None) -> None:
        headers = [(b"content-type", ctype), (b"content-length", str(len(body) if length is None else length).encode()), (b"cache-control", cache), *HEADERS]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def _announce_when_ready(port: int) -> None:
    import urllib.request

    url = f"http://127.0.0.1:{port}"
    for _ in range(600):
        try:
            with urllib.request.urlopen(f"{url}{API_PREFIX}/health", timeout=2) as r:  # noqa: S310 - loopback only
                if r.status == 200:
                    print(f"QAULIUM_STUDIO_READY {url}", flush=True)
                    import logging

                    from .version import RELEASE

                    logging.getLogger("qstudio.desktop").info("Qaulium Studio %s ready on %s (this computer only)", RELEASE, url)
                    return
        except OSError:
            pass
        time.sleep(0.2)
    print("QAULIUM_STUDIO_FAILED the API did not answer within 120 s", flush=True)


#: The stages the desktop shell's start-up screen shows (desktop/splash): the shell adds the last one.
STAGES = 4


def stage(n: int, text: str) -> None:
    """One line the shell reads from standard output: ``QAULIUM_STUDIO_STAGE n/total text``."""
    print(f"QAULIUM_STUDIO_STAGE {n}/{STAGES} {text}", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m qstudio_api.desktop")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--static", type=Path, required=True, help="the built interface (frontend/dist)")
    ap.add_argument("--safe-mode", action="store_true", help="start with every extension inactive")
    args = ap.parse_args(argv)
    if args.safe_mode:
        from qstudio_ext import runtime

        runtime.safe_mode = True
    if not (args.static / "index.html").is_file():
        print(f"QAULIUM_STUDIO_FAILED no index.html in {args.static}", flush=True)
        return 2

    import uvicorn

    stage(1, "Starting the service")
    from .main import app as api
    from .main import extensions

    stage(2, "Checking MENOS")
    try:
        import menos

        menos_line = f"MENOS {getattr(menos, '__version__', '')} ready".replace("  ", " ")
    except Exception as exc:  # noqa: BLE001 - the app still starts; runs say MENOS is not available
        menos_line = f"MENOS is not available: {exc}"
    stage(2, menos_line)
    active = extensions.active()
    for i, ext_id in enumerate(active, 1):
        stage(3, f"Loading extensions: {i} of {len(active)} ({ext_id})")
    extensions.contributions(None)  # parsed once here, so the window opens with them ready
    stage(3, f"Loading extensions: {len(active)} active" if active else ("Safe Mode: extensions are off" if extensions.listing()["safe_mode"] else "No extensions installed"))

    threading.Thread(target=_announce_when_ready, args=(args.port,), daemon=True).start()
    uvicorn.run(DesktopApp(api, args.static), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
