#!/usr/bin/env python3
"""Seed a THROWAWAY SQLite database to the nominal-load size of config/slo.yaml (owner decision 5).

    QSTUDIO_DB=$T/load.db uv run python scripts/seed_load_dataset.py --db $T/load.db [--config config/slo.yaml]
    # staging (PostgreSQL, schema already migrated): the signed-in test accounts' orgs get data first
    uv run python scripts/seed_load_dataset.py --database-url "$STAGING_DATABASE_URL" --existing-orgs 25 --i-know-this-is-not-production

Default size (``nominal_load.dataset``): 100 accounts (each a dev sign-in ``load-seed-NNN@example.com`` with its
personal org and 2 projects), 10,000 runs (100 per account, created over the last 30 days, ~94% succeeded) and
50,000 artifact records (5 per run). Runs and artifacts are direct inserts (fast: one transaction each), but valid
rows the API lists and opens (``GET /runs``, ``GET /runs/{id}``, ``GET /v1/artifacts``); artifact contents are not
written (file downloads are excluded from the nominal load). The schema is created by the store itself (the same
migrations as the API). Refuses an existing non-empty runs table unless ``--force``, and production always.

``--existing-orgs N`` (staging, where sign-in is Supabase and the dev accounts cannot sign in): the first N
accounts are the N oldest orgs already in the database (the test accounts, after each signed in once), the rest
are created as above. ``--database-url`` writes to PostgreSQL (not run in this repository's tests: no PostgreSQL
there; the SQL is the same with ``%s`` placeholders).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("counts", "params", "table", "plot", "report")
GRAPH = {
    "schema": "qstudio-graph/v0.2",
    "name": "GHZ state",
    "nodes": [{"id": "ghz", "type": "ghz", "params": {"n": 4}}, {"id": "m", "type": "measure", "params": {}}],
    "edges": [{"id": "ghz.out->m.in", "source": "ghz", "sourcePort": "out", "target": "m", "targetPort": "in", "kind": "measure"}],
}


def email(i: int) -> str:
    return f"load-seed-{i:03d}@example.com"


def sizes(config: Path) -> dict[str, int]:
    import yaml

    d = (yaml.safe_load(config.read_text()) or {}).get("nominal_load", {}).get("dataset", {})
    return {"accounts": int(d.get("accounts", 100)), "runs": int(d.get("runs", 10_000)), "artifacts": int(d.get("artifacts", 50_000))}


def seed(db: Path | None, accounts: int, runs: int, artifacts: int, *, seed_value: int = 7, force: bool = False, database_url: str | None = None, existing_orgs: int = 0) -> dict[str, Any]:
    if (os.environ.get("QSTUDIO_ENV") or "").strip().lower() == "production" and database_url is None:
        raise SystemExit("seed_load_dataset: refused with QSTUDIO_ENV=production (a throwaway database only)")
    from qstudio_api.auth import Accounts

    t0 = time.perf_counter()
    if database_url:
        import psycopg

        from qstudio_api.store import PostgresStore

        store: Any = PostgresStore(database_url)
        con: Any = psycopg.connect(database_url)
        ph = "%s"
    else:
        assert db is not None
        os.environ["QSTUDIO_DB"] = str(db)  # the store and Accounts below touch nothing else
        from qstudio_api.store import SqliteStore

        store = SqliteStore(str(db))  # creates the schema (the API's own migrations)
        con = sqlite3.connect(str(db))
        ph = "?"
    if store.query("SELECT COUNT(*) AS n FROM runs")[0]["n"] and not force:
        raise SystemExit(f"{database_url and 'the database' or db} already has runs: seed a fresh throwaway database (or --force)")
    acc = Accounts(store)
    rng = random.Random(seed_value)
    now = time.time()
    people: list[tuple[str, str]] = []
    if existing_orgs:
        for row in store.query("SELECT m.org_id, m.user_id FROM memberships m JOIN orgs o ON o.id = m.org_id WHERE m.role = 'admin' ORDER BY o.created LIMIT ?", (existing_orgs,)):
            people.append((str(row["user_id"]), str(row["org_id"])))
    for i in range(len(people), accounts):
        uid = acc.user_for_subject(f"dev:{email(i)}", email(i), f"Load {i:03d}")
        org = store.query("SELECT org_id FROM memberships WHERE user_id = ?", (uid,))[0]["org_id"]
        people.append((uid, org))

    def many(sql: str, rows: list[tuple[Any, ...]]) -> None:
        cur = con.cursor()
        cur.executemany(sql.replace("?", ph), rows)

    with con.transaction() if database_url else con:
        many(
            "INSERT INTO projects (id, org_id, name, created_by, created, updated, deleted_at) VALUES (?, ?, ?, ?, ?, ?, NULL)",
            [(f"p-load-{i:03d}-{k}", org, f"Load project {k + 1}", uid, now - 40 * 86400, now - rng.uniform(0, 30) * 86400) for i, (uid, org) in enumerate(people) for k in range(2)],
        )
    per = max(1, runs // max(1, accounts))
    graph = json.dumps(GRAPH, separators=(",", ":"))
    run_rows: list[tuple[Any, ...]] = []
    art_rows: list[tuple[Any, ...]] = []
    arts_per_run = max(1, artifacts // max(1, runs))
    versions = json.dumps({"qstudio": "load-seed"})
    for i, (uid, org) in enumerate(people):
        for r in range(per):
            if len(run_rows) >= runs:
                break
            rid = f"r-load-{i:03d}-{r:04d}-{uuid.UUID(int=rng.getrandbits(128)).hex[:8]}"
            created = now - rng.uniform(0, 30 * 86400)
            failed = rng.random() < 0.06
            counts = {"0000": rng.randint(400, 600), "1111": rng.randint(400, 600)}
            result = None if failed else json.dumps({"backends": {"aer_shots": {"counts": counts, "shots": sum(counts.values())}}}, separators=(",", ":"))
            wid = f"w-load-{i:03d}-{r % 4}"
            run_rows.append((
                rid, created, created + 0.4, created + 1.2 + rng.random(), "failed" if failed else "succeeded", hashlib.sha256(rid.encode()).hexdigest(), None,
                wid, f"Load workflow {r % 4 + 1}", f"p-load-{i:03d}-{r % 2}", json.dumps(["aer_shots"]), graph, json.dumps({"stages": []}),
                json.dumps({"backends": ["aer_shots"]}), versions, result, "Seeded failure (load test)." if failed else None,
                json.dumps([{"t": 0.0, "type": "queued", "message": "Queued", "ts": created + 0.3}]), org, uid,
            ))
            for k in range(arts_per_run):
                if len(art_rows) >= artifacts:
                    break
                kind = KINDS[k % len(KINDS)]
                aid = f"a-{rid}-{k}"
                art_rows.append((
                    aid, org, uid, kind, f"{kind} of run {r + 1}", "json", "application/json", hashlib.sha256(aid.encode()).hexdigest(), rng.randint(200, 40_000),
                    json.dumps([kind]), json.dumps({"kind": kind}), 1, None, rid, wid, f"Load workflow {r % 4 + 1}", "m", "out", None,
                    hashlib.sha256(rid.encode()).hexdigest(), json.dumps({"run": rid, "seeded": "load"}), created + 1.5,
                ))
    with con.transaction() if database_url else con:
        many(
            "INSERT INTO runs (id, created, started, finished, status, ir_hash, graph_hash, workflow_id, workflow_name, project_id, backends, graph, ir, config, versions, result, error, events, org_id, user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            run_rows,
        )
        many(
            "INSERT INTO artifacts (id, org_id, user_id, kind, name, format, media_type, sha256, bytes, tags, preview, complete, cached_from, run_id, workflow_id, workflow_name, node, port, stage, ir_hash, lineage, created) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            art_rows,
        )
    con.execute("ANALYZE")
    con.commit()
    con.close()
    got = {t: store.query(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"] for t in ("users", "orgs", "projects", "runs", "artifacts")}
    return {"db": str(db) if db else "postgresql (url not printed)", "rows": got, "seconds": round(time.perf_counter() - t0, 1), "emails": f"{email(0)} .. {email(accounts - 1)}"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--db", type=Path, help="the throwaway SQLite file (created)")
    where.add_argument("--database-url", help="a staging PostgreSQL database, schema migrated (needs --i-know-this-is-not-production)")
    ap.add_argument("--existing-orgs", type=int, default=0, help="give the first N accounts' data to the N oldest orgs already there (staging test accounts)")
    ap.add_argument("--i-know-this-is-not-production", dest="confirmed", action="store_true")
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "slo.yaml")
    ap.add_argument("--accounts", type=int)
    ap.add_argument("--runs", type=int)
    ap.add_argument("--artifacts", type=int)
    ap.add_argument("--force", action="store_true", help="add to a database that already has runs")
    args = ap.parse_args(argv)
    n = sizes(args.config)
    if args.database_url and not args.confirmed:
        ap.error("--database-url writes thousands of rows: add --i-know-this-is-not-production (staging only)")
    out = seed(args.db, args.accounts or n["accounts"], args.runs or n["runs"], args.artifacts or n["artifacts"], force=args.force, database_url=args.database_url, existing_orgs=args.existing_orgs)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
