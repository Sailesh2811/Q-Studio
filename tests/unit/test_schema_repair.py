"""A database "current" by number but missing tables and columns is made whole (KI-DB-2; schema_repair.py)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from qstudio_api.schema_repair import plan, repair
from qstudio_api.store import MIGRATIONS, SqliteStore


def _drifted(path: Path) -> None:
    """A fresh database, then shaped like one another checkout migrated: steps 19–20 never ran, foreign tables added."""
    SqliteStore(str(path))._db.close()
    db = sqlite3.connect(path)
    db.executescript(
        """
        DROP TABLE listing_fetches; DROP TABLE ws_tickets; DROP TABLE device_codes;
        CREATE TABLE listings_old AS SELECT id, org_id, created_by, dataset_id, publisher, visibility, status, title,
            summary, intended_use, limitations, biases, provenance, citation_bibtex, license_spdx, task, domain, label,
            source_url, format, bytes, n_rows, n_columns, features, search_text, verified, verified_at, verified_by,
            downloads, uses, adds, curated, seed, latest_version, created, updated FROM listings;
        DROP TABLE listings;
        CREATE TABLE listings (id TEXT PRIMARY KEY, org_id TEXT NOT NULL, created_by TEXT, dataset_id TEXT NOT NULL,
            publisher TEXT NOT NULL, visibility TEXT NOT NULL, status TEXT NOT NULL, title TEXT NOT NULL,
            summary TEXT NOT NULL, intended_use TEXT NOT NULL, limitations TEXT NOT NULL, biases TEXT,
            provenance TEXT NOT NULL, citation_bibtex TEXT, license_spdx TEXT NOT NULL, task TEXT NOT NULL,
            domain TEXT, label TEXT, source_url TEXT, format TEXT, bytes INTEGER, n_rows INTEGER,
            n_columns INTEGER, features INTEGER, search_text TEXT NOT NULL, verified INTEGER NOT NULL,
            verified_at REAL, verified_by TEXT, downloads INTEGER NOT NULL, uses INTEGER NOT NULL,
            adds INTEGER NOT NULL, curated INTEGER NOT NULL, seed TEXT, latest_version INTEGER,
            created REAL NOT NULL, updated REAL NOT NULL, other_branch TEXT);
        DROP TABLE listings_old;
        INSERT INTO listings VALUES ('l1','o',NULL,'d1','p','public','published','Iris','s','u','l',NULL,'p',NULL,
            'CC-BY-4.0','classification',NULL,NULL,NULL,'csv',1,150,5,4,'iris',1,NULL,NULL,0,0,0,1,'iris',1,0,0,'kept');
        CREATE TABLE blender_jobs (id TEXT PRIMARY KEY, org_id TEXT);
        INSERT INTO blender_jobs VALUES ('b1', 'o');
        """
    )
    db.commit()
    db.close()


def test_a_drifted_database_is_repaired_keeping_every_row(tmp_path: Path) -> None:
    path = tmp_path / "runs.db"
    _drifted(path)
    store = SqliteStore(str(path))
    assert any(d.startswith("rebuild table listings") for d in store.repaired)
    assert "create table listing_fetches" in store.repaired
    cols = {r["name"]: r for r in store.query("PRAGMA table_info(listings)")}
    assert {"card", "kind", "qubits"} <= set(cols) and cols["dataset_id"]["notnull"] == 0
    row = store.query("SELECT title, kind, other_branch FROM listings WHERE id = 'l1'")[0]
    assert row == {"title": "Iris", "kind": "hosted", "other_branch": "kept"}  # data and foreign columns kept
    assert store.query("SELECT id FROM blender_jobs") == [{"id": "b1"}]  # foreign tables untouched
    store.execute("INSERT INTO listing_fetches (id, listing_id, org_id, user_id, url, status, max_bytes, created) VALUES ('f', 'l1', 'o', 'u', 'x', 'queued', 1, 0)")
    assert plan(store._db, MIGRATIONS) == []
    assert list(tmp_path.glob("runs.db.bak-*")), "a copy is made before repairing"


def test_a_current_database_is_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "runs.db"
    SqliteStore(str(path))._db.close()
    again = SqliteStore(str(path))
    assert again.repaired == []
    assert not list(tmp_path.glob("runs.db.bak-*"))
