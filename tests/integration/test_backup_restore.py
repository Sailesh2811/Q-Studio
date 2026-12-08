"""Backups that restore (docs/release/BACKUP_RESTORE.md; CI job `backup-restore`).

* PostgreSQL (``QSTUDIO_IT_PG_URL``, any database on a throwaway server: the test creates and drops its own
  ``qs_backup_src`` / ``qs_backup_dst``): migrate an empty database, populate it through the product's own
  services (accounts, orgs, projects, folders, workflows, settings, runs, audit rows), ``pg_dump -Fc`` it with
  ``scripts/platform_backup.py``, restore into a **recreated** database, ``qstudio migrate --check``, compare
  row counts of every table and the content of sample rows.
* Buckets (``QSTUDIO_IT_BUCKETS=1``, Docker): two RustFS servers (the production-like profile's pinned image)
  stand in for the Railway bucket and the second provider; ``platform_backup.py bucket-sync`` (pinned rclone)
  copies one bucket to the other; every key, size and MD5 must match; a second sync after a delete and an
  overwrite keeps the old versions under ``--backup-dir``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
PG = os.environ.get("QSTUDIO_IT_PG_URL")
BUCKETS = os.environ.get("QSTUDIO_IT_BUCKETS") == "1"

pytestmark = pytest.mark.integration


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("platform_backup_it", ROOT / "scripts" / "platform_backup.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


pb = _load()


# -- PostgreSQL -----------------------------------------------------------------------------------------


def _drop(url: str) -> None:
    import psycopg
    from psycopg import sql

    with psycopg.connect(pb.with_database(url, "postgres"), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(pb.database_name(url))))


def _populate(url: str) -> dict[str, Any]:
    """A migrated platform database with rows written by the product's services."""
    from qstudio_api import migrate
    from qstudio_api import store as store_mod
    from qstudio_api.auth import Accounts
    from qstudio_api import audit
    from qstudio_api.projects.service import Projects
    from qstudio_api.store import PostgresStore

    store_mod.set_migration_mode("none")
    try:
        store = PostgresStore(url)
        assert migrate.migrate_all(store)["after"]["at_head"]
    finally:
        store_mod.set_migration_mode(None)
    store = PostgresStore(url)
    accounts, projects = Accounts(store), Projects(store)
    graph = json.loads((ROOT / "tests/fixtures/graphs/grover_builtin.json").read_text())
    for u in range(3):
        login = accounts.dev_login(f"backup{u}@example.test", f"Backup {u}")
        who = accounts.principal(login["user_id"], None)
        for p in range(4):
            proj = projects.create_project(who, f"project {u}-{p}")
            folder = projects.create_folder(who, proj["id"], "drafts")
            for w in range(3):
                projects.create_workflow(who, proj["id"], {"name": f"wf {w}", "folder": folder["id"], "doc": {"graph": graph}})
        projects.put_setting(who, "editor.theme", {"mode": "dark", "user": u})
        for r in range(40):
            store.create({"id": f"run-{u}-{r}", "created": time.time(), "status": "succeeded", "ir_hash": f"h{r % 7}", "org_id": who.org_id, "graph": graph, "result": {"counts": {"00": r, "11": 100 - r}}})
        for a in range(25):
            audit.record(store, actor=who.user_id, org_id=who.org_id, action="backup.test", resource={"kind": "test", "id": f"t-{a}", "name": "row"}, detail={"n": a})
    return {"store": store}


@pytest.mark.skipif(not PG, reason="set QSTUDIO_IT_PG_URL to a throwaway PostgreSQL server (creates and drops qs_backup_src/_dst)")
def test_postgres_backup_restores_into_a_recreated_database(tmp_path: Path) -> None:
    assert PG
    src, dst = pb.with_database(PG, "qs_backup_src"), pb.with_database(PG, "qs_backup_dst")
    _drop(src)
    _drop(dst)
    import psycopg

    with psycopg.connect(pb.with_database(PG, "postgres"), autocommit=True) as conn:
        conn.execute("CREATE DATABASE qs_backup_src")
    try:
        _populate(src)
        before = pb.counts(src)
        assert before["runs"] == 120 and before["project_workflows"] == 36 and before["platform_audit"] >= 75

        dump = tmp_path / "platform.dump"
        # Through the CLI, exactly as the runbook says (pg_dump/pg_restore from the pinned image unless local ones are >= 17).
        env = {k: v for k, v in os.environ.items() if not k.startswith("QSTUDIO_")}
        out = subprocess.run([sys.executable, str(ROOT / "scripts/platform_backup.py"), "backup", "--db", src, "--out", str(dump)], env=env, capture_output=True, text=True, timeout=600)
        assert out.returncode == 0, out.stderr
        _, password = pb.split_password(src)
        if password:
            assert password not in out.stdout + out.stderr
        assert json.loads(out.stdout)["bytes"] > 0

        # A target that already has tables is refused without --recreate; the restore then recreates it.
        with psycopg.connect(pb.with_database(PG, "postgres"), autocommit=True) as conn:
            conn.execute("CREATE DATABASE qs_backup_dst")
        with psycopg.connect(dst, autocommit=True) as conn:
            conn.execute("CREATE TABLE leftover (id int)")
        refused = subprocess.run([sys.executable, str(ROOT / "scripts/platform_backup.py"), "restore", "--db", dst, "--in", str(dump)], env=env, capture_output=True, text=True, timeout=600)
        assert refused.returncode == 2 and "--recreate" in refused.stderr

        res = subprocess.run([sys.executable, str(ROOT / "scripts/platform_backup.py"), "restore", "--db", dst, "--in", str(dump), "--recreate"], env=env, capture_output=True, text=True, timeout=900)
        assert res.returncode == 0, res.stdout + res.stderr
        report = json.loads(res.stdout)
        assert report["migrate_check"]["at_head"] is True, report
        if password:
            assert password not in res.stdout + res.stderr

        after = pb.counts(dst)
        assert "leftover" not in after
        cmp = pb.compare(before, after)
        assert cmp["equal"], cmp["differences"]
        print(f"\nrestored {cmp['tables']} tables, {cmp['rows_b']} rows (source {cmp['rows_a']}); dump {dump.stat().st_size} bytes")

        with psycopg.connect(src) as a, psycopg.connect(dst) as b:
            q = "SELECT id, doc FROM project_workflows ORDER BY id"
            assert a.execute(q).fetchall() == b.execute(q).fetchall()
            q = "SELECT id, result FROM runs ORDER BY id"
            assert a.execute(q).fetchall() == b.execute(q).fetchall()
    finally:
        _drop(src)
        _drop(dst)


# -- buckets ------------------------------------------------------------------------------------------

RUSTFS = "rustfs/rustfs:1.0.4@sha256:ed9210d6411d77ffceb70d94b964a3cb7d225983368bc25bebe01e995293dcc2"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def two_buckets() -> Iterator[dict[str, Any]]:
    servers = []
    run = secrets.token_hex(3)
    try:
        for role in ("src", "dst"):
            port, key, secret = _free_port(), f"{role}{secrets.token_hex(6)}", secrets.token_urlsafe(24)
            name = f"qs-bucket-it-{role}-{run}"
            subprocess.run(
                ["docker", "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:9000", "-e", "RUSTFS_ACCESS_KEY", "-e", "RUSTFS_SECRET_KEY",
                 "-e", "RUSTFS_ADDRESS=:9000", "-e", "RUSTFS_CONSOLE_ENABLE=false", RUSTFS],
                env={**os.environ, "RUSTFS_ACCESS_KEY": key, "RUSTFS_SECRET_KEY": secret}, check=True, capture_output=True, timeout=300,
            )
            servers.append({"role": role, "name": name, "endpoint": f"http://127.0.0.1:{port}", "key": key, "secret": secret})
        yield {s["role"]: s for s in servers}
    finally:
        for s in servers:
            subprocess.run(["docker", "rm", "-f", s["name"]], capture_output=True, timeout=60)


def _client(s: dict[str, Any]) -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client("s3", endpoint_url=s["endpoint"], aws_access_key_id=s["key"], aws_secret_access_key=s["secret"], region_name="us-east-1",
                        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 10}))


def _wait(client: Any) -> None:
    for _ in range(60):
        try:
            client.list_buckets()
            return
        except Exception:  # noqa: BLE001 - starting up
            time.sleep(1)
    raise AssertionError("RustFS did not start")


def _listing(client: Any, bucket: str, prefix: str = "") -> dict[str, tuple[int, str]]:
    out = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            body = client.get_object(Bucket=bucket, Key=o["Key"])["Body"].read()
            out[o["Key"]] = (len(body), hashlib.md5(body).hexdigest())  # noqa: S324 - content comparison only
    return out


@pytest.mark.skipif(not BUCKETS or not shutil.which("docker"), reason="set QSTUDIO_IT_BUCKETS=1 (needs Docker: two RustFS servers and the rclone image)")
def test_bucket_copy_to_a_second_bucket(two_buckets: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    s, d = _client(two_buckets["src"]), _client(two_buckets["dst"])
    _wait(s)
    _wait(d)
    s.create_bucket(Bucket="studio-objects")
    d.create_bucket(Bucket="studio-objects-copy")
    d.create_bucket(Bucket="studio-objects-archive")
    rng = __import__("random").Random(7)
    keys = {}
    for i in range(60):
        key = f"{['datasets', 'artifacts', 'runs/results'][i % 3]}/obj-{i:03d}.bin"
        size = rng.choice([0, 1, 1000, 70_000, 6 * 1024 * 1024 + 17]) if i % 10 == 0 else rng.randint(1, 50_000)
        body = rng.randbytes(size)
        s.put_object(Bucket="studio-objects", Key=key, Body=body)
        keys[key] = body

    # The rclone remotes, only as environment variables (never a config file, never an argument).
    for role, env in (("SRC", two_buckets["src"]), ("DST", two_buckets["dst"])):
        for k, v in {"TYPE": "s3", "PROVIDER": "Other", "ENDPOINT": env["endpoint"], "ACCESS_KEY_ID": env["key"],
                     "SECRET_ACCESS_KEY": env["secret"], "REGION": "us-east-1", "FORCE_PATH_STYLE": "true"}.items():
            monkeypatch.setenv(f"RCLONE_CONFIG_{role}_{k}", v)

    res = pb.bucket_sync("studio-objects", "studio-objects-copy")
    assert res["check"] == "identical"
    src_list, dst_list = _listing(s, "studio-objects"), _listing(d, "studio-objects-copy")
    assert src_list == dst_list and len(dst_list) == 60
    assert res["dst_size"]["count"] == 60 and res["dst_size"]["bytes"] == sum(len(b) for b in keys.values())
    print(f"\ncopied {res['dst_size']['count']} objects, {res['dst_size']['bytes']} bytes; keys, sizes and MD5 identical")

    # The next run: one object deleted, one overwritten at the source; the copy follows, the old versions are kept.
    s.delete_object(Bucket="studio-objects", Key="datasets/obj-000.bin")
    s.put_object(Bucket="studio-objects", Key="artifacts/obj-001.bin", Body=b"new content")
    res2 = pb.bucket_sync("studio-objects", "studio-objects-copy", backup_dir="studio-objects-archive/run-2")
    assert res2["check"] == "identical" and res2["dst_size"]["count"] == 59
    assert _listing(s, "studio-objects") == _listing(d, "studio-objects-copy")
    kept = _listing(d, "studio-objects-archive")
    assert set(kept) == {"run-2/datasets/obj-000.bin", "run-2/artifacts/obj-001.bin"}
    assert kept["run-2/artifacts/obj-001.bin"][1] == hashlib.md5(keys["artifacts/obj-001.bin"]).hexdigest()  # noqa: S324
