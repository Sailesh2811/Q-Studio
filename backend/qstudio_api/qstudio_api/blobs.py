"""Content-addressed blobs for datasets and artifacts, on top of the object store.

A blob's key is ``blobs/<org>/<sha256>``: the same bytes are stored once per
org. Deduplication stops at the org on purpose — sharing across orgs would let
one tenant learn that another holds a given file.

Downloads go through signed, time-limited URLs. The S3 driver presigns its
own; for the local store the API signs ``/v1/blobs/<token>`` with an HMAC over
(org, key, expiry, filename), so a URL can't be widened to another key or org
or kept past its expiry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import qstudio_config
import secrets
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from .objects import ObjectStore
from .store import SqlStore

#: Longest a signed download URL may live.
MAX_URL_TTL_S = 24 * 3600
DEFAULT_URL_TTL_S = 15 * 60
CHUNK = 1024 * 1024


class BlobError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def blob_key(org_id: str, sha256: str) -> str:
    if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
        raise BlobError(f"not a sha256 digest: {sha256!r}")
    return f"blobs/{org_id}/{sha256}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _cache_dir() -> Path:
    root = Path(qstudio_config.environ.get("QSTUDIO_BLOB_CACHE") or Path.home() / ".qstudio" / "cache" / "blobs")
    root.mkdir(parents=True, exist_ok=True)
    return root


class Blobs:
    def __init__(self, objects: ObjectStore, store: SqlStore) -> None:
        self.objects = objects
        self.store = store

    # -- bytes ------------------------------------------------------------------------------
    def put(self, org_id: str, path: Path, content_type: str = "application/octet-stream") -> tuple[str, int, bool]:
        """Store a file by content: (sha256, size, already stored)."""
        digest = sha256_file(path)
        key = blob_key(org_id, digest)
        size = path.stat().st_size
        if self.objects.size(key) == size:
            return digest, size, True
        self.objects.put_file(key, path, content_type)
        return digest, size, False

    def put_bytes(self, org_id: str, data: bytes, content_type: str = "application/octet-stream") -> tuple[str, int, bool]:
        digest = hashlib.sha256(data).hexdigest()
        key = blob_key(org_id, digest)
        if self.objects.size(key) == len(data):
            return digest, len(data), True
        self.objects.put(key, data, content_type)
        return digest, len(data), False

    def exists(self, org_id: str, sha256: str) -> bool:
        return self.objects.size(blob_key(org_id, sha256)) is not None

    def open(self, org_id: str, sha256: str) -> IO[bytes]:
        return self.objects.open(blob_key(org_id, sha256))

    def read(self, org_id: str, sha256: str) -> bytes:
        return self.objects.get(blob_key(org_id, sha256))

    def delete(self, org_id: str, sha256: str) -> None:
        self.objects.delete(blob_key(org_id, sha256))

    @contextmanager
    def local_path(self, org_id: str, sha256: str, progress: Callable[[int, int | None], None] | None = None) -> Iterator[Path]:
        """The blob as a local file (readers need a path). S3 blobs are cached by digest, so a copy can't go stale.

        ``progress(done, total)`` is told the bytes copied so far when the blob has to be fetched.
        """
        key = blob_key(org_id, sha256)
        root = getattr(self.objects, "root", None)
        if isinstance(root, Path):
            yield root / key
            return
        cached = _cache_dir() / org_id / sha256
        if not cached.is_file():
            cached.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=cached.parent)
            total = self.objects.size(key) if hasattr(self.objects, "size") else None
            with os.fdopen(fd, "wb") as out, self.objects.open(key) as src:
                done = 0
                while chunk := src.read(CHUNK):
                    out.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
            if sha256_file(Path(tmp)) != sha256:
                os.unlink(tmp)
                raise BlobError(f"blob {sha256[:12]} failed its checksum on download", 500)
            os.replace(tmp, cached)
        yield cached

    # -- signed download URLs --------------------------------------------------------------------
    def _secret(self) -> bytes:
        return self.store.meta_setdefault("blob_url_secret", secrets.token_urlsafe(48)).encode()

    def sign(self, org_id: str, sha256: str, filename: str, ttl_s: int = DEFAULT_URL_TTL_S, content_type: str = "application/octet-stream") -> dict[str, Any]:
        ttl_s = max(1, min(int(ttl_s), MAX_URL_TTL_S))
        key = blob_key(org_id, sha256)
        expires = int(time.time()) + ttl_s
        native = self.objects.presign(key, ttl_s, filename)
        if native:
            return {"url": native, "expires": expires}
        claims = {"o": org_id, "k": key, "e": expires, "f": filename, "t": content_type}
        body = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode()).decode().rstrip("=")
        mac = base64.urlsafe_b64encode(hmac.new(self._secret(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
        return {"url": f"/v1/blobs/{body}.{mac}", "expires": expires}

    def verify(self, token: str) -> dict[str, Any]:
        """The claims of a valid, unexpired token; BlobError(404) otherwise (no hint which check failed)."""
        try:
            body, mac = token.split(".", 1)
            want = base64.urlsafe_b64encode(hmac.new(self._secret(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
            if not hmac.compare_digest(want, mac):
                raise ValueError("bad signature")
            claims: dict[str, Any] = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            if int(claims["e"]) < time.time():
                raise ValueError("expired")
            if not str(claims["k"]).startswith(f"blobs/{claims['o']}/"):
                raise ValueError("key outside its org")
            return claims
        except (ValueError, KeyError, TypeError) as exc:
            raise BlobError("This download link is invalid or has expired.", 404) from exc
