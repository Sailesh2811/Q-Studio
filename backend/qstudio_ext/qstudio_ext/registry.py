"""The update and extension registry: static, signed files a publisher puts on any web server or folder.

Layout under the configured address (``network.update_url``)::

    <channel>/studio.json         signed: the latest Studio release of the channel (UPDATES.md)
    <channel>/index.json          signed: every extension and its versions (REGISTRY.md)
    studio/<file>                 Studio installers (.deb, .exe)
    extensions/<id>-<version>.qext

A signed file is ``{"signed": {...}, "signature": {"alg": "ed25519", "key_id", "signature"}}``; the signature
covers ``DOCUMENT_PREFIX`` + the canonical JSON of ``signed`` (sorted keys, no spaces, UTF-8). It must come
from a key in ``config/extension-keys.json``. Every artifact is listed with its size and sha256 and checked
after download.

Requests: a plain GET, with a fixed User-Agent and nothing that identifies the person or the computer (no
version, no id, no cookie). Allowed addresses: ``https://``, ``file://``, and ``http://`` on the loopback
only (a test registry). Nothing here runs unless the person set an address and left the switch on.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import trust

USER_AGENT = "QauliumStudio-Updater"
TIMEOUT_S = 30
MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
STUDIO_KIND = "qaulium-studio-update/v1"
INDEX_KIND = "qaulium-extension-index/v1"
_LOOPBACK = re.compile(r"^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?(/|$)")


class RegistryError(RuntimeError):
    """``code``: off | address | network | signature | format | hash | space | size; the message says why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_document(payload: dict[str, Any], private_key_pem: bytes) -> dict[str, Any]:
    return {"signed": payload, "signature": trust.sign_bytes(trust.DOCUMENT_PREFIX + canonical(payload), private_key_pem)}


def verify_document(doc: Any, kind: str) -> tuple[dict[str, Any], trust.Key]:
    if not isinstance(doc, dict) or not isinstance(doc.get("signed"), dict) or not isinstance(doc.get("signature"), dict):
        raise RegistryError("format", "not a signed registry document")
    sig = doc["signature"]
    if sig.get("alg") != "ed25519":
        raise RegistryError("signature", f"signature algorithm {sig.get('alg')!r} is not ed25519")
    try:
        raw = base64.b64decode(str(sig.get("signature")), validate=True)
    except ValueError as exc:
        raise RegistryError("signature", "the signature cannot be read") from exc
    key = trust.verify_bytes(trust.DOCUMENT_PREFIX + canonical(doc["signed"]), str(sig.get("key_id")), raw)
    if key is None:
        known = sig.get("key_id") in {k.key_id for k in trust.trusted()}
        raise RegistryError("signature", "the signature does not match the document" if known else f"signed with a key this build does not trust ({sig.get('key_id')})")
    if doc["signed"].get("kind") != kind:
        raise RegistryError("format", f"expected a {kind} document, got {doc['signed'].get('kind')!r}")
    return doc["signed"], key


def check_address(base: str) -> str:
    base = base.strip()
    if not base:
        raise RegistryError("off", "no update address is set (Settings → Network)")
    if not (base.startswith(("https://", "file://")) or _LOOPBACK.match(base)):
        raise RegistryError("address", "the update address must be https://, file:// or http:// on this computer")
    return base.rstrip("/") + "/"


def resolve(base: str, rel: str) -> str:
    """An artifact's address: relative paths are under the registry address; absolute ones must be allowed too."""
    url = urllib.parse.urljoin(check_address(base), rel)
    check_address(url.rsplit("/", 1)[0])
    return url


def _open(url: str, headers: dict[str, str] | None = None) -> Any:
    if url.startswith("file://"):
        return open(urllib.request.url2pathname(urllib.parse.urlparse(url).path), "rb")  # noqa: SIM115
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*", **(headers or {})})
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT_S)  # noqa: S310 - the scheme is checked by check_address
    except urllib.error.HTTPError as exc:
        raise RegistryError("network", f"{url}: HTTP {exc.code}") from exc
    except OSError as exc:
        raise RegistryError("network", f"{url}: {exc}") from exc


def fetch_json(base: str, rel: str) -> Any:
    url = resolve(base, rel)
    try:
        with _open(url) as r:
            data = r.read(MAX_DOCUMENT_BYTES + 1)
    except FileNotFoundError as exc:
        raise RegistryError("network", f"{url}: not found") from exc
    except RegistryError:
        raise
    except OSError as exc:
        raise RegistryError("network", f"{url}: {exc}") from exc
    if len(data) > MAX_DOCUMENT_BYTES:
        raise RegistryError("size", f"{url} is larger than {MAX_DOCUMENT_BYTES:,} bytes")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise RegistryError("format", f"{url} is not JSON: {exc}") from exc


def studio_release(base: str, channel: str) -> dict[str, Any]:
    signed, key = verify_document(fetch_json(base, f"{channel}/studio.json"), STUDIO_KIND)
    if signed.get("channel") != channel:
        raise RegistryError("format", f"the manifest is for the {signed.get('channel')!r} channel, not {channel!r}")
    return {**signed, "signed_by": key.key_id}


def extension_index(base: str, channel: str) -> dict[str, Any]:
    signed, key = verify_document(fetch_json(base, f"{channel}/index.json"), INDEX_KIND)
    if signed.get("channel") != channel:
        raise RegistryError("format", f"the index is for the {signed.get('channel')!r} channel, not {channel!r}")
    return {**signed, "signed_by": key.key_id}


def download(url: str, dest: Path, *, size: int, sha256: str, progress: Callable[[int, int], None] | None = None, free_bytes: Callable[[Path], int] | None = None) -> Path:
    """Download ``url`` to ``dest``: resumes a ``.part`` file, checks free space first and the hash after.

    The finished file appears at ``dest`` only once its size and sha256 match; a mismatch deletes the
    partial file and raises, so a bad download is never kept or used.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    free = (free_bytes or (lambda p: shutil.disk_usage(p).free))(dest.parent)
    need = size - have
    if free < need + 64 * 1024 * 1024:  # leave room for the install itself
        raise RegistryError("space", f"not enough free space in {dest.parent}: {need:,} bytes needed and 64 MB to spare, {free:,} free")
    if have < size:
        headers = {"Range": f"bytes={have}-"} if have else {}
        with _open(url, headers) as r:
            status = getattr(r, "status", 200)
            if have and status != 206:  # the server ignored the range: start again
                have = 0
                mode = "wb"
            else:
                mode = "ab" if have else "wb"
            with open(part, mode) as f:
                while True:
                    chunk = r.read(1024 * 256)
                    if not chunk:
                        break
                    have += len(chunk)
                    if have > size:
                        f.close()
                        part.unlink(missing_ok=True)
                        raise RegistryError("size", f"{url} is larger than the {size:,} bytes the manifest lists")
                    f.write(chunk)
                    if progress:
                        progress(have, size)
    if part.stat().st_size != size:
        raise RegistryError("network", f"the download stopped at {part.stat().st_size:,} of {size:,} bytes; it resumes from there next time")
    digest = hashlib.sha256()
    with open(part, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != sha256:
        part.unlink()
        raise RegistryError("hash", f"the downloaded file does not match its sha256 in the signed manifest (got {digest.hexdigest()[:16]}…); it was deleted")
    os.replace(part, dest)
    return dest


def contribution_kinds(entry: dict[str, Any]) -> list[str]:
    """The contribution kinds an index entry advertises (``commands``, ``themes``, ...), sorted.

    Read from ``contributes`` on the entry or on its latest version, as a list of kinds or an object keyed by
    kind. An index that carries neither gives ``[]``: nothing is guessed.
    """
    versions = entry.get("versions")
    latest = versions[-1] if isinstance(versions, list) and versions and isinstance(versions[-1], dict) else {}
    for raw in (entry.get("contributes"), latest.get("contributes")):
        if isinstance(raw, dict):
            return sorted(str(k) for k, v in raw.items() if v)
        if isinstance(raw, list):
            return sorted({str(k) for k in raw})
    return []


def search_text(entry: dict[str, Any]) -> str:
    """Lower-case text the registry search matches: id, name, publisher, description, categories."""
    cats = entry.get("categories")
    parts = [entry.get("id"), entry.get("displayName"), entry.get("publisher"), entry.get("description"), *(cats if isinstance(cats, list) else [])]
    return " ".join(str(p) for p in parts if p).lower()
