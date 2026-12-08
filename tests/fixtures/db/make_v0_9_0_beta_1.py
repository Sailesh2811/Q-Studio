#!/usr/bin/env python3
"""Regenerate ``tests/fixtures/db/v0.9.0-beta.1.sqlite``: a SQLite store as release v0.9.0-beta.1 wrote it.

    uv run python tests/fixtures/db/make_v0_9_0_beta_1.py            # writes the fixture next to this script
    uv run python tests/fixtures/db/make_v0_9_0_beta_1.py --out X.db

The tag's own code makes the database: ``git archive v0.9.0-beta.1 backend`` is unpacked into a temporary
directory (no worktree, nothing else in the repository changes), and a child Python that imports only that
code (``-I`` and the unpacked packages first on ``sys.path``) runs the tag's ``qstudio migrate``
(``migrate.migrate_all``: product schema 18 and every platform namespace of the release) on an empty file,
then writes a few rows through that schema: an org, a user and the membership, a project with a workflow, a
synced workflow, a run, battery ledger rows (a recharge and a drain of that run), and a dataset. Fixed ids
and times, so a regenerated file holds the same rows. The file is compacted (``PRAGMA page_size = 1024; VACUUM``) at the end.

The migration tests (``tests/unit/test_migration_paths.py``) upgrade a copy of it with this code; CI needs
only the committed file, not the tag. Run this again only if the fixture must change; nothing secret is in it.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TAG = "v0.9.0-beta.1"
OUT = Path(__file__).resolve().parent / "v0.9.0-beta.1.sqlite"

#: Runs inside the child, against the tag's code only.
CHILD = r'''
import json, os, sys
sys.path[:0] = sys.argv[1].split(os.pathsep)
db = sys.argv[2]
from qstudio_api import migrate, store
assert store.__file__.startswith(sys.argv[3]), store.__file__  # the tag's code, never this checkout's
store.set_migration_mode("none")
s = store.PostgresStore(db) if db.startswith(("postgres://", "postgresql://")) else store.SqliteStore(db)
res = migrate.migrate_all(s)
assert res["after"]["at_head"] and s.schema_version() == 18, res
T = 1767225600.0  # 2026-01-01T00:00:00Z
ORG, USER, PROJECT = "o-beta1-org", "u-beta1-user", "p-beta1-project"
graph = {"schema": "qstudio-graph/v0.3", "name": "Bell", "nodes": [{"id": "b", "type": "bell_state", "params": {}}, {"id": "m", "type": "measure"}],
         "edges": [{"id": "e", "source": "b", "sourcePort": "out", "target": "m", "targetPort": "in"}]}
doc = json.dumps({"format": "qstudio-workflow/v1", "name": "Bell", "graph": graph, "layout": {}}, sort_keys=True)
s.execute_many([
    ("INSERT INTO orgs (id, name, personal, created) VALUES (?, ?, ?, ?)", (ORG, "Beta lab", 0, T)),
    ("INSERT INTO users (id, subject, email, name, created) VALUES (?, ?, ?, ?, ?)", (USER, "dev:beta1@example.test", "beta1@example.test", "Beta One", T)),
    ("INSERT INTO memberships (org_id, user_id, role, created) VALUES (?, ?, ?, ?)", (ORG, USER, "admin", T)),
    ("INSERT INTO projects (id, org_id, name, created_by, created, updated) VALUES (?, ?, ?, ?, ?, ?)", (PROJECT, ORG, "Beta project", USER, T, T)),
    ("INSERT INTO project_workflows (id, project_id, org_id, name, folder, favorite, doc, revision, created, updated, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
     ("pw-beta1-bell", PROJECT, ORG, "Bell", None, 1, doc, 3, T, T + 60, USER)),
    ("INSERT INTO workflows (id, org_id, name, doc, version, source, created, updated, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
     ("wf-beta1-synced", ORG, "Bell (synced)", doc, 2, "cli", T, T + 120, USER)),
    ("INSERT INTO datasets (id, org_id, name, description, tags, created_by, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
     ("ds-beta1-iris", ORG, "Iris", "150 flowers, 4 features", json.dumps(["sample"]), USER, T, T)),
    ("INSERT INTO battery_ledger (id, org_id, user_id, delta, reason, run_id, backend, stage, ts, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
     ("l-beta1-recharge", ORG, None, 10_000_000, "recharge", None, None, None, T, json.dumps({"plan": "free"}))),
    ("INSERT INTO battery_ledger (id, org_id, user_id, delta, reason, run_id, backend, stage, ts, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
     ("l-beta1-drain", ORG, USER, -1_250, "drain", "r-beta1-run", "aer_shots", "s0", T + 200, json.dumps({"basis": "0.125 s simulator time"}))),
])
s.create({"id": "r-beta1-run", "created": T + 180, "started": T + 181, "finished": T + 190, "status": "succeeded", "ir_hash": "ir-beta1",
          "workflow_id": "pw-beta1-bell", "workflow_name": "Bell", "project_id": PROJECT, "backends": ["aer_shots"], "graph": graph,
          "config": {"backends": ["aer_shots"]}, "result": {"results": {"aer_shots": {"counts": {"00": 509, "11": 515}}}},
          "events": [{"t": 0.0, "type": "queued", "message": "Queued"}], "org_id": ORG, "user_id": USER})
if isinstance(s, store.SqliteStore):
    s._db.execute("PRAGMA page_size = 1024")
    s._db.execute("VACUUM")
print(json.dumps(res["after"]["schema"]))
'''


def _with_tag_code(target: str, tmp: Path) -> str:
    """Unpack the tag's backend under ``tmp`` and run ``CHILD`` with it against ``target`` (a file or a URL)."""
    src = tmp / "src"
    src.mkdir()
    archive = tmp / "backend.tar"
    subprocess.run(["git", "archive", "--format=tar", "--output", str(archive), TAG, "backend"], cwd=ROOT, check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(src, filter="data")
    packages = sorted(str(p) for p in (src / "backend").iterdir() if p.is_dir())
    env = {k: v for k, v in os.environ.items() if not k.startswith("QSTUDIO_")}
    env.update(QSTUDIO_HOME=str(tmp / "home"), QSTUDIO_OBJECTS_DIR=str(tmp / "objects"))
    env["QSTUDIO_DATABASE_URL" if target.startswith(("postgres://", "postgresql://")) else "QSTUDIO_DB"] = target
    proc = subprocess.run([sys.executable, "-I", "-c", CHILD, os.pathsep.join(packages), target, str(src)], env=env, cwd=tmp, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"the {TAG} code failed to build the database:\n{proc.stderr[-3000:]}")
    return proc.stdout.strip()


def build(out: Path, tmp_root: Path | None = None) -> str:
    """The SQLite fixture, written to ``out``; the schema state the tag's migrate reported."""
    with tempfile.TemporaryDirectory(prefix="qstudio-beta1-", dir=tmp_root) as tmp:
        db = Path(tmp) / "beta1.sqlite"
        schema = _with_tag_code(str(db), Path(tmp))
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(db, out)
        return schema


def build_postgres(url: str, tmp_root: Path | None = None) -> str:
    """The same rows, written by the tag's code into an empty PostgreSQL database (the PostgreSQL migration test)."""
    with tempfile.TemporaryDirectory(prefix="qstudio-beta1-", dir=tmp_root) as tmp:
        return _with_tag_code(url, Path(tmp))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--tmp", type=Path, default=None, help="where the temporary checkout goes (default: the system temp directory)")
    args = ap.parse_args()
    schema = build(args.out, args.tmp)
    print(f"wrote {args.out} ({args.out.stat().st_size} bytes) with {TAG}'s code; schema {schema}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
