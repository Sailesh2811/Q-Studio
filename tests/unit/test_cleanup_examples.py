"""scripts/cleanup_examples.py: report template copies, delete only chosen identical ones."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from conftest import ROOT

SCRIPT = ROOT / "scripts" / "cleanup_examples.py"


def db(tmp: Path) -> Path:
    path = tmp / "runs.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE workflows (id TEXT, org_id TEXT, name TEXT, doc TEXT, updated REAL)")
    con.execute("CREATE TABLE project_workflows (id TEXT, org_id TEXT, name TEXT, doc TEXT, updated REAL, project_id TEXT, deleted_at REAL)")
    grover = json.loads((ROOT / "templates/workflows/grover-search.qstudio.json").read_text())
    edited = json.loads(json.dumps(grover))
    edited["graph"]["nodes"][0]["params"]["n"] = 4
    con.execute("INSERT INTO project_workflows VALUES ('copy', 'o', 'Grover Search', ?, 0, 'p', NULL)", (json.dumps(grover),))
    con.execute("INSERT INTO project_workflows VALUES ('mine', 'o', 'Grover Search', ?, 0, 'p', NULL)", (json.dumps(edited),))
    con.execute("INSERT INTO workflows VALUES ('synced', 'o', 'Grover', ?, 0)", (json.dumps(grover["graph"]),))
    con.commit()
    return path


def run(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], env={"QSTUDIO_DB": str(path), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)


def test_report_lists_identical_copies_and_keeps_the_rest(tmp_path: Path) -> None:
    path = db(tmp_path)
    before = path.read_bytes()
    rows = {r["id"]: r for r in json.loads(run(path, "--report", "--json").stdout)}
    assert rows["copy"]["template"] == "grover-search" and rows["synced"]["template"] == "grover-search"
    assert rows["mine"]["template"] is None
    assert path.read_bytes() == before  # the report never writes


def test_apply_deletes_only_chosen_identical_ids(tmp_path: Path) -> None:
    path = db(tmp_path)
    refused = run(path, "--apply", "--ids", "copy,mine")
    assert refused.returncode != 0 and "mine" in refused.stderr
    assert run(path, "--apply", "--ids", "copy").returncode == 0
    left = {r[0] for r in sqlite3.connect(path).execute("SELECT id FROM project_workflows UNION SELECT id FROM workflows")}
    assert left == {"mine", "synced"}
