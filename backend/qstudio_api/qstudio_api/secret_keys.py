"""The master key ``QSTUDIO_SECRET_KEY``: key IDs, rotation and the start-up check.

``QSTUDIO_SECRET_KEY`` (32 random bytes, base64) seals every secret the platform
stores (``vault.seal``) and is the material of the HMAC-derived secrets
(instance tokens and webhook secrets, alarm and bucket webhook secrets, the
Functions signing key, Compute sticky cookies). It is not an instance API key.

* **Key ID.** ``kid`` = the first 8 hex characters of SHA-256 of the key as
  configured. New ciphertexts are ``v2:<kid>:<base64>``; ``v1:`` ciphertexts
  (no key ID) are still read.
* **Rotation.** Set the new key as ``QSTUDIO_SECRET_KEY`` and the old one in
  ``QSTUDIO_SECRET_KEY_PREVIOUS`` (a comma list), restart, then run
  ``qstudio keys rotate``: every sealed value is re-sealed under the new key,
  stored signatures are re-signed, and the key check is updated. While
  ``..._PREVIOUS`` is set, values and signatures made with an old key are still
  read and verified; anything new uses the current key.
* **Fail closed.** The database keeps a key check value (an HMAC of a fixed
  string under the key it was last sealed with; never the key). At start the
  API and the workers refuse to run when a check exists and no configured key
  matches it, naming the variables and the command. A first start with a key
  records it; if sealed values already exist, one is opened first to make sure
  the key is the one they were sealed with.

docs/deploy/operators/secret-key-rotation.md has the procedure.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import qstudio_config
import secrets as _random
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from .store import SqlStore

log = logging.getLogger("qstudio.secret_keys")

ENV = "QSTUDIO_SECRET_KEY"
ENV_PREVIOUS = "QSTUDIO_SECRET_KEY_PREVIOUS"
CHECK_META = "secret_key_check"
_CHECK_MESSAGE = b"qstudio-secret-key-check-v1"


class SecretKeyError(RuntimeError):
    """The configured master key cannot read what the database holds (start-up refuses)."""


def kid(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()[:8]


def current() -> str | None:
    return qstudio_config.environ.get(ENV) or None


def previous() -> list[str]:
    cur = current()
    out: list[str] = []
    for part in (qstudio_config.environ.get(ENV_PREVIOUS) or "").split(","):
        part = part.strip()
        if part and part != cur and part not in out:
            out.append(part)
    return out


def configured() -> list[str]:
    """Every key that may read: the current one first, then the previous ones."""
    cur = current()
    return ([cur] if cur else []) + previous()


def decode(raw: str, name: str = ENV) -> bytes:
    """The 32 key bytes of a configured value; ValueError with the variable's name otherwise."""
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except ValueError as exc:
        raise ValueError(f"{name} is not valid base64.") from exc
    if len(key) != 32:
        raise ValueError(f"{name} must decode to exactly 32 bytes.")
    return key


# -- HMAC material for derived secrets ------------------------------------------------------------


def material(store: SqlStore, meta_key: str) -> str:
    """What derived secrets are signed with: the current key, else a random value kept in the DB."""
    raw = current() or store.meta(meta_key)
    if not raw:
        raw = store.meta_setdefault(meta_key, _random.token_urlsafe(48))
    return raw


def materials(store: SqlStore, meta_key: str) -> list[str]:
    """What a derived secret may be verified with: ``material`` first, then the previous keys."""
    first = material(store, meta_key)
    return [first] + [p for p in previous() if p != first]


# -- the key check --------------------------------------------------------------------------------


def check_value(raw: str) -> str:
    return f"{kid(raw)}:{hmac.new(raw.encode(), _CHECK_MESSAGE, hashlib.sha256).hexdigest()}"


def _matches(stored: str, raw: str) -> bool:
    return hmac.compare_digest(stored, check_value(raw))


def record(store: SqlStore) -> None:
    raw = current()
    if raw:
        store.set_meta(CHECK_META, check_value(raw))


def _mismatch(stored_kid: str) -> SecretKeyError:
    have = ", ".join(kid(k) for k in configured()) or "none"
    return SecretKeyError(
        f"{ENV} does not match the key this database's secrets are sealed with (key ID {stored_kid}; configured key IDs: {have}). "
        f"Refusing to start, so no secret is lost or re-sealed with the wrong key. If the key was changed on purpose, put the old key in "
        f"{ENV_PREVIOUS}, the new one in {ENV}, restart, and run `qstudio keys rotate`. Otherwise restore the previous {ENV}."
    )


def startup_check(store: SqlStore) -> str:
    """Refuse (SecretKeyError) a configured key that cannot read the database; the state found.

    Returns ``"no-key"`` (secrets disabled, as before), ``"ok"``, ``"recorded"`` (first start with a
    key) or ``"rotation-pending"`` (the data is sealed with a key in ``..._PREVIOUS``).
    """
    raw = current()
    stored = store.meta(CHECK_META)
    if not raw:
        if stored:
            log.warning("%s is not set, but this database holds secrets sealed with key ID %s: secrets are disabled until it is set.", ENV, stored.split(":", 1)[0])
        return "no-key"
    decode(raw)
    for p in previous():
        decode(p, ENV_PREVIOUS)
    if stored is None:
        sample = next(_sample(store), None)
        if sample is not None and not _opens(sample):
            raise SecretKeyError(
                f"{ENV} cannot open the secrets already stored in this database (checked one in {sample[0]}). Refusing to start. "
                f"Set {ENV} to the key they were sealed with; to change keys, put the old one in {ENV_PREVIOUS} and run `qstudio keys rotate`."
            )
        record(store)
        return "recorded"
    if _matches(stored, raw):
        return "ok"
    if any(_matches(stored, p) for p in previous()):
        log.warning("The database is still sealed with key ID %s from %s: run `qstudio keys rotate`, then remove %s.", stored.split(":", 1)[0], ENV_PREVIOUS, ENV_PREVIOUS)
        return "rotation-pending"
    raise _mismatch(stored.split(":", 1)[0])


def enforce(store: SqlStore, process: str) -> str:
    """``startup_check``, turned into a clean exit with the message (API, workers, scheduler)."""
    try:
        return startup_check(store)
    except (SecretKeyError, ValueError) as exc:
        raise SystemExit(f"{process}: {exc}") from None


# -- every sealed value the database holds --------------------------------------------------------


@dataclass
class Sealed:
    """One stored ciphertext: where it is, its AAD context, and how to write a new one."""

    table: str
    org_id: str
    context: str
    value: str
    write: Callable[[str], None]


def _rows(store: SqlStore, sql: str) -> list[dict[str, Any]]:
    try:
        return store.query(sql)
    except Exception:  # noqa: BLE001 - the table does not exist (its service never started on this DB)
        return []


def sealed_values(store: SqlStore) -> Iterator[Sealed]:
    """Every vault ciphertext in the database. Keep in step with every ``vault.seal`` call site
    (tests/unit/test_secret_key_rotation.py enforces it)."""
    def upd(sql: str, *args: Any) -> Callable[[str], None]:
        return lambda v: store.execute(sql, (v, *args))

    for r in _rows(store, "SELECT org_id, name, ciphertext FROM secrets"):
        yield Sealed("secrets", r["org_id"], r["name"], r["ciphertext"], upd("UPDATE secrets SET ciphertext = ? WHERE org_id = ? AND name = ?", r["org_id"], r["name"]))
    for r in _rows(store, "SELECT project_id, org_id, name, ciphertext FROM project_secrets"):
        yield Sealed("project_secrets", r["org_id"], f"project:{r['project_id']}:{r['name']}", r["ciphertext"], upd("UPDATE project_secrets SET ciphertext = ? WHERE project_id = ? AND name = ?", r["project_id"], r["name"]))
    for r in _rows(store, "SELECT org_id, environment, name, ciphertext FROM env_variables"):
        yield Sealed("env_variables", r["org_id"], f"env:{r['environment']}:{r['name']}", r["ciphertext"], upd("UPDATE env_variables SET ciphertext = ? WHERE org_id = ? AND environment = ? AND name = ?", r["org_id"], r["environment"], r["name"]))


def _sample(store: SqlStore) -> Iterator[tuple[str, str, str, str]]:
    for s in sealed_values(store):
        yield s.table, s.org_id, s.context, s.value


def _opens(sample: tuple[str, str, str, str]) -> bool:
    from .vault import unseal

    try:
        unseal(sample[1], sample[2], sample[3])
        return True
    except Exception:  # noqa: BLE001 - any failure means the configured keys cannot read it
        return False


# -- rotation -------------------------------------------------------------------------------------


def rotate(store: SqlStore, dry_run: bool = False) -> dict[str, Any]:
    """Re-seal every stored secret and re-sign every stored signature under the current key.

    Values already under the current key are left alone (idempotent). Nothing is written in a dry
    run. The key check is recorded only when every value could be read.
    """
    from .vault import kid_of, seal, unseal

    raw = current()
    if not raw:
        raise SecretKeyError(f"Set {ENV} to the new key (and {ENV_PREVIOUS} to the old one) before rotating.")
    decode(raw)
    now_kid = kid(raw)
    tables: dict[str, dict[str, int]] = {}
    failures: list[str] = []
    for s in list(sealed_values(store)):
        t = tables.setdefault(s.table, {"resealed": 0, "current": 0, "failed": 0})
        if kid_of(s.value) == now_kid:
            t["current"] += 1
            continue
        try:
            plain = unseal(s.org_id, s.context, s.value)
        except Exception as exc:  # noqa: BLE001 - reported, and the check is not recorded
            t["failed"] += 1
            failures.append(f"{s.table} ({s.context}): {type(exc).__name__}")
            continue
        if not dry_run:
            s.write(seal(s.org_id, s.context, plain))
        t["resealed"] += 1
    if not failures and not dry_run:
        record(store)
    return {"key_id": now_kid, "dry_run": dry_run, "tables": tables, "failures": failures, "check_recorded": not failures and not dry_run}
