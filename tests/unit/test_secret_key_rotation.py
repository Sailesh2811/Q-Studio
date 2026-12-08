"""QSTUDIO_SECRET_KEY rotation (Phase 1.12 decision 7e): key IDs, old+new keys during rotation,
``qstudio keys rotate``, and the fail-closed start-up check."""

from __future__ import annotations

import ast
import base64
import secrets
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag

from qstudio_api import secret_keys, vault
from qstudio_api.store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "backend" / "qstudio_api" / "qstudio_api"


def new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


@pytest.fixture
def store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(str(tmp_path / "runs.db"))


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> Any:
    def use(current: str | None, previous: str | None = None) -> None:
        if current is None:
            monkeypatch.delenv(secret_keys.ENV, raising=False)
        else:
            monkeypatch.setenv(secret_keys.ENV, current)
        if previous is None:
            monkeypatch.delenv(secret_keys.ENV_PREVIOUS, raising=False)
        else:
            monkeypatch.setenv(secret_keys.ENV_PREVIOUS, previous)

    return use


def fill(store: SqliteStore) -> dict[str, str]:
    """One sealed value in every place the app stores one; the plaintexts by place."""
    now = time.time()
    plain = {t: f"value-of-{t}" for t in ("secrets", "project_secrets", "env_variables")}
    store.execute("INSERT INTO secrets (org_id, name, ciphertext, created, updated) VALUES (?, ?, ?, ?, ?)", ("o1", "TOKEN", vault.seal("o1", "TOKEN", plain["secrets"]), now, now))
    store.execute(
        "INSERT INTO project_secrets (project_id, org_id, name, ciphertext, notebook, created, updated) VALUES (?, ?, ?, ?, 1, ?, ?)",
        ("p1", "o1", "PKEY", vault.seal("o1", "project:p1:PKEY", plain["project_secrets"]), now, now),
    )
    store.execute(
        "INSERT INTO env_variables (org_id, environment, name, ciphertext, created, updated) VALUES (?, ?, ?, ?, ?, ?)",
        ("o1", "production", "DB_PASS", vault.seal("o1", "env:production:DB_PASS", plain["env_variables"]), now, now),
    )
    return plain


def read_all(store: SqliteStore) -> dict[str, str]:
    return {s.table: vault.unseal(s.org_id, s.context, s.value) for s in secret_keys.sealed_values(store)}


EXPECTED = {
    "secrets": "secrets",
    "project_secrets": "project_secrets",
    "env_variables": "env_variables",
}


def test_ciphertexts_name_their_key_and_v1_values_still_open(keys: Any) -> None:
    k = new_key()
    keys(k)
    sealed = vault.seal("o1", "A", "x")
    assert sealed.startswith(f"v2:{secret_keys.kid(k)}:") and vault.kid_of(sealed) == secret_keys.kid(k)
    assert vault.unseal("o1", "A", sealed) == "x"
    # A v1 value (no key ID), as Phase 1.11 wrote them.
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    v1 = "v1:" + base64.b64encode(nonce + AESGCM(secret_keys.decode(k)).encrypt(nonce, b"old", b"o1:A")).decode()
    assert vault.kid_of(v1) is None and vault.unseal("o1", "A", v1) == "old"


def test_during_rotation_old_values_open_and_new_writes_use_the_new_key(keys: Any) -> None:
    old, new = new_key(), new_key()
    keys(old)
    before = vault.seal("o1", "A", "kept")
    keys(new, old)
    assert vault.unseal("o1", "A", before) == "kept"
    after = vault.seal("o1", "B", "fresh")
    assert vault.kid_of(after) == secret_keys.kid(new)
    keys(new)  # previous dropped: the old value names a key that is no longer configured
    with pytest.raises(vault.VaultError, match="QSTUDIO_SECRET_KEY_PREVIOUS"):
        vault.unseal("o1", "A", before)


def test_rotate_reseals_everything_and_old_key_can_go(store: SqliteStore, keys: Any) -> None:
    old, new = new_key(), new_key()
    keys(old)
    plain = fill(store)
    assert secret_keys.startup_check(store) == "recorded"
    keys(new, old)
    assert secret_keys.startup_check(store) == "rotation-pending"
    dry = secret_keys.rotate(store, dry_run=True)
    assert dry["tables"]["secrets"] == {"resealed": 1, "current": 0, "failed": 0} and not dry["check_recorded"]
    assert all(vault.kid_of(s.value) == secret_keys.kid(old) for s in secret_keys.sealed_values(store)), "a dry run writes nothing"
    out = secret_keys.rotate(store)
    assert set(out["tables"]) == set(EXPECTED)
    assert all(t["resealed"] == 1 and t["failed"] == 0 for t in out["tables"].values()), out
    assert out["check_recorded"] and not out["failures"]
    keys(new)  # the old key is gone: everything still opens, under the new key ID only
    values = read_all(store)
    assert values == {table: plain[place] for table, place in EXPECTED.items()}
    assert {vault.kid_of(s.value) for s in secret_keys.sealed_values(store)} == {secret_keys.kid(new)}
    assert secret_keys.startup_check(store) == "ok"
    # Idempotent: a second run has nothing to do.
    again = secret_keys.rotate(store)
    assert all(t["resealed"] == 0 for t in again["tables"].values())


def test_rotate_upgrades_v1_values(store: SqliteStore, keys: Any) -> None:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    k = new_key()
    keys(k)
    nonce = secrets.token_bytes(12)
    v1 = "v1:" + base64.b64encode(nonce + AESGCM(secret_keys.decode(k)).encrypt(nonce, b"legacy", b"o1:OLD")).decode()
    store.execute("INSERT INTO secrets (org_id, name, ciphertext, created, updated) VALUES ('o1', 'OLD', ?, 0, 0)", (v1,))
    out = secret_keys.rotate(store)
    assert out["tables"]["secrets"]["resealed"] == 1
    row = store.query("SELECT ciphertext FROM secrets WHERE name = 'OLD'")[0]["ciphertext"]
    assert vault.kid_of(row) == secret_keys.kid(k) and vault.unseal("o1", "OLD", row) == "legacy"


def test_a_changed_key_without_rotation_refuses_to_start(store: SqliteStore, keys: Any) -> None:
    keys(new_key())
    fill(store)
    assert secret_keys.startup_check(store) == "recorded"
    keys(new_key())
    with pytest.raises(secret_keys.SecretKeyError) as err:
        secret_keys.startup_check(store)
    msg = str(err.value)
    assert "QSTUDIO_SECRET_KEY" in msg and "QSTUDIO_SECRET_KEY_PREVIOUS" in msg and "qstudio keys rotate" in msg
    with pytest.raises(SystemExit, match="qstudio-api: QSTUDIO_SECRET_KEY does not match"):
        secret_keys.enforce(store, "qstudio-api")
    # The check value is not the key and does not reveal it.
    stored = store.meta(secret_keys.CHECK_META) or ""
    assert stored and not any(k in stored for k in (secret_keys.current() or "",))


def test_first_start_with_a_wrong_key_on_existing_secrets_refuses(store: SqliteStore, keys: Any) -> None:
    """A database from before key checks existed: one sealed value is opened before recording."""
    keys(new_key())
    fill(store)
    keys(new_key())
    with pytest.raises(secret_keys.SecretKeyError, match="cannot open the secrets already stored"):
        secret_keys.startup_check(store)
    assert store.meta(secret_keys.CHECK_META) is None


def test_without_a_key_nothing_changes(store: SqliteStore, keys: Any) -> None:
    keys(None)
    assert secret_keys.startup_check(store) == "no-key"
    with pytest.raises(vault.VaultError) as err:
        vault.seal("o1", "A", "x")
    assert err.value.status == 503


def test_rotate_reports_values_no_key_opens_and_keeps_the_check(store: SqliteStore, keys: Any) -> None:
    lost = new_key()
    keys(lost)
    fill(store)
    keys(new_key())
    out = secret_keys.rotate(store)
    assert out["failures"] and not out["check_recorded"]
    assert store.meta(secret_keys.CHECK_META) is None


def test_derived_secrets_verify_with_previous_keys_during_rotation(store: SqliteStore, keys: Any) -> None:
    old, new = new_key(), new_key()
    keys(old)

    class Inst:
        from qstudio_api.instances.control import Instances

        token = Instances.token
        check_token = Instances.check_token
        _material = Instances._material
        webhook_secret = Instances.webhook_secret
        webhook_secrets = Instances.webhook_secrets

        def __init__(self, s: SqliteStore) -> None:
            self.store = s

    inst = Inst(store)
    tok, hook = inst.token("i1"), inst.webhook_secret("i1")
    keys(new, old)
    assert inst.check_token("i1", tok) and inst.token("i1") != tok
    assert hook in inst.webhook_secrets("i1") and inst.webhook_secrets("i1")[0] != hook
    keys(new)
    assert not inst.check_token("i1", tok)


def test_invalid_keys_are_named(store: SqliteStore, keys: Any) -> None:
    keys("not-32-bytes")
    with pytest.raises(SystemExit, match="QSTUDIO_SECRET_KEY must decode to exactly 32 bytes"):
        secret_keys.enforce(store, "qstudio-api")
    keys(new_key(), "c2hvcnQ=")
    with pytest.raises(SystemExit, match="QSTUDIO_SECRET_KEY_PREVIOUS must decode"):
        secret_keys.enforce(store, "qstudio-api")


# -- every call site is covered ----------------------------------------------------------------------

#: Where ``vault.seal`` is called, and the table ``secret_keys.sealed_values`` re-seals for it.
SEAL_SITES = {
    "vault.py": {"secrets", "project_secrets"},
    "instances/control.py": {"env_variables"},
}


def _calls(path: Path, name: str) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call) and ((isinstance(n.func, ast.Name) and n.func.id == name) or (isinstance(n.func, ast.Attribute) and n.func.attr == name)))


def test_every_seal_call_site_is_rotated() -> None:
    found = {p.relative_to(API).as_posix() for p in API.rglob("*.py") if p.name != "secret_keys.py" and _calls(p, "seal")}
    assert found == set(SEAL_SITES), f"a new vault.seal call site needs a place in secret_keys.sealed_values and SEAL_SITES: {sorted(found ^ set(SEAL_SITES))}"
    covered = {t for ts in SEAL_SITES.values() for t in ts}
    assert covered == set(EXPECTED)


def test_only_secret_keys_reads_the_master_key() -> None:
    """Derived secrets (HMACs) go through secret_keys.material/materials, so rotation reaches them."""
    readers = []
    for p in API.rglob("*.py"):
        if p.name in ("secret_keys.py",):
            continue
        text = p.read_text(encoding="utf-8")
        for needle in ('environ.get("QSTUDIO_SECRET_KEY")', "environ['QSTUDIO_SECRET_KEY']", 'environ["QSTUDIO_SECRET_KEY"]', 'getenv("QSTUDIO_SECRET_KEY")'):
            if needle in text:
                readers.append(str(p.relative_to(API)))
    assert not readers, f"read QSTUDIO_SECRET_KEY through secret_keys (rotation): {readers}"


def test_cli_has_keys_rotate_with_honest_help() -> None:
    from typer.testing import CliRunner

    from qstudio_cli.main import app

    out = CliRunner().invoke(app, ["keys", "rotate", "--help"])
    assert out.exit_code == 0
    assert "master key QSTUDIO_SECRET_KEY" in out.output and "not an instance API key" in out.output


def test_cli_rotate_runs_against_the_database(tmp_path: Path, keys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from qstudio_cli.main import app

    db = tmp_path / "cli.db"
    monkeypatch.setenv("QSTUDIO_DB", str(db))
    monkeypatch.delenv("QSTUDIO_DATABASE_URL", raising=False)
    old, new = new_key(), new_key()
    keys(old)
    s = SqliteStore(str(db))
    s.execute("INSERT INTO secrets (org_id, name, ciphertext, created, updated) VALUES ('o1', 'T', ?, 0, 0)", (vault.seal("o1", "T", "v"),))
    keys(new, old)
    dry = CliRunner().invoke(app, ["keys", "rotate", "--dry-run"])
    assert dry.exit_code == 0 and "would re-seal" in dry.output
    run = CliRunner().invoke(app, ["keys", "rotate"])
    assert run.exit_code == 0, run.output
    assert "re-sealed" in run.output and "Remove QSTUDIO_SECRET_KEY_PREVIOUS" in run.output
    keys(new)
    assert vault.unseal("o1", "T", s.query("SELECT ciphertext FROM secrets")[0]["ciphertext"]) == "v"


def test_wrong_key_for_v1_raises_invalid_tag(keys: Any) -> None:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    k = new_key()
    nonce = secrets.token_bytes(12)
    v1 = "v1:" + base64.b64encode(nonce + AESGCM(secret_keys.decode(k)).encrypt(nonce, b"x", b"o1:A")).decode()
    keys(new_key())
    with pytest.raises(InvalidTag):
        vault.unseal("o1", "A", v1)
