"""Helpers for the extension-system tests: real VSIX builders and a local Open VSX-shaped HTTP registry.

The registry is a real HTTP server (stdlib) speaking the subset of the Open VSX API the client uses, so the real
client, downloader, hash check, retry logic and installer all run; nothing about installation is faked.
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse


def make_manifest(name: str = "demo", publisher: str = "acme", version: str = "1.0.0", **kw: Any) -> dict[str, Any]:
    m: dict[str, Any] = {"name": name, "publisher": publisher, "version": version, "engines": {"vscode": "^1.80.0"},
                         "displayName": name.title(), "description": f"{name} test extension", "main": "./extension.js",
                         "activationEvents": ["onStartupFinished"], "categories": ["Other"]}
    m.update(kw)
    return m


JS_OK = ("const vscode = require('vscode');\n"
         "exports.activate = (c) => { vscode.commands.registerCommand('demo.hi', () => "
         "vscode.window.showInformationMessage('hi')); };\n")


def build_vsix(manifest: dict[str, Any], files: dict[str, bytes | str] | None = None, *, js: str | None = JS_OK,
               vsixmanifest: bool = True, content_types: bool = True, extra_root: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if vsixmanifest:
            zf.writestr("extension.vsixmanifest", "<PackageManifest/>")
        if content_types:
            zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("extension/package.json", json.dumps(manifest))
        if js is not None and manifest.get("main"):
            zf.writestr("extension/" + manifest["main"].lstrip("./"), js)
        for k, v in (files or {}).items():
            zf.writestr("extension/" + k, v)
        for k, v in (extra_root or {}).items():
            zf.writestr(k, v)
    return buf.getvalue()


class LocalRegistry:
    """Open VSX-shaped server. ``add`` publishes a VSIX; ``fail_next`` injects transient failures."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, dict[str, Any]]] = {}  # id -> version -> record
        self.requests: list[str] = []
        self._fail: list[int] = []
        self.redirect_files = False
        self.corrupt_hash = False
        self.lock = threading.Lock()
        reg = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:  # silence
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json",
                      headers: dict[str, str] | None = None) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                u = urlparse(self.path)
                with reg.lock:
                    reg.requests.append(self.path)
                    if reg._fail:
                        code = reg._fail.pop(0)
                        if code:
                            self._send(code, b"{}", headers={"Retry-After": "0"})
                            return
                parts = [unquote(p) for p in u.path.split("/") if p]
                try:
                    reg.route(self, u, parts)
                except KeyError:
                    self._send(404, b'{"error":"not found"}')

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}/api"
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.02), daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def fail_next(self, *codes: int) -> None:
        self._fail = list(codes)

    def add(self, vsix: bytes, *, signed: bool = True, downloads: int = 10, extra: dict[str, Any] | None = None) -> str:
        with zipfile.ZipFile(io.BytesIO(vsix)) as zf:
            pj = json.loads(zf.read("extension/package.json"))
        ns, name, ver = pj["publisher"], pj["name"], pj["version"]
        rec = {"vsix": vsix, "pj": pj, "signed": signed, "downloads": downloads, "extra": extra or {}}
        self.items.setdefault(f"{ns}.{name}".lower(), {})[ver] = rec
        return f"{ns}.{name}".lower()

    def _details(self, eid: str, ver: str) -> dict[str, Any]:
        rec = self.items[eid][ver]
        pj = rec["pj"]
        ns, name = pj["publisher"], pj["name"]
        base = f"{self.base}/{ns}/{name}/{ver}/file"
        files = {"download": f"{base}/{eid}-{ver}.vsix", "sha256": f"{base}/{eid}-{ver}.sha256",
                 "manifest": f"{base}/package.json", "readme": f"{base}/readme.md", "changelog": f"{base}/changelog.md"}
        if rec["signed"]:
            files["signature"] = f"{base}/{eid}-{ver}.sigzip"

        def refs(ids: list[str]) -> list[dict[str, str]]:
            return [dict(zip(("namespace", "name"), i.split(".", 1), strict=True)) for i in ids]

        d = {"namespace": ns, "name": name, "version": ver, "displayName": pj.get("displayName", name),
             "description": pj.get("description", ""), "categories": pj.get("categories", []),
             "tags": pj.get("keywords", []), "engines": pj["engines"], "downloadCount": rec["downloads"],
             "averageRating": 4.0, "reviewCount": 1, "timestamp": "2026-01-01T00:00:00Z", "files": files,
             "license": pj.get("license"), "repository": "https://example.invalid/repo",
             "dependencies": refs(pj.get("extensionDependencies", [])),
             "bundledExtensions": refs(pj.get("extensionPack", []))}
        d.update(rec["extra"])
        return d

    def _latest(self, eid: str) -> str:
        from qstudio_ext.semver import Version
        return max(self.items[eid], key=Version)

    def route(self, h: Any, u: Any, parts: list[str]) -> None:
        assert parts[0] == "api"
        parts = parts[1:]
        if parts[:2] == ["-", "search"]:
            q = parse_qs(u.query)
            query = (q.get("query", [""])[0]).lower()
            out = []
            for eid in self.items:
                d = self._details(eid, self._latest(eid))
                if query in (eid + " " + d["displayName"] + " " + d["description"]).lower():
                    out.append(d)
            off, size = int(q.get("offset", ["0"])[0]), int(q.get("size", ["20"])[0])
            h._send(200, json.dumps({"offset": off, "totalSize": len(out), "extensions": out[off:off + size]}).encode())
            return
        if len(parts) >= 2:
            eid = f"{parts[0]}.{parts[1]}".lower()
            if eid not in self.items:
                raise KeyError(eid)
            rest = parts[2:]
            if not rest or (len(rest) == 1 and rest[0] != "versions"):
                ver = self._latest(eid) if not rest or rest[0] == "latest" else rest[0]
                if ver not in self.items[eid]:
                    raise KeyError(ver)
                h._send(200, json.dumps(self._details(eid, ver)).encode())
                return
            if rest == ["versions"]:
                base = f"{self.base}/{parts[0]}/{parts[1]}"
                h._send(200, json.dumps({"offset": 0, "totalSize": len(self.items[eid]),
                                         "versions": {v: f"{base}/{v}" for v in self.items[eid]}}).encode())
                return
            if len(rest) == 3 and rest[1] == "file":
                ver, fname = rest[0], rest[2]
                rec = self.items[eid][ver]
                if fname.endswith(".vsix"):
                    if self.redirect_files and "redir" not in u.query:
                        loc = f"{self.base}/{parts[0]}/{parts[1]}/{ver}/file/{fname}?redir=1"
                        h._send(302, b"", headers={"Location": loc})
                        return
                    h._send(200, rec["vsix"], "application/octet-stream")
                elif fname.endswith(".sha256"):
                    digest = "0" * 64 if self.corrupt_hash else hashlib.sha256(rec["vsix"]).hexdigest()
                    h._send(200, f"{digest}  {eid}-{ver}.vsix\n".encode(), "text/plain")
                elif fname == "package.json":
                    h._send(200, json.dumps(rec["pj"]).encode())
                elif fname in ("readme.md", "changelog.md"):
                    h._send(200, f"# {fname} of {eid}\n".encode(), "text/markdown")
                else:
                    raise KeyError(fname)
                return
        raise KeyError(u.path)
