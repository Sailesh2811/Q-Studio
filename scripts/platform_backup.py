"""Back up and restore the platform database; copy a bucket to a second one (docs/release/BACKUP_RESTORE.md).

    # PostgreSQL (production): pg_dump -Fc / pg_restore, from the pinned postgres image unless --pg-tools local
    uv run python scripts/platform_backup.py backup  --db "$QSTUDIO_DATABASE_URL" --out platform.dump
    uv run python scripts/platform_backup.py restore --db postgresql://u@host:5432/qstudio_restore --in platform.dump --recreate
    # SQLite (laptop): the online backup API (consistent while the API runs)
    uv run python scripts/platform_backup.py backup  --db ~/.qstudio/runs.db --out runs.db.bak
    uv run python scripts/platform_backup.py restore --db ~/.qstudio/runs.db --in runs.db.bak --recreate
    # Row counts per table (JSON); two databases: exit 1 if any count differs
    uv run python scripts/platform_backup.py counts --db A [--db B]
    # A bucket to a second bucket with rclone (pinned image); credentials only from RCLONE_CONFIG_SRC_* / _DST_*
    uv run python scripts/platform_backup.py bucket-sync --src-bucket studio-objects --dst-bucket studio-objects-copy

``--db`` defaults to ``QSTUDIO_DATABASE_URL``, then ``DATABASE_URL``, then ``QSTUDIO_DB``. Anything that
starts with ``postgres://`` or ``postgresql://`` is PostgreSQL; everything else is a SQLite file path.

Passwords never reach a command line or the output: the PostgreSQL password goes to the tools as
``PGPASSWORD`` (passed into the container by name), every URL printed is redacted, and rclone reads its
remotes from ``RCLONE_CONFIG_*`` variables passed by name.

``restore`` writes a database from a dump and then runs ``qstudio migrate --check`` against it (exit 1 if
the restored schema is behind this code: run ``qstudio migrate`` before starting the services). It refuses a
target that already has tables unless ``--recreate`` is given, because ``pg_restore --clean`` only drops what
the dump contains (docs/deploy/operators/upgrades.md). ``--recreate`` drops and recreates the PostgreSQL
database (``DROP DATABASE … WITH (FORCE)``: stop the API, scheduler and workers first), or moves an existing
SQLite file aside to ``<file>.pre-restore-<UTC time>``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
#: The PostgreSQL client tools: the same image as the production-like profile (docker-compose.production-like.yml).
PG_IMAGE = "postgres:17.11-alpine@sha256:266d3c257594e195b309ae9d1805e54c788f1d7b375f56bf6c367aac6c917e7b"
#: rclone 1.75.2 (2026-10-09), multi-arch index digest.
RCLONE_IMAGE = "rclone/rclone:1.75.2@sha256:2687085f718d3c628f7fdfb77c52a1d344332aed543110bb88088f2c70d43eb5"
#: The oldest PostgreSQL client major that can dump the server (17); a local pg_dump older than this is not used.
PG_MAJOR = 17


class BackupError(Exception):
    pass


# -- helpers ------------------------------------------------------------------------------------------


def is_postgres(db: str) -> bool:
    return db.startswith(("postgres://", "postgresql://"))


def redact(url: str) -> str:
    """The URL with its password replaced by ``***`` (for every printed line)."""
    if not is_postgres(url):
        return url
    parts = urlsplit(url)
    if parts.password is None:
        return url
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{parts.username or ''}:***@{host}" + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def split_password(url: str) -> tuple[str, str | None]:
    """(URL without the password, the password) so the password travels as PGPASSWORD, not on a command line."""
    parts = urlsplit(url)
    if parts.password is None:
        return url, None
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    user = quote(unquote(parts.username or ""), safe="")
    netloc = (f"{user}@" if user else "") + host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)), unquote(parts.password)


def with_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "/" + quote(name, safe=""), parts.query, parts.fragment))


def database_name(url: str) -> str:
    name = unquote(urlsplit(url).path.lstrip("/"))
    if not name:
        raise BackupError(f"{redact(url)}: the URL names no database")
    return name


def default_db() -> str:
    for name in ("QSTUDIO_DATABASE_URL", "DATABASE_URL"):
        if (os.environ.get(name) or "").strip():
            return os.environ[name].strip()
    return os.environ.get("QSTUDIO_DB") or str(Path.home() / ".qstudio" / "runs.db")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_checksum(path: Path) -> Path:
    out = path.with_name(path.name + ".sha256")
    out.write_text(f"{sha256(path)}  {path.name}\n", encoding="utf-8")
    return out


def check_checksum(path: Path) -> bool | None:
    """True/False if ``<file>.sha256`` exists and matches or not; None when there is none."""
    side = path.with_name(path.name + ".sha256")
    if not side.exists():
        return None
    expected = side.read_text(encoding="utf-8").split()[0]
    return expected == sha256(path)


def utc_stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


# -- PostgreSQL tools (local or the pinned image) -----------------------------------------------------


def local_pg_ok(tool: str) -> bool:
    exe = shutil.which(tool)
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    digits = "".join(ch if ch.isdigit() or ch == "." else " " for ch in out).split()
    return bool(digits) and int(digits[0].split(".")[0]) >= PG_MAJOR


def pg_command(tool: str, args: list[str], mode: str, image: str) -> list[str]:
    """The argv that runs a PostgreSQL client tool: locally, or in the pinned image (host network, stdin/stdout)."""
    use_local = mode == "local" or (mode == "auto" and local_pg_ok(tool))
    if use_local:
        exe = shutil.which(tool)
        if not exe:
            raise BackupError(f"{tool} is not installed (use --pg-tools docker)")
        return [exe, *args]
    if not shutil.which("docker"):
        raise BackupError(f"neither a local {tool} >= {PG_MAJOR} nor docker is available")
    return ["docker", "run", "--rm", "-i", "--network", "host", "-e", "PGPASSWORD", image, tool, *args]


def run_pg(tool: str, args: list[str], password: str | None, mode: str, image: str, *, stdin: Any = None, stdout: Any = None) -> None:
    env = dict(os.environ)
    env.pop("PGPASSWORD", None)
    if password is not None:
        env["PGPASSWORD"] = password
    argv = pg_command(tool, args, mode, image)
    proc = subprocess.run(argv, env=env, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode(errors="replace").strip()
        if password:
            err = err.replace(password, "***")
        raise BackupError(f"{tool} failed (exit {proc.returncode}): {err[-2000:]}")


# -- tables and counts --------------------------------------------------------------------------------


def counts(db: str) -> dict[str, int]:
    """Rows per table (every base table of the public schema / every SQLite table but sqlite_*)."""
    if is_postgres(db):
        import psycopg

        with psycopg.connect(db) as conn:
            names = [
                r[0]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
                ).fetchall()
            ]
            out = {}
            for name in names:
                ident = '"' + name.replace('"', '""') + '"'
                row = conn.execute(f"SELECT count(*) FROM {ident}").fetchone()  # noqa: S608 - identifiers from the catalogue
                out[name] = int(row[0]) if row else 0
            return out
    path = Path(db)
    if not path.exists():
        raise BackupError(f"{db}: no such SQLite file")
    lite = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in lite.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: int(lite.execute(f'SELECT count(*) FROM "{n.replace(chr(34), chr(34) * 2)}"').fetchone()[0]) for n in names}  # noqa: S608
    finally:
        lite.close()


def compare(a: dict[str, int], b: dict[str, int]) -> dict[str, Any]:
    tables = sorted(set(a) | set(b))
    diff = {t: {"a": a.get(t), "b": b.get(t)} for t in tables if a.get(t) != b.get(t)}
    return {"equal": not diff, "tables": len(tables), "rows_a": sum(a.values()), "rows_b": sum(b.values()), "differences": diff}


# -- backup / restore ---------------------------------------------------------------------------------


def backup(db: str, out: Path, *, pg_tools: str = "auto", pg_image: str = PG_IMAGE) -> dict[str, Any]:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".partial")
    if is_postgres(db):
        url, password = split_password(db)
        with tmp.open("wb") as fh:
            run_pg("pg_dump", ["--format=custom", "--no-owner", "--no-acl", "--dbname", url], password, pg_tools, pg_image, stdout=fh)
    else:
        src_path = Path(db).expanduser()
        if not src_path.exists():
            raise BackupError(f"{db}: no such SQLite file")
        src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)  # the online backup API: a consistent copy while the API keeps writing
        finally:
            dst.close()
            src.close()
    if tmp.stat().st_size == 0:
        tmp.unlink()
        raise BackupError("the backup is empty")
    tmp.replace(out)
    write_checksum(out)
    return {"backup": str(out), "bytes": out.stat().st_size, "sha256": sha256(out), "database": redact(db), "kind": "postgres" if is_postgres(db) else "sqlite"}


def _pg_recreate(url: str) -> None:
    import psycopg
    from psycopg import sql

    name = database_name(url)
    admin = with_database(url, "postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def _pg_has_tables(url: str) -> bool:
    import psycopg

    with psycopg.connect(url) as conn:
        row = conn.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'").fetchone()
        return bool(row and row[0])


def restore(db: str, src: Path, *, recreate: bool = False, pg_tools: str = "auto", pg_image: str = PG_IMAGE) -> dict[str, Any]:
    if not src.exists():
        raise BackupError(f"{src}: no such backup")
    if check_checksum(src) is False:
        raise BackupError(f"{src}: does not match {src.name}.sha256 (damaged or replaced)")
    moved: str | None = None
    if is_postgres(db):
        if recreate:
            _pg_recreate(db)
        elif _pg_has_tables(db):
            raise BackupError(f"{redact(db)} already has tables: restore into a recreated database (--recreate) or a new one")
        url, password = split_password(db)
        with src.open("rb") as fh:
            run_pg("pg_restore", ["--no-owner", "--no-acl", "--exit-on-error", "--single-transaction", "--dbname", url], password, pg_tools, pg_image, stdin=fh)
    else:
        target = Path(db).expanduser()
        side = [target.with_name(target.name + s) for s in ("-wal", "-shm")]
        if target.exists() or any(p.exists() for p in side):
            if not recreate:
                raise BackupError(f"{target} exists: stop the API and pass --recreate (the file is moved aside, not deleted)")
            stamp = utc_stamp()
            for p in (target, *side):
                if p.exists():
                    p.replace(p.with_name(f"{p.name}.pre-restore-{stamp}"))
            moved = str(target.with_name(f"{target.name}.pre-restore-{stamp}"))
        target.parent.mkdir(parents=True, exist_ok=True)
        s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        d = sqlite3.connect(target)
        try:
            s.backup(d)
        finally:
            d.close()
            s.close()
    out: dict[str, Any] = {"restored": redact(db), "from": str(src), "kind": "postgres" if is_postgres(db) else "sqlite"}
    if moved:
        out["previous_file"] = moved
    return out


def migrate_check(db: str) -> dict[str, Any]:
    """``qstudio migrate --check --json`` against ``db`` in a child process (this code's schema head)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("QSTUDIO_") and k != "DATABASE_URL"}
    if is_postgres(db):
        env["QSTUDIO_DATABASE_URL"] = db
    else:
        env["QSTUDIO_DB"] = str(Path(db).expanduser())
    proc = subprocess.run([sys.executable, "-m", "qstudio_api.migrate", "--check", "--json"], env=env, capture_output=True, text=True, check=False, timeout=300)
    try:
        report = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        err = proc.stderr.strip()
        if is_postgres(db):
            _, pw = split_password(db)
            if pw:
                err = err.replace(pw, "***")
        return {"at_head": False, "error": err[-1000:] or f"exit {proc.returncode}"}
    if isinstance(report.get("database"), str):
        report["database"] = redact(report["database"])
    return report


# -- buckets (rclone) ---------------------------------------------------------------------------------


def rclone_env_names() -> list[str]:
    return sorted(k for k in os.environ if k.startswith(("RCLONE_CONFIG_SRC_", "RCLONE_CONFIG_DST_")))


def bucket_sync(
    src_bucket: str,
    dst_bucket: str,
    *,
    image: str = RCLONE_IMAGE,
    network: str = "host",
    check: bool = True,
    dry_run: bool = False,
    backup_dir: str | None = None,
) -> dict[str, Any]:
    """``rclone sync src:<bucket> dst:<bucket>`` then ``rclone check`` in the pinned image. Remotes ``src``/``dst``
    come only from RCLONE_CONFIG_SRC_* / RCLONE_CONFIG_DST_* in this environment, passed to the container by name.
    ``backup_dir`` (``<bucket>/<prefix>`` on ``dst``) keeps what the sync would delete or overwrite there,
    instead of losing it: a sync mirrors deletions too."""
    names = rclone_env_names()
    for remote in ("SRC", "DST"):
        if f"RCLONE_CONFIG_{remote}_TYPE" not in os.environ:
            raise BackupError(f"set RCLONE_CONFIG_{remote}_TYPE (and the rest of the {remote.lower()} remote) in the environment")
    if not shutil.which("docker"):
        raise BackupError("docker is needed to run the pinned rclone image")
    base = ["docker", "run", "--rm", "--network", network]
    for n in names:
        base += ["-e", n]
    steps = [["sync", f"src:{src_bucket}", f"dst:{dst_bucket}", "--checksum", "--stats-one-line", "-v"]
             + (["--backup-dir", f"dst:{backup_dir}"] if backup_dir else [])
             + (["--dry-run"] if dry_run else [])]
    if check and not dry_run:
        steps.append(["check", f"src:{src_bucket}", f"dst:{dst_bucket}", "--one-way"])
    steps.append(["size", f"dst:{dst_bucket}", "--json"])
    out: dict[str, Any] = {"src": src_bucket, "dst": dst_bucket, "image": image}
    for argv in steps:
        proc = subprocess.run([*base, image, *argv], capture_output=True, text=True, check=False, timeout=6 * 3600)
        if proc.returncode != 0:
            raise BackupError(f"rclone {argv[0]} failed (exit {proc.returncode}): {proc.stderr.strip()[-2000:]}")
        if argv[0] == "size":
            out["dst_size"] = json.loads(proc.stdout)
        elif argv[0] == "check":
            out["check"] = "identical"
    return out


# -- CLI ----------------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="platform_backup.py", description=__doc__.split("\n")[0] if __doc__ else None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def pg_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--pg-tools", choices=["auto", "local", "docker"], default="auto", help=f"local pg_dump/pg_restore (>= {PG_MAJOR}) or the pinned image (auto: local when new enough)")
        p.add_argument("--pg-image", default=PG_IMAGE, help="the image with the PostgreSQL client tools")

    b = sub.add_parser("backup", help="write a backup of the database")
    b.add_argument("--db", default=None, help="PostgreSQL URL or SQLite path (default: QSTUDIO_DATABASE_URL, DATABASE_URL, QSTUDIO_DB)")
    b.add_argument("--out", type=Path, default=None, help="the backup file (default: platform-<UTC time>.dump / .sqlite)")
    pg_opts(b)

    r = sub.add_parser("restore", help="restore a backup into a database, then run `qstudio migrate --check`")
    r.add_argument("--db", default=None, help="the target (PostgreSQL URL or SQLite path)")
    r.add_argument("--in", dest="src", type=Path, required=True, help="the backup file")
    r.add_argument("--recreate", action="store_true", help="drop and recreate the target database (SQLite: move the file aside)")
    r.add_argument("--no-check", action="store_true", help="skip `qstudio migrate --check` after the restore")
    pg_opts(r)

    c = sub.add_parser("counts", help="rows per table as JSON; with two --db, compare them (exit 1 if different)")
    c.add_argument("--db", action="append", default=None, help="one or two databases")

    s = sub.add_parser("bucket-sync", help="copy a bucket to a second bucket with rclone (pinned image)")
    s.add_argument("--src-bucket", required=True)
    s.add_argument("--dst-bucket", required=True)
    s.add_argument("--image", default=RCLONE_IMAGE)
    s.add_argument("--network", default="host", help="docker network for the rclone container (default: host)")
    s.add_argument("--no-check", action="store_true", help="skip `rclone check` after the sync")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--backup-dir", default=None, help="<bucket>/<prefix> on dst that keeps deleted or overwritten objects (a different bucket or a prefix outside --dst-bucket)")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "backup":
            db = args.db or default_db()
            out = args.out or Path(f"platform-{utc_stamp()}.{'dump' if is_postgres(db) else 'sqlite'}")
            result = backup(db, out, pg_tools=args.pg_tools, pg_image=args.pg_image)
            result["tables"] = len(counts(db))
        elif args.cmd == "restore":
            db = args.db or default_db()
            result = restore(db, args.src, recreate=args.recreate, pg_tools=args.pg_tools, pg_image=args.pg_image)
            result["rows"] = sum(counts(db).values())
            if not args.no_check:
                result["migrate_check"] = migrate_check(db)
                print(json.dumps(result, indent=2))
                return 0 if result["migrate_check"].get("at_head") else 1
        elif args.cmd == "counts":
            dbs = args.db or [default_db()]
            if len(dbs) > 2:
                raise BackupError("give one or two --db")
            if len(dbs) == 1:
                print(json.dumps({"database": redact(dbs[0]), "counts": counts(dbs[0])}, indent=2))
                return 0
            res = compare(counts(dbs[0]), counts(dbs[1]))
            res.update(a=redact(dbs[0]), b=redact(dbs[1]))
            print(json.dumps(res, indent=2))
            return 0 if res["equal"] else 1
        else:
            result = bucket_sync(args.src_bucket, args.dst_bucket, image=args.image, network=args.network, check=not args.no_check, dry_run=args.dry_run, backup_dir=args.backup_dir)
    except BackupError as exc:
        print(f"platform_backup: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
