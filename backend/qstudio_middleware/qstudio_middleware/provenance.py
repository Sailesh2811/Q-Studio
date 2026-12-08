"""Provenance bundles (docs/middleware/PLAN.md §5, decision Q11; format in docs/middleware/PROVENANCE.md).

A bundle is a manifest plus content-addressed objects. The manifest lists every
entry's SHA-256, size and media type, the run's metadata, and ``manifest_hash``:
the SHA-256 of the RFC 8785 (JCS) canonical manifest without ``manifest_hash``
and ``signature``. An optional Ed25519 signature covers that hash. Verification
fails closed: anything not provably intact and signed by a known key is
``failed`` or ``unsigned``, never ``verified``.

Pure library: no server, store or clock access except the ``created``/``signed_at`` defaults.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import math
import qstudio_config
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

FORMAT = "qstudio.provenance"
VERSION = 1
ALG = "Ed25519"
ENV_KEY = "QSTUDIO_PROVENANCE_SIGNING_KEY"
ENV_KEY_ID = "QSTUDIO_PROVENANCE_SIGNING_KEY_ID"
ENV_VERIFY_KEYS = "QSTUDIO_PROVENANCE_VERIFY_KEYS"
JSON_MEDIA = "application/json"
BINARY_MEDIA = "application/octet-stream"
#: Keys of the manifest that ``manifest_hash`` does not cover.
UNHASHED = ("manifest_hash", "signature")
Status = Literal["verified", "unsigned", "failed"]


class ProvenanceError(ValueError):
    """A bundle cannot be built, signed or read."""


class CanonicalError(ProvenanceError):
    """A value is not I-JSON (NaN, Infinity, a lone surrogate, an unsupported type)."""


class SecretFound(ProvenanceError):
    """A value that looks like a credential is in the bundle. The message names where, never the value."""


class BundleError(ProvenanceError):
    """An archive is malformed or an object does not match its hash."""


# --- RFC 8785 canonical JSON -------------------------------------------------------------

_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _string(s: str) -> str:
    out = []
    for ch in s:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ch < " ":
            out.append(f"\\u{ord(ch):04x}")
        elif "\ud800" <= ch <= "\udfff":
            raise CanonicalError("string has a lone surrogate (not I-JSON)")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _number(x: float) -> str:
    """ECMAScript Number::toString (RFC 8785 §3.2.2.3) from Python's shortest round-trip repr."""
    if math.isnan(x) or math.isinf(x):
        raise CanonicalError("NaN and Infinity are not JSON")
    if x == 0:
        return "0"  # also -0
    sign = "-" if x < 0 else ""
    _, digits_t, exp = Decimal(repr(abs(x))).as_tuple()
    digits = "".join(map(str, digits_t)).rstrip("0")
    assert isinstance(exp, int)
    exp += len(digits_t) - len(digits)  # value = int(digits) * 10**exp
    k = len(digits)
    n = k + exp  # value = 0.digits * 10**n
    if k <= n <= 21:
        body = digits + "0" * (n - k)
    elif 0 < n <= 21:
        body = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        body = "0." + "0" * -n + digits
    else:
        e = n - 1
        body = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + body


def _canon(v: Any) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        if abs(v) <= 2**53:
            return str(v)
        text = _number(float(v))
        # exact doubles, and the canonical text of a big double read back as an int, keep their meaning
        if float(v) != v and text != str(v):
            raise CanonicalError(f"integer {v} is not exactly representable as an IEEE 754 double")
        return text
    if isinstance(v, float):
        return _number(v)
    if isinstance(v, str):
        return _string(v)
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(_canon(i) for i in v) + "]"
    if isinstance(v, Mapping):
        if not all(isinstance(k, str) for k in v):
            raise CanonicalError("object keys must be strings")
        for k in v:
            _string(k)  # reject lone surrogates before sorting
        keys = sorted(v, key=lambda k: k.encode("utf-16-be"))  # UTF-16 code unit order
        return "{" + ",".join(_string(k) + ":" + _canon(v[k]) for k in keys) + "}"
    raise CanonicalError(f"{type(v).__name__} is not a JSON value")


def canonicalize(value: Any) -> bytes:
    """The RFC 8785 canonical UTF-8 bytes of a JSON value."""
    return _canon(value).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_hash(value: Any) -> str:
    """SHA-256 (hex) of the canonical form of a JSON value."""
    return sha256_hex(canonicalize(value))


# --- secret scan --------------------------------------------------------------------------

#: Normalized key names (lowercase, ``_``/``-``/``.`` removed) ending with one of these hold credentials.
SECRET_KEY_SUFFIXES = (
    "token", "apikey", "secret", "password", "passwd", "authorization", "privatekey", "servicerole",
    "servicerolekey", "credential", "credentials", "accesskey", "secretkey", "signingkey", "bearer", "cookie",
)
#: (pattern, filtered): a filtered match that is a lowercase snake_case identifier (``qsp_angles_for_x``) is code, not a key.
_SECRET_VALUES: tuple[tuple[re.Pattern[str], bool], ...] = (
    (re.compile(r"\bqs[pka]_[A-Za-z0-9_-]{32,}"), True),  # Studio personal, instance and platform keys
    (re.compile(r"\b(?:sk|gsk)[-_][A-Za-z0-9_-]{20,}"), True),  # common hosted-API key shapes
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"), True),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), False),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), False),  # JWT
    (re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"), False),
)
_IDENTIFIER = re.compile(r"[a-z0-9_-]*")


def _secret_value(s: str) -> bool:
    return any(not filtered or not _IDENTIFIER.fullmatch(m.group()) for rx, filtered in _SECRET_VALUES for m in rx.finditer(s))


def _norm(key: str) -> str:
    return re.sub(r"[_\-.\s]", "", key.lower())


def scan_secrets(value: Any, where: str = "$") -> None:
    """Raise :class:`SecretFound` if a JSON value has a credential-named key or a credential-shaped string."""
    if isinstance(value, Mapping):
        for k, v in value.items():
            path = f"{where}.{k}"
            if _norm(str(k)).endswith(SECRET_KEY_SUFFIXES) and v not in (None, "", {}, []) and not isinstance(v, (bool, int, float)):
                raise SecretFound(f"{path}: the key name looks like a credential")
            if _secret_value(str(k)):
                raise SecretFound(f"{where}: a key looks like a credential")
            scan_secrets(v, path)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            scan_secrets(v, f"{where}[{i}]")
    elif isinstance(value, str) and _secret_value(value):
        raise SecretFound(f"{where}: the value looks like a credential")


def _scan_bytes(data: bytes, where: str) -> None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return  # binary (QPY and such): nothing a text pattern can say
    if _secret_value(text):
        raise SecretFound(f"{where}: the content looks like it holds a credential")


# --- manifest -----------------------------------------------------------------------------


def entry_bytes(value: Any) -> bytes:
    """An entry's stored bytes: ``bytes`` as given, any JSON value as its canonical form."""
    return bytes(value) if isinstance(value, (bytes, bytearray, memoryview)) else canonicalize(value)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_manifest(manifest: Mapping[str, Any]) -> str:
    """The manifest hash: canonical SHA-256 of the manifest without ``manifest_hash`` and ``signature``."""
    return canonical_hash({k: v for k, v in manifest.items() if k not in UNHASHED})


def build_manifest(
    entries: Mapping[str, Any],
    meta: Mapping[str, Any],
    *,
    run_id: str,
    created: str | None = None,
    media_types: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """An unsigned manifest for ``entries`` (name -> bytes or JSON value). Refuses anything secret-shaped.

    ``meta`` is the caller's record (spec version, IR / policy / profile hashes, recipe, library
    versions, seeds, ``checks_off``, ...); it must be JSON. ``created`` defaults to now (UTC).
    """
    if not isinstance(run_id, str) or not run_id:
        raise ProvenanceError("run_id is a non-empty string")
    scan_secrets(dict(meta), "meta")
    scan_secrets(run_id, "run_id")
    listed: dict[str, dict[str, Any]] = {}
    for name, value in entries.items():
        if not isinstance(name, str) or not name:
            raise ProvenanceError("entry names are non-empty strings")
        scan_secrets(name, "entries")
        is_bytes = isinstance(value, (bytes, bytearray, memoryview))
        if is_bytes:
            _scan_bytes(bytes(value), f"entries[{name!r}]")
        else:
            scan_secrets(value, f"entries[{name!r}]")
        data = entry_bytes(value)
        media = (media_types or {}).get(name) or (BINARY_MEDIA if is_bytes else JSON_MEDIA)
        listed[name] = {"sha256": sha256_hex(data), "bytes": len(data), "media_type": media}
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "version": VERSION,
        "run_id": run_id,
        "created": created or _now(),
        "meta": json.loads(canonicalize(dict(meta))),  # a canonical, detached copy
        "entries": listed,
    }
    manifest["manifest_hash"] = hash_manifest(manifest)
    manifest["signature"] = None
    return manifest


# --- signing ------------------------------------------------------------------------------


def _b64(text: str, size: int, what: str) -> bytes:
    try:
        raw = base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError, AttributeError) as exc:
        raise ProvenanceError(f"{what} is not base64") from exc
    if len(raw) != size:
        raise ProvenanceError(f"{what} must be {size} raw bytes, got {len(raw)}")
    return raw


def _signed_message(manifest_hash: str, key_id: str, signed_at: str) -> bytes:
    """What the signature covers: the manifest hash bound to the algorithm, key id and time."""
    return canonicalize({"alg": ALG, "key_id": key_id, "manifest_hash": manifest_hash, "signed_at": signed_at})


def sign(manifest: Mapping[str, Any], env: Mapping[str, str] = qstudio_config.environ, *, signed_at: str | None = None) -> dict[str, Any]:
    """A copy of ``manifest`` with an Ed25519 ``signature`` block, or ``signature: None`` (unsigned) when no key is set.

    A set but malformed key, or a key without a key id, is an error (never a silent unsigned bundle).
    """
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    out = json.loads(canonicalize(dict(manifest)))
    if out.get("manifest_hash") != hash_manifest(out):
        raise ProvenanceError("manifest_hash does not match the manifest; refusing to sign")
    secret = (env.get(ENV_KEY) or "").strip()
    if not secret:
        out["signature"] = None
        return out
    key_id = (env.get(ENV_KEY_ID) or "").strip()
    if not key_id:
        raise ProvenanceError(f"{ENV_KEY} is set but {ENV_KEY_ID} is not")
    key = Ed25519PrivateKey.from_private_bytes(_b64(secret, 32, ENV_KEY))
    at = signed_at or _now()
    value = key.sign(_signed_message(out["manifest_hash"], key_id, at))
    out["signature"] = {"alg": ALG, "key_id": key_id, "signed_at": at, "value": base64.b64encode(value).decode()}
    return out


@dataclass(frozen=True)
class Verification:
    status: Status
    reason: str
    key_id: str | None = None
    manifest_hash: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "verified"


def _verify_keys(env: Mapping[str, str]) -> dict[str, str]:
    raw = env.get(ENV_VERIFY_KEYS)
    if not raw:
        return {}
    try:
        keys = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProvenanceError(f"{ENV_VERIFY_KEYS} is not JSON") from exc
    if not isinstance(keys, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in keys.items()):
        raise ProvenanceError(f"{ENV_VERIFY_KEYS} is a JSON object of key id -> base64 public key")
    return keys


def check_entries(manifest: Mapping[str, Any], entries: Mapping[str, Any]) -> str | None:
    """Why ``entries`` do not match the manifest, or None when every one matches by name, size and hash."""
    listed = manifest.get("entries")
    if not isinstance(listed, Mapping):
        return "manifest has no entries table"
    if set(listed) != set(entries):
        missing, extra = sorted(set(listed) - set(entries)), sorted(set(entries) - set(listed))
        return f"entries differ from the manifest (missing {missing}, unlisted {extra})"
    for name, info in listed.items():
        data = entry_bytes(entries[name])
        if not isinstance(info, Mapping) or info.get("bytes") != len(data) or info.get("sha256") != sha256_hex(data):
            return f"entry {name!r} does not match its hash"
    return None


def verify(manifest: Mapping[str, Any], entries: Mapping[str, Any] | None = None, env: Mapping[str, str] = qstudio_config.environ) -> Verification:
    """Check integrity, then the signature. Fails closed; an unsigned bundle is never ``verified``."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    def failed(reason: str, key_id: str | None = None) -> Verification:
        return Verification("failed", reason, key_id, claimed if isinstance(claimed, str) else None)

    claimed = manifest.get("manifest_hash") if isinstance(manifest, Mapping) else None
    if not isinstance(manifest, Mapping) or manifest.get("format") != FORMAT or manifest.get("version") != VERSION:
        return failed("not a provenance manifest of a known version")
    try:
        actual = hash_manifest(manifest)
    except CanonicalError as exc:
        return failed(f"manifest is not canonical JSON: {exc}")
    if claimed != actual:
        return failed("manifest was changed: its hash does not match manifest_hash")
    if entries is not None:
        try:
            problem = check_entries(manifest, entries)
        except CanonicalError as exc:
            problem = f"an entry is not JSON or bytes: {exc}"
        if problem:
            return failed(problem)
    sig = manifest.get("signature")
    if sig is None:
        return Verification("unsigned", "the bundle has no signature (intact, but its origin is not proven)", None, actual)
    if not isinstance(sig, Mapping) or set(sig) != {"alg", "key_id", "signed_at", "value"} or not all(isinstance(sig[k], str) for k in sig):
        return failed("signature block is malformed")
    key_id = sig["key_id"]
    if sig["alg"] != ALG:
        return failed(f"unsupported signature algorithm {sig['alg']!r}", key_id)
    try:
        value = _b64(sig["value"], 64, "signature value")
        keys = _verify_keys(env)
    except ProvenanceError as exc:
        return failed(str(exc), key_id)
    if key_id not in keys:
        return failed(f"unknown key id {key_id!r} (not in {ENV_VERIFY_KEYS})", key_id)
    try:
        public = Ed25519PublicKey.from_public_bytes(_b64(keys[key_id], 32, f"verify key {key_id!r}"))
        public.verify(value, _signed_message(actual, key_id, sig["signed_at"]))
    except ProvenanceError as exc:
        return failed(str(exc), key_id)
    except InvalidSignature:
        return failed(f"signature does not verify with key {key_id!r}", key_id)
    return Verification("verified", f"intact and signed by key {key_id!r}", key_id, actual)


# --- archive ------------------------------------------------------------------------------

MANIFEST_NAME = "manifest.json"
OBJECTS = "objects/"
_EPOCH = (1980, 1, 1, 0, 0, 0)
_HEX64 = re.compile(r"[0-9a-f]{64}")


def _info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=_EPOCH)
    info.compress_type = zipfile.ZIP_STORED  # byte-identical on every platform and zlib build
    info.create_system = 3
    info.external_attr = 0o644 << 16
    return info


def export_bundle(manifest: Mapping[str, Any], entries: Mapping[str, Any]) -> bytes:
    """A deterministic ``.qsbundle`` (zip): ``manifest.json`` then ``objects/<sha256>`` in sorted order."""
    problem = check_entries(manifest, entries)
    if problem or manifest.get("manifest_hash") != hash_manifest(manifest):
        raise BundleError(problem or "manifest_hash does not match the manifest")
    objects = {sha256_hex(d): d for d in (entry_bytes(v) for v in entries.values())}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(_info(MANIFEST_NAME), canonicalize(dict(manifest)))
        for digest in sorted(objects):
            zf.writestr(_info(OBJECTS + digest), objects[digest])
    return buf.getvalue()


def import_bundle(data: bytes, *, max_bytes: int = 1 << 30) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Read a ``.qsbundle``, checking every object's hash and the manifest hash. Does not check the signature (see :func:`verify`)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise BundleError("not a zip archive") from exc
    with zf:
        infos = {i.filename: i for i in zf.infolist()}
        if MANIFEST_NAME not in infos or len(infos) != len(zf.infolist()):
            raise BundleError("archive has no manifest.json, or a name twice")
        if sum(i.file_size for i in infos.values()) > max_bytes:
            raise BundleError(f"archive expands beyond {max_bytes} bytes")
        try:
            manifest = json.loads(zf.read(MANIFEST_NAME), parse_constant=_reject_constant)
            ok_hash = isinstance(manifest, dict) and manifest.get("manifest_hash") == hash_manifest(manifest)
        except (ValueError, UnicodeDecodeError) as exc:  # JSONDecodeError and CanonicalError are ValueErrors
            raise BundleError("manifest.json is not canonical-able JSON") from exc
        if not ok_hash:
            raise BundleError("manifest was changed (or is not a manifest): its hash does not match manifest_hash")
        listed = manifest.get("entries")
        if not isinstance(listed, dict) or not all(
            isinstance(i, dict) and isinstance(i.get("sha256"), str) and _HEX64.fullmatch(i["sha256"]) and isinstance(i.get("bytes"), int) for i in listed.values()
        ):
            raise BundleError("manifest entries are malformed")
        wanted = {i["sha256"]: i for i in listed.values()}
        if set(infos) - {MANIFEST_NAME} != {OBJECTS + h for h in wanted}:
            raise BundleError("archive objects differ from the manifest")
        objects: dict[str, bytes] = {}
        for digest, info in wanted.items():
            zi = infos[OBJECTS + digest]
            if zi.file_size != info.get("bytes"):
                raise BundleError(f"object {digest} has the wrong size")
            blob = zf.read(zi)
            if sha256_hex(blob) != digest:
                raise BundleError(f"object {digest} does not match its hash")
            objects[digest] = blob
    return manifest, {name: objects[info["sha256"]] for name, info in listed.items()}


def _reject_constant(name: str) -> None:
    raise CanonicalError(f"{name} is not JSON")
