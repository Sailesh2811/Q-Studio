"""Per-organisation secrets, encrypted at rest and never shown again.

Values are sealed with AES-256-GCM under ``QSTUDIO_SECRET_KEY`` (32 bytes,
base64; generate one with ``python -c "import secrets,base64;
print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"``). The
org and name are bound into each ciphertext (associated data), so a sealed
value cannot be moved to another org or name. The API stores, lists (names
and dates only) and deletes secrets; it never returns a value. Runs receive
their org's secrets at execution, in memory only.

Without ``QSTUDIO_SECRET_KEY`` secrets are disabled (the API says so) rather
than stored in the clear. Ciphertexts name the key that sealed them
(``v2:<key id>:…``); ``QSTUDIO_SECRET_KEY_PREVIOUS`` keeps old keys readable
during a rotation (``qstudio keys rotate``, ``secret_keys.py``).
"""

from __future__ import annotations

import base64
import re
import secrets as _random
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import secret_keys
from .store import SqlStore

NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_V1 = "v1:"
_V2 = "v2:"


class VaultError(ValueError):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _decode(raw: str, name: str) -> bytes:
    try:
        return secret_keys.decode(raw, name)
    except ValueError as exc:
        raise VaultError(str(exc), 500) from exc


def _key() -> bytes:
    raw = secret_keys.current()
    if not raw:
        raise VaultError("Secrets are disabled: set QSTUDIO_SECRET_KEY (32 random bytes, base64) on the API and workers.", 503)
    return _decode(raw, secret_keys.ENV)


def _keys() -> list[tuple[str, bytes]]:
    """(key ID, key) of every key that may open a value: the current one first, then the previous ones."""
    _key()
    out = [(secret_keys.kid(raw), _decode(raw, secret_keys.ENV)) for raw in [secret_keys.current() or ""]]
    out += [(secret_keys.kid(raw), _decode(raw, secret_keys.ENV_PREVIOUS)) for raw in secret_keys.previous()]
    return out


def kid_of(sealed: str) -> str | None:
    """The key ID a ciphertext names (None for ``v1:`` values, which carry none)."""
    if sealed.startswith(_V2):
        return sealed[len(_V2) :].split(":", 1)[0]
    return None


def seal(org_id: str, name: str, value: str) -> str:
    """``v2:<key id>:<base64(nonce + ciphertext)>`` under the current ``QSTUDIO_SECRET_KEY``."""
    raw = secret_keys.current() or ""
    nonce = _random.token_bytes(12)
    ct = AESGCM(_key()).encrypt(nonce, value.encode(), f"{org_id}:{name}".encode())
    return f"{_V2}{secret_keys.kid(raw)}:" + base64.b64encode(nonce + ct).decode()


def unseal(org_id: str, name: str, sealed: str) -> str:
    """Open a ``v2:`` value with the key it names, or a ``v1:`` value with any configured key."""
    aad = f"{org_id}:{name}".encode()
    keys = _keys()
    if sealed.startswith(_V2):
        kid, _, body = sealed[len(_V2) :].partition(":")
        match = [k for i, k in keys if i == kid]
        if not match:
            raise VaultError(
                f"a secret is sealed with key ID {kid}, which is neither QSTUDIO_SECRET_KEY nor in QSTUDIO_SECRET_KEY_PREVIOUS "
                "(see docs/deploy/operators/secret-key-rotation.md)",
                500,
            )
        blob = base64.b64decode(body)
        return AESGCM(match[0]).decrypt(blob[:12], blob[12:], aad).decode()
    if not sealed.startswith(_V1):
        raise VaultError("unknown secret format", 500)
    blob = base64.b64decode(sealed[len(_V1) :])
    error: Exception | None = None
    for _, key in keys:
        try:
            return AESGCM(key).decrypt(blob[:12], blob[12:], aad).decode()
        except InvalidTag as exc:
            error = exc
    assert error is not None
    raise error


class Vault:
    def __init__(self, store: SqlStore) -> None:
        self.store = store

    def put(self, org_id: str, name: str, value: str) -> dict[str, Any]:
        if not NAME.match(name):
            raise VaultError("Secret names are UPPER_SNAKE_CASE, e.g. QISKIT_IBM_TOKEN.")
        if not value or len(value) > 8192:
            raise VaultError("A secret value must be 1 to 8192 characters.")
        sealed, now = seal(org_id, name, value), time.time()
        self.store.execute(
            "INSERT INTO secrets (org_id, name, ciphertext, created, updated) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (org_id, name) DO UPDATE SET ciphertext = excluded.ciphertext, updated = excluded.updated",
            (org_id, name, sealed, now, now),
        )
        return {"name": name, "updated": now}

    def names(self, org_id: str) -> list[dict[str, Any]]:
        return self.store.query("SELECT name, created, updated FROM secrets WHERE org_id = ? ORDER BY name", (org_id,))

    def delete(self, org_id: str, name: str) -> None:
        self.store.execute("DELETE FROM secrets WHERE org_id = ? AND name = ?", (org_id, name))

    def values(self, org_id: str) -> dict[str, str]:
        """All of an org's secrets, decrypted — for a run's execution only."""
        rows = self.store.query("SELECT name, ciphertext FROM secrets WHERE org_id = ?", (org_id,))
        if not rows:
            return {}
        return {r["name"]: unseal(org_id, r["name"], r["ciphertext"]) for r in rows}


class ProjectSecrets:
    """A project's own secrets (Code view → Secrets): sealed like org secrets, bound to the
    org, the project and the name, and never returned. Each says whether the project's runs
    may use it ("available to notebook")."""

    def __init__(self, store: SqlStore) -> None:
        self.store = store

    @staticmethod
    def _aad(project_id: str, name: str) -> str:
        return f"project:{project_id}:{name}"

    def put(self, org_id: str, project_id: str, name: str, value: str, notebook: bool = True) -> dict[str, Any]:
        if not NAME.match(name):
            raise VaultError("Secret names are UPPER_SNAKE_CASE, e.g. QISKIT_IBM_TOKEN.")
        if not value or len(value) > 8192:
            raise VaultError("A secret value must be 1 to 8192 characters.")
        sealed, now = seal(org_id, self._aad(project_id, name), value), time.time()
        self.store.execute(
            "INSERT INTO project_secrets (project_id, org_id, name, ciphertext, notebook, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (project_id, name) DO UPDATE SET ciphertext = excluded.ciphertext, notebook = excluded.notebook, updated = excluded.updated",
            (project_id, org_id, name, sealed, 1 if notebook else 0, now, now),
        )
        return {"name": name, "notebook": notebook, "updated": now}

    def names(self, org_id: str, project_id: str) -> list[dict[str, Any]]:
        rows = self.store.query(
            "SELECT name, notebook, created, updated FROM project_secrets WHERE org_id = ? AND project_id = ? ORDER BY name",
            (org_id, project_id),
        )
        return [{**dict(r), "notebook": bool(r["notebook"])} for r in rows]

    def set_notebook(self, org_id: str, project_id: str, name: str, on: bool) -> dict[str, Any]:
        n = self.store.count(
            "UPDATE project_secrets SET notebook = ?, updated = ? WHERE org_id = ? AND project_id = ? AND name = ?",
            (1 if on else 0, time.time(), org_id, project_id, name),
        )
        if not n:
            raise VaultError("unknown secret", 404)
        return {"name": name, "notebook": on}

    def delete(self, org_id: str, project_id: str, name: str) -> None:
        self.store.execute("DELETE FROM project_secrets WHERE org_id = ? AND project_id = ? AND name = ?", (org_id, project_id, name))

    def values(self, org_id: str, project_id: str) -> dict[str, str]:
        """The project's secrets its runs may use, decrypted — for execution only."""
        rows = self.store.query(
            "SELECT name, ciphertext FROM project_secrets WHERE org_id = ? AND project_id = ? AND notebook = 1",
            (org_id, project_id),
        )
        return {r["name"]: unseal(org_id, self._aad(project_id, r["name"]), r["ciphertext"]) for r in rows}
