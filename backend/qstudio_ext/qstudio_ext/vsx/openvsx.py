"""Client for the Open VSX registry API (https://open-vsx.org/api).

Only https and only the registry's hosts are contacted (downloads are redirected by Open VSX to
``openvsx.eclipsecontent.org``, which is allow-listed).  Tests may pass ``base_url`` of a local server together
with ``allow_insecure_loopback=True`` (http on 127.0.0.1 only).  Transient failures (5xx, 429, connect/read
errors) are retried with exponential backoff; everything else raises a typed error.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

DEFAULT_BASE = "https://open-vsx.org/api"
DEFAULT_ALLOWED_HOSTS = frozenset({"open-vsx.org", "openvsx.eclipsecontent.org"})
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024

_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_VER = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]*$")

SORT_MAP = {"relevance": "relevance", "downloads": "downloadCount", "rating": "averageRating", "updated": "timestamp",
            "downloadCount": "downloadCount", "averageRating": "averageRating", "timestamp": "timestamp"}


class OpenVsxError(Exception):
    code = "openvsx_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NetworkError(OpenVsxError):
    code = "network_error"


class NotFound(OpenVsxError):
    code = "not_found"


class TooLarge(OpenVsxError):
    code = "too_large"


class IntegrityError(OpenVsxError):
    code = "hash_mismatch"


class BadRequest(OpenVsxError):
    code = "bad_request"


def split_id(ext_id: str) -> tuple[str, str]:
    parts = ext_id.split(".", 1)
    if len(parts) != 2 or not _PART.match(parts[0]) or not _PART.match(parts[1]):
        raise BadRequest(f"{ext_id!r} is not a valid extension id (publisher.name)")
    return parts[0], parts[1]


def check_version(v: str) -> str:
    if not _VER.match(v or ""):
        raise BadRequest(f"{v!r} is not a valid version")
    return v


@dataclass
class Download:
    path: Path
    sha256: str
    size: int
    registry_sha256: str | None
    hash_verified: bool


class OpenVsxClient:
    def __init__(self, base_url: str = DEFAULT_BASE, *, timeout: float = 20.0, retries: int = 3,
                 backoff: float = 0.5, allowed_hosts: set[str] | frozenset[str] | None = None,
                 allow_insecure_loopback: bool = False, max_download_bytes: int = MAX_DOWNLOAD_BYTES,
                 transport: httpx.BaseTransport | None = None, user_agent: str = "qaulium-studio-vsx/1") -> None:
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = max(0, retries)
        self.backoff = backoff
        self.allow_insecure = allow_insecure_loopback
        self.max_download = max_download_bytes
        base_host = urlparse(self.base).hostname or ""
        self.allowed = set(allowed_hosts) if allowed_hosts is not None else (
            set(DEFAULT_ALLOWED_HOSTS) | ({base_host} if base_host and allow_insecure_loopback else set()))
        self._check_url(self.base)
        self._http = httpx.Client(timeout=timeout, follow_redirects=False, transport=transport,
                                  headers={"User-Agent": user_agent, "Accept": "application/json"})

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OpenVsxClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ plumbing
    def _check_url(self, url: str) -> None:
        p = urlparse(url)
        host = (p.hostname or "").lower()
        if p.scheme == "https":
            ok = host in self.allowed or any(host.endswith("." + h) for h in self.allowed if "." in h)
            if not ok:
                raise NetworkError(f"host {host!r} is not an allowed registry host")
            return
        if p.scheme == "http" and self.allow_insecure:
            try:
                loop = ipaddress.ip_address(host).is_loopback
            except ValueError:
                loop = host == "localhost"
            if loop:
                return
        raise NetworkError(f"only https URLs to the registry are allowed, not {url!r}")

    def _send(self, method: str, url: str, *, params: dict | None = None, stream: bool = False,
              accept: str | None = None) -> httpx.Response:
        """One request with redirects (each hop re-checked) and retries; returns an open response when streaming."""
        headers = {"Accept": accept} if accept else {}
        attempt = 0
        while True:
            try:
                cur = url
                for _hop in range(5):
                    self._check_url(cur)
                    req = self._http.build_request(method, cur, params=params if cur == url else None, headers=headers)
                    resp = self._http.send(req, stream=stream)
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location", "")
                        resp.close()
                        if not loc:
                            raise NetworkError("redirect without a location")
                        cur = str(httpx.URL(cur).join(loc))
                        continue
                    break
                else:
                    raise NetworkError("too many redirects")
                if resp.status_code == 404:
                    resp.close()
                    raise NotFound(f"{cur} was not found")
                if resp.status_code in (429, 500, 502, 503, 504):
                    retry_after = resp.headers.get("retry-after")
                    resp.close()
                    raise _Retry(f"HTTP {resp.status_code} from {cur}", retry_after)
                if resp.status_code >= 400:
                    resp.close()
                    raise OpenVsxError(f"HTTP {resp.status_code} from {cur}")
                return resp
            except (httpx.TransportError, _Retry) as exc:
                if attempt >= self.retries:
                    raise NetworkError(f"request to {url} failed after {attempt + 1} attempts: {exc}") from exc
                delay = self.backoff * (2 ** attempt)
                if isinstance(exc, _Retry) and exc.retry_after and exc.retry_after.isdigit():
                    delay = min(float(exc.retry_after), 30.0)
                time.sleep(delay)
                attempt += 1

    def _json(self, path: str, params: dict | None = None) -> Any:
        resp = self._send("GET", f"{self.base}{path}", params=params)
        try:
            return resp.json()
        except ValueError as exc:
            raise OpenVsxError(f"invalid JSON from {path}: {exc}") from exc
        finally:
            resp.close()

    def _text(self, url: str, cap: int = 2 * 1024 * 1024) -> str:
        resp = self._send("GET", url, accept="text/plain,*/*")
        try:
            if len(resp.content) > cap:
                raise TooLarge(f"{url} exceeds {cap} bytes")
            return resp.text
        finally:
            resp.close()

    # ------------------------------------------------------------------ API
    def search(self, query: str = "", *, category: str | None = None, sort_by: str = "relevance",
               sort_order: str = "desc", offset: int = 0, size: int = 20, language: str | None = None) -> dict[str, Any]:
        if sort_by not in SORT_MAP:
            raise BadRequest(f"unknown sort {sort_by!r}")
        if sort_order not in ("asc", "desc"):
            raise BadRequest("sortOrder must be asc or desc")
        if not (0 <= offset <= 100000) or not (1 <= size <= 100):
            raise BadRequest("offset must be 0..100000 and size 1..100")
        params: dict[str, Any] = {"offset": offset, "size": size, "sortBy": SORT_MAP[sort_by], "sortOrder": sort_order}
        if query:
            params["query"] = query
        if category:
            params["category"] = category
        if language:
            params["query"] = f"{query} {language}".strip()
        data = self._json("/-/search", params)
        return {"total": data.get("totalSize", 0), "offset": offset,
                "items": [summarise(e) for e in data.get("extensions", [])]}

    def get_extension(self, ext_id: str, version: str | None = None) -> dict[str, Any]:
        ns, name = split_id(ext_id)
        path = f"/{quote(ns)}/{quote(name)}" + (f"/{quote(check_version(version))}" if version else "")
        return self._json(path)

    def versions(self, ext_id: str, size: int = 100) -> list[dict[str, Any]]:
        ns, name = split_id(ext_id)
        data = self._json(f"/{quote(ns)}/{quote(name)}/versions", {"size": size})
        vs = data.get("versions", {})
        if isinstance(vs, dict):
            return [{"version": v, "url": u} for v, u in vs.items()]
        return [{"version": v.get("version"), "url": v.get("url"), "timestamp": v.get("timestamp"),
                 "engines": v.get("engines")} for v in vs]

    def readme(self, details: dict[str, Any]) -> str | None:
        url = (details.get("files") or {}).get("readme")
        return self._text(url) if url else None

    def changelog(self, details: dict[str, Any]) -> str | None:
        url = (details.get("files") or {}).get("changelog")
        return self._text(url) if url else None

    def package_json(self, details: dict[str, Any]) -> dict[str, Any] | None:
        """The extension's package.json as published (no VSIX download)."""
        url = (details.get("files") or {}).get("manifest")
        if not url:
            return None
        import json
        try:
            return json.loads(self._text(url, cap=5 * 1024 * 1024))
        except ValueError as exc:
            raise OpenVsxError(f"package.json at {url} is not valid JSON: {exc}") from exc

    def registry_sha256(self, details: dict[str, Any]) -> str | None:
        url = (details.get("files") or {}).get("sha256")
        if not url:
            return None
        try:
            text = self._text(url, cap=4096).strip()
        except NotFound:
            return None
        m = re.match(r"^([0-9a-fA-F]{64})\b", text)
        return m.group(1).lower() if m else None

    def download(self, details: dict[str, Any], dest: Path, *, max_bytes: int | None = None,
                 verify_registry_hash: bool = True) -> Download:
        """Stream the VSIX named by ``details['files']['download']`` to ``dest`` (atomic, size-capped)."""
        url = (details.get("files") or {}).get("download")
        if not url:
            raise NotFound("the registry lists no download for this version")
        cap = max_bytes or self.max_download
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        expected = self.registry_sha256(details) if verify_registry_hash else None
        resp = self._send("GET", url, stream=True, accept="application/octet-stream,*/*")
        try:
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > cap:
                raise TooLarge(f"download is {declared} bytes (limit {cap})")
            h = hashlib.sha256()
            size = 0
            try:
                with open(tmp, "wb") as fh:
                    for chunk in resp.iter_bytes(1 << 16):
                        size += len(chunk)
                        if size > cap:
                            raise TooLarge(f"download exceeds {cap} bytes")
                        h.update(chunk)
                        fh.write(chunk)
            except httpx.TransportError as exc:
                raise NetworkError(f"download interrupted: {exc}") from exc
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        finally:
            resp.close()
        digest = h.hexdigest()
        if expected and digest != expected:
            tmp.unlink(missing_ok=True)
            raise IntegrityError(f"sha256 {digest} does not match the registry's {expected}")
        import os
        os.replace(tmp, dest)
        return Download(dest, digest, size, expected, expected is not None)


class _Retry(Exception):
    def __init__(self, msg: str, retry_after: str | None = None) -> None:
        super().__init__(msg)
        self.retry_after = retry_after


def summarise(e: dict[str, Any]) -> dict[str, Any]:
    """Registry entry -> the contract's ExtSummary fields we can fill from Open VSX (no install state)."""
    from .manifest import map_studio_categories
    ns, name = e.get("namespace", ""), e.get("name", "")
    cats = e.get("categories") or []
    tags = e.get("tags") or []
    engines = e.get("engines") or {}
    return {
        "id": f"{ns}.{name}".lower(), "namespace": ns, "name": name, "displayName": e.get("displayName") or name,
        "description": e.get("description") or "", "version": e.get("version"), "publisher": ns,
        "categories": cats, "studioCategories": map_studio_categories(cats, tags, None,
                                                                    f"{name} {e.get('displayName', '')} {e.get('description', '')}"),
        "tags": tags, "downloads": e.get("downloadCount", 0), "rating": e.get("averageRating"),
        "reviewCount": e.get("reviewCount", 0), "timestamp": e.get("timestamp"),
        "iconUrl": (e.get("files") or {}).get("icon"), "license": e.get("license"), "engines": engines,
        "signed": bool((e.get("files") or {}).get("signature")), "verified": e.get("verified"),
        "deprecated": e.get("deprecated", False),
    }
