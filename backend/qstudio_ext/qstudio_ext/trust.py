"""The publisher keys this build of Qaulium Studio accepts (Ed25519): for extension packages, the extension
registry index and Studio's own update manifests.

The public keys live in ``config/extension-keys.json`` (``[{"key_id", "publisher", "public_key"}]``, the
public key as base64 of its 32 raw bytes). The file ships **empty**: no production key has been made, so
until the publisher adds theirs at release (docs/extensions/AUTHORING.md) a signed package is refused as
"signed with an unknown key". Private keys are never in the repository; ``scripts/publish`` takes the key
file as an argument.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
KEYS_FILE = _ROOT / "config" / "extension-keys.json"
SIGNED_PREFIX = b"qaulium-qext-v1\n"


@dataclass(frozen=True)
class Key:
    key_id: str
    publisher: str
    public_key: bytes


def key_id(public_key: bytes) -> str:
    return hashlib.sha256(public_key).hexdigest()[:16]


_override: list[Key] | None = None


def trusted() -> list[Key]:
    if _override is not None:
        return list(_override)
    try:
        rows = json.loads(KEYS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    out = []
    for r in rows:
        raw = base64.b64decode(r["public_key"])
        if len(raw) != 32 or key_id(raw) != r["key_id"]:
            raise ValueError(f"{KEYS_FILE}: key {r.get('key_id')!r} is malformed or its id does not match it")
        out.append(Key(r["key_id"], r.get("publisher", ""), raw))
    return out


def use_keys(keys: list[Key] | None) -> None:
    """Tests only: accept exactly these keys (None: the shipped file again)."""
    global _override
    _override = keys


#: What a registry document's signature covers: this prefix, then the canonical JSON of the document.
DOCUMENT_PREFIX = b"qaulium-registry-v1\n"


def verify_bytes(message: bytes, key: str, signature: bytes) -> Key | None:
    """The trusted key ``key`` if it made ``signature`` over ``message``, else None."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    for k in trusted():
        if k.key_id != key:
            continue
        try:
            Ed25519PublicKey.from_public_bytes(k.public_key).verify(signature, message)
            return k
        except InvalidSignature:
            return None
    return None


def verify(contents_hash: str, key: str, signature: bytes) -> Key | None:
    """The trusted key that made ``signature`` over ``contents_hash`` (a package), or None."""
    return verify_bytes(SIGNED_PREFIX + contents_hash.encode(), key, signature)


def sign_bytes(message: bytes, private_key_pem: bytes) -> dict[str, str]:
    """A signature document for ``message`` (publishing tool and tests; never at run time)."""
    from cryptography.hazmat.primitives import serialization

    priv = serialization.load_pem_private_key(private_key_pem, password=None)
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    sig = priv.sign(message)  # type: ignore[call-arg]
    return {"alg": "ed25519", "key_id": key_id(pub), "signature": base64.b64encode(sig).decode()}


def sign(contents_hash: str, private_key_pem: bytes) -> dict[str, str]:
    """The SIGNATURE document of a package whose content manifest hashes to ``contents_hash``."""
    return sign_bytes(SIGNED_PREFIX + contents_hash.encode(), private_key_pem)


def public_key_entry(private_key_pem: bytes, publisher: str) -> dict[str, str]:
    """The line to add to config/extension-keys.json for a key (the public half only)."""
    from cryptography.hazmat.primitives import serialization

    priv = serialization.load_pem_private_key(private_key_pem, password=None)
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {"key_id": key_id(pub), "publisher": publisher, "public_key": base64.b64encode(pub).decode()}
