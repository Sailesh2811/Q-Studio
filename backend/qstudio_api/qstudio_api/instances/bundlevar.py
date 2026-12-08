"""A workflow bundle carried in environment variables (gzip + base64), for drivers without image builds.

The ``local-docker`` driver bakes ``bundle.json`` into a per-version image. The
``railway`` driver runs one published runtime image for every instance and
hands each one its bundle as two service variables:

* ``QSTUDIO_INSTANCE_BUNDLE_B64``: ``base64(gzip(json))`` of the bundle;
* ``QSTUDIO_INSTANCE_BUNDLE_SHA256``: the SHA-256 of the JSON, checked on load.

The instance runtime (``runtime.py``) reads these when they are set, before
falling back to the file. Nothing here talks to the network.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import json
from collections.abc import Mapping
from typing import Any

B64_VAR = "QSTUDIO_INSTANCE_BUNDLE_B64"
SHA_VAR = "QSTUDIO_INSTANCE_BUNDLE_SHA256"


class BundleError(ValueError):
    pass


def encode(bundle: dict[str, Any]) -> tuple[str, str]:
    """``(base64 text, sha256 of the JSON)``; deterministic for the same bundle."""
    raw = json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()
    # mtime=0: the same bundle always encodes to the same text (re-apply compares it).
    packed = gzip.compress(raw, compresslevel=9, mtime=0)
    return base64.b64encode(packed).decode("ascii"), hashlib.sha256(raw).hexdigest()


def decode(text: str, sha256: str | None = None) -> dict[str, Any]:
    try:
        raw = gzip.decompress(base64.b64decode(text.encode("ascii"), validate=True))
    except (binascii.Error, OSError, EOFError, UnicodeEncodeError) as exc:
        raise BundleError(f"{B64_VAR} is not gzip+base64 ({type(exc).__name__})") from exc
    if sha256 and hashlib.sha256(raw).hexdigest() != sha256:
        raise BundleError(f"{B64_VAR} does not match {SHA_VAR} (the bundle was changed or truncated)")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise BundleError(f"{B64_VAR} does not hold a JSON object")
    return doc


def sha_of(text: str) -> str:
    """The SHA-256 of the JSON inside an encoded bundle."""
    try:
        return hashlib.sha256(gzip.decompress(base64.b64decode(text.encode("ascii"), validate=True))).hexdigest()
    except (binascii.Error, OSError, EOFError, UnicodeEncodeError) as exc:
        raise BundleError(f"{B64_VAR} is not gzip+base64 ({type(exc).__name__})") from exc


def from_env(env: Mapping[str, str]) -> dict[str, Any] | None:
    """The bundle from the variables, or ``None`` when they are not set."""
    text = env.get(B64_VAR)
    if not text:
        return None
    return decode(text, env.get(SHA_VAR) or None)
