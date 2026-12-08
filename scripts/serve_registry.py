"""Serve a registry folder on this computer only, for testing updates and extension installs.

    uv run python scripts/serve_registry.py out/registry --port 8765

Then set Settings → Network → Update address to http://127.0.0.1:8765/. Loopback only; ranges are
supported, so interrupted downloads resume as they would from a real server.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os
import re
from pathlib import Path


class Handler(http.server.SimpleHTTPRequestHandler):
    def send_head(self):  # type: ignore[no-untyped-def]
        rng = self.headers.get("Range")
        path = Path(self.translate_path(self.path))
        m = re.match(r"bytes=(\d+)-$", rng or "")
        if not m or not path.is_file():
            return super().send_head()
        start, size = int(m[1]), path.stat().st_size
        if start >= size:
            self.send_error(416)
            return None
        f = open(path, "rb")  # noqa: SIM115 - closed by the base class
        f.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
        self.send_header("Content-Length", str(size - start))
        self.end_headers()
        return f

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"registry: {fmt % args}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    handler = functools.partial(Handler, directory=os.fspath(a.folder.resolve()))
    with http.server.ThreadingHTTPServer(("127.0.0.1", a.port), handler) as srv:
        print(f"serving {a.folder.resolve()} at http://127.0.0.1:{a.port}/", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
