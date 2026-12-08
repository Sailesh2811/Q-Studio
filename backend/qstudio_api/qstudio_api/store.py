"""Persistence: runs, accounts, the library, shares, secrets and the result cache.

A run record keeps the graph, the IR it built, the run config (backends,
condition sets and seeds), the package versions, the per-stage compiled code
(inside ``result``), the event log and the results — everything needed to
re-run it exactly.

``Store`` is the interface. ``SqlStore`` implements it once, in SQL that
both drivers accept, over two drivers:

* SQLite (default; one file, standard library) — ``QSTUDIO_DB`` or
  ``~/.qstudio/runs.db``;
* Postgres — set ``QSTUDIO_DATABASE_URL=postgresql://…`` (the
  docker-compose platform does).

The schema is versioned; both drivers run the same steps. In development and
staging a store migrates itself when it is opened (as before). With
``QSTUDIO_ENV=production`` it never does: migrations are an explicit release
step (``qstudio migrate``, ``qstudio_api.migrate``, under a database lock), and
opening a store whose schema is behind the code raises ``SchemaBehindError``.
"""

from __future__ import annotations

import contextlib
import json
import qstudio_config
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

#: Bump with a migration step in ``MIGRATIONS``.
#: 1 runs · 2 tenancy, users, orgs, memberships, library, shares, forks ·
#: 3 secrets, result cache, cache provenance and offloaded results on runs ·
#: 4 Batteries: ledger, plans, billing periods, budgets, alerts, gifts, boosts, profiles ·
#: 5 deployed instances: instances, deployments, API keys, environment variables, request and usage records ·
#: 6 variational-loop checkpoints on runs · 7 verifications · 8 synced workflow documents ·
#: 9 sweep points, instance jobs · 10 the stage cache · 11 datasets, dataset versions, uploads ·
#: 12 artifacts, artifact references, retention policies ·
#: 13 projects, project workflows (with a Trash), folders, project secrets, user settings ·
#: 14 user snippets · 15 the checks report on runs, checks cached by content ·
#: 16 artifacts: display name, your tags, pinned and starred.
#: 19 sign-in (Phase 2.2): account status, MFA, sign-out-everywhere, personal tokens, device codes, socket tickets.
#: 20 marketplace link-out listings (nullable dataset_id, kind, fetch_subset, max_bytes, qubits), listing fetches.
#: 21 the Studio Middleware (Phase 2.3): the stage report on runs, the stage cache, stale marks.
#: 22 specs and their versions, S8's report on runs, provenance bundles, Device Profiles.
SCHEMA_VERSION = 22

class SchemaBehindError(RuntimeError):
    """The database schema is older than this code and this process may not migrate it (production)."""


class SchemaAheadError(RuntimeError):
    """The database schema is newer than this code (KI-DB-1): a newer release migrated it. Never opened."""


#: "migrate" (apply missing steps when a store opens), "check" (refuse a schema that is behind) or
#: "none" (neither: ``qstudio_api.migrate`` opens the store, takes the lock, then migrates). ``None``:
#: "check" with QSTUDIO_ENV=production, else "migrate".
_mode_override: str | None = None


def set_migration_mode(mode: str | None) -> None:
    if mode not in (None, "migrate", "check", "none"):
        raise ValueError(f"unknown migration mode {mode!r}")
    global _mode_override
    _mode_override = mode


def migration_mode() -> str:
    if _mode_override is not None:
        return _mode_override
    return "check" if (qstudio_config.environ.get("QSTUDIO_ENV") or "").strip().lower() == "production" else "migrate"


def behind_message(what: str, have: int, want: int) -> str:
    return (
        f"The database schema ({what}) is at step {have}, this code needs step {want}, and QSTUDIO_ENV=production never migrates on start. "
        "Run the release step first: `qstudio migrate` (or `python -m qstudio_api.migrate`; on Railway it is the api service's pre-deploy command)."
    )


def ahead_message(what: str, have: int, know: int) -> str:
    return (
        f"The database schema ({what}) is at step {have}, but this code only knows {know} steps: a newer release migrated this database. "
        "Refusing to start, because this code would skip or misread what it does not know. Run the newer release, or roll back by restoring "
        "the backup taken before that release migrated (`qstudio migrate` writes one; docs/release/ROLLBACK.md)."
    )


LOCAL_ORG = "local"
LOCAL_USER = "local"

#: JSON-encoded columns.
_JSON = ("backends", "graph", "ir", "config", "versions", "result", "events", "checkpoint", "checks", "middleware", "middleware_post")
_COLUMNS = (
    "id",
    "created",
    "started",
    "finished",
    "status",
    "ir_hash",
    "graph_hash",
    "workflow_id",
    "workflow_name",
    "project_id",
    "backends",
    "graph",
    "ir",
    "config",
    "versions",
    "result",
    "error",
    "events",
    "rerun_of",
    "compare_id",
    "org_id",
    "user_id",
    "cache_key",
    "cached_from",
    "result_ref",
    "result_bytes",
    "checkpoint",
    "checks",
    "middleware",
    "middleware_post",
)
#: What a history list needs; the heavy columns stay out of it.
_SUMMARY = ("id", "created", "started", "finished", "status", "ir_hash", "workflow_id", "workflow_name", "project_id", "backends", "error", "rerun_of", "compare_id", "cached_from")

# Migration steps. ``{FLOAT}`` is a 64-bit float in each dialect (SQLite REAL
# is already 8 bytes; Postgres REAL is 4, too coarse for Unix timestamps).
MIGRATIONS: list[list[str]] = [
    [
        """CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, created {FLOAT} NOT NULL, started {FLOAT}, finished {FLOAT},
            status TEXT NOT NULL, ir_hash TEXT NOT NULL, graph_hash TEXT,
            workflow_id TEXT, workflow_name TEXT, project_id TEXT, backends TEXT,
            graph TEXT, ir TEXT, config TEXT, versions TEXT,
            result TEXT, error TEXT, events TEXT, rerun_of TEXT, compare_id TEXT)""",
        "CREATE INDEX IF NOT EXISTS runs_workflow ON runs (workflow_id, created)",
        "CREATE INDEX IF NOT EXISTS runs_project ON runs (project_id, created)",
        "CREATE INDEX IF NOT EXISTS runs_ir ON runs (ir_hash)",
        "CREATE INDEX IF NOT EXISTS runs_compare ON runs (compare_id)",
    ],
    [
        "ALTER TABLE runs ADD COLUMN org_id TEXT",
        "ALTER TABLE runs ADD COLUMN user_id TEXT",
        # Runs from before accounts belonged to the single local user.
        f"UPDATE runs SET org_id = '{LOCAL_ORG}', user_id = '{LOCAL_USER}' WHERE org_id IS NULL",
        "CREATE INDEX IF NOT EXISTS runs_org ON runs (org_id, created)",
        "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, subject TEXT UNIQUE NOT NULL, email TEXT,
            name TEXT, created {FLOAT} NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS orgs (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, personal INTEGER NOT NULL,
            created {FLOAT} NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS memberships (
            org_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL,
            created {FLOAT} NOT NULL, PRIMARY KEY (org_id, user_id))""",
        """CREATE TABLE IF NOT EXISTS library (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            name TEXT NOT NULL, version TEXT NOT NULL, description TEXT,
            tags TEXT, visibility TEXT NOT NULL, node TEXT NOT NULL,
            node_type TEXT, is_unitary INTEGER, created {FLOAT} NOT NULL,
            UNIQUE (org_id, name, version))""",
        "CREATE INDEX IF NOT EXISTS library_visibility ON library (visibility)",
        """CREATE TABLE IF NOT EXISTS shares (
            token TEXT PRIMARY KEY, org_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            name TEXT, doc TEXT NOT NULL, run_id TEXT, created {FLOAT} NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS forks (
            id TEXT PRIMARY KEY, share_token TEXT NOT NULL, org_id TEXT NOT NULL,
            user_id TEXT NOT NULL, created {FLOAT} NOT NULL)""",
    ],
    [
        "ALTER TABLE runs ADD COLUMN cache_key TEXT",
        "ALTER TABLE runs ADD COLUMN cached_from TEXT",
        "ALTER TABLE runs ADD COLUMN result_ref TEXT",
        """CREATE TABLE IF NOT EXISTS secrets (
            org_id TEXT NOT NULL, name TEXT NOT NULL, ciphertext TEXT NOT NULL,
            created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL, PRIMARY KEY (org_id, name))""",
        """CREATE TABLE IF NOT EXISTS result_cache (
            key TEXT NOT NULL, org_id TEXT NOT NULL, run_id TEXT NOT NULL,
            created {FLOAT} NOT NULL, PRIMARY KEY (org_id, key))""",
    ],
    [
        "ALTER TABLE runs ADD COLUMN result_bytes BIGINT",
        # Append-only: rows are inserted, never updated or deleted. A level is SUM(delta).
        # Amounts are millionths of a battery.
        """CREATE TABLE IF NOT EXISTS battery_ledger (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT, delta BIGINT NOT NULL,
            reason TEXT NOT NULL, run_id TEXT, backend TEXT, stage TEXT,
            ts {FLOAT} NOT NULL, meta TEXT)""",
        "CREATE INDEX IF NOT EXISTS ledger_org ON battery_ledger (org_id, ts)",
        "CREATE INDEX IF NOT EXISTS ledger_run ON battery_ledger (run_id)",
        """CREATE TABLE IF NOT EXISTS org_plans (
            org_id TEXT PRIMARY KEY, plan TEXT NOT NULL, anchor {FLOAT} NOT NULL,
            assigned_by TEXT, updated {FLOAT} NOT NULL)""",
        # One row per billing period that has been recharged (makes recharge idempotent).
        """CREATE TABLE IF NOT EXISTS battery_periods (
            org_id TEXT NOT NULL, start {FLOAT} NOT NULL, done {FLOAT} NOT NULL,
            PRIMARY KEY (org_id, start))""",
        # user_id '' is the org-wide budget.
        """CREATE TABLE IF NOT EXISTS battery_budgets (
            org_id TEXT NOT NULL, user_id TEXT NOT NULL, monthly_cap BIGINT NOT NULL,
            updated {FLOAT} NOT NULL, PRIMARY KEY (org_id, user_id))""",
        """CREATE TABLE IF NOT EXISTS battery_alerts (
            org_id TEXT NOT NULL, user_id TEXT NOT NULL, period {FLOAT} NOT NULL,
            threshold INTEGER NOT NULL, ts {FLOAT} NOT NULL,
            PRIMARY KEY (org_id, user_id, period, threshold))""",
        """CREATE TABLE IF NOT EXISTS gifts (
            id TEXT PRIMARY KEY, from_user TEXT NOT NULL, from_org TEXT NOT NULL,
            to_org TEXT NOT NULL, to_user TEXT, amount BIGINT NOT NULL, note TEXT,
            ts {FLOAT} NOT NULL, seen INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS boosts (
            id TEXT PRIMARY KEY, from_user TEXT NOT NULL, from_org TEXT NOT NULL,
            to_org TEXT NOT NULL, amount BIGINT NOT NULL, ts {FLOAT} NOT NULL,
            until {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS boosts_to ON boosts (to_org, until)",
        """CREATE TABLE IF NOT EXISTS profiles (
            user_id TEXT PRIMARY KEY, cosmetics TEXT NOT NULL, updated {FLOAT} NOT NULL)""",
    ],
    [
        # id is the public slug: <id>.localhost and /i/<id>/.
        """CREATE TABLE IF NOT EXISTS instances (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT, name TEXT NOT NULL,
            environment TEXT NOT NULL, project TEXT, status TEXT NOT NULL, size TEXT NOT NULL,
            replicas INTEGER NOT NULL, backend TEXT NOT NULL, conditions TEXT,
            current_deployment TEXT, tunnel_url TEXT, created {FLOAT} NOT NULL,
            updated {FLOAT} NOT NULL, last_request {FLOAT}, uptime_charged_at {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS instances_org ON instances (org_id, environment)",
        """CREATE TABLE IF NOT EXISTS deployments (
            id TEXT PRIMARY KEY, instance_id TEXT NOT NULL, version INTEGER NOT NULL,
            status TEXT NOT NULL, source TEXT NOT NULL, from_deployment TEXT,
            graph TEXT NOT NULL, ir TEXT NOT NULL, ir_hash TEXT NOT NULL, image TEXT,
            logs TEXT, error TEXT, created_by TEXT, created {FLOAT} NOT NULL, finished {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS deployments_instance ON deployments (instance_id, version)",
        """CREATE TABLE IF NOT EXISTS instance_keys (
            id TEXT PRIMARY KEY, instance_id TEXT NOT NULL, org_id TEXT NOT NULL, name TEXT NOT NULL,
            prefix TEXT NOT NULL, hash TEXT UNIQUE NOT NULL, created {FLOAT} NOT NULL,
            last_used {FLOAT}, revoked {FLOAT})""",
        """CREATE TABLE IF NOT EXISTS env_variables (
            org_id TEXT NOT NULL, environment TEXT NOT NULL, name TEXT NOT NULL,
            ciphertext TEXT NOT NULL, created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL,
            PRIMARY KEY (org_id, environment, name))""",
        """CREATE TABLE IF NOT EXISTS instance_requests (
            id TEXT PRIMARY KEY, instance_id TEXT NOT NULL, ts {FLOAT} NOT NULL, method TEXT,
            path TEXT, status INTEGER, ms {FLOAT}, key_id TEXT)""",
        "CREATE INDEX IF NOT EXISTS instance_requests_ts ON instance_requests (instance_id, ts)",
        """CREATE TABLE IF NOT EXISTS instance_usage (
            id TEXT PRIMARY KEY, instance_id TEXT NOT NULL, ts {FLOAT} NOT NULL, job_id TEXT,
            key_id TEXT, cached INTEGER NOT NULL, queue_ms {FLOAT}, micro BIGINT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS instance_usage_ts ON instance_usage (instance_id, ts)",
    ],
    [
        # Variational loops checkpoint here (per hybrid stage) so a paused,
        # cancelled or interrupted run can resume where it stopped.
        "ALTER TABLE runs ADD COLUMN checkpoint TEXT",
    ],
    [
        # Verify button results, by the block's version hash (badges, promotion to Subroutine).
        """CREATE TABLE IF NOT EXISTS verifications (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT, node_hash TEXT NOT NULL,
            node_type TEXT, spec_hash TEXT NOT NULL, spec TEXT NOT NULL, passed INTEGER,
            result TEXT NOT NULL, created {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS verifications_node ON verifications (org_id, node_hash, created)",
    ],
    [
        # Workflow documents shared by a synced file (qstudio sync) and the canvas.
        """CREATE TABLE IF NOT EXISTS workflows (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, name TEXT NOT NULL, doc TEXT NOT NULL,
            version INTEGER NOT NULL, source TEXT, created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL,
            updated_by TEXT)""",
        "CREATE INDEX IF NOT EXISTS workflows_org ON workflows (org_id, updated)",
    ],
    [
        # Sweep points by content (IR, values, conditions, seed, versions): an
        # overlapping sweep only computes its new points. Per org.
        """CREATE TABLE IF NOT EXISTS sweep_points (
            org_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, created {FLOAT} NOT NULL,
            PRIMARY KEY (org_id, key))""",
        # Instance sweep jobs, kept by the control plane so they outlive an instance's sleep or restart.
        """CREATE TABLE IF NOT EXISTS instance_jobs (
            id TEXT PRIMARY KEY, instance_id TEXT NOT NULL, status TEXT NOT NULL, doc TEXT NOT NULL,
            created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS instance_jobs_instance ON instance_jobs (instance_id, created)",
    ],
    [
        # Finished stages by content, so a notebook's next cell reuses the
        # stages it shares with the last run. Per org.
        """CREATE TABLE IF NOT EXISTS stage_cache (
            org_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, created {FLOAT} NOT NULL,
            PRIMARY KEY (org_id, key))""",
    ],
    [
        # Datasets: named, per org; each upload of new bytes is a new immutable
        # version. ``sha256`` is the uploaded file, ``table_sha256`` its Parquet
        # form (both blobs, deduplicated per org).
        """CREATE TABLE IF NOT EXISTS datasets (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, name TEXT NOT NULL, description TEXT,
            tags TEXT, created_by TEXT, created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL,
            UNIQUE (org_id, name))""",
        """CREATE TABLE IF NOT EXISTS dataset_versions (
            id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, org_id TEXT NOT NULL, version INTEGER NOT NULL,
            sha256 TEXT NOT NULL, bytes BIGINT NOT NULL, filename TEXT NOT NULL, format TEXT NOT NULL,
            table_sha256 TEXT NOT NULL, table_bytes BIGINT NOT NULL, metadata TEXT NOT NULL,
            scan TEXT NOT NULL, created_by TEXT, created {FLOAT} NOT NULL,
            UNIQUE (dataset_id, version), UNIQUE (dataset_id, sha256))""",
        "CREATE INDEX IF NOT EXISTS dataset_versions_sha ON dataset_versions (org_id, sha256)",
        # Resumable uploads: parts are objects until the upload completes.
        """CREATE TABLE IF NOT EXISTS uploads (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT, filename TEXT NOT NULL,
            size BIGINT NOT NULL, sha256 TEXT NOT NULL, chunk BIGINT NOT NULL, parts TEXT NOT NULL,
            created {FLOAT} NOT NULL, expires {FLOAT} NOT NULL)""",
    ],
    [
        # Everything a run produces, saved automatically; immutable rows over
        # content-addressed blobs. ``lineage`` answers "where did this come from".
        """CREATE TABLE IF NOT EXISTS artifacts (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT, kind TEXT NOT NULL, name TEXT NOT NULL,
            format TEXT NOT NULL, media_type TEXT NOT NULL, sha256 TEXT NOT NULL, bytes BIGINT NOT NULL,
            tags TEXT NOT NULL, preview TEXT NOT NULL, complete INTEGER NOT NULL, cached_from TEXT,
            run_id TEXT, workflow_id TEXT, workflow_name TEXT, node TEXT, port TEXT, stage TEXT,
            ir_hash TEXT, lineage TEXT NOT NULL, created {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS artifacts_org ON artifacts (org_id, created)",
        "CREATE INDEX IF NOT EXISTS artifacts_run ON artifacts (run_id)",
        "CREATE INDEX IF NOT EXISTS artifacts_workflow ON artifacts (org_id, workflow_id, created)",
        "CREATE INDEX IF NOT EXISTS artifacts_sha ON artifacts (org_id, sha256)",
        # What depends on what: a deployment on a model, an artifact derived from another.
        """CREATE TABLE IF NOT EXISTS artifact_refs (
            org_id TEXT NOT NULL, artifact_id TEXT NOT NULL, ref_type TEXT NOT NULL, ref_id TEXT NOT NULL,
            relation TEXT NOT NULL, created {FLOAT} NOT NULL, PRIMARY KEY (artifact_id, ref_type, ref_id))""",
        "CREATE INDEX IF NOT EXISTS artifact_refs_ref ON artifact_refs (org_id, ref_type, ref_id)",
        # Per workspace ('' workflow) and optional per-workflow overrides.
        """CREATE TABLE IF NOT EXISTS retention_policies (
            org_id TEXT NOT NULL, workflow_id TEXT NOT NULL, policy TEXT NOT NULL, updated {FLOAT} NOT NULL,
            PRIMARY KEY (org_id, workflow_id))""",
    ],
    [
        # Projects and their workflows on the platform (they lived in the browser before).
        # ``deleted_at`` set = in the Trash, restorable until the sweeper purges it.
        """CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, name TEXT NOT NULL, created_by TEXT,
            created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL, deleted_at {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS projects_org ON projects (org_id, updated)",
        # Ids are per org (a browser's ids are kept on import), so the key includes the org.
        """CREATE TABLE IF NOT EXISTS project_workflows (
            id TEXT NOT NULL, project_id TEXT NOT NULL, org_id TEXT NOT NULL, name TEXT NOT NULL,
            folder TEXT, favorite INTEGER NOT NULL, doc TEXT NOT NULL, revision INTEGER NOT NULL,
            template_provenance TEXT, created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL,
            updated_by TEXT, deleted_at {FLOAT}, PRIMARY KEY (org_id, id))""",
        "CREATE INDEX IF NOT EXISTS project_workflows_project ON project_workflows (org_id, project_id, updated)",
        """CREATE TABLE IF NOT EXISTS project_folders (
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL, org_id TEXT NOT NULL, name TEXT NOT NULL,
            position INTEGER NOT NULL)""",
        # Per-project secrets, sealed like org secrets; ``notebook`` = available to this project's runs.
        """CREATE TABLE IF NOT EXISTS project_secrets (
            project_id TEXT NOT NULL, org_id TEXT NOT NULL, name TEXT NOT NULL, ciphertext TEXT NOT NULL,
            notebook INTEGER NOT NULL, created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL,
            PRIMARY KEY (project_id, name))""",
        """CREATE TABLE IF NOT EXISTS user_settings (
            user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated {FLOAT} NOT NULL,
            PRIMARY KEY (user_id, key))""",
    ],
    [
        # Snippets users save (shipped ones are files in templates/snippets).
        """CREATE TABLE IF NOT EXISTS snippets (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT, title TEXT NOT NULL, description TEXT,
            tags TEXT NOT NULL, fragment TEXT NOT NULL, created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS snippets_org ON snippets (org_id, updated)",
    ],
    [
        # The automated checks before a run (pipeline.py): the report, kept with the run.
        "ALTER TABLE runs ADD COLUMN checks TEXT",
        # Check results by content (IR, compile choice, target, backend, check version…), per org.
        """CREATE TABLE IF NOT EXISTS check_results (
            org_id TEXT NOT NULL, key TEXT NOT NULL, report TEXT NOT NULL, created {FLOAT} NOT NULL,
            PRIMARY KEY (org_id, key))""",
    ],
    [
        # What a user changes about an artifact; the recorded name and tags stay as they were.
        "ALTER TABLE artifacts ADD COLUMN display_name TEXT",
        "ALTER TABLE artifacts ADD COLUMN user_tags TEXT",
        "ALTER TABLE artifacts ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE artifacts ADD COLUMN starred INTEGER NOT NULL DEFAULT 0",
    ],
    [
        # The Dataset Marketplace: a listing is a dataset with a data card, visible by its
        # visibility once published; counts are real. Curated listings come from templates/datasets.
        """CREATE TABLE IF NOT EXISTS listings (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, created_by TEXT, dataset_id TEXT NOT NULL,
            publisher TEXT NOT NULL, visibility TEXT NOT NULL, status TEXT NOT NULL, title TEXT NOT NULL,
            summary TEXT NOT NULL, intended_use TEXT NOT NULL, limitations TEXT NOT NULL, biases TEXT,
            provenance TEXT NOT NULL, citation_bibtex TEXT, license_spdx TEXT NOT NULL, task TEXT NOT NULL,
            domain TEXT, label TEXT, source_url TEXT, format TEXT, bytes INTEGER, n_rows INTEGER,
            n_columns INTEGER, features INTEGER, search_text TEXT NOT NULL, verified INTEGER NOT NULL,
            verified_at {FLOAT}, verified_by TEXT, downloads INTEGER NOT NULL, uses INTEGER NOT NULL,
            adds INTEGER NOT NULL, curated INTEGER NOT NULL, seed TEXT, latest_version INTEGER,
            created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS listings_visible ON listings (status, visibility, org_id)",
        "CREATE INDEX IF NOT EXISTS listings_seed ON listings (seed)",
        """CREATE TABLE IF NOT EXISTS listing_versions (
            id TEXT PRIMARY KEY, listing_id TEXT NOT NULL, version INTEGER NOT NULL,
            dataset_version INTEGER NOT NULL, sha256 TEXT NOT NULL, changelog TEXT, card TEXT NOT NULL,
            card_md TEXT NOT NULL, stats TEXT NOT NULL, spark TEXT, latest INTEGER NOT NULL,
            created {FLOAT} NOT NULL, UNIQUE (listing_id, version))""",
        """CREATE TABLE IF NOT EXISTS listing_reports (
            id TEXT PRIMARY KEY, listing_id TEXT NOT NULL, reporter_org TEXT NOT NULL, reporter TEXT,
            reason TEXT NOT NULL, status TEXT NOT NULL, reviewer TEXT, notes TEXT, created {FLOAT} NOT NULL,
            resolved {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS listing_reports_status ON listing_reports (status, created)",
    ],
    [
        # Aiden's memory: conversations per user (resumable from any device) and the
        # notes a user asked it to keep.
        """CREATE TABLE IF NOT EXISTS assistant_chats (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT NOT NULL, title TEXT NOT NULL,
            created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS assistant_chats_user ON assistant_chats (org_id, user_id, updated)",
        """CREATE TABLE IF NOT EXISTS assistant_messages (
            id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
            thinking TEXT, extra TEXT, created {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS assistant_messages_chat ON assistant_messages (chat_id, created)",
        """CREATE TABLE IF NOT EXISTS assistant_notes (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT NOT NULL, text TEXT NOT NULL,
            created {FLOAT} NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS assistant_notes_user ON assistant_notes (org_id, user_id, created)",
    ],
    [
        # Phase 2.2 A2/A3 (docs/phase2_2/PLAN.md §2.3–2.7): sign-in with Supabase. An account's
        # status (no row: active), MFA as Supabase last reported it (enforced on every request),
        # tokens issued before a "sign out everywhere" refused, personal access tokens for the CLI
        # (sha256 only), the CLI's device codes, and single-use WebSocket tickets.
        "ALTER TABLE users ADD COLUMN mfa_enabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN auth_checked {FLOAT}",
        "ALTER TABLE users ADD COLUMN tokens_valid_after {FLOAT}",
        """CREATE TABLE IF NOT EXISTS account_status (
            user_id TEXT PRIMARY KEY, status TEXT NOT NULL, reason TEXT, changed {FLOAT} NOT NULL,
            changed_by TEXT, purge_after {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS account_status_purge ON account_status (status, purge_after)",
        """CREATE TABLE IF NOT EXISTS personal_tokens (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL, hash TEXT UNIQUE NOT NULL,
            prefix TEXT NOT NULL, scopes TEXT NOT NULL, org_id TEXT, created {FLOAT} NOT NULL,
            expires {FLOAT} NOT NULL, last_used {FLOAT}, revoked {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS personal_tokens_user ON personal_tokens (user_id, created)",
        """CREATE TABLE IF NOT EXISTS device_codes (
            device_hash TEXT PRIMARY KEY, user_code TEXT UNIQUE NOT NULL, client TEXT,
            created {FLOAT} NOT NULL, expires {FLOAT} NOT NULL, approved_by TEXT, token TEXT,
            delivered INTEGER NOT NULL DEFAULT 0, last_poll {FLOAT})""",
        """CREATE TABLE IF NOT EXISTS ws_tickets (
            hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, org_id TEXT, path TEXT NOT NULL,
            expires {FLOAT} NOT NULL)""",
    ],
    [
        # Phase 2.2 D2 (docs/phase2_2/PLAN.md §6): link-out listings. A listing is ``hosted`` (a dataset
        # in its publisher's org) or ``link_out`` (only its card: the data stays at its source, and a
        # user may import a declared, size-capped subset, recorded in ``listing_fetches``), so
        # ``dataset_id`` becomes nullable. SQLite cannot drop NOT NULL in place, so the table is rebuilt
        # (same columns and indexes, both dialects). ``qubits``: computed from the real data.
        """CREATE TABLE listings_v20 (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, created_by TEXT, dataset_id TEXT,
            publisher TEXT NOT NULL, visibility TEXT NOT NULL, status TEXT NOT NULL, title TEXT NOT NULL,
            summary TEXT NOT NULL, intended_use TEXT NOT NULL, limitations TEXT NOT NULL, biases TEXT,
            provenance TEXT NOT NULL, citation_bibtex TEXT, license_spdx TEXT NOT NULL, task TEXT NOT NULL,
            domain TEXT, label TEXT, source_url TEXT, format TEXT, bytes INTEGER, n_rows INTEGER,
            n_columns INTEGER, features INTEGER, search_text TEXT NOT NULL, verified INTEGER NOT NULL,
            verified_at {FLOAT}, verified_by TEXT, downloads INTEGER NOT NULL, uses INTEGER NOT NULL,
            adds INTEGER NOT NULL, curated INTEGER NOT NULL, seed TEXT, latest_version INTEGER,
            created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL,
            kind TEXT NOT NULL DEFAULT 'hosted', fetch_subset TEXT, max_bytes BIGINT, qubits INTEGER,
            license_url TEXT, card TEXT)""",
        """INSERT INTO listings_v20 (id, org_id, created_by, dataset_id, publisher, visibility, status, title,
            summary, intended_use, limitations, biases, provenance, citation_bibtex, license_spdx, task, domain,
            label, source_url, format, bytes, n_rows, n_columns, features, search_text, verified, verified_at,
            verified_by, downloads, uses, adds, curated, seed, latest_version, created, updated, kind, qubits)
           SELECT id, org_id, created_by, dataset_id, publisher, visibility, status, title,
            summary, intended_use, limitations, biases, provenance, citation_bibtex, license_spdx, task, domain,
            label, source_url, format, bytes, n_rows, n_columns, features, search_text, verified, verified_at,
            verified_by, downloads, uses, adds, curated, seed, latest_version, created, updated, 'hosted', features
           FROM listings""",
        "DROP TABLE listings",
        "ALTER TABLE listings_v20 RENAME TO listings",
        # PostgreSQL names the primary key after the table it was created on: give it its old name back.
        "@postgres ALTER INDEX listings_v20_pkey RENAME TO listings_pkey",
        "CREATE INDEX IF NOT EXISTS listings_visible ON listings (status, visibility, org_id)",
        "CREATE INDEX IF NOT EXISTS listings_seed ON listings (seed)",
        """CREATE TABLE IF NOT EXISTS listing_fetches (
            id TEXT PRIMARY KEY, listing_id TEXT NOT NULL, org_id TEXT NOT NULL, user_id TEXT NOT NULL,
            url TEXT NOT NULL, status TEXT NOT NULL, max_bytes BIGINT NOT NULL, expected_sha256 TEXT,
            sha256 TEXT, bytes BIGINT, dataset_id TEXT, dataset_version INTEGER, error TEXT,
            created {FLOAT} NOT NULL, finished {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS listing_fetches_owner ON listing_fetches (org_id, user_id, created)",
    ],
    [
        # Phase 2.3 M1 (docs/middleware/PLAN.md §2): the run's stages S0–S9 as the Studio Middleware
        # ran them (status, reason, mode, timing, cache hit per stage; the policy hash), kept with the run.
        "ALTER TABLE runs ADD COLUMN middleware TEXT",
        # Stage results reused by content (the engine's cache), per org.
        """CREATE TABLE IF NOT EXISTS middleware_cache (
            org_id TEXT NOT NULL, key TEXT NOT NULL, stage TEXT NOT NULL, value TEXT NOT NULL,
            created {FLOAT} NOT NULL, PRIMARY KEY (org_id, key))""",
        # Server-side stale marks (§3.4): a run, artifact, check report or compile entry whose inputs
        # changed or failed. ``cause``: gate_failure | spec_version | profile_drift; ``node``: where.
        """CREATE TABLE IF NOT EXISTS stale_marks (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, entity TEXT NOT NULL, entity_id TEXT NOT NULL,
            cause TEXT NOT NULL, node TEXT, stage TEXT, reason TEXT NOT NULL, detail TEXT,
            created {FLOAT} NOT NULL, cleared {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS stale_marks_entity ON stale_marks (org_id, entity, entity_id)",
    ],
    [
        # Phase 2.3 M2 (docs/middleware/PLAN.md §3): a workflow's scientific spec. Versions are immutable:
        # a change is a new row; ``locked_changes`` lists the locked fields it changed, approved by ``approved_by``.
        """CREATE TABLE IF NOT EXISTS specs (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, workflow_id TEXT NOT NULL, pack TEXT NOT NULL,
            current_version INTEGER NOT NULL, created {FLOAT} NOT NULL, updated {FLOAT} NOT NULL)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS specs_workflow ON specs (org_id, workflow_id)",
        """CREATE TABLE IF NOT EXISTS spec_versions (
            spec_id TEXT NOT NULL, org_id TEXT NOT NULL, version INTEGER NOT NULL, doc TEXT NOT NULL,
            hash TEXT NOT NULL, actor TEXT NOT NULL, created_by TEXT, approved_by TEXT, reason TEXT,
            locked_changes TEXT, created {FLOAT} NOT NULL, PRIMARY KEY (spec_id, version))""",
        # Stage S8 after the run (Tier 4: shot noise, comparison with the exact reference), written when it ends.
        "ALTER TABLE runs ADD COLUMN middleware_post TEXT",
        # Provenance bundles (§5): one per finished run, its entries content-addressed in the object store.
        """CREATE TABLE IF NOT EXISTS provenance (
            run_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, manifest TEXT NOT NULL, manifest_hash TEXT NOT NULL,
            signed INTEGER NOT NULL, created {FLOAT} NOT NULL)""",
        # Device Profiles (§6): calibration snapshots per backend, content-hashed, never edited.
        """CREATE TABLE IF NOT EXISTS device_profiles (
            backend TEXT NOT NULL, content_hash TEXT NOT NULL, snapshot TEXT NOT NULL, source TEXT NOT NULL,
            calibration_date TEXT, created {FLOAT} NOT NULL, PRIMARY KEY (backend, content_hash))""",
    ],
]


_UUID7_LOCK = threading.Lock()
_uuid7_last: tuple[int, int] = (0, 0)  # (ms, random part) of the last id: ids from one process never go backwards


def uuid7() -> str:
    """A time-ordered UUID (RFC 9562 v7): 48-bit Unix ms, version, random.

    Monotonic within a process (RFC 9562 section 6.2): ids made in the same millisecond, or after the clock stepped
    back, still sort in creation order. Rows written together (a ledger period's cap and recharge) tie on ``ts`` on
    a coarse clock (Windows), and the id is their tie-break.
    """
    global _uuid7_last
    with _UUID7_LOCK:
        ms = int(time.time() * 1000) & ((1 << 48) - 1)
        last_ms, last_rand = _uuid7_last
        if ms <= last_ms:
            ms, rand = last_ms, last_rand + 1 + secrets.randbits(16)
        else:
            rand = secrets.randbits(73)  # top bit clear: room to count up within the millisecond
        _uuid7_last = (ms, rand)
    value = (ms << 80) | (0x7 << 76) | ((rand >> 62) << 64) | (0b10 << 62) | (rand & ((1 << 62) - 1))
    return str(uuid.UUID(int=value))


class Store(Protocol):
    def create(self, record: dict[str, Any]) -> None: ...

    def update(self, run_id: str, **fields: Any) -> None: ...

    def get(self, run_id: str) -> dict[str, Any] | None: ...

    def list(self, *, org_id: str | None = None, workflow_id: str | None = None, project_id: str | None = None, compare_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]: ...

    def results_for(self, ir_hash: str, limit: int = 20, org_id: str | None = None) -> list[dict[str, Any]]: ...


def default_db_path() -> str:
    """``QSTUDIO_DB``, else ``~/.qstudio/runs.db``."""
    path = qstudio_config.environ.get("QSTUDIO_DB")
    if path:
        return path
    home = Path.home() / ".qstudio"
    home.mkdir(parents=True, exist_ok=True)
    return str(home / "runs.db")


class SqlStore:
    """All queries, once. Subclasses provide the driver (connections, placeholders)."""

    float_type = "REAL"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        mode = migration_mode()
        if mode == "migrate":
            self._migrate()
        elif mode == "check":
            self.require_current()

    # -- driver hooks -----------------------------------------------------------------------
    def _run(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        raise NotImplementedError

    def _fetch(self, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _count(self, sql: str, args: tuple[Any, ...]) -> int:
        """Run one write; the number of rows it changed."""
        raise NotImplementedError

    def _version(self) -> int:
        raise NotImplementedError

    def _set_version(self, version: int) -> list[tuple[str, tuple[Any, ...]]]:
        raise NotImplementedError

    # -- schema -------------------------------------------------------------------------------
    def _migrate(self) -> None:
        version = self._version()
        self._refuse_ahead(version)
        for step, statements in enumerate(MIGRATIONS, start=1):
            if version >= step:
                continue
            ddl = [(s.replace("{FLOAT}", self.float_type), ()) for s in self._for_dialect(statements)]
            # One transaction per step: a failed step leaves the previous version.
            self._run([*ddl, *self._set_version(step)])

    def _for_dialect(self, statements: list[str]) -> list[str]:
        """A step's statements for this database: ``@postgres `` / ``@sqlite `` prefixed ones run on that dialect
        only (rarely needed: e.g. naming an index after a table rebuild, which only PostgreSQL keeps by name)."""
        mine = "@postgres " if self.float_type == "DOUBLE PRECISION" else "@sqlite "
        out = []
        for st in statements:
            if st.startswith(("@postgres ", "@sqlite ")):
                if st.startswith(mine):
                    out.append(st[len(mine):])
                continue
            out.append(st)
        return out

    def schema_version(self) -> int:
        """The applied step of ``MIGRATIONS`` (0 for an empty database)."""
        return self._version()

    @staticmethod
    def _refuse_ahead(version: int) -> None:
        if version > len(MIGRATIONS):
            raise SchemaAheadError(ahead_message("core", version, len(MIGRATIONS)))

    def require_current(self) -> None:
        have = self._version()
        self._refuse_ahead(have)
        if have < SCHEMA_VERSION:
            raise SchemaBehindError(behind_message("core", have, SCHEMA_VERSION))

    def migrate(self) -> None:
        """Apply the missing steps of ``MIGRATIONS`` (``qstudio_api.migrate`` calls it under the lock)."""
        self._migrate()

    # -- generic access (accounts, library, shares, secrets, cache) -----------------------------
    def execute(self, sql: str, args: tuple[Any, ...] = ()) -> None:
        self._run([(sql, args)])

    def query(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        return self._fetch(sql, args)

    def execute_many(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        """Several writes in one transaction: all or none."""
        self._run(statements)

    def count(self, sql: str, args: tuple[Any, ...] = ()) -> int:
        """One write; the number of rows it changed."""
        return self._count(sql, args)

    @contextlib.contextmanager
    def atomic(self, key: str, *more: str) -> Iterator[Tx]:
        """A check and the writes it allows, as one transaction that excludes every other ``atomic(key)`` (BT-10).

        ``more``: further keys taken after ``key``, in that order (the queue cap's lock after the org's; every caller
        takes them in the same order, so two transactions never wait on each other in a cycle).
        PostgreSQL: a transaction holding ``pg_advisory_xact_lock`` on each key (every API replica);
        SQLite: ``BEGIN IMMEDIATE`` (the database's write lock, every process) under the store's lock.
        Use only the yielded ``Tx`` inside: the store's own methods would wait for the lock (SQLite).
        Commits at the end; an exception rolls everything back.
        """
        raise NotImplementedError
        yield  # pragma: no cover

    def meta(self, key: str, default: str | None = None) -> str | None:
        rows = self.query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else default

    def meta_setdefault(self, key: str, value: str) -> str:
        """Store ``value`` unless the key exists; the stored value either way (first writer wins)."""
        self.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING", (key, value))
        return self.meta(key) or value

    def set_meta(self, key: str, value: str) -> None:
        self.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))

    # -- runs ---------------------------------------------------------------------------------
    @staticmethod
    def _encode(fields: dict[str, Any]) -> dict[str, Any]:
        return {k: (json.dumps(v, separators=(",", ":")) if k in _JSON and v is not None else v) for k, v in fields.items()}

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        for k in _JSON:
            if out.get(k) is not None:
                out[k] = json.loads(out[k])
        return out

    def create_statement(self, record: dict[str, Any]) -> tuple[str, tuple[Any, ...]]:
        """The INSERT of a run record (``create``; ``Batteries.admit_write`` runs it inside its check)."""
        unknown = set(record) - set(_COLUMNS)
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        enc = self._encode(record)
        cols = ", ".join(enc)
        return f"INSERT INTO runs ({cols}) VALUES ({', '.join('?' * len(enc))})", tuple(enc.values())

    def update_statement(self, run_id: str, **fields: Any) -> tuple[str, tuple[Any, ...]]:
        """The UPDATE of a run's fields (``update``)."""
        unknown = set(fields) - set(_COLUMNS)
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        enc = self._encode(fields)
        sets = ", ".join(f"{k} = ?" for k in enc)
        return f"UPDATE runs SET {sets} WHERE id = ?", (*enc.values(), run_id)

    def create(self, record: dict[str, Any]) -> None:
        self.execute(*self.create_statement(record))

    def update(self, run_id: str, **fields: Any) -> None:
        self.execute(*self.update_statement(run_id, **fields))

    def transition(self, run_id: str, from_status: tuple[str, ...], **fields: Any) -> bool:
        """Update only if the run is still in one of ``from_status`` (atomic); True if it was."""
        unknown = set(fields) - set(_COLUMNS)
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        enc = self._encode(fields)
        sets = ", ".join(f"{k} = ?" for k in enc)
        marks = ", ".join("?" * len(from_status))
        return self._count(f"UPDATE runs SET {sets} WHERE id = ? AND status IN ({marks})", (*enc.values(), run_id, *from_status)) > 0

    def get(self, run_id: str) -> dict[str, Any] | None:
        rows = self._fetch("SELECT * FROM runs WHERE id = ?", (run_id,))
        return self._decode(rows[0]) if rows else None

    def list(self, *, org_id: str | None = None, workflow_id: str | None = None, project_id: str | None = None, compare_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        where, args = [], []
        for col, val in (("org_id", org_id), ("workflow_id", workflow_id), ("project_id", project_id), ("compare_id", compare_id)):
            if val is not None:
                where.append(f"{col} = ?")
                args.append(val)
        sql = f"SELECT {', '.join(_SUMMARY)} FROM runs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created DESC, id DESC LIMIT ?"
        return [self._decode(r) for r in self._fetch(sql, (*args, max(1, min(limit, 500))))]

    def results_for(self, ir_hash: str, limit: int = 20, org_id: str | None = None) -> list[dict[str, Any]]:
        """Recent successful results of the same IR (for runtime estimates)."""
        sql = "SELECT id, result, result_ref FROM runs WHERE ir_hash = ? AND status = 'succeeded' AND cached_from IS NULL"
        args: list[Any] = [ir_hash]
        if org_id is not None:
            sql += " AND org_id = ?"
            args.append(org_id)
        return [self._decode(r) for r in self._fetch(sql + " ORDER BY created DESC LIMIT ?", (*args, limit))]


class Tx:
    """Queries and writes inside ``SqlStore.atomic``: one connection, one transaction."""

    def __init__(self, execute: Any) -> None:
        self._execute = execute

    def query(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self._execute(sql, args).fetchall()]

    def execute(self, sql: str, args: tuple[Any, ...] = ()) -> int:
        """One write; the number of rows it changed."""
        return int(self._execute(sql, args).rowcount)


class SqliteStore(SqlStore):
    float_type = "REAL"

    def __init__(self, path: str | None = None) -> None:
        self.path = path or default_db_path()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        super().__init__()
        if migration_mode() == "migrate":
            # A database shared by checkouts with different migration lists can be "current" by number and
            # still miss tables or columns (KI-DB-2): make it whole (schema_repair.py).
            from .schema_repair import repair

            with self._lock:
                self.repaired = repair(self._db, self.path, MIGRATIONS)

    def _run(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        with self._lock, self._db:
            # sqlite3 opens a transaction implicitly only before INSERT/UPDATE/DELETE, so DDL and
            # PRAGMA user_version would commit one by one; an explicit BEGIN makes a migration step
            # (and any execute_many) all or none.
            if not self._db.in_transaction:
                self._db.execute("BEGIN")
            for sql, args in statements:
                self._db.execute(sql, args)

    def _fetch(self, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def _count(self, sql: str, args: tuple[Any, ...]) -> int:
        with self._lock, self._db:
            return self._db.execute(sql, args).rowcount

    @contextlib.contextmanager
    def atomic(self, key: str, *more: str) -> Iterator[Tx]:
        with self._lock:
            if self._db.in_transaction:
                self._db.commit()
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield Tx(self._db.execute)
            except BaseException:
                self._db.rollback()
                raise
            self._db.commit()

    def _version(self) -> int:
        with self._lock:
            return int(self._db.execute("PRAGMA user_version").fetchone()[0])

    def _set_version(self, version: int) -> list[tuple[str, tuple[Any, ...]]]:
        return [(f"PRAGMA user_version = {int(version)}", ())]


class PostgresStore(SqlStore):
    """Postgres via psycopg 3, one connection per call from a small pool."""

    float_type = "DOUBLE PRECISION"

    def __init__(self, url: str) -> None:
        import psycopg
        from psycopg.rows import dict_row

        self.url = url
        self._psycopg = psycopg
        self._dict_row = dict_row
        self._local = threading.local()
        if migration_mode() == "migrate":
            self._ensure_version_table()
        super().__init__()

    def _ensure_version_table(self) -> None:
        with self._psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS qstudio_schema (version INTEGER NOT NULL)")
            if conn.execute("SELECT COUNT(*) FROM qstudio_schema").fetchone()[0] == 0:
                conn.execute("INSERT INTO qstudio_schema (version) VALUES (0)")

    def migrate(self) -> None:
        self._ensure_version_table()
        self._migrate()

    def _conn(self) -> Any:
        conn = getattr(self._local, "conn", None)
        if conn is None or conn.closed:
            conn = self._psycopg.connect(self.url, row_factory=self._dict_row)
            self._local.conn = conn
        return conn

    @staticmethod
    def _sql(sql: str) -> str:
        # Our SQL uses ? placeholders and never a literal ? or %.
        return sql.replace("%", "%%").replace("?", "%s")

    def _run(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        conn = self._conn()
        with conn.transaction():
            for sql, args in statements:
                conn.execute(self._sql(sql), args)

    def _fetch(self, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        conn = self._conn()
        with conn.transaction():
            return [dict(r) for r in conn.execute(self._sql(sql), args).fetchall()]

    def _count(self, sql: str, args: tuple[Any, ...]) -> int:
        conn = self._conn()
        with conn.transaction():
            return conn.execute(self._sql(sql), args).rowcount

    @contextlib.contextmanager
    def atomic(self, key: str, *more: str) -> Iterator[Tx]:
        conn = self._conn()
        with conn.transaction():
            for k in (key, *more):
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (k,))
            yield Tx(lambda sql, args: conn.execute(self._sql(sql), args))

    def _version(self) -> int:
        if self._fetch("SELECT to_regclass('qstudio_schema') AS t", ())[0]["t"] is None:
            return 0  # an empty database (production opens it without creating anything)
        rows = self._fetch("SELECT version FROM qstudio_schema", ())
        return int(rows[0]["version"]) if rows else 0

    def _set_version(self, version: int) -> list[tuple[str, tuple[Any, ...]]]:
        return [("UPDATE qstudio_schema SET version = ?", (int(version),))]


def open_store() -> SqlStore:
    """Postgres when ``QSTUDIO_DATABASE_URL`` is set, else SQLite."""
    url = qstudio_config.environ.get("QSTUDIO_DATABASE_URL")
    return PostgresStore(url) if url else SqliteStore()
