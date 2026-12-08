"""Scheduled, encrypted backups of the platform database and Studio's objects; restore, verify and the drill.

Phase 2.5 M6 (DAT-2, DAT-3, DAT-6). Owner targets: RPO 6 h (a backup every ``QSTUDIO_BACKUP_INTERVAL_HOURS``,
default 6; the alert condition when the last successful one is older than ``QSTUDIO_BACKUP_ALERT_HOURS``, default
8) and RTO 4 h (measured by the restore drill, ``docs/release/BACKUP_RESTORE.md``).

What one backup holds, at the destination (``QSTUDIO_BACKUP_S3_*``: a bucket that is not Studio's own; or, off
production, ``QSTUDIO_BACKUP_DIR``), under ``QSTUDIO_BACKUP_PREFIX`` (default ``qstudio-backups/``):

* ``runs/<id>/started.json``: written first (a backup in progress; the pruner leaves its objects alone);
* ``runs/<id>/database.enc``: the database, encrypted. PostgreSQL: ``pg_dump --format=custom`` of a snapshot
  exported from the transaction that counted the rows (so the counts in the manifest are the dump's); SQLite: a
  consistent copy with the backup API;
* ``runs/<id>/objects.enc``: the object index, encrypted: every key under the backed-up prefixes (default
  ``blobs``, ``results``, ``compile``, ``uploads``) with its size, change fingerprint (S3 ETag, or the local
  file's mtime) and sha256;
* ``objects/<sha[:2]>/<sha256>``: each distinct object content, encrypted once and shared by every backup that
  holds it. A backup is **incremental**: a key whose size and fingerprint match the previous backup's index is
  not read again;
* ``runs/<id>/manifest.json``: written last (a backup without one is incomplete): sha256 and sizes of the
  plaintext and the ciphertext, the schema version of every namespace, rows per table, the Batteries ledger's row
  count and sum per org, object counts and bytes, the key id, the timestamps, the release, and an HMAC of all of
  it under the backup key (so a manifest edited at the destination is refused).

Encryption is envelope encryption with the AES-256-GCM primitive the secret vault uses (``vault.py``) and its key
helpers (``secret_keys.decode`` / ``kid``): every file gets a random data key, sealed under ``QSTUDIO_BACKUP_KEY``
(32 random bytes, base64; ``QSTUDIO_BACKUP_KEY_PREVIOUS`` keeps older keys readable after a rotation), and is
written in 1 MiB chunks, each sealed with its index and an end marker as associated data (a truncated, reordered
or edited file does not decrypt). **Without the backup key, no backup can be read**: keep it in the password
manager, apart from ``QSTUDIO_SECRET_KEY`` (production refuses the same value for both).

Retention (``prune``): every backup of the last ``QSTUDIO_BACKUP_KEEP_ALL_HOURS`` (48), then the newest of each UTC
day for ``QSTUDIO_BACKUP_KEEP_DAILY_DAYS`` (14), then the newest of each ISO week for
``QSTUDIO_BACKUP_KEEP_WEEKLY_WEEKS`` (8); the newest complete backup is never removed. Object contents no kept
backup refers to are then deleted. A deleted or purged account therefore leaves the backups when the last backup
taken before its deletion ages out (at most 8 weeks and a few days with the defaults).

    qstudio backup run | list | status | verify <id|latest> | restore <id|latest> --into DIR | prune | drill

Restore writes into a **scratch** directory by default. It replaces live data only with ``--target-db`` (and,
for objects, ``--target-objects primary``) **and** ``--confirm-overwrite-live``.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import hmac
import json
import logging
import os
import qstudio_config
import secrets as _random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import secret_keys

log = logging.getLogger("qstudio.backup")

KEY_ENV = "QSTUDIO_BACKUP_KEY"
KEY_PREVIOUS_ENV = "QSTUDIO_BACKUP_KEY_PREVIOUS"
DEFAULT_PREFIX = "qstudio-backups/"
DEFAULT_OBJECT_PREFIXES = ("blobs", "results", "compile", "uploads")
#: Seconds between the scheduler's looks (is a backup due? is the last one stale?).
LOOK_S = 300.0
#: meta keys: the last successful backup and the last attempt (JSON).
META_LAST = "backup:last_success"
META_ATTEMPT = "backup:last_attempt"
#: When something first looked for a backup in this database (the scheduler's start, /health, the alert probe):
#: the startup grace counts from here while no successful backup exists (owner decision 6). Set once, never moved.
META_SINCE = "backup:first_looked"
#: How long a backup is waited for after a fresh deploy before ``backup-stale`` fires (QSTUDIO_BACKUP_STARTUP_GRACE_MIN).
STARTUP_GRACE_MIN = 30.0
#: Seconds an unfinished backup (started.json, no manifest) is left alone by the pruner.
INCOMPLETE_GRACE_S = 24 * 3600
FORMAT = 1
MAGIC = b"QSB1"
CHUNK = 1024 * 1024
#: Tables whose row counts are runtime state, not data: the leader lock and backup bookkeeping live in ``meta``.
VOLATILE_TABLES = ("meta",)


class BackupError(RuntimeError):
    """A backup, restore or verification could not be done (the message says why)."""


# -- configuration -------------------------------------------------------------------------------------------


def _env(name: str, default: str = "") -> str:
    return (qstudio_config.environ.get(name) or default).strip()


def _float(name: str, default: float) -> float:
    raw = _env(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise BackupError(f"{name} is {raw!r}, not a number") from exc
    if value < 0:
        raise BackupError(f"{name} must not be negative")
    return value


def enabled_switch() -> bool:
    return _env("QSTUDIO_BACKUP", "on").lower() not in ("0", "off", "false", "no")


def interval_s() -> float:
    return _float("QSTUDIO_BACKUP_INTERVAL_HOURS", 6.0) * 3600


def alert_after_s() -> float:
    return _float("QSTUDIO_BACKUP_ALERT_HOURS", 8.0) * 3600


def startup_grace_s() -> float:
    try:
        return _float("QSTUDIO_BACKUP_STARTUP_GRACE_MIN", STARTUP_GRACE_MIN) * 60
    except BackupError:
        return STARTUP_GRACE_MIN * 60


@dataclass(frozen=True)
class Retention:
    keep_all_hours: float = 48.0
    daily_days: float = 14.0
    weekly_weeks: float = 8.0

    @classmethod
    def from_env(cls) -> Retention:
        return cls(_float("QSTUDIO_BACKUP_KEEP_ALL_HOURS", 48.0), _float("QSTUDIO_BACKUP_KEEP_DAILY_DAYS", 14.0), _float("QSTUDIO_BACKUP_KEEP_WEEKLY_WEEKS", 8.0))


def object_prefixes() -> tuple[str, ...]:
    raw = _env("QSTUDIO_BACKUP_OBJECT_PREFIXES")
    if not raw:
        return DEFAULT_OBJECT_PREFIXES
    return tuple(p.strip().strip("/") for p in raw.split(",") if p.strip().strip("/"))


def keys() -> list[tuple[str, bytes]]:
    """(key id, key) of every backup key that may read: ``QSTUDIO_BACKUP_KEY`` first, then the previous ones."""
    out: list[tuple[str, bytes]] = []
    cur = _env(KEY_ENV)
    if cur:
        out.append((secret_keys.kid(cur), _decode_key(cur, KEY_ENV)))
    for part in _env(KEY_PREVIOUS_ENV).split(","):
        part = part.strip()
        if part and part != cur:
            out.append((secret_keys.kid(part), _decode_key(part, KEY_PREVIOUS_ENV)))
    return out


def _decode_key(raw: str, name: str) -> bytes:
    try:
        return secret_keys.decode(raw, name)
    except ValueError as exc:
        raise BackupError(str(exc)) from exc


def current_key() -> tuple[str, bytes]:
    cur = _env(KEY_ENV)
    if not cur:
        raise BackupError(f"backups are encrypted and {KEY_ENV} is not set (32 random bytes, base64; keep it apart from QSTUDIO_SECRET_KEY)")
    return secret_keys.kid(cur), _decode_key(cur, KEY_ENV)


def _norm_endpoint(url: str) -> str:
    p = urlsplit(url.strip())
    host = (p.hostname or url).lower()
    port = p.port or (443 if p.scheme == "https" else 80 if p.scheme == "http" else None)
    return f"{host}:{port}"


def same_bucket_problem(env: dict[str, str] | None = None) -> str | None:
    """Why the configured destination is not separate from the primary store (None when it is)."""
    e = dict(qstudio_config.environ if env is None else env)
    b_ep, b_bucket = (e.get("QSTUDIO_BACKUP_S3_ENDPOINT") or "").strip(), (e.get("QSTUDIO_BACKUP_S3_BUCKET") or "").strip()
    p_ep, p_bucket = (e.get("QSTUDIO_S3_ENDPOINT") or "").strip(), (e.get("QSTUDIO_S3_BUCKET") or "").strip()
    if b_bucket and p_bucket and b_bucket == p_bucket and _norm_endpoint(b_ep or p_ep) == _norm_endpoint(p_ep or b_ep):
        return f"the backup bucket {b_bucket!r} is Studio's own bucket (QSTUDIO_S3_BUCKET at the same endpoint): a backup must live apart from what it protects"
    if b_bucket and b_bucket == _system_bucket() and p_ep and _norm_endpoint(b_ep or p_ep) == _norm_endpoint(p_ep):
        return f"the backup bucket {b_bucket!r} is Storage's system bucket: a backup must live apart from what it protects"
    b_dir = (e.get("QSTUDIO_BACKUP_DIR") or "").strip()
    if b_dir and not b_bucket:
        objects_dir = Path(e.get("QSTUDIO_OBJECTS_DIR") or Path.home() / ".qstudio" / "objects").expanduser().resolve()
        d = Path(b_dir).expanduser().resolve()
        if d == objects_dir or objects_dir in d.parents or d in objects_dir.parents:
            return f"QSTUDIO_BACKUP_DIR {d} overlaps the object directory {objects_dir}: a backup must live apart from what it protects"
    return None


def _system_bucket() -> str:
    return "qs-system-objects"


def configured() -> bool:
    return bool(_env("QSTUDIO_BACKUP_S3_BUCKET") or _env("QSTUDIO_BACKUP_DIR"))


def prefix() -> str:
    p = _env("QSTUDIO_BACKUP_PREFIX", DEFAULT_PREFIX).strip("/")
    return (p + "/") if p else ""


def destination() -> Any:
    """The backup destination as an object store (refuses the primary bucket or directory)."""
    from .objects import LocalObjectStore

    if problem := same_bucket_problem():
        raise BackupError(problem)
    bucket = _env("QSTUDIO_BACKUP_S3_BUCKET")
    if bucket:
        return _s3_destination(bucket)
    d = _env("QSTUDIO_BACKUP_DIR")
    if not d:
        raise BackupError("no backup destination: set QSTUDIO_BACKUP_S3_ENDPOINT and QSTUDIO_BACKUP_S3_BUCKET (production) or QSTUDIO_BACKUP_DIR")
    return LocalObjectStore(str(Path(d).expanduser()))


def _s3_destination(bucket: str) -> Any:
    import boto3
    from botocore.config import Config

    from .objects import S3ObjectStore

    style = _env("QSTUDIO_BACKUP_S3_ADDRESSING", "path").lower()
    store = object.__new__(S3ObjectStore)
    store.bucket = bucket
    store.client = boto3.client(
        "s3",
        endpoint_url=_env("QSTUDIO_BACKUP_S3_ENDPOINT") or None,
        aws_access_key_id=_env("QSTUDIO_BACKUP_S3_ACCESS_KEY") or None,
        aws_secret_access_key=_env("QSTUDIO_BACKUP_S3_SECRET_KEY") or None,
        region_name=_env("QSTUDIO_BACKUP_S3_REGION", "us-east-1"),
        config=Config(s3={"addressing_style": style if style in ("path", "virtual", "auto") else "path"}, retries={"max_attempts": 5}),
    )
    return store


# -- envelope encryption (AES-256-GCM, the vault's primitive) ------------------------------------------------


def _wrap_aad(kid: str) -> bytes:
    return b"qstudio-backup-dek:" + kid.encode()


def encrypt_stream(src: IO[bytes], out: IO[bytes], key: tuple[str, bytes]) -> dict[str, Any]:
    """Encrypt ``src`` into ``out``; the plaintext's sha256 and size, and the ciphertext's."""
    kid, kek = key
    dek, wrap_nonce, nonce_prefix = _random.token_bytes(32), _random.token_bytes(12), _random.token_bytes(8)
    header = json.dumps(
        {"v": 1, "kid": kid, "chunk": CHUNK, "np": base64.b64encode(nonce_prefix).decode(), "dek": base64.b64encode(wrap_nonce + AESGCM(kek).encrypt(wrap_nonce, dek, _wrap_aad(kid))).decode()},
        separators=(",", ":"),
    ).encode()
    plain, enc = hashlib.sha256(), hashlib.sha256()
    n_plain = n_enc = 0

    def emit(b: bytes) -> None:
        nonlocal n_enc
        out.write(b)
        enc.update(b)
        n_enc += len(b)

    emit(MAGIC + len(header).to_bytes(4, "big") + header)
    aead, index = AESGCM(dek), 0
    chunk = src.read(CHUNK)
    while True:
        nxt = src.read(CHUNK) if chunk else b""
        final = not nxt
        plain.update(chunk)
        n_plain += len(chunk)
        ct = aead.encrypt(nonce_prefix + index.to_bytes(4, "big"), chunk, header + index.to_bytes(8, "big") + (b"\x01" if final else b"\x00"))
        emit(len(ct).to_bytes(4, "big") + ct)
        if final:
            break
        chunk, index = nxt, index + 1
    return {"sha256": plain.hexdigest(), "bytes": n_plain, "encrypted_sha256": enc.hexdigest(), "encrypted_bytes": n_enc, "key_id": kid}


def _read_exact(src: IO[bytes], n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        part = src.read(n - len(buf))
        if not part:
            break
        buf += part
    return buf


def decrypt_stream(src: IO[bytes], out: IO[bytes], keyring: list[tuple[str, bytes]] | None = None) -> dict[str, Any]:
    """Decrypt what ``encrypt_stream`` wrote; BackupError on a wrong key, an edit, a reordering or a truncation."""
    keyring = keys() if keyring is None else keyring
    if _read_exact(src, 4) != MAGIC:
        raise BackupError("not a Qaulium Studio backup file (bad magic)")
    header = _read_exact(src, int.from_bytes(_read_exact(src, 4), "big"))
    try:
        h = json.loads(header)
        wrapped = base64.b64decode(h["dek"])
        nonce_prefix = base64.b64decode(h["np"])
        kid = str(h["kid"])
    except (ValueError, KeyError, TypeError) as exc:
        raise BackupError("damaged backup header") from exc
    match = [k for i, k in keyring if i == kid]
    if not match:
        raise BackupError(f"this backup is encrypted with backup key id {kid}, which is neither {KEY_ENV} nor in {KEY_PREVIOUS_ENV}")
    try:
        dek = AESGCM(match[0]).decrypt(wrapped[:12], wrapped[12:], _wrap_aad(kid))
    except InvalidTag as exc:
        raise BackupError("the backup's data key does not open with the configured backup key") from exc
    aead, index, digest, size = AESGCM(dek), 0, hashlib.sha256(), 0
    while True:
        raw_len = _read_exact(src, 4)
        if len(raw_len) < 4:
            raise BackupError("the backup file is truncated (no final chunk)")
        ct = _read_exact(src, int.from_bytes(raw_len, "big"))
        nonce = nonce_prefix + index.to_bytes(4, "big")
        for final in (False, True):
            try:
                chunk = aead.decrypt(nonce, ct, header + index.to_bytes(8, "big") + (b"\x01" if final else b"\x00"))
                break
            except InvalidTag:
                chunk = None
        if chunk is None:
            raise BackupError(f"the backup file is damaged or was changed (chunk {index} fails authentication)")
        out.write(chunk)
        digest.update(chunk)
        size += len(chunk)
        if final:
            if src.read(1):
                raise BackupError("the backup file has data after its final chunk")
            return {"sha256": digest.hexdigest(), "bytes": size, "key_id": kid}
        index += 1


def encrypt_file(src: Path, dst: Path, key: tuple[str, bytes]) -> dict[str, Any]:
    with src.open("rb") as fi, dst.open("wb") as fo:
        return encrypt_stream(fi, fo, key)


def _manifest_mac(manifest: dict[str, Any], kek: bytes) -> str:
    body = json.dumps({k: v for k, v in manifest.items() if k != "mac"}, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hmac.new(hmac.new(kek, b"qstudio-backup-manifest-v1", hashlib.sha256).digest(), body, hashlib.sha256).hexdigest()


def check_manifest(manifest: dict[str, Any], keyring: list[tuple[str, bytes]] | None = None) -> None:
    keyring = keys() if keyring is None else keyring
    kid = manifest.get("key_id")
    match = [k for i, k in keyring if i == kid]
    if not match:
        raise BackupError(f"backup {manifest.get('id')} is encrypted with backup key id {kid}, which is not configured ({KEY_ENV} / {KEY_PREVIOUS_ENV})")
    if not hmac.compare_digest(str(manifest.get("mac") or ""), _manifest_mac(manifest, match[0])):
        raise BackupError(f"backup {manifest.get('id')}: its manifest was changed after it was written (HMAC mismatch)")


# -- reading a database's contents (counts, ledger) ----------------------------------------------------------


def _sqlite_tables(db: sqlite3.Connection) -> list[str]:
    return [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def sqlite_facts(path: Path) -> dict[str, Any]:
    """Rows per table, and the ledger's row count and sum per org, of a SQLite file (read-only)."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {t: int(db.execute(f'SELECT COUNT(*) FROM "{t.replace(chr(34), chr(34) * 2)}"').fetchone()[0]) for t in _sqlite_tables(db)}  # noqa: S608
        ledger: dict[str, dict[str, int]] = {}
        if "battery_ledger" in tables:
            for org, n, s in db.execute("SELECT org_id, COUNT(*), COALESCE(SUM(delta), 0) FROM battery_ledger GROUP BY org_id ORDER BY org_id"):
                ledger[str(org)] = {"rows": int(n), "sum": int(s)}
        return {"tables": tables, "ledger": ledger}
    finally:
        db.close()


def _pg_facts(conn: Any) -> dict[str, Any]:
    names = [r[0] for r in conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name").fetchall()]
    tables = {}
    for name in names:
        ident = '"' + name.replace('"', '""') + '"'
        tables[name] = int(conn.execute(f"SELECT count(*) FROM {ident}").fetchone()[0])  # noqa: S608 - identifiers from the catalogue
    ledger: dict[str, dict[str, int]] = {}
    if "battery_ledger" in tables:
        for org, n, s in conn.execute("SELECT org_id, COUNT(*), COALESCE(SUM(delta), 0) FROM battery_ledger GROUP BY org_id ORDER BY org_id").fetchall():
            ledger[str(org)] = {"rows": int(n), "sum": int(s)}
    return {"tables": tables, "ledger": ledger}


def schema_of(store: Any) -> dict[str, Any]:
    from .migrate import status

    return {k: int(v["applied"]) for k, v in status(store)["schema"].items()}


def dump_database(store: Any, dest: Path) -> dict[str, Any]:
    """Write a consistent dump of ``store`` to ``dest``; what it holds (kind, rows per table, ledger, schema)."""
    from .migrate import _BackupFailed, _sqlite_backup, pg_dump_file
    from .store import PostgresStore

    schema = schema_of(store)
    if isinstance(store, PostgresStore):
        import psycopg

        # Count inside a repeatable-read transaction and dump its exported snapshot: the counts are the dump's.
        with psycopg.connect(store.url) as conn:
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            conn.read_only = True
            snap = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
            facts = _pg_facts(conn)
            try:
                pg_dump_file(store.url, dest, snapshot=str(snap))
            except _BackupFailed as exc:
                raise BackupError(str(exc)) from exc
            conn.rollback()
        return {"kind": "postgres", "format": "pg_dump-custom", "schema": schema, **facts}
    _sqlite_backup(store, dest)
    return {"kind": "sqlite", "format": "sqlite", "schema": schema, **sqlite_facts(dest)}


# -- objects: fingerprints and the index ---------------------------------------------------------------------


def fingerprint(store: Any, key: str) -> str:
    """size:change-marker of an object (S3: ETag; local: mtime in ns); "size:" when no marker is known."""
    client, bucket = getattr(store, "client", None), getattr(store, "bucket", None)
    if client is not None and bucket:
        try:
            h = client.head_object(Bucket=bucket, Key=key)
            return f"{int(h['ContentLength'])}:{str(h.get('ETag') or '').strip(chr(34))}"
        except Exception:  # noqa: BLE001 - e.g. a key served by a fallback store: no marker
            pass
    root = getattr(store, "root", None)
    if root is not None:
        st = (Path(root) / key).stat()
        return f"{st.st_size}:{st.st_mtime_ns}"
    return f"{store.size(key)}:"


def _blob_key(sha: str) -> str:
    return f"{prefix()}objects/{sha[:2]}/{sha}"


def _run_key(backup_id: str, name: str) -> str:
    return f"{prefix()}runs/{backup_id}/{name}"


def _hash_object(store: Any, key: str, tmp: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with store.open(key) as f, tmp.open("wb") as out:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            out.write(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def backup_objects(source: Any, dest: Any, key: tuple[str, bytes], previous: dict[str, list[Any]], scratch: Path, prefixes: tuple[str, ...]) -> tuple[dict[str, list[Any]], dict[str, Any]]:
    """Copy every object under ``prefixes`` (encrypted, by content) unless the previous index already has it."""
    index: dict[str, list[Any]] = {}
    stats: dict[str, Any] = {"objects": 0, "bytes": 0, "uploaded": 0, "uploaded_bytes": 0, "reused": 0, "prefixes": {}}
    for pre in prefixes:
        count = size = 0
        for k in source.keys(pre):
            fp = fingerprint(source, k)
            prev = previous.get(k)
            if prev and prev[1] == fp and not fp.endswith(":"):
                index[k] = prev
                stats["reused"] += 1
            else:
                tmp = scratch / "object"
                sha, n = _hash_object(source, k, tmp)
                if dest.size(_blob_key(sha)) is None:
                    enc = scratch / "object.enc"
                    encrypt_file(tmp, enc, key)
                    dest.put_file(_blob_key(sha), enc, "application/octet-stream")
                    stats["uploaded"] += 1
                    stats["uploaded_bytes"] += n
                else:
                    stats["reused"] += 1
                index[k] = [n, fp, sha]
            count += 1
            size += int(index[k][0])
        stats["prefixes"][pre] = {"objects": count, "bytes": size}
        stats["objects"] += count
        stats["bytes"] += size
    return index, stats


# -- the backup ----------------------------------------------------------------------------------------------


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id(now: float | None = None) -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now if now is not None else time.time())) + "-" + _random.token_hex(3)


def _put_json(dest: Any, k: str, doc: dict[str, Any]) -> None:
    dest.put(k, json.dumps(doc, indent=1, sort_keys=True, default=str).encode(), "application/json")


def _get_json(dest: Any, k: str) -> dict[str, Any]:
    return dict(json.loads(dest.get(k)))


def _read_encrypted_json(dest: Any, k: str, keyring: list[tuple[str, bytes]] | None = None) -> Any:
    import io

    out = io.BytesIO()
    with dest.open(k) as f:
        decrypt_stream(f, out, keyring)
    return json.loads(out.getvalue())


def load_index(dest: Any, manifest: dict[str, Any], keyring: list[tuple[str, bytes]] | None = None) -> dict[str, list[Any]]:
    if not manifest.get("objects", {}).get("index"):
        return {}
    return dict(_read_encrypted_json(dest, manifest["objects"]["index"], keyring))


def take(store: Any, objects: Any | None = None, *, dest: Any | None = None, kind: str = "scheduled", now: Callable[[], float] = time.time) -> dict[str, Any]:
    """Take one backup: the database, then the objects; write the manifest last; record it. The manifest."""
    from .version import RELEASE

    key = current_key()
    dest = destination() if dest is None else dest
    t0, backup_id = now(), new_id(now())
    started = time.monotonic()
    _put_json(dest, _run_key(backup_id, "started.json"), {"id": backup_id, "started": t0, "kind": kind})
    with tempfile.TemporaryDirectory(prefix="qstudio-backup-") as tmp:
        scratch = Path(tmp)
        raw = scratch / "database"
        db = dump_database(store, raw)
        enc = scratch / "database.enc"
        db["file"] = {**encrypt_file(raw, enc, key), "key": _run_key(backup_id, "database.enc")}
        raw.unlink()
        dest.put_file(db["file"]["key"], enc, "application/octet-stream")
        enc.unlink()
        db_s = round(time.monotonic() - started, 3)
        obj: dict[str, Any] = {"index": None, "objects": 0, "bytes": 0, "skipped": "no object store given"}
        if objects is not None:
            previous: dict[str, list[Any]] = {}
            last = latest(dest)
            if last:
                try:
                    previous = load_index(dest, last)
                except (BackupError, OSError, ValueError) as exc:
                    log.warning("backup: the previous object index cannot be read (%s); every object is read again", exc)
            index, stats = backup_objects(objects, dest, key, previous, scratch, object_prefixes())
            idx_plain, idx_enc = scratch / "index.json", scratch / "index.enc"
            idx_plain.write_text(json.dumps(index, separators=(",", ":"), sort_keys=True))
            info = encrypt_file(idx_plain, idx_enc, key)
            dest.put_file(_run_key(backup_id, "objects.enc"), idx_enc, "application/octet-stream")
            obj = {**stats, "index": _run_key(backup_id, "objects.enc"), "index_sha256": info["sha256"], "store": getattr(objects, "kind", "?")}
    finished = now()
    manifest: dict[str, Any] = {
        "format": FORMAT, "id": backup_id, "kind": kind, "release": RELEASE, "created": t0, "created_iso": _iso(t0), "finished": finished,
        "duration_s": round(time.monotonic() - started, 3), "database_s": db_s, "key_id": key[0], "database": db, "objects": obj,
    }
    manifest["mac"] = _manifest_mac(manifest, key[1])
    _put_json(dest, _run_key(backup_id, "manifest.json"), manifest)
    return manifest


def record_success(store: Any, manifest: dict[str, Any]) -> None:
    from . import telemetry

    summary = {"id": manifest["id"], "created": manifest["created"], "finished": manifest["finished"], "duration_s": manifest["duration_s"],
               "database_bytes": manifest["database"]["file"]["bytes"], "objects": manifest["objects"].get("objects", 0)}
    store.set_meta(META_LAST, json.dumps(summary, separators=(",", ":")))
    store.set_meta(META_ATTEMPT, json.dumps({**summary, "ok": True, "ts": manifest["finished"]}, separators=(",", ":")))
    telemetry.note_backup(float(manifest["finished"]), True, float(manifest["duration_s"]))


def record_failure(store: Any, error: str, now: float | None = None) -> None:
    from . import telemetry

    ts = now if now is not None else time.time()
    with contextlib.suppress(Exception):
        store.set_meta(META_ATTEMPT, json.dumps({"ok": False, "ts": ts, "error": error[:500]}, separators=(",", ":")))
    telemetry.note_backup(None, False, None)


# -- listing and retention -----------------------------------------------------------------------------------


def manifests(dest: Any) -> list[dict[str, Any]]:
    """Every complete backup at the destination, newest first."""
    out = []
    for k in dest.keys(prefix() + "runs"):
        if k.endswith("/manifest.json"):
            try:
                out.append(_get_json(dest, k))
            except (ValueError, OSError) as exc:
                log.warning("backup: unreadable manifest %s: %s", k, exc)
    return sorted(out, key=lambda m: (float(m.get("created") or 0), str(m.get("id"))), reverse=True)


def latest(dest: Any) -> dict[str, Any] | None:
    ms = manifests(dest)
    return ms[0] if ms else None


def find(dest: Any, which: str) -> dict[str, Any]:
    ms = manifests(dest)
    if not ms:
        raise BackupError("there is no complete backup at the destination")
    if which in ("latest", ""):
        return ms[0]
    for m in ms:
        if m["id"] == which:
            return m
    raise BackupError(f"no backup {which!r} (qstudio backup list)")


def plan_retention(items: list[dict[str, Any]], now: float, policy: Retention) -> tuple[list[str], list[str]]:
    """(kept ids, removed ids) of complete backups, newest first: all in ``keep_all_hours``, then one per UTC day
    for ``daily_days``, then one per ISO week for ``weekly_weeks``; the newest is always kept."""
    keep: list[str] = []
    days: set[str] = set()
    weeks: set[tuple[int, int]] = set()
    for i, m in enumerate(sorted(items, key=lambda m: float(m["created"]), reverse=True)):
        created = float(m["created"])
        age = now - created
        dt = datetime.fromtimestamp(created, UTC)
        day, week = dt.strftime("%Y-%m-%d"), dt.isocalendar()[:2]
        if i == 0 or age <= policy.keep_all_hours * 3600:
            keep.append(m["id"])
        elif age <= policy.daily_days * 86400 and day not in days:
            keep.append(m["id"])
        elif age <= policy.weekly_weeks * 7 * 86400 and (week[0], week[1]) not in weeks:
            keep.append(m["id"])
        else:
            continue
        days.add(day)
        weeks.add((week[0], week[1]))
    removed = [m["id"] for m in items if m["id"] not in keep]
    return keep, removed


def prune(dest: Any | None = None, *, now: float | None = None, policy: Retention | None = None, dry_run: bool = False, keyring: list[tuple[str, bytes]] | None = None) -> dict[str, Any]:
    """Remove the backups the retention policy no longer keeps, then the object contents no kept backup refers to."""
    dest = destination() if dest is None else dest
    now = time.time() if now is None else now
    policy = Retention.from_env() if policy is None else policy
    items = manifests(dest)
    kept, removed = plan_retention(items, now, policy)
    by_id = {m["id"]: m for m in items}
    run_keys: dict[str, list[str]] = {}
    for k in dest.keys(prefix() + "runs"):
        run_keys.setdefault(k[len(prefix() + "runs/") :].split("/", 1)[0], []).append(k)
    in_progress = False
    stale_incomplete = []
    for rid, ks in run_keys.items():
        if rid in by_id:
            continue
        try:
            started = float(_get_json(dest, _run_key(rid, "started.json")).get("started") or 0)
        except Exception:  # noqa: BLE001 - no started.json either: treat as old debris
            started = 0.0
        if now - started < INCOMPLETE_GRACE_S:
            in_progress = True
        else:
            stale_incomplete.append(rid)
    out: dict[str, Any] = {"kept": kept, "removed": removed, "incomplete_removed": stale_incomplete, "objects_removed": 0, "dry_run": dry_run}
    if dry_run:
        return out
    for rid in [*removed, *stale_incomplete]:
        for k in run_keys.get(rid, []):
            dest.delete(k)
    if in_progress:
        out["objects_skipped"] = "a backup is in progress: unreferenced object contents are removed at the next prune"
        return out
    referenced: set[str] = set()
    for rid in kept:
        for entry in load_index(dest, by_id[rid], keyring).values():
            referenced.add(str(entry[2]))
    for k in list(dest.keys(prefix() + "objects")):
        if k.rsplit("/", 1)[-1] not in referenced:
            dest.delete(k)
            out["objects_removed"] += 1
    return out


# -- status (the alert condition) ----------------------------------------------------------------------------


def mark_started(store: Any, now: float | None = None) -> float | None:
    """The first time anything looked for a backup here (kept; a restart does not move it). None if unwritable."""
    ts = time.time() if now is None else now
    try:
        return float(json.loads(store.meta_setdefault(META_SINCE, json.dumps({"ts": ts})))["ts"])
    except Exception:  # noqa: BLE001 - a read-only shell (the CLI) or an older store: no grace clock
        return None


def status(store: Any, now: float | None = None) -> dict[str, Any]:
    """The last successful backup and whether it is stale (older than ``QSTUDIO_BACKUP_ALERT_HOURS``).

    While no successful backup exists (a fresh deploy), the alert waits ``QSTUDIO_BACKUP_STARTUP_GRACE_MIN`` (30)
    minutes from the first look (``mark_started``); the scheduler takes the first backup at start, so a working
    destination never alerts, and a failing one alerts once the grace is over."""
    now = time.time() if now is None else now
    last = None
    with contextlib.suppress(Exception):
        raw = store.meta(META_LAST)
        last = json.loads(raw) if raw else None
    attempt = None
    with contextlib.suppress(Exception):
        raw = store.meta(META_ATTEMPT)
        attempt = json.loads(raw) if raw else None
    on = configured() and enabled_switch()
    production = _env("QSTUDIO_ENV").lower() == "production"
    try:
        threshold = alert_after_s()
    except BackupError:
        threshold = 8 * 3600.0
    age = (now - float(last["finished"])) if last else None
    grace_until = None
    if last is None and (on or production):
        since = mark_started(store, now)
        grace_until = None if since is None else since + startup_grace_s()
    if last is not None:
        stale = (on or production) and age is not None and age > threshold
    else:
        stale = (on or production) and (grace_until is None or now > grace_until)
    out: dict[str, Any] = {
        "configured": configured(), "enabled": on, "last_success": last, "age_s": round(age, 1) if age is not None else None,
        "alert_after_s": threshold, "stale": bool(stale), "last_attempt": attempt,
        "waiting_for_first": last is None and (on or production) and not stale, "grace_until": grace_until,
    }
    if stale:
        out["alert"] = "backup_stale"
    return out


# -- verify and restore --------------------------------------------------------------------------------------


@dataclass
class Report:
    id: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)

    def add(self, name: str, ok: bool, detail: Any = None) -> bool:
        self.checks.append({"check": name, "ok": bool(ok), **({"detail": detail} if detail is not None else {})})
        return ok

    @property
    def ok(self) -> bool:
        return all(c["ok"] for c in self.checks)

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "ok": self.ok, "checks": self.checks, "timings_s": self.timings}


@contextlib.contextmanager
def _timed(report: Report, name: str) -> Iterator[None]:
    t = time.monotonic()
    try:
        yield
    finally:
        report.timings[name] = round(time.monotonic() - t, 3)


def _decrypt_to(dest: Any, k: str, path: Path, keyring: list[tuple[str, bytes]] | None) -> dict[str, Any]:
    with dest.open(k) as f, path.open("wb") as out:
        return decrypt_stream(f, out, keyring)


def _ledger_ok(path: Path) -> tuple[bool, Any]:
    """The restored ledger reconciled: what the code reports per org equals the sum of its rows (ledger_check)."""
    from . import ledger_check
    from . import store as store_mod
    from .store import SqliteStore

    previous = store_mod._mode_override
    store_mod.set_migration_mode("none")
    try:
        s = SqliteStore(str(path))
        try:
            res = ledger_check.reconcile(s, write=False)
        finally:
            with contextlib.suppress(Exception):
                s._db.close()
    finally:
        store_mod.set_migration_mode(previous)
    return res["ok"], {"orgs": res["orgs"], "drift": res["drift"]}


def _smoke(path: Path) -> tuple[bool, dict[str, Any]]:
    """Open the restored file the way the API does (no migration) and read through the product's code."""
    from . import store as store_mod
    from .store import SqliteStore

    previous = store_mod._mode_override
    store_mod.set_migration_mode("none")
    out: dict[str, Any] = {}
    try:
        s = SqliteStore(str(path))
        try:
            if s.schema_version() == 0:
                out["note"] = "an empty database (never migrated): nothing to read"
                return True, out
            out["runs_listed"] = len(s.list(limit=5))
            out["users"] = int(s.query("SELECT COUNT(*) AS n FROM users")[0]["n"])
            rows = s.query("SELECT org_id, name, ciphertext FROM secrets LIMIT 1")
            if not rows:
                out["secret_canary"] = "no sealed secret in this backup"
            elif not secret_keys.current():
                out["secret_canary"] = "not checked: QSTUDIO_SECRET_KEY is not set here"
            else:
                from .vault import unseal

                try:
                    unseal(rows[0]["org_id"], rows[0]["name"], rows[0]["ciphertext"])
                    out["secret_canary"] = "opened with the configured QSTUDIO_SECRET_KEY"
                except Exception as exc:  # noqa: BLE001 - reported
                    out["secret_canary"] = f"FAILED: {type(exc).__name__}: {exc}"
                    return False, out
        finally:
            with contextlib.suppress(Exception):
                s._db.close()
    except Exception as exc:  # noqa: BLE001 - reported
        out["error"] = f"{type(exc).__name__}: {exc}"
        return False, out
    finally:
        store_mod.set_migration_mode(previous)
    return True, out


def restore(
    which: str = "latest",
    into: Path | None = None,
    *,
    dest: Any | None = None,
    sample: int | None = 20,
    objects: bool = True,
    pg_scratch_url: str | None = None,
    keyring: list[tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    """Restore a backup into the scratch directory ``into`` (database file + ``objects/``) and verify it.

    Checks: the manifest's HMAC; the database's sha256 and size; SQLite ``integrity_check``; the schema version of
    every namespace; rows per table and the ledger per org against the manifest; the ledger reconciled; a smoke
    read through the product's store (and a sealed secret opened, when ``QSTUDIO_SECRET_KEY`` is set); every
    object content present, and ``sample`` of them (None: all) decrypted and checked against their sha256 (all of
    them when ``objects`` restores the files).
    """
    from .objects import LocalObjectStore

    dest = destination() if dest is None else dest
    keyring = keys() if keyring is None else keyring
    manifest = find(dest, which)
    rep = Report(manifest["id"])
    t_all = time.monotonic()
    problem = _try(lambda: check_manifest(manifest, keyring))
    if not rep.add("manifest_hmac", problem is None, problem):
        return {**rep.to_json(), "manifest": _public(manifest)}
    into = Path(tempfile.mkdtemp(prefix=f"qstudio-restore-{manifest['id']}-")) if into is None else Path(into).expanduser()
    _refuse_live(into)
    into.mkdir(parents=True, exist_ok=True)
    if any(into.iterdir()):
        raise BackupError(f"{into} is not empty: restore into a new or empty scratch directory")
    db = manifest["database"]
    db_path = into / ("database.sqlite" if db["kind"] == "sqlite" else "database.dump")
    with _timed(rep, "database_decrypt"):
        got = _decrypt_to(dest, db["file"]["key"], db_path, keyring)
    rep.add("database_sha256", got["sha256"] == db["file"]["sha256"] and got["bytes"] == db["file"]["bytes"], {"sha256": got["sha256"], "bytes": got["bytes"]})
    with _timed(rep, "database_checks"):
        if db["kind"] == "sqlite":
            _check_sqlite(rep, db_path, db)
        else:
            _check_postgres(rep, db_path, db, pg_scratch_url)
    idx = load_index(dest, manifest, keyring) if manifest.get("objects", {}).get("index") else {}
    if manifest.get("objects", {}).get("index"):
        with _timed(rep, "objects"):
            rep.add("object_count", len(idx) == int(manifest["objects"]["objects"]), {"index": len(idx), "manifest": manifest["objects"]["objects"]})
            missing = sorted({e[2] for e in idx.values() if dest.size(_blob_key(str(e[2]))) is None})
            rep.add("object_contents_present", not missing, {"missing": missing[:20]} if missing else {"contents": len({e[2] for e in idx.values()})})
            local = LocalObjectStore(str(into / "objects")) if objects else None
            keys_sorted = sorted(idx)
            if not objects and sample is not None and len(keys_sorted) > sample:
                step = max(1, len(keys_sorted) // sample)
                keys_sorted = keys_sorted[::step][:sample]
            bad: list[str] = []
            with tempfile.TemporaryDirectory(prefix="qstudio-restore-obj-") as tmp:
                for k in keys_sorted:
                    n, _, sha = idx[k]
                    p = Path(tmp) / "o"
                    try:
                        r = _decrypt_to(dest, _blob_key(str(sha)), p, keyring)
                    except (BackupError, OSError) as exc:
                        bad.append(f"{k}: {exc}")
                        continue
                    if r["sha256"] != sha or r["bytes"] != int(n):
                        bad.append(f"{k}: sha256 or size differs")
                        continue
                    if local is not None:
                        local.put_file(k, p)
            rep.add("object_hashes", not bad, {"checked": len(keys_sorted), "bad": bad[:20]} if bad else {"checked": len(keys_sorted), "restored": local is not None})
    rep.timings["total"] = round(time.monotonic() - t_all, 3)
    return {**rep.to_json(), "into": str(into), "database": str(db_path), "objects_dir": str(into / "objects") if objects and idx else None, "manifest": _public(manifest)}


def _try(fn: Callable[[], Any]) -> str | None:
    try:
        fn()
        return None
    except BackupError as exc:
        return str(exc)


def _public(m: dict[str, Any]) -> dict[str, Any]:
    db = m.get("database") or {}
    return {
        "id": m.get("id"), "kind": m.get("kind"), "created_iso": m.get("created_iso"), "release": m.get("release"), "duration_s": m.get("duration_s"),
        "key_id": m.get("key_id"), "database": {"kind": db.get("kind"), "bytes": (db.get("file") or {}).get("bytes"), "tables": len(db.get("tables") or {}), "rows": sum((db.get("tables") or {}).values()), "schema": db.get("schema")},
        "objects": {k: (m.get("objects") or {}).get(k) for k in ("objects", "bytes", "uploaded", "reused")},
    }


def _refuse_live(into: Path) -> None:
    live = Path(_env("QSTUDIO_DB") or Path.home() / ".qstudio" / "runs.db").expanduser().resolve()
    objects_dir = Path(_env("QSTUDIO_OBJECTS_DIR") or Path.home() / ".qstudio" / "objects").expanduser().resolve()
    target = into.resolve()
    if target in (live, objects_dir) or objects_dir in target.parents:
        raise BackupError(f"{into} is live data; restore into a scratch directory (or use --target-db with --confirm-overwrite-live)")


def _check_sqlite(rep: Report, path: Path, db: dict[str, Any]) -> None:
    from . import store as store_mod
    from .store import SqliteStore

    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as lite:  # a bare `with connect()` never closes it (file stays locked on Windows)
        rep.add("sqlite_integrity", lite.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    facts = sqlite_facts(path)
    want = {t: n for t, n in db["tables"].items() if t not in VOLATILE_TABLES}
    got = {t: n for t, n in facts["tables"].items() if t not in VOLATILE_TABLES}
    diff = {t: {"manifest": want.get(t), "restored": got.get(t)} for t in sorted(set(want) | set(got)) if want.get(t) != got.get(t)}
    rep.add("row_counts", not diff, diff or {"tables": len(got), "rows": sum(got.values())})
    rep.add("ledger_per_org", facts["ledger"] == db["ledger"], None if facts["ledger"] == db["ledger"] else {"manifest": db["ledger"], "restored": facts["ledger"]})
    previous = store_mod._mode_override
    store_mod.set_migration_mode("none")
    try:
        s = SqliteStore(str(path))
        try:
            schema = schema_of(s)
        finally:
            with contextlib.suppress(Exception):
                s._db.close()
    finally:
        store_mod.set_migration_mode(previous)
    rep.add("schema_version", schema == db["schema"], {"manifest": db["schema"], "restored": schema})
    ok, detail = _ledger_ok(path)
    rep.add("ledger_reconciled", ok, detail)
    ok, detail = _smoke(path)
    rep.add("smoke", ok, detail)


def _check_postgres(rep: Report, path: Path, db: dict[str, Any], scratch_url: str | None) -> None:
    """A PostgreSQL dump: ``pg_restore --list`` reads it; with a scratch database, restored and counted."""
    exe = shutil.which("pg_restore")
    if not exe:
        rep.add("pg_restore_list", False, "pg_restore is not installed here (PostgreSQL client tools, at least the server's major: 18 on Railway)")
        return
    proc = subprocess.run([exe, "--list", str(path)], capture_output=True, check=False, timeout=600)
    rep.add("pg_restore_list", proc.returncode == 0, None if proc.returncode == 0 else proc.stderr.decode(errors="replace")[-500:])
    if not scratch_url:
        rep.add("pg_scratch_restore", True, "not run: pass --pg-scratch-url to restore into a scratch database and compare row counts")
        return
    restore_postgres(path, scratch_url, confirm_overwrite=False)
    import psycopg

    with psycopg.connect(scratch_url) as conn:
        facts = _pg_facts(conn)
    want = {t: n for t, n in db["tables"].items() if t not in VOLATILE_TABLES}
    got = {t: n for t, n in facts["tables"].items() if t not in VOLATILE_TABLES}
    diff = {t: {"manifest": want.get(t), "restored": got.get(t)} for t in sorted(set(want) | set(got)) if want.get(t) != got.get(t)}
    rep.add("row_counts", not diff, diff or {"tables": len(got), "rows": sum(got.values())})
    rep.add("ledger_per_org", facts["ledger"] == db["ledger"])


def restore_postgres(dump: Path, url: str, *, confirm_overwrite: bool) -> None:
    """``pg_restore`` a dump into ``url``: refused when the database has tables, unless ``confirm_overwrite``."""
    import psycopg

    from .migrate import _split_password

    with psycopg.connect(url) as conn:
        row = conn.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'").fetchone()
        has_tables = bool(row and row[0])
    if has_tables and not confirm_overwrite:
        raise BackupError("the target database already has tables: restore into a new, empty database (a scratch database), or recreate it first")
    exe = shutil.which("pg_restore")
    if not exe:
        raise BackupError("pg_restore is not installed here (PostgreSQL client tools, at least the server's major: 18 on Railway)")
    bare, password = _split_password(url)
    env = {k: v for k, v in os.environ.items() if k != "PGPASSWORD"}
    if password is not None:
        env["PGPASSWORD"] = password
    args = [exe, "--no-owner", "--no-acl", "--exit-on-error", "--single-transaction", *(["--clean", "--if-exists"] if has_tables else []), "--dbname", bare, str(dump)]
    proc = subprocess.run(args, env=env, capture_output=True, check=False, timeout=4 * 3600)
    if proc.returncode != 0:
        err = proc.stderr.decode(errors="replace")
        raise BackupError(f"pg_restore failed (exit {proc.returncode}): {(err.replace(password, '***') if password else err)[-1500:]}")


def restore_live(result: dict[str, Any], *, target_db: str, target_objects: str | None, confirm: bool) -> dict[str, Any]:
    """Put a verified scratch restore in place of live data. Refused without ``confirm``."""
    if not confirm:
        raise BackupError("replacing live data needs --confirm-overwrite-live (stop the api, scheduler and workers first)")
    if not result["ok"]:
        raise BackupError("the backup did not verify; nothing was replaced")
    out: dict[str, Any] = {}
    src = Path(result["database"])
    if target_db.startswith(("postgres://", "postgresql://")):
        if src.suffix != ".dump":
            raise BackupError("this backup is a SQLite database; it cannot be restored into PostgreSQL")
        restore_postgres(src, target_db, confirm_overwrite=True)
        out["database"] = "restored into the PostgreSQL target"
    else:
        if src.suffix != ".sqlite":
            raise BackupError("this backup is a PostgreSQL dump; give a postgresql:// --target-db")
        target = Path(target_db).expanduser()
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        moved = []
        for p in (target, target.with_name(target.name + "-wal"), target.with_name(target.name + "-shm")):
            if p.exists():
                p.replace(p.with_name(f"{p.name}.pre-restore-{stamp}"))
                moved.append(str(p.with_name(f"{p.name}.pre-restore-{stamp}")))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        out["database"] = str(target)
        out["moved_aside"] = moved
    if target_objects and result.get("objects_dir"):
        from .objects import LocalObjectStore, open_objects

        live = open_objects() if target_objects == "primary" else LocalObjectStore(target_objects.removeprefix("dir:"))
        scratch = LocalObjectStore(result["objects_dir"])
        copied = 0
        for pre in object_prefixes():
            for k in scratch.keys(pre):
                if live.size(k) != scratch.size(k):
                    live.put_file(k, scratch.root / k)
                    copied += 1
        out["objects_copied"] = copied
    return out


# -- the drill -----------------------------------------------------------------------------------------------


def drill(store: Any, objects: Any | None, *, dest: Any | None = None, into: Path | None = None) -> dict[str, Any]:
    """Back up now, restore into a scratch directory, verify everything; the timings (the RTO's software part)."""
    t = time.monotonic()
    manifest = take(store, objects, dest=dest, kind="drill")
    t_backup = round(time.monotonic() - t, 3)
    t = time.monotonic()
    res = restore(manifest["id"], into, dest=dest, sample=None, objects=True)
    t_restore = round(time.monotonic() - t, 3)
    return {"ok": res["ok"], "id": manifest["id"], "backup_s": t_backup, "restore_verify_s": t_restore, "total_s": round(t_backup + t_restore, 3), "restore": res}


# -- the scheduler -------------------------------------------------------------------------------------------


def due(store: Any, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    raw = store.meta(META_LAST)
    if not raw:
        return True
    try:
        return now - float(json.loads(raw)["finished"]) >= interval_s()
    except (ValueError, KeyError, TypeError):
        return True


def tick(store: Any, objects: Any | None, *, dest: Any | None = None, now: Callable[[], float] = time.time) -> dict[str, Any]:
    """One look of the scheduler: back up (and prune) when due; report a stale backup as an error and a metric."""
    out: dict[str, Any] = {"ran": False}
    if not (configured() and enabled_switch()):
        out["skipped"] = "no backup destination configured" if enabled_switch() else "QSTUDIO_BACKUP=off"
    elif due(store, now()):
        out["ran"] = True
        try:
            manifest = take(store, objects, dest=dest, now=now)
            record_success(store, manifest)
            out["id"] = manifest["id"]
            log.info("backup %s written (%s s, database %s bytes, %s objects)", manifest["id"], manifest["duration_s"], manifest["database"]["file"]["bytes"], manifest["objects"].get("objects", 0))
            try:
                out["prune"] = prune(dest, now=now())
            except Exception as exc:  # noqa: BLE001 - a failed prune does not undo the backup
                log.exception("backup: prune failed")
                out["prune_error"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - recorded, alerted on through status()
            log.error("backup failed: %s", exc, extra={"event": "backup.failed"}, exc_info=True)
            record_failure(store, f"{type(exc).__name__}: {exc}", now())
            out["error"] = str(exc)
    st = status(store, now())
    if st["stale"]:
        log.error(
            "backup is stale: the last successful backup is %s (alert after %.0f h)",
            f"{st['age_s'] / 3600:.1f} h old" if st["age_s"] is not None else "missing", st["alert_after_s"] / 3600,
            extra={"event": "backup.stale", "alert": "backup_stale"},
        )
    out["status"] = st
    return out


def first_run(store: Any, objects: Any | None, *, dest: Any | None = None, now: Callable[[], float] = time.time, ready: Callable[[], bool] | None = None,
              sleep: Callable[[float], None] = time.sleep, poll_s: float = 5.0, max_wait_s: float = LOOK_S) -> dict[str, Any]:
    """The scheduler leader's first backup on a fresh deploy (owner decision 6): once its own health is good
    (``ready``: database, schema at head, queue, objects; waited for up to ``max_wait_s``), at once, without waiting
    for the first look interval. Nothing when a successful backup already exists (``tick`` keeps the schedule)."""
    mark_started(store, now())
    if store.meta(META_LAST):
        return {"ran": False, "skipped": "a successful backup exists"}
    not_ready = False
    if ready is not None:
        waited = 0.0
        while not ready():
            if waited >= max_wait_s:
                not_ready = True
                log.warning("backup: the scheduler is not healthy after %.0f s; taking the first backup anyway", waited)
                break
            sleep(poll_s)
            waited += poll_s
    out = tick(store, objects, dest=dest, now=now)
    if not_ready:
        out["not_ready"] = True
    return out


def start_scheduler(store: Any, objects: Any | None, look_s: float = LOOK_S, ready: Callable[[], bool] | None = None) -> threading.Thread:
    """The ``backup`` loop on the scheduler's leader: the first backup at start (``first_run``), then a look every
    ``look_s`` seconds (back up when due, report a stale backup)."""
    from . import telemetry

    with contextlib.suppress(Exception):
        raw = store.meta(META_LAST)
        if raw:
            telemetry.note_backup(float(json.loads(raw)["finished"]), None, None)

    from .lifecycle import draining, loops

    # A pass that stops beating makes the scheduler's /readyz name it (M5); a stale backup also alerts (8 h).
    loops.register("backup", look_s)

    def loop() -> None:
        first = True
        while not draining.is_set():
            with loops.tick("backup", look_s):
                try:
                    if first:
                        first_run(store, objects, ready=ready)
                    else:
                        tick(store, objects)
                except Exception:  # noqa: BLE001 - the next look retries
                    log.exception("backup scheduler pass failed")
            first = False
            time.sleep(look_s)

    t = threading.Thread(target=loop, name="qstudio-backup", daemon=True)
    t.start()
    return t


# -- CLI -----------------------------------------------------------------------------------------------------


def _open() -> tuple[Any, Any]:
    from .migrate import open_unmigrated
    from .objects import open_objects

    return open_unmigrated(), open_objects()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qstudio backup", description="Encrypted backups of the database and objects: take, list, verify, restore, prune, drill.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run", help="take a backup now (then prune)")
    p_run.add_argument("--no-objects", action="store_true", help="the database only")
    p_run.add_argument("--no-prune", action="store_true")
    sub.add_parser("list", help="the complete backups at the destination, newest first")
    sub.add_parser("status", help="the last successful backup; exit 1 when stale (older than QSTUDIO_BACKUP_ALERT_HOURS), 2 when not configured")
    for name in ("verify", "restore"):
        p = sub.add_parser(name, help="decrypt and check a backup" if name == "verify" else "restore a backup into a scratch directory (and, with --target-db and --confirm-overwrite-live, over live data)")
        p.add_argument("id", nargs="?", default="latest")
        p.add_argument("--into", type=Path, default=None, help="scratch directory (new or empty; default: a new temporary directory)")
        p.add_argument("--sample", default="20", help="verify: object contents to decrypt and hash (a number, or all)")
        p.add_argument("--pg-scratch-url", default=None, help="PostgreSQL backups: an empty scratch database to restore into and count")
        if name == "restore":
            p.add_argument("--target-db", default=None, help="replace this live database (SQLite path or postgresql:// URL) after the scratch restore verified")
            p.add_argument("--target-objects", default=None, help="replace live objects too: primary (the configured store) or dir:PATH")
            p.add_argument("--confirm-overwrite-live", action="store_true", help="required with --target-db: you stopped the services and mean it")
    p_prune = sub.add_parser("prune", help="apply the retention policy")
    p_prune.add_argument("--dry-run", action="store_true")
    p_drill = sub.add_parser("drill", help="back up, restore into a scratch directory, verify, and time it")
    p_drill.add_argument("--into", type=Path, default=None)
    ap.add_argument("--json", action="store_true")
    args, rest = ap.parse_known_args(argv)
    if "--json" in rest:
        args.json = True
    try:
        return _run(args)
    except BackupError as exc:
        print(f"qstudio backup: {exc}", file=sys.stderr)
        return 3


def _print(args: Any, doc: Any, text: str) -> None:
    print(json.dumps(doc, indent=1, default=str) if args.json else text)


def _run(args: Any) -> int:
    if args.cmd == "list":
        ms = manifests(destination())
        _print(args, [_public(m) for m in ms], "\n".join(f"{m['id']}  {m['created_iso']}  {m['kind']:<9} db {m['database']['file']['bytes']:>12} B  objects {m['objects'].get('objects', 0):>7}  key {m['key_id']}" for m in ms) or "no backups")
        return 0
    if args.cmd == "prune":
        res = prune(dry_run=args.dry_run)
        _print(args, res, f"kept {len(res['kept'])}, removed {len(res['removed'])} backup(s), {res['objects_removed']} object content(s)" + (" (dry run)" if args.dry_run else ""))
        return 0
    store, objects = _open()
    if args.cmd == "status":
        st = status(store)
        _print(args, st, ("STALE: " if st["stale"] else "ok: ") + (f"last backup {st['last_success']['id']}, {st['age_s'] / 3600:.1f} h ago" if st["last_success"] else "no successful backup recorded") + ("" if st["configured"] else " (no destination configured)"))
        return 2 if not st["configured"] else 1 if st["stale"] else 0
    if args.cmd == "run":
        try:
            manifest = take(store, None if args.no_objects else objects, kind="manual")
        except Exception as exc:
            record_failure(store, f"{type(exc).__name__}: {exc}")
            raise
        record_success(store, manifest)
        pr = None if args.no_prune else prune()
        _print(args, {"backup": _public(manifest), "prune": pr}, f"backup {manifest['id']} written in {manifest['duration_s']} s")
        return 0
    if args.cmd == "drill":
        res = drill(store, objects, into=args.into)
        _print(args, res, f"drill {'PASSED' if res['ok'] else 'FAILED'}: backup {res['backup_s']} s, restore and verify {res['restore_verify_s']} s, total {res['total_s']} s; restored into {res['restore']['into']}")
        return 0 if res["ok"] else 1
    sample = None if str(args.sample).lower() == "all" else int(args.sample)
    if args.cmd == "verify":
        with tempfile.TemporaryDirectory(prefix="qstudio-verify-") as tmp:
            res = restore(args.id, args.into or Path(tmp) / "restore", sample=sample, objects=False, pg_scratch_url=args.pg_scratch_url)
            _print(args, res, _summary(res))
        return 0 if res["ok"] else 1
    if args.target_db and not args.confirm_overwrite_live:
        raise BackupError("--target-db replaces live data: add --confirm-overwrite-live (after stopping the api, scheduler and workers)")
    res = restore(args.id, args.into, sample=sample, objects=True, pg_scratch_url=args.pg_scratch_url)
    if args.target_db and res["ok"]:
        res["live"] = restore_live(res, target_db=args.target_db, target_objects=args.target_objects, confirm=args.confirm_overwrite_live)
    _print(args, res, _summary(res) + f"\nrestored into {res.get('into')}" + (f"\nlive: {res['live']}" if res.get("live") else ""))
    return 0 if res["ok"] else 1


def _summary(res: dict[str, Any]) -> str:
    lines = [f"backup {res['id']}: {'OK' if res['ok'] else 'FAILED'}"]
    lines += [f"  {'ok  ' if c['ok'] else 'FAIL'} {c['check']}" + (f": {c['detail']}" if not c["ok"] and "detail" in c else "") for c in res["checks"]]
    lines.append("  timings: " + ", ".join(f"{k} {v} s" for k, v in res.get("timings_s", {}).items()))
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
