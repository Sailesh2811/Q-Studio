"""Phase 2.5 M6: scheduled encrypted backups, restore into a scratch directory, verification, retention, the drill.

Runs on SQLite and the local object store (the CI-scale drill). The PostgreSQL and S3 paths are exercised with
fakes (pg_dump/psycopg and boto3 are not called for real here): see docs/release/BACKUP_RESTORE.md §5.
"""

from __future__ import annotations

import base64
import io
import json
import secrets
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import backup, ledger_check, settings
from qstudio_api.batteries import Batteries
from qstudio_api.objects import LocalObjectStore
from qstudio_api.store import SqliteStore


def _key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    for n in ("QSTUDIO_ENV", "QSTUDIO_BACKUP", "QSTUDIO_BACKUP_S3_BUCKET", "QSTUDIO_BACKUP_S3_ENDPOINT", "QSTUDIO_S3_ENDPOINT", "QSTUDIO_S3_BUCKET",
              "QSTUDIO_BACKUP_KEY_PREVIOUS", "QSTUDIO_BACKUP_INTERVAL_HOURS", "QSTUDIO_BACKUP_ALERT_HOURS", "QSTUDIO_BACKUP_PREFIX", "QSTUDIO_SECRET_KEY_PREVIOUS"):
        monkeypatch.delenv(n, raising=False)
    key = _key()
    monkeypatch.setenv("QSTUDIO_BACKUP_KEY", key)
    monkeypatch.setenv("QSTUDIO_SECRET_KEY", _key())
    monkeypatch.setenv("QSTUDIO_OBJECTS_DIR", str(tmp_path / "objects"))
    monkeypatch.setenv("QSTUDIO_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("QSTUDIO_DB", str(tmp_path / "live.db"))
    store = SqliteStore(str(tmp_path / "live.db"))
    objects = LocalObjectStore(str(tmp_path / "objects"))
    return {"store": store, "objects": objects, "key": key, "tmp": tmp_path, "dest": backup.destination()}


def _populate(store: SqliteStore, objects: LocalObjectStore, orgs: int = 3, runs_per_org: int = 20, objects_per_org: int = 15) -> dict[str, Any]:
    """Accounts, orgs, runs, a sealed secret, Batteries ledger rows and objects (0 B to ~200 KiB)."""
    from qstudio_api.vault import Vault

    now = time.time()
    bat = Batteries(store)
    made = {"orgs": [], "objects": 0}
    for i in range(orgs):
        org, user = f"o-drill-{i}", f"u-drill-{i}"
        store.execute("INSERT INTO users (id, subject, email, name, created) VALUES (?, ?, ?, ?, ?)", (user, f"dev:{user}", f"{user}@example.com", user, now))
        store.execute("INSERT INTO orgs (id, name, personal, created) VALUES (?, ?, 1, ?)", (org, org, now))
        store.execute("INSERT INTO memberships (org_id, user_id, role, created) VALUES (?, ?, 'admin', ?)", (org, user, now))
        for r in range(runs_per_org):
            store.create({"id": f"r-{i}-{r}", "created": now - r * 60, "status": "succeeded", "ir_hash": "h", "org_id": org, "user_id": user, "result_ref": f"results/{org}/r-{i}-{r}.json"})
        bat.write(org, 10_000_000, "grant", user_id=user, ts=now - 7200)
        for r in range(5):
            bat.write(org, -12_345, "drain", user_id=user, run_id=f"r-{i}-{r}", ts=now - 7000 + r)
        Vault(store).put(org, "QISKIT_IBM_TOKEN", f"token-{i}")
        for k in range(objects_per_org):
            data = secrets.token_bytes((k * 13_337) % 200_000)
            objects.put(f"blobs/{org}/{k:04d}", data, "application/octet-stream")
            made["objects"] += 1
        objects.put(f"results/{org}/r-{i}-0.json", json.dumps({"counts": {"00": 512}}).encode())
        made["objects"] += 1
        made["orgs"].append(org)
    return made


# -- encryption -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("size", [0, 1, backup.CHUNK - 1, backup.CHUNK, backup.CHUNK + 1, 3 * backup.CHUNK + 17])
def test_envelope_encryption_round_trips(size: int) -> None:
    raw = secrets.token_bytes(32)
    key = ("k1", raw)
    data = secrets.token_bytes(size)
    enc = io.BytesIO()
    info = backup.encrypt_stream(io.BytesIO(data), enc, key)
    assert size < 32 or data[:32] not in enc.getvalue()  # not stored in the clear
    out = io.BytesIO()
    got = backup.decrypt_stream(io.BytesIO(enc.getvalue()), out, [key])
    assert out.getvalue() == data and got["sha256"] == info["sha256"] and got["bytes"] == size


def test_a_changed_truncated_or_foreign_backup_file_is_refused() -> None:
    key = ("k1", secrets.token_bytes(32))
    data = secrets.token_bytes(2 * backup.CHUNK + 5)
    enc = io.BytesIO()
    backup.encrypt_stream(io.BytesIO(data), enc, key)
    blob = enc.getvalue()
    flipped = bytearray(blob)
    flipped[-10] ^= 1
    with pytest.raises(backup.BackupError, match="damaged or was changed"):
        backup.decrypt_stream(io.BytesIO(bytes(flipped)), io.BytesIO(), [key])
    # Cut after the first chunk: no final marker.
    header_len = 8 + int.from_bytes(blob[4:8], "big")
    first = header_len + 4 + int.from_bytes(blob[header_len : header_len + 4], "big")
    with pytest.raises(backup.BackupError, match="truncated"):
        backup.decrypt_stream(io.BytesIO(blob[:first]), io.BytesIO(), [key])
    with pytest.raises(backup.BackupError, match="neither QSTUDIO_BACKUP_KEY"):
        backup.decrypt_stream(io.BytesIO(blob), io.BytesIO(), [("other", secrets.token_bytes(32))])
    with pytest.raises(backup.BackupError, match="does not open"):
        backup.decrypt_stream(io.BytesIO(blob), io.BytesIO(), [("k1", secrets.token_bytes(32))])


# -- the CI-scale drill ---------------------------------------------------------------------------------------


def test_restore_drill_sqlite_and_local_objects(env: dict[str, Any], tmp_path: Path) -> None:
    """Create data, back up, restore into a scratch directory, verify everything, and time it (RTO, software part)."""
    store, objects, dest = env["store"], env["objects"], env["dest"]
    made = _populate(store, objects)
    ledger_check.reconcile(store, now=time.time() + 3600)  # checkpoints exist, so the restored copy carries them
    t0 = time.monotonic()
    res = backup.drill(store, objects, dest=dest, into=tmp_path / "scratch")
    elapsed = time.monotonic() - t0
    assert res["ok"], json.dumps(res["restore"]["checks"], indent=1)
    checks = {c["check"]: c for c in res["restore"]["checks"]}
    for name in ("manifest_hmac", "database_sha256", "sqlite_integrity", "row_counts", "ledger_per_org", "schema_version", "ledger_reconciled", "smoke", "object_count", "object_contents_present", "object_hashes"):
        assert checks[name]["ok"], name
    assert checks["smoke"]["detail"]["secret_canary"].startswith("opened")
    # The restored files are the originals.
    restored = LocalObjectStore(str(tmp_path / "scratch" / "objects"))
    for org in made["orgs"]:
        for k in objects.keys(f"blobs/{org}"):
            assert restored.get(k) == objects.get(k)
    assert sqlite3.connect(tmp_path / "scratch" / "database.sqlite").execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 60
    # Nothing at the destination is readable without the key: no plaintext object bytes, no SQLite header.
    for k in dest.keys(backup.prefix() + "objects"):
        assert not dest.get(k).startswith(b"SQLite format 3")
    db_key = res["restore"]["manifest"]["id"]
    assert not dest.get(f"{backup.prefix()}runs/{db_key}/database.enc").startswith(b"SQLite format 3")
    print(f"\nDRILL (3 orgs, 60 runs, {made['objects']} objects): backup {res['backup_s']} s, restore+verify {res['restore_verify_s']} s, total {elapsed:.2f} s")
    assert elapsed < 120


def test_backups_are_incremental_by_key_and_fingerprint(env: dict[str, Any]) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    _populate(store, objects, orgs=1, objects_per_org=10)
    first = backup.take(store, objects, dest=dest)
    assert first["objects"]["uploaded"] == 11 and first["objects"]["reused"] == 0
    objects.put("blobs/o-drill-0/new", b"new content", "application/octet-stream")
    second = backup.take(store, objects, dest=dest)
    assert second["objects"]["objects"] == 12
    assert second["objects"]["uploaded"] == 1 and second["objects"]["reused"] == 11
    # Same content under another key: stored once.
    objects.put("blobs/o-drill-0/copy", b"new content", "application/octet-stream")
    third = backup.take(store, objects, dest=dest)
    assert third["objects"]["uploaded"] == 0
    assert len(list(dest.keys(backup.prefix() + "objects"))) == 12


def test_a_changed_manifest_or_object_fails_verification(env: dict[str, Any], tmp_path: Path) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    _populate(store, objects, orgs=1, objects_per_org=3)
    m = backup.take(store, objects, dest=dest)
    mkey = f"{backup.prefix()}runs/{m['id']}/manifest.json"
    edited = json.loads(dest.get(mkey))
    edited["database"]["tables"]["runs"] = 1
    dest.put(mkey, json.dumps(edited).encode())
    res = backup.restore(m["id"], tmp_path / "a", dest=dest)
    assert not res["ok"] and res["checks"][0] == {"check": "manifest_hmac", "ok": False, "detail": f"backup {m['id']}: its manifest was changed after it was written (HMAC mismatch)"}
    dest.put(mkey, json.dumps(m).encode())
    # One object content replaced with garbage.
    victim = next(iter(dest.keys(backup.prefix() + "objects")))
    dest.put(victim, b"QSB1garbage")
    res = backup.restore(m["id"], tmp_path / "b", dest=dest, sample=None)
    assert not res["ok"]
    assert {c["check"] for c in res["checks"] if not c["ok"]} == {"object_hashes"}


def test_restore_refuses_live_data_and_a_non_empty_directory(env: dict[str, Any], tmp_path: Path) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    _populate(store, objects, orgs=1, objects_per_org=1)
    backup.take(store, objects, dest=dest)
    with pytest.raises(backup.BackupError, match="live data"):
        backup.restore("latest", Path(env["tmp"]) / "objects", dest=dest)
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "x").write_text("x")
    with pytest.raises(backup.BackupError, match="not empty"):
        backup.restore("latest", busy, dest=dest)
    res = backup.restore("latest", tmp_path / "ok", dest=dest)
    with pytest.raises(backup.BackupError, match="confirm-overwrite-live"):
        backup.restore_live(res, target_db=str(env["tmp"] / "live.db"), target_objects=None, confirm=False)
    # With the confirmation: the live file is moved aside, not deleted.
    out = backup.restore_live(res, target_db=str(tmp_path / "target.db"), target_objects=f"dir:{tmp_path / 'live-objects'}", confirm=True)
    assert Path(out["database"]).exists() and out["objects_copied"] == 2


def test_the_cli_restores_and_refuses_live_without_confirmation(env: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store, objects = env["store"], env["objects"]
    _populate(store, objects, orgs=1, objects_per_org=2)
    assert backup.main(["run", "--json"]) == 0
    assert backup.main(["list"]) == 0
    assert backup.main(["verify", "latest", "--sample", "all"]) == 0
    assert backup.main(["restore", "latest", "--target-db", str(tmp_path / "x.db")]) == 3
    assert "confirm-overwrite-live" in capsys.readouterr().err
    assert backup.main(["restore", "latest", "--into", str(tmp_path / "scratch")]) == 0
    assert (tmp_path / "scratch" / "database.sqlite").exists()
    assert backup.main(["status"]) == 0


# -- separation from the primary store --------------------------------------------------------------------------


def test_the_primary_bucket_or_directory_is_refused_as_the_destination(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    e = {"QSTUDIO_S3_ENDPOINT": "https://t3.storageapi.dev", "QSTUDIO_S3_BUCKET": "studio-objects"}
    assert "Studio's own bucket" in (backup.same_bucket_problem({**e, "QSTUDIO_BACKUP_S3_BUCKET": "studio-objects"}) or "")
    assert "Studio's own bucket" in (backup.same_bucket_problem({**e, "QSTUDIO_BACKUP_S3_ENDPOINT": "https://t3.storageapi.dev:443/", "QSTUDIO_BACKUP_S3_BUCKET": "studio-objects"}) or "")
    assert backup.same_bucket_problem({**e, "QSTUDIO_BACKUP_S3_ENDPOINT": "https://s3.eu-central-003.backblazeb2.com", "QSTUDIO_BACKUP_S3_BUCKET": "studio-objects"}) is None
    assert backup.same_bucket_problem({**e, "QSTUDIO_BACKUP_S3_BUCKET": "studio-backups"}) is None
    assert "system bucket" in (backup.same_bucket_problem({**e, "QSTUDIO_BACKUP_S3_BUCKET": "qs-system-objects"}) or "")
    assert "overlaps" in (backup.same_bucket_problem({"QSTUDIO_OBJECTS_DIR": str(tmp_path / "o"), "QSTUDIO_BACKUP_DIR": str(tmp_path / "o" / "bak")}) or "")
    monkeypatch.setenv("QSTUDIO_S3_ENDPOINT", e["QSTUDIO_S3_ENDPOINT"])
    monkeypatch.setenv("QSTUDIO_S3_BUCKET", e["QSTUDIO_S3_BUCKET"])
    monkeypatch.setenv("QSTUDIO_BACKUP_S3_BUCKET", "studio-objects")
    with pytest.raises(backup.BackupError, match="own bucket"):
        backup.destination()


def test_the_s3_destination_uses_its_own_endpoint_and_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not run against a real bucket here: boto3.client is replaced and its arguments checked."""
    import boto3

    seen: dict[str, Any] = {}
    monkeypatch.setattr(boto3, "client", lambda *a, **k: seen.update(k) or object())
    monkeypatch.setenv("QSTUDIO_S3_ENDPOINT", "https://t3.storageapi.dev")
    monkeypatch.setenv("QSTUDIO_S3_BUCKET", "studio-objects")
    monkeypatch.setenv("QSTUDIO_BACKUP_S3_ENDPOINT", "https://backup.example")
    monkeypatch.setenv("QSTUDIO_BACKUP_S3_BUCKET", "studio-backups")
    monkeypatch.setenv("QSTUDIO_BACKUP_S3_ACCESS_KEY", "AKBACKUP")
    monkeypatch.setenv("QSTUDIO_BACKUP_S3_SECRET_KEY", "backup-secret")
    monkeypatch.setenv("QSTUDIO_BACKUP_S3_ADDRESSING", "virtual")
    dest = backup.destination()
    assert dest.bucket == "studio-backups"
    assert seen["endpoint_url"] == "https://backup.example" and seen["aws_access_key_id"] == "AKBACKUP" and seen["aws_secret_access_key"] == "backup-secret"
    assert seen["config"].s3 == {"addressing_style": "virtual"}


def test_the_s3_fingerprint_is_the_etag(monkeypatch: pytest.MonkeyPatch) -> None:
    class Client:
        def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803 - boto3's names
            return {"ContentLength": 7, "ETag": '"abc"'}

    class Fake:
        client, bucket = Client(), "b"

    assert backup.fingerprint(Fake(), "blobs/x") == "7:abc"


# -- PostgreSQL (mocked: not run against a server here) ---------------------------------------------------------


def test_a_postgres_backup_dumps_the_snapshot_it_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import psycopg

    from qstudio_api import migrate
    from qstudio_api.store import PostgresStore

    calls: list[Any] = []

    class Conn:
        isolation_level = None
        read_only = False

        def __enter__(self) -> Conn:
            return self

        def __exit__(self, *a: Any) -> None:
            pass

        def execute(self, sql: str, *a: Any) -> Any:
            calls.append(sql)

            class R:
                def fetchone(self_inner) -> Any:
                    return ("00000003-0000001B-1",) if "pg_export_snapshot" in sql else (4,)

                def fetchall(self_inner) -> Any:
                    if "information_schema" in sql:
                        return [("runs",), ("battery_ledger",)]
                    return [("o1", 2, 5)]

            return R()

        def rollback(self) -> None:
            calls.append("rollback")

    monkeypatch.setattr(psycopg, "connect", lambda url: Conn())
    store = object.__new__(PostgresStore)
    store.url = "postgresql://u:pw@db:5432/qstudio"
    monkeypatch.setattr(backup, "schema_of", lambda s: {"core": 22})
    dumped: dict[str, Any] = {}
    monkeypatch.setattr(migrate, "pg_dump_file", lambda url, dest, snapshot=None: dumped.update(url=url, snapshot=snapshot) or dest.write_bytes(b"PGDMP"))
    facts = backup.dump_database(store, tmp_path / "db.dump")
    assert dumped == {"url": "postgresql://u:pw@db:5432/qstudio", "snapshot": "00000003-0000001B-1"}
    assert facts["kind"] == "postgres" and facts["tables"] == {"runs": 4, "battery_ledger": 4} and facts["ledger"] == {"o1": {"rows": 2, "sum": 5}}
    assert calls[-1] == "rollback"


def test_pg_dump_takes_the_snapshot_and_keeps_the_password_off_argv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import subprocess

    from qstudio_api import migrate

    seen: dict[str, Any] = {}

    def run(args: list[str], env: dict[str, str], **kw: Any) -> Any:
        seen["args"], seen["pw"] = args, env.get("PGPASSWORD")
        Path(args[args.index("--file") + 1]).write_bytes(b"PGDMP")
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/pg_dump")
    monkeypatch.setattr(migrate.subprocess, "run", run)
    migrate.pg_dump_file("postgresql://u:s3cret@db:5432/qstudio", tmp_path / "x.dump", snapshot="snap-1")
    assert "--snapshot" in seen["args"] and "snap-1" in seen["args"]
    assert seen["pw"] == "s3cret" and not any("s3cret" in a for a in seen["args"])
    assert (tmp_path / "x.dump").read_bytes() == b"PGDMP"


# -- retention ----------------------------------------------------------------------------------------------------


def test_retention_keeps_all_recent_then_daily_then_weekly() -> None:
    now = 1_800_000_000.0
    items = [{"id": f"b{h}", "created": now - h * 3600} for h in range(0, 24 * 80, 6)]  # every 6 h for 80 days
    kept, removed = backup.plan_retention(items, now, backup.Retention(48, 14, 8))
    ages = sorted((now - next(i["created"] for i in items if i["id"] == k)) / 3600 for k in kept)
    assert len([a for a in ages if a <= 48]) == 9  # every one of the last 48 h
    daily = [a for a in ages if 48 < a <= 14 * 24]
    assert 11 <= len(daily) <= 13  # one per remaining day
    weekly = [a for a in ages if 14 * 24 < a <= 8 * 7 * 24]
    assert 5 <= len(weekly) <= 7
    assert all(a <= 8 * 7 * 24 for a in ages)
    assert len(kept) + len(removed) == len(items)
    # The newest is kept even when everything is old.
    kept, _ = backup.plan_retention([{"id": "old", "created": now - 400 * 86400}], now, backup.Retention(48, 14, 8))
    assert kept == ["old"]


def test_prune_removes_old_backups_and_unreferenced_contents(env: dict[str, Any]) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    _populate(store, objects, orgs=1, objects_per_org=2)
    t = [time.time() - 70 * 86400]  # past the 8 weekly backups
    old = backup.take(store, objects, dest=dest, now=lambda: t[0])
    objects.delete("blobs/o-drill-0/0001")  # only in the old backup
    new = backup.take(store, objects, dest=dest)
    before = set(dest.keys(backup.prefix() + "objects"))
    res = backup.prune(dest, policy=backup.Retention(48, 14, 8))
    assert res["removed"] == [old["id"]] and res["kept"] == [new["id"]]
    after = set(dest.keys(backup.prefix() + "objects"))
    assert len(before - after) == 1 and res["objects_removed"] == 1
    assert not list(dest.keys(f"{backup.prefix()}runs/{old['id']}"))
    assert backup.restore("latest", Path(env["tmp"]) / "r", dest=dest)["ok"]


def test_prune_leaves_contents_alone_while_a_backup_is_in_progress(env: dict[str, Any]) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    _populate(store, objects, orgs=1, objects_per_org=1)
    backup.take(store, objects, dest=dest)
    dest.put(f"{backup.prefix()}objects/ff/{'f' * 64}", b"uploaded by a backup still running")
    dest.put(f"{backup.prefix()}runs/inflight/started.json", json.dumps({"started": time.time()}).encode())
    res = backup.prune(dest)
    assert "in progress" in res["objects_skipped"] and dest.size(f"{backup.prefix()}objects/ff/{'f' * 64}") is not None


# -- schedule and alert ----------------------------------------------------------------------------------------------


def test_the_scheduler_backs_up_when_due_and_alerts_when_stale(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    clock = [time.time()]
    st = backup.status(store, clock[0])
    # Configured, never backed up: inside the 30-minute startup grace (owner decision 6), then stale.
    assert not st["stale"] and st["waiting_for_first"] and st["last_success"] is None
    st = backup.status(store, clock[0] + 31 * 60)
    assert st["stale"] and st["alert"] == "backup_stale"
    out = backup.tick(store, objects, dest=dest, now=lambda: clock[0])
    assert out["ran"] and not out["status"]["stale"]
    clock[0] += 5 * 3600
    assert not backup.tick(store, objects, dest=dest, now=lambda: clock[0])["ran"]  # not due before 6 h
    clock[0] += 3600
    assert backup.tick(store, objects, dest=dest, now=lambda: clock[0])["ran"]
    # A failing destination: no new success; after 8 h the alert condition holds and is logged as an error.
    monkeypatch.setattr(backup, "take", lambda *a, **k: (_ for _ in ()).throw(OSError("bucket unreachable")))
    clock[0] += 6 * 3600
    out = backup.tick(store, objects, dest=dest, now=lambda: clock[0])
    assert out["error"] == "bucket unreachable" and not out["status"]["stale"]
    assert json.loads(store.meta(backup.META_ATTEMPT))["ok"] is False
    clock[0] += 2.5 * 3600
    with caplog.at_level("ERROR", logger="qstudio.backup"):
        out = backup.tick(store, objects, dest=dest, now=lambda: clock[0])
    assert out["status"]["stale"] and out["status"]["alert"] == "backup_stale"
    assert any(getattr(r, "event", None) == "backup.stale" for r in caplog.records)


def test_no_destination_means_no_backup_and_no_alert_outside_production(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QSTUDIO_BACKUP_DIR")
    out = backup.tick(env["store"], env["objects"])
    assert not out["ran"] and out["skipped"] == "no backup destination configured" and not out["status"]["stale"]
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    t = time.time()
    assert not backup.status(env["store"], t)["stale"]  # the startup grace
    assert backup.status(env["store"], t + 31 * 60)["stale"]


def test_health_reports_the_alert_conditions() -> None:
    from fastapi.testclient import TestClient

    from qstudio_api.main import app

    body = TestClient(app).get("/health").json()
    assert set(body["data_safety"]) >= {"backup", "ledger", "alerts"}
    assert body["data_safety"]["backup"]["alert_after_s"] == 8 * 3600


# -- production settings ------------------------------------------------------------------------------------------------


def test_production_requires_a_backup_key_and_a_separate_bucket_on_the_scheduler() -> None:
    base = {"QSTUDIO_S3_ENDPOINT": "https://t3.storageapi.dev", "QSTUDIO_S3_BUCKET": "studio-objects", "QSTUDIO_S3_ACCESS_KEY": "AKSTUDIO", "QSTUDIO_SECRET_KEY": _key()}
    names = {n for n, _, _ in settings.backup_problems(base)}
    assert {"QSTUDIO_BACKUP_KEY", "QSTUDIO_BACKUP_S3_ENDPOINT", "QSTUDIO_BACKUP_S3_BUCKET", "QSTUDIO_BACKUP_S3_ACCESS_KEY", "QSTUDIO_BACKUP_S3_SECRET_KEY"} <= names
    good = {**base, "QSTUDIO_BACKUP_KEY": _key(), "QSTUDIO_BACKUP_S3_ENDPOINT": "https://backup.example", "QSTUDIO_BACKUP_S3_BUCKET": "studio-backups", "QSTUDIO_BACKUP_S3_ACCESS_KEY": "AKBACKUP", "QSTUDIO_BACKUP_S3_SECRET_KEY": "x" * 40}
    assert settings.backup_problems(good) == []
    for change, name in (
        ({"QSTUDIO_BACKUP_S3_ENDPOINT": "https://t3.storageapi.dev", "QSTUDIO_BACKUP_S3_BUCKET": "studio-objects"}, "QSTUDIO_BACKUP_S3_BUCKET"),
        ({"QSTUDIO_BACKUP_KEY": base["QSTUDIO_SECRET_KEY"]}, "QSTUDIO_BACKUP_KEY"),
        ({"QSTUDIO_BACKUP_S3_ACCESS_KEY": "AKSTUDIO"}, "QSTUDIO_BACKUP_S3_ACCESS_KEY"),
        ({"QSTUDIO_BACKUP": "off"}, "QSTUDIO_BACKUP"),
        ({"QSTUDIO_BACKUP_INTERVAL_HOURS": "12"}, "QSTUDIO_BACKUP_INTERVAL_HOURS"),
        ({"QSTUDIO_BACKUP_DIR": "/data/backups"}, "QSTUDIO_BACKUP_DIR"),
        ({"QSTUDIO_BACKUP_KEY": "short"}, "QSTUDIO_BACKUP_KEY"),
    ):
        assert name in {n for n, _, _ in settings.backup_problems({**good, **change})}, change
    # Only the process that runs the loops needs them: the api role does not.
    env = {"QSTUDIO_ENV": "production"}
    assert "QSTUDIO_BACKUP_KEY" in {p.name for p in settings.validate(env, role="scheduler")}
    assert "QSTUDIO_BACKUP_KEY" not in {p.name for p in settings.validate(env, role="api")}


def test_an_old_key_still_reads_after_a_rotation(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store, objects, dest = env["store"], env["objects"], env["dest"]
    _populate(store, objects, orgs=1, objects_per_org=1)
    m = backup.take(store, objects, dest=dest)
    monkeypatch.setenv("QSTUDIO_BACKUP_KEY", _key())
    with pytest.raises(backup.BackupError):
        backup.check_manifest(m)
    monkeypatch.setenv("QSTUDIO_BACKUP_KEY_PREVIOUS", env["key"])
    assert backup.restore(m["id"], tmp_path / "r", dest=dest)["ok"]
    shutil.rmtree(tmp_path / "r")


def test_the_drill_passes_on_a_database_that_was_never_migrated(env: dict[str, Any], tmp_path: Path) -> None:
    """Regression (M6): the drill's restore crashed (no battery_ledger table) on a fresh, empty database file."""
    from qstudio_api import store as store_mod

    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    store_mod.set_migration_mode("none")
    try:
        res = backup.drill(SqliteStore(str(empty)), env["objects"], dest=env["dest"], into=tmp_path / "scratch")
    finally:
        store_mod.set_migration_mode(None)
    assert res["ok"], [c for c in res["restore"]["checks"] if not c["ok"]]
