# Upgrading to 0.9.0-beta.1

Phase 1.12 M5. Upgrade notes from a build **before Phase 1.11** (any `0.1.0` checkout up to the Phase 1.9 follow-ups,
for example `c74b312`, the "previous version" the migrations were tested from) to `v0.9.0-beta.1`. The same notes
hold from a Phase 1.11 build (`27c5acc` and after); the parts that changed only in Phase 1.12 are marked **(1.12)**.

How this page is tested: the upgrade of a pre-1.11 database is `tests/unit/test_migrations_upgrade.py` (a committed
`c74b312` SQLite snapshot upgraded keeping every row) and the PostgreSQL path was run in M1
(`STABILIZATION_REPORT.md`, "Migrations"). The commands below that change your checkout or stack are marked `skip`
with the test that covers them; the version check runs offline in CI.

## 1. The version

| Where | Spelling |
|---|---|
| Git tag, release images, npm packages, OpenAPI `info.version`, docs footer | `0.9.0-beta.1` (semantic versioning) |
| `pyproject.toml` files, `uv.lock`, `pip show` | `0.9.0b1` (PEP 440: `-beta.1` → `b1`, `-alpha.N` → `aN`, `-rc.N` → `rcN`) |

The single source is `backend/qstudio_api/qstudio_api/version.py`; `scripts/release_version.py --check` (CI) keeps the
others in step, and the release workflows refuse a tag that does not match. Node manifests keep their own per-node
versions; they are not product versions.

<!-- doctest: offline expect="0.9.0-beta.1" -->
```bash
uv run python scripts/release_version.py
uv run python scripts/release_version.py --pep440
curl -fsS "$QSTUDIO_URL/openapi.json" | python -c "import json, sys; print(json.load(sys.stdin)['info']['version'])"
```

**Licence (1.12).** Qaulium Studio is proprietary from this release: `LICENSE` ("All rights reserved"); the Python
packages declare `LicenseRef-Proprietary`, the npm packages `UNLICENSED` and `private`, the node manifests
`LicenseRef-Proprietary`. Third-party components keep their own licences (`NOTICE`).

## 2. Before you upgrade

1. **Back up** the platform database and the bucket (`ROLLBACK.md` section 2). The upgrade adds migration steps;
   going back to a pre-1.11 build is a restore of this backup, not a down migration.
2. Copy `.env` (laptop) or note your Railway variables, and keep `QSTUDIO_SECRET_KEY` in a password manager.
3. Read `KNOWN_ISSUES.md` (one item needs you before any public release: KI-SEC-1) and `FEATURE_FLAGS.md`.

## 3. Migrations

> **Backups (Phase 2.5).** `qstudio migrate` (the release step on Railway) takes a backup before it changes the
> schema. A laptop store that migrates itself when the app starts (`qstudio serve`, `migrate.py`) takes **no**
> backup: copy `~/.qstudio/runs.db` first, or run `qstudio migrate` before starting the new version.

| Schema | Before Phase 1.11 | 0.9.0-beta.1 |
|---|---|---|
| Product (core) schema | 17 steps (`c74b312`) | 18 steps; every earlier table kept with its rows |
| Platform namespaces (`platform_migrations`) | none | `resources`, `events`, `audit`, `storage`, `databases`, `functions`, `compute` (2 steps), `monitor`, `keys` |
| New tables | — | 48 (the Phase 1.11 platform: resources, events, audit log, buckets, databases, functions, services, monitor, access keys) |

Every step is listed by hash in `contracts/migrations.json`; steps are append-only and forward-safe
(`COMPATIBILITY.md`). The migration from `c74b312` keeps all 45 earlier tables with identical row counts
(`STABILIZATION_REPORT.md`).

**How migrations run changed (1.12):**

* **Laptop** (`QSTUDIO_ENV` unset or `development`, `qstudio serve` or `docker compose up`): the API still migrates
  when it starts, as before.
* **Production** (`QSTUDIO_ENV=production`): migrations are a **separate release step**, `qstudio migrate`
  (equivalently `python -m qstudio_api.migrate`), run once per deploy under a database lock (PostgreSQL advisory lock;
  SQLite a lock file). The API, scheduler and workers never migrate on start: with a schema behind the code they
  refuse to start, and `/readyz` answers 503 naming it. On Railway this is the `api` service's pre-deploy command
  (`DEPLOY_TO_RAILWAY.md` section 8).
* `qstudio migrate --check` changes nothing and exits 1 when the schema is behind.
* `qstudio migrate` backs the database up before it applies a step (Phase 2.5 M1, KI-DB-3 fixed): PostgreSQL
  `pg_dump -Fc` to `QSTUDIO_MIGRATE_BACKUP_DIR` or the bucket under `backups/pre-migrate/`; SQLite a copy next to the
  file. In production it refuses to migrate when the backup fails (exit 4; override `QSTUDIO_MIGRATE_SKIP_BACKUP`
  with a reason). Nothing pending: no backup. `BACKUP_RESTORE.md` *Before a release*; restoring: `ROLLBACK.md` §3.
* A schema **newer** than the code is refused at start-up and by `qstudio migrate` (exit 5; KI-DB-1 fixed): an older
  release cannot run on a database a newer one migrated; restore the pre-migrate backup instead.

**Backups and the ledger check (Phase 2.5 M6).** The release adds one platform namespace, `ledger` (one step: the
table `ledger_checkpoints`, additive). On Railway the `scheduler` service now needs the backup variables
(`QSTUDIO_BACKUP_KEY`, `QSTUDIO_BACKUP_S3_*`; `CLOUD_CONFIG_CHECKLIST.md` steps 7-9): production refuses to start it
without them. The first backup runs within 5 minutes of the scheduler starting. The Trash keeps its 30 days
(`QSTUDIO_TRASH_DAYS`); the new retention jobs for runs, logs, Aiden chats and caches are off until configured
(`BACKUP_RESTORE.md`, `LEGAL_INPUTS.md` §4).

**Secret key check (1.12).** The database now records a key check value for `QSTUDIO_SECRET_KEY`. The first start
with a key opens one stored secret to confirm the key, then records the check. Afterwards a changed key **without**
a rotation makes the API and workers refuse to start, naming the variables and the fix (fail closed). New sealed
values use key IDs (`v2:<kid>:…`); old `v1` values are still read. To change the key: the new key, the old one in
`QSTUDIO_SECRET_KEY_PREVIOUS`, restart, `qstudio keys rotate`, then remove the previous key
(`docs/deploy/operators/secret-key-rotation.md`).

## 4. New production settings (1.12)

`QSTUDIO_ENV=production` now checks every setting at start and refuses to start with one message listing each
problem and its fix (`settings.py`; full table in `ENVIRONMENT.md`). If you ran with `QSTUDIO_ENV=production` before
(for example the production gate or the e2e-prod suite on SQLite with dev sign-in), that now fails: use
`QSTUDIO_ENV=staging` (same checks, reported as warnings) for such test setups.

| Required in production | Rule |
|---|---|
| `QSTUDIO_DATABASE_URL` (or Railway's `DATABASE_URL`) | PostgreSQL; SQLite (`QSTUDIO_DB`) refused |
| `QSTUDIO_REDIS_URL` (or Railway's `REDIS_URL`) | required |
| `QSTUDIO_S3_ENDPOINT`, `QSTUDIO_S3_BUCKET`, `QSTUDIO_S3_ACCESS_KEY`, `QSTUDIO_S3_SECRET_KEY` | required; a local object directory (`QSTUDIO_OBJECTS_DIR`) refused. New: `QSTUDIO_S3_ADDRESSING` (`path` default, `virtual` for Railway buckets) |
| `QSTUDIO_SECRET_KEY` | 32 random bytes, base64; not an example value; must match the database's key check |
| `QSTUDIO_WORKLOAD_SECRET` | 32+ random characters, different from the key (a laptop may leave it unset; production has no fallback) |
| `QSTUDIO_AUTH=supabase` with `QSTUDIO_SUPABASE_URL` and `QSTUDIO_SUPABASE_PUBLISHABLE_KEY` | `off`, `dev` and, since Phase 2.5, `oidc` refused (generic OIDC is not in this release for production); `QSTUDIO_DEV_AUTH_SECRET` refused |
| `QSTUDIO_PUBLIC_URL`, `QSTUDIO_CORS_ORIGINS` | `https://`, no `localhost` |
| `QSTUDIO_SANDBOX=off` | the code-import sandbox needs Docker |
| `QSTUDIO_INSTANCES_CONFIG` | names the instances file (`config/instances.production.yaml`); the Railway images set it |
| drivers | `QSTUDIO_INSTANCES_DRIVER` `railway` or `none`; `local-docker` only with `QSTUDIO_ALLOW_DOCKER_IN_PRODUCTION=1` **and** `QSTUDIO_DOCKER_SOCKET_ACK=accept-docker-socket-risk`; Kubernetes always refused |

Also refused in production: values copied from `.env.example` or the docs, the development switches
(`QSTUDIO_IBM_FAKE_BACKEND`, `QSTUDIO_MONITOR_PRIVATE_TARGETS=on`, `QSTUDIO_STORAGE_WEBHOOK_PRIVATE=on`), and a
database holding `qstudio seed-dev` demo data. Production no longer reads `.env` (laptops still do). New optional
settings: `QSTUDIO_ROLE` (`all` default; `api`, `scheduler`, `worker` for separate processes), `PORT`,
`RAILWAY_DEPLOYMENT_DRAINING_SECONDS`, `QSTUDIO_LOG_JSON` (on by default in production), the hardening limits
(`QSTUDIO_MAX_BODY_MB`, `QSTUDIO_RATE_LIMIT_*`, `QSTUDIO_TRUSTED_PROXIES`, `QSTUDIO_HSTS_MAX_AGE`, …). Check a
configuration with `qstudio doctor --cloud`.

## 5. Sign-in and access changes

* **Laptop default (since `56fd1eb`):** `.env.example` sets `QSTUDIO_AUTH=off`, the single local user, so a fresh
  laptop needs no sign-in. Existing `.env` files keep their value. Use `dev` for several test accounts.
* **Production (1.12):** OIDC only (above). The browser sign-in screen asks for a token to paste; there is no
  redirect sign-in flow yet (register X01).
* **`?token=` on HTTP calls (1.12):** HTTP requests authenticate with the `Authorization: Bearer` header only; a
  `?token=` query parameter is read for **WebSockets only** (it would end up in logs, browser history and Referer
  headers). A script that downloaded files or followed event streams with `?token=` must send the header instead.
* **Access keys (1.12, decision 7):** a new platform access key is bound to one project by default; organization-wide
  keys (`org_wide: true`) only when an org admin creates them.
* **Rate limits (1.12):** per client IP and per credential on sign-in, failed credentials, run submission, deploys
  and the AI endpoints (429 with `Retry-After`; `HARDENING.md`). Behind a proxy, set `QSTUDIO_TRUSTED_PROXIES` so the
  client IP is the real one (KI-SEC-4).
* **CORS (1.12):** explicit methods and headers, origins from `QSTUDIO_CORS_ORIGINS` only, no credentials.

## 6. Observability is opt-in on a laptop (1.12, decision 4)

The OpenTelemetry Collector, VictoriaMetrics and VictoriaLogs (about 700 MB of memory limits) are now the
`observability` compose profile, **off by default** on a laptop. Turn them on with:

<!-- doctest: skip reason="rewrites .env and restarts the stack; tests/unit/test_feature_flags.py::test_setup_env_observability_switch covers the switch" -->
```bash
uv run python scripts/setup_env.py --observability
docker compose up -d --wait
```

which sets `COMPOSE_PROFILES=observability`, `QSTUDIO_OBSERVABILITY=on` and `OTEL_TRACES_EXPORTER=otlp` in `.env`.
Off, Monitor stays on and says its stores are not running (metric and log queries answer 503 `store_unavailable`),
and nothing exports telemetry. In production Monitor is **on** and its stores run as their own services
(`metrics`, `logs`, `otel-collector`; `DEPLOY_TO_RAILWAY.md`). The database-backed "light mode" is not built
(register).

## 7. What is on and off (1.12)

| | Laptop | Production |
|---|---|---|
| Storage, Functions, Databases, Compute (Phase 1.11) | on | **off** (they need the Docker socket; Storage off by the user's decision for the beta) |
| Monitor | on (stores opt-in) | on (stores as services) |
| Kubernetes drivers | refused unless `QSTUDIO_EXPERIMENTAL_KUBERNETES=on` | always refused |
| Billing | batteries spent at beta prices (`billing.charge: true` since 2026-11-06); **no money charged** (no payment provider); prices labelled beta | same |

The full table, with the tests behind each row: `FEATURE_FLAGS.md`.

## 8. Upgrade steps

**Laptop or a single host (Docker Compose):**

<!-- doctest: skip reason="changes the checkout and rebuilds the stack; tests/unit/test_migrations_upgrade.py upgrades a pre-1.11 database in CI" -->
```bash
git fetch --tags && git checkout v0.9.0-beta.1
uv sync
uv run python scripts/setup_env.py
docker compose build
docker compose up -d --wait
```

`setup_env.py` adds the settings this release introduces to `.env` and never changes existing values. The API
migrates on start; `docker compose logs api` shows a failed step (the API then does not become healthy). Check
with `qstudio doctor` and `docs/deploy/operators/upgrades.md` step 3.

**`qstudio serve` (SQLite, no Docker):** check out the tag, `uv sync`, start `qstudio serve` again; it migrates
`~/.qstudio/runs.db` (or `QSTUDIO_DB`) on start. KI-DB-2: a `runs.db` with tables this repository never created
starts, but keep its backup.

**Railway (first deploy of this release):** follow `DEPLOY_TO_RAILWAY.md` from the start. There is no earlier
Railway release to upgrade from.

## 9. If it goes wrong

`ROLLBACK.md`: a code-only rollback where no migration step was added, otherwise the pre-upgrade backup restored
into a recreated database and the previous build started on it (tested from `c74b312` on SQLite and PostgreSQL).
