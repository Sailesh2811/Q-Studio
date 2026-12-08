"""Find copies of shipped templates stored as workflows; delete only the ones you pick.

    uv run python scripts/cleanup_examples.py --report
    uv run python scripts/cleanup_examples.py --apply --ids w-1,w-2

Scans the platform's synced workflows (`workflows`, from `qstudio sync`) and
project workflows (`project_workflows`). A row whose graph is identical to a
shipped template's (templates/workflows, compared as normalised JSON) is
listed as removable; anything else is listed as possibly user data and kept.
--report never writes: SQLite is opened read-only (no migration runs), so it
is safe on a live database. (With Postgres the store opens as the API opens it.) --apply deletes exactly the ids given, and only
if each is still identical to a template.

Uses QSTUDIO_DB (default ~/.qstudio/runs.db) or QSTUDIO_DATABASE_URL.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TABLES = ("workflows", "project_workflows")


def canonical(graph: Any) -> str:
    """A graph as compared: sorted keys, no layout-only or volatile fields."""

    def strip(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: strip(x) for k, x in sorted(v.items()) if k not in ("position", "savedAt", "resolved")}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v

    return json.dumps(strip(graph), sort_keys=True, separators=(",", ":"))


def shipped() -> dict[str, str]:
    """Canonical graph → template id, for every shipped template."""
    out = {}
    for p in sorted((ROOT / "templates" / "workflows").glob("*.qstudio.json")):
        out[canonical(json.loads(p.read_text(encoding="utf-8"))["graph"])] = p.name.removesuffix(".qstudio.json")
    return out


class Db:
    def __init__(self, write: bool) -> None:
        url = os.environ.get("QSTUDIO_DATABASE_URL")
        if url:
            sys.path.insert(0, str(ROOT / "backend" / "qstudio_api"))
            from qstudio_api.store import open_store

            self.store: Any = open_store()
            self.sqlite = None
        else:
            path = os.environ.get("QSTUDIO_DB") or str(Path.home() / ".qstudio" / "runs.db")
            if not Path(path).is_file():
                raise SystemExit(f"no database at {path}")
            self.path = path
            self.sqlite = sqlite3.connect(f"file:{path}?mode={'rw' if write else 'ro'}", uri=True)
            self.sqlite.row_factory = sqlite3.Row

    def tables(self) -> set[str]:
        if self.sqlite is None:
            return set(TABLES)
        return {r[0] for r in self.sqlite.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    def rows(self, table: str) -> list[dict[str, Any]]:
        cols = "id, org_id, name, doc, updated" + (", project_id, deleted_at" if table == "project_workflows" else "")
        sql = f"SELECT {cols} FROM {table}"  # noqa: S608 - fixed table names
        if self.sqlite is None:
            return [dict(r) for r in self.store.query(sql, ())]
        return [dict(r) for r in self.sqlite.execute(sql)]

    def delete(self, table: str, org_id: str, wf_id: str) -> None:
        sql = f"DELETE FROM {table} WHERE id = ? AND org_id = ?"  # noqa: S608
        if self.sqlite is None:
            self.store.execute(sql, (wf_id, org_id))
        else:
            with self.sqlite:
                self.sqlite.execute(sql, (wf_id, org_id))


def scan(db: Db) -> list[dict[str, Any]]:
    known = shipped()
    out = []
    for table in TABLES:
        if table not in db.tables():
            continue
        for r in db.rows(table):
            try:
                doc = json.loads(r["doc"])
                graph = doc.get("graph", doc)
            except (TypeError, ValueError):
                graph = None
            match = known.get(canonical(graph)) if graph is not None else None
            out.append({"table": table, "id": r["id"], "org_id": r["org_id"], "name": r["name"], "template": match, "trashed": bool(r.get("deleted_at"))})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--apply", action="store_true")
    ap.add_argument("--ids", default="", help="with --apply: comma-separated workflow ids from the report")
    ap.add_argument("--json", action="store_true", help="the report as JSON")
    args = ap.parse_args()
    db = Db(write=args.apply)
    rows = scan(db)
    if args.report:
        if args.json:
            print(json.dumps(rows, indent=2))
            return 0
        removable = [r for r in rows if r["template"]]
        kept = [r for r in rows if not r["template"]]
        print(f"{len(rows)} workflow(s) scanned in {', '.join(TABLES)}.")
        print(f"\nIdentical to a shipped template (removable with --apply --ids …): {len(removable)}")
        for r in removable:
            print(f"  {r['id']:<40} {r['table']:<18} {r['name']!r} = template {r['template']}{' (in Trash)' if r['trashed'] else ''}")
        print(f"\nPossibly user data, kept: {len(kept)}")
        for r in kept:
            print(f"  {r['id']:<40} {r['table']:<18} {r['name']!r}{' (in Trash)' if r['trashed'] else ''}")
        return 0
    wanted = {i.strip() for i in args.ids.split(",") if i.strip()}
    if not wanted:
        raise SystemExit("--apply needs --ids (from --report)")
    by_id = {r["id"]: r for r in rows}
    missing = wanted - set(by_id)
    edited = [i for i in wanted & set(by_id) if not by_id[i]["template"]]
    if missing or edited:
        raise SystemExit(f"refused: unknown ids {sorted(missing)}; not identical to a template {sorted(edited)}")
    for i in sorted(wanted):
        r = by_id[i]
        db.delete(r["table"], r["org_id"], i)
        print(f"deleted {i} ({r['table']}, {r['name']!r})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
