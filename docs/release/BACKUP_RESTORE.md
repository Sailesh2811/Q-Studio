# Backup and restore (Studio on Railway, and the laptop)

Phase 1.12 M4, rewritten for Phase 2.5 M6 (data safety). What holds Studio's state, how Studio backs it up by
itself, how to restore and verify a backup, how the restore drill measures the recovery time, and the manual
tools that remain. The laptop (Docker Compose) runbooks remain in
[backup and disaster recovery](../deploy/operators/backup-dr.md); what to do when something is lost is the
[disaster recovery runbook](../operations/runbooks/disaster-recovery.md).

**Owner targets (approved, internal, measured on staging):** RPO **6 hours** (a backup every 6 hours; an alert when
the last successful one is older than 8 hours) and RTO **4 hours** (proven by a timed restore drill, §5). A missed
target is a go/no-go item, not an automatic failure.

| What | Where (Railway) | Backed up by Studio (M6) | Also |
|---|---|---|---|
| Platform database: accounts, orgs, projects, workflows, runs, Batteries ledger, resources, audit log, sealed secrets | the `Postgres` service (a volume) | **Yes**: every 6 h, encrypted, to the backup bucket (§1) | Railway volume backups, `platform_backup.py` and the pre-migrate dump (§6) |
| Studio's objects: run results, datasets, artifacts, uploads, compile cache | the Railway bucket `objects` | **Yes**: the same backup, incremental, encrypted (§1). Railway does **not** back buckets up | `bucket-sync` with rclone (§7) |
| Queues and run events | the `Redis` service | n/a | transient, not backed up |
| `QSTUDIO_SECRET_KEY` (and the previous key during a rotation), `QSTUDIO_WORKLOAD_SECRET`, **`QSTUDIO_BACKUP_KEY`** | Railway variables | No | your password manager, on every change. **Without `QSTUDIO_SECRET_KEY` the sealed secrets in a backup cannot be read; without `QSTUDIO_BACKUP_KEY` no backup can be read at all** |

## 1. Scheduled backups (`backend/qstudio_api/qstudio_api/backup.py`)

The scheduler leader (the process holding `leader:scheduler`, role `scheduler`, or `all` on a laptop) looks every
5 minutes and takes a backup when the last successful one is `QSTUDIO_BACKUP_INTERVAL_HOURS` old (default 6):

1. **Database.** PostgreSQL: `pg_dump --format=custom` of a snapshot exported (`pg_export_snapshot()`) from a
   repeatable-read transaction in which the rows of every table and the ledger per org are counted, so the counts
   in the manifest are exactly the dump's. SQLite: a consistent copy with the backup API. The scheduler image
   carries `postgresql-client-18` (from the PostgreSQL Debian repository) for `pg_dump`.
2. **Objects** under `QSTUDIO_BACKUP_OBJECT_PREFIXES` (default `blobs,results,compile,uploads`; not `backups/`).
   Incremental: a key whose size and change marker (S3 ETag; local mtime) match the previous backup's index is not
   read again. Each distinct content is stored once (`objects/<sha[:2]>/<sha256>`), shared by every backup that
   holds it.
3. **Manifest**, written last (a backup without one is incomplete and ignored): the sha256 and sizes of the
   plaintext and the ciphertext, the schema version of every namespace, rows per table, the ledger's row count and
   sum per org, object counts and bytes per prefix, the key id, start and end times, the release, and an HMAC over
   all of it under the backup key.

Layout at the destination, under `QSTUDIO_BACKUP_PREFIX` (default `qstudio-backups/`):

```
qstudio-backups/runs/<id>/started.json     # first: a backup in progress
qstudio-backups/runs/<id>/database.enc     # the dump, encrypted
qstudio-backups/runs/<id>/objects.enc      # the object index (key -> size, fingerprint, sha256), encrypted
qstudio-backups/runs/<id>/manifest.json    # last; plaintext metadata + HMAC
qstudio-backups/objects/<aa>/<sha256>      # each object content, encrypted, shared between backups
```

`<id>` is the UTC start time and 6 random hex characters (`20261109T120000Z-3fa9c1`).

### Encryption

Envelope encryption with the AES-256-GCM primitive and key helpers of the secret vault (`vault.py`,
`secret_keys.decode` / `kid`): every file gets a random 256-bit data key, sealed under `QSTUDIO_BACKUP_KEY`
(32 random bytes, base64) and stored in the file's header with the key id; the content is sealed in 1 MiB chunks,
each bound to the header, its index and an end marker, so an edited, reordered or truncated file is refused. The
manifest's HMAC makes an edited manifest refused too (DAT-6: a dump on the backup bucket is unreadable without the
key).

* Generate the key: `python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`.
  Production refuses the same value as `QSTUDIO_SECRET_KEY`.
* **Rotation:** set the new key as `QSTUDIO_BACKUP_KEY` and the old one in `QSTUDIO_BACKUP_KEY_PREVIOUS` (a comma
  list). New backups use the new key; old ones stay readable. Remove the old key once every backup made with it has
  aged out (8 weeks and a few days with the default retention), never before.
* Keep both keys in the password manager with two named holders (DAT-5). A lost backup key makes every backup
  unreadable; a leaked one is a [compromised secret](../operations/runbooks/disaster-recovery.md#_4-compromised-secret).

### The destination: a separate bucket

| Setting | Production |
|---|---|
| `QSTUDIO_BACKUP_S3_ENDPOINT`, `QSTUDIO_BACKUP_S3_BUCKET`, `QSTUDIO_BACKUP_S3_ACCESS_KEY`, `QSTUDIO_BACKUP_S3_SECRET_KEY` (`_REGION`, `_ADDRESSING`) | required on the scheduler |
| `QSTUDIO_BACKUP_KEY` | required on the scheduler; not `QSTUDIO_SECRET_KEY` |
| `QSTUDIO_BACKUP_DIR` (a local directory) | refused; development and laptops only |

The backup is refused, in every environment, when the destination is Studio's own bucket (`QSTUDIO_S3_BUCKET` at
the same endpoint), Storage's system bucket, or a directory that overlaps `QSTUDIO_OBJECTS_DIR`. Production also
refuses the same access key as Studio's bucket (one leaked key could delete both). Recommended: a bucket at a
**second provider**, with versioning or object lock there if it offers it, and credentials that can write and
delete only that bucket. The backup variables are needed only on the `scheduler` service (and the operator's CLI),
never on `api` or the workers.

### Retention (`qstudio backup prune`, run after every scheduled backup)

| Age | Kept |
|---|---|
| up to `QSTUDIO_BACKUP_KEEP_ALL_HOURS` (48) | every backup (8 at 6-hourly) |
| up to `QSTUDIO_BACKUP_KEEP_DAILY_DAYS` (14) | the newest of each UTC day |
| up to `QSTUDIO_BACKUP_KEEP_WEEKLY_WEEKS` (8) | the newest of each ISO week |
| older | removed; the newest complete backup is never removed |

About 28 backups at steady state. After removing backups, object contents that no kept backup refers to are
deleted, except while another backup is in progress (a `started.json` without a manifest, younger than 24 h).
Incomplete backups older than 24 h are removed.

**Deletion and backups.** Nothing is ever removed *from* a backup. A row or object deleted in Studio (a purged
account, a retention job, a Trash purge) stays in the backups taken before the deletion until they age out: at most
**8 weeks plus up to 6 days** with the defaults (the weekly backup of the deletion's week). A restore brings deleted
data back: after restoring an old backup, run the account purge and the retention jobs again
(`qstudio retention run`; scheduled deletions are purged on the scheduler's next pass) before opening the service.
`LEGAL_INPUTS.md` §2.7 states this for the privacy notice.

### Status, metrics and the alert

| Signal | Where |
|---|---|
| Last successful backup (id, finish time, duration, sizes) | `meta` row `backup:last_success`; last attempt (with the error) `backup:last_attempt` |
| `GET /health` → `data_safety.backup` | `configured`, `enabled`, `age_s`, `alert_after_s`, `stale`, `waiting_for_first`, `grace_until`, `last_id`, and `alert: "backup_stale"` when stale; `data_safety.alerts` lists every alert condition |
| The startup grace | `meta` row `backup:first_looked`: when anything first looked for a backup in this database (the scheduler's start, `/health`, the alert probe); set once, a restart does not move it |
| Metrics | `qstudio.backup.age` (s, gauge), `qstudio.backup.runs` (by result), `qstudio.backup.duration` (s) |
| Logs | `backup failed: …` (`event=backup.failed`), `backup is stale: …` (`event=backup.stale`, `alert=backup_stale`) at ERROR on every scheduler look while stale |
| CLI | `qstudio backup status`: exit 0 fresh, 1 stale, 2 not configured |

**Alert condition:** `data_safety.backup.stale` is true when backups are configured (always in
production) and the last success is older than `QSTUDIO_BACKUP_ALERT_HOURS` (default 8), or, when no backup has
ever succeeded, once the **startup grace** is over: `QSTUDIO_BACKUP_STARTUP_GRACE_MIN` (default 30) minutes from
the first look (owner decision 6, Phase 2.5).

**A fresh deploy.** The scheduler's leader takes the **first backup at start**, as soon as its own readiness is
good (database, schema at head after the `api`'s pre-deploy migration, queue, bucket; waited for up to 5 minutes,
then tried anyway), not at its first 5-minute look. A working destination therefore has a backup within minutes and
never alerts; a failing one fires `backup-failed` (warning) at once and `backup-stale` (critical) when the 30
minutes are over, within one evaluation interval (60 s). Tested with a test clock
(`tests/unit/test_backup_first_run.py`). Since M7 the
scheduler evaluates it as alert `backup-stale` (and `backup-failed` for a failed last attempt) and sends it to the
on-call webhook (`config/alerts.yaml`, `docs/operations/runbooks/backup-stale.md`, `backup-failed.md`); the external
check on `/api/health` (non-empty `data_safety.alerts`, alert `health-alerts-present`) catches a scheduler that is
down and so cannot alert.

## 2. Commands

```bash
qstudio backup run [--no-objects] [--no-prune]     # a backup now (also before risky manual work)
qstudio backup list                               # complete backups, newest first
qstudio backup status                             # exit 1 when stale
qstudio backup verify [<id>|latest] [--sample N|all] [--pg-scratch-url URL]
qstudio backup restore [<id>|latest] --into DIR   # scratch restore + every check (below)
qstudio backup restore <id> --into DIR --target-db <live> [--target-objects primary|dir:PATH] --confirm-overwrite-live
qstudio backup prune [--dry-run]
qstudio backup drill [--into DIR]                 # back up, restore into scratch, verify, time it
```

They read the same variables as the scheduler (database, object store, backup destination and key). Exit codes:
0 ok, 1 a check failed, 3 refused or impossible (the reason on stderr). `--json` prints the full result.

## 3. Restore

**A restore never writes over live data by default.** `restore` decrypts into a **new or empty scratch
directory** (`database.sqlite` or `database.dump`, and `objects/` as a local object store), refuses the live
database's path and the live object directory, and verifies:

| Check | What it proves |
|---|---|
| `manifest_hmac` | the manifest is the one the backup wrote, and the configured key (or a previous one) opens it |
| `database_sha256` | the decrypted dump is byte-for-byte what was backed up |
| `sqlite_integrity` | `PRAGMA integrity_check` is `ok` (SQLite) |
| `pg_restore_list` / `pg_scratch_restore` | PostgreSQL: `pg_restore --list` reads the dump; with `--pg-scratch-url` (an empty scratch database) it is restored there and counted |
| `row_counts` | rows per table equal the manifest's (the `meta` table is runtime state and not compared) |
| `ledger_per_org` | the Batteries ledger's row count and sum per org equal the manifest's |
| `schema_version` | the schema step of every namespace equals the manifest's |
| `ledger_reconciled` | the reconciliation of §4 passes on the restored copy (read-only) |
| `smoke` | the restored database opens through the product's store; runs list; a sealed secret opens with `QSTUDIO_SECRET_KEY` (DAT-5's canary), when one is set here |
| `object_count`, `object_contents_present`, `object_hashes` | every key of the index is there; every content is present; `restore` decrypts **all** of them and checks each sha256 and size (`verify` samples `--sample`, default 20) |

**Over live data** (a real recovery, the [runbook](../operations/runbooks/disaster-recovery.md) says when): stop
`api`, `scheduler`, `worker-sim` and `worker-qpu` first, then

```bash
qstudio backup restore <id> --into /tmp/restore-<id> --target-db "$QSTUDIO_DATABASE_URL" --target-objects primary --confirm-overwrite-live
```

It replaces nothing unless the scratch restore verified. SQLite: the live file (and its `-wal`/`-shm`) is moved
aside to `<file>.pre-restore-<UTC time>`, then replaced. PostgreSQL: `pg_restore --clean --if-exists
--single-transaction` into the target; **prefer a recreated or new database** (`platform_backup.py restore
--recreate`, §6), because `--clean` only drops what the dump contains. Objects: every key whose size differs is
copied into the configured store (nothing is deleted there). Then `qstudio migrate --check` (and `qstudio migrate`
if a backup from an older release is *behind*), start the services, `qstudio doctor --cloud --url …`, and the smoke
checks of `DEPLOY_TO_RAILWAY.md`.

## 4. Ledger reconciliation (daily)

`ledger_check.py`, on the scheduler leader every `QSTUDIO_LEDGER_CHECK_INTERVAL_HOURS` (24): per org, a checkpoint
(`ledger_checkpoints`: row count, sum and sha256 of every ledger row up to a time, in (ts, id) order) must still
match (an update, a delete or a backdated insert is `tampered`); the level and per-period use the code reports
equal the rows' sum (`level_mismatch`, `period_use_mismatch`); every opened billing period has its recharge row
(`period_without_recharge`). Findings: ERROR log `event=ledger.drift`, metric `qstudio.ledger.drift`, `/health`
`data_safety.ledger.alert = "ledger_drift"` (and `ledger_check_stale` when no check ran for two intervals); a
drifted org keeps its old checkpoint, so the alert repeats until someone looks. By hand: `qstudio ledger check`
(exit 1 on drift; `--read-only` writes nothing). Response: [runbook §8](../operations/runbooks/disaster-recovery.md#_8-ledger-drift).

## 5. The restore drill and the RTO

### In CI (small scale, every run)

`tests/unit/test_backup.py::test_restore_drill_sqlite_and_local_objects` creates 3 accounts and orgs, 60 runs, 18
ledger rows, sealed secrets and 48 objects (0 B to ~200 KiB), backs up to a local destination, restores into a
temporary directory and passes every check of §3, then asserts that nothing at the destination is readable as a
database or plaintext. The other tests in that file cover tampering, key rotation, retention, the schedule and the
stale alert, separation from the primary bucket, and the PostgreSQL and S3 paths with fakes.

Measured on the development laptop (2026-11-09, niced, shared machine):

| Scale | Backup | Restore + verify (all objects) |
|---|---|---|
| CI test: 60 runs, 48 objects | 0.49 s | 0.03 s |
| 20 orgs, 20,000 runs, 10,000 ledger rows (15 MB SQLite), 1,000 objects (224.5 MB) | 1.6 s | 0.76 s |
| second backup of the same data (incremental: 0 uploaded, 1,000 reused) | 0.11 s | — |

These are local-disk numbers. They are **not** the RTO: that is dominated by the database size, the network to the
backup bucket and the people. Measure it on staging.

### On staging (the RTO measurement; monthly and after any change to this procedure)

Not run yet (no Railway staging project in this phase). Fill one worksheet per drill and keep it with the release
evidence:

| Step | Command or action | Started (UTC) | Ended | Minutes |
|---|---|---|---|---|
| 0. Declare the incident; page the operator on call | — | | | |
| 1. Stop `api`, `scheduler`, `worker-sim`, `worker-qpu` | Railway: remove active deployments | | | |
| 2. Choose the backup | `qstudio backup list` | | | |
| 3. Create the target database (new, empty) | Railway: new `Postgres` service, or `platform_backup.py restore --recreate` on a copy | | | |
| 4. Scratch restore and verify (decrypt, all object hashes) | `qstudio backup restore <id> --into /tmp/r --pg-scratch-url <empty scratch db>` | | | |
| 5. Restore over the target | `… --target-db <new db> --target-objects primary --confirm-overwrite-live` | | | |
| 6. Schema step | `qstudio migrate --check` (then `qstudio migrate` if behind) | | | |
| 7. Point the services at the target; start them | `QSTUDIO_DATABASE_URL` / `QSTUDIO_S3_*`; deploy | | | |
| 8. Verify | `qstudio doctor --cloud --url …`; DEPLOY_TO_RAILWAY.md smoke; `qstudio ledger check`; a sealed secret opens | | | |
| 9. Re-apply deletions made after the backup | `qstudio retention run`; scheduled purges run on the scheduler's next pass | | | |
| **Total (RTO)** | target ≤ 240 min | | | |
| Data lost (RPO): backup's `created_iso` to the incident | target ≤ 6 h | | | |

Record: the backup id and size, the database and bucket sizes, every check's result, who did it, and anything
that went wrong. A drill over 4 h or a backup older than 6 h at the incident is a go/no-go item for the release.

## 6. Manual tools: `scripts/platform_backup.py` (database)

Still useful for a one-off dump from an operator's machine, a restore into a **recreated** PostgreSQL database, and
`counts` between two databases. Since M6 the scheduled backups above are the primary copy.

`scripts/platform_backup.py` works on PostgreSQL (`pg_dump --format=custom` / `pg_restore`) and on SQLite (the
online backup API, consistent while the API runs). The PostgreSQL client tools come from the pinned image
`postgres:17.11-alpine@sha256:266d3c25…` (the production-like profile's), run with `docker run --network host`;
`--pg-tools local` uses an installed `pg_dump` 17 or newer instead (`auto`, the default, picks a local one when it is
new enough). The password never appears on a command line or in the output: it is passed to the tools as
`PGPASSWORD` (into the container by name) and every printed URL is redacted.

### Back up

From a machine with Docker and this checkout, using the database's public URL (Railway: the `Postgres`
service → Settings → Networking → *Public Access* creates a TCP proxy and the `DATABASE_PUBLIC_URL` variable;
remove the public access again afterwards if you do not need it):

```bash
export PGURL='postgresql://postgres:<password>@<proxy host>:<port>/railway'   # DATABASE_PUBLIC_URL; never commit it
uv run python scripts/platform_backup.py backup --db "$PGURL" --out "backups/platform-$(date -u +%Y%m%dT%H%M%SZ).dump"
```

It writes the dump and `<dump>.sha256`, and prints its size, checksum and the number of tables. `pg_dump` takes a
consistent snapshot while Studio keeps running. The dump holds every user's data and the sealed secrets: keep it
encrypted at rest (a bucket with server-side encryption, or `gpg --symmetric`), never in the repository.

Laptop (SQLite, `qstudio serve`): `uv run python scripts/platform_backup.py backup --db ~/.qstudio/runs.db --out runs-$(date -u +%Y%m%d).sqlite`
(no need to stop the API).

### Restore

1. Stop the services that write: `api`, `scheduler`, `worker-sim`, `worker-qpu` (Railway: remove their active
   deployments or scale to zero). `web` may stay.
2. Restore into a **recreated** database. `pg_restore --clean` only drops what the dump contains, so tables a newer
   release added would survive and a later upgrade would skip them (found in M1; see the
   [upgrade guide](../deploy/operators/upgrades.md)). The script refuses a target that already has tables unless
   `--recreate` is given, which runs `DROP DATABASE … WITH (FORCE)` and `CREATE DATABASE` through the `postgres`
   maintenance database:

   ```bash
   uv run python scripts/platform_backup.py restore --db "$PGURL" --in backups/platform-<time>.dump --recreate
   ```

   It checks the dump against its `.sha256` (a damaged or replaced file is refused), restores in one transaction
   (`--single-transaction --exit-on-error --no-owner --no-acl`), then runs `qstudio migrate --check` against the
   restored database and exits 1 if the schema is behind this code.
3. If the check says *behind* (a backup from an older release), run the release step: `qstudio migrate`
   (Railway: redeploy `api`; its pre-deploy command is `qstudio migrate`).
4. Start the services, then `qstudio doctor --cloud --url https://<your Studio>` and the smoke checks of
   `DEPLOY_TO_RAILWAY.md`.
5. Compare row counts against the source if it still exists:
   `uv run python scripts/platform_backup.py counts --db "$SOURCE_URL" --db "$PGURL"` (exit 1 and the differing
   tables if any count differs).

Restoring to a **new** database (a drill, or keeping the damaged one for analysis) is the same command with a
different database name in the URL; nothing else changes.

SQLite: stop the API, then
`uv run python scripts/platform_backup.py restore --db ~/.qstudio/runs.db --in runs-<date>.sqlite --recreate`;
the current file (and its `-wal`/`-shm`) is moved aside to `runs.db.pre-restore-<UTC time>`, not deleted.

### Railway's own volume backups

The `Postgres` service keeps its data on a Railway volume. Turn on its scheduled backups in the service's
*Backups* tab (Railway docs, *Volumes → Backups*): **daily** (kept 6 days), **weekly** (kept 27 days) and/or
**monthly** (kept 89 days); manual backups are limited to 50 % of the volume's size. A restore mounts a new volume
from the backup and stages a redeploy you confirm. They are incremental copy-on-write snapshots of the whole volume,
billed like volume storage. Use them *in addition* to the logical dumps above: a snapshot lives in the same Railway
project and account, a dump can be kept elsewhere and restored into any PostgreSQL 17. The same applies to any other
service you give a volume (e.g. a RustFS service if Storage is later turned on, Monitor's stores).

### Schedule

Since M6 Studio schedules its own encrypted backups (§1). These commands are for one-off copies and for restoring
into a recreated database; a cron schedule of them is no longer needed. Railway volume backups of `Postgres`
(daily + weekly) remain a useful second, independent copy inside Railway.

### Before a release: the pre-migrate backup `qstudio migrate` takes

Since Phase 2.5 M1 (KI-DB-3 fixed), `qstudio migrate`, the `api` service's pre-deploy command, backs the database
up itself, under the migration lock, **before** it applies any pending step (`backend/qstudio_api/qstudio_api/migrate.py`,
`backup_before`). Nothing pending, or an empty database: no backup.

| Database | What it writes | Where |
|---|---|---|
| PostgreSQL | `pg_dump --format=custom --no-owner --no-acl` (the format `platform_backup.py restore` reads), named `<database>.pre-migrate-core<N>-<UTC time>.dump`, where N is the core schema step before the migration | `QSTUDIO_MIGRATE_BACKUP_DIR` when set (a mounted volume), else the bucket under `backups/pre-migrate/` (`QSTUDIO_S3_*`) |
| SQLite | a consistent copy with the backup API, `<file>.pre-migrate-core<N>-<UTC time>.sqlite` | next to the database file, or `QSTUDIO_MIGRATE_BACKUP_DIR` |

The path or object key is printed (`backup …` in the summary line; `"backup"` with `--json`) and logged as
`pre-migrate backup written: …`. The Railway images install `postgresql-client-18` for `pg_dump`; its major must be at
least the server's (Railway's Postgres is 18; `pg_dump` 17 aborts with "server version mismatch" and migrate then refuses).

**If the backup fails**, production refuses to migrate and changes nothing (exit 4, the reason on stderr: `pg_dump`
missing or failing, or nowhere durable to write: no `QSTUDIO_MIGRATE_BACKUP_DIR` and no bucket). The deploy then
stops at its pre-deploy step and the previous deployment keeps serving. Fix the cause and redeploy. Only if you have
taken a backup another way (`platform_backup.py backup`, a Railway volume backup), set
`QSTUDIO_MIGRATE_SKIP_BACKUP` to the reason (for example `volume backup 2026-11-10 09:00 by ops`) for that one
deploy, then remove it: the reason is logged with a warning (`migrating WITHOUT a backup`). A blank value is no
reason. Outside production a failed backup is a warning and the migration goes ahead.

The pre-migrate backups are not deleted by Studio: prune `backups/pre-migrate/` by hand (keep at least the last
release's). They are a release safety net, not the scheduled backup (§1). Restoring from one: `ROLLBACK.md` §3 *With a schema change*.

## 7. Manual tools: the bucket with rclone (`bucket-sync`)

The scheduled backup (§1) already copies Studio's objects, encrypted, to the backup bucket. `bucket-sync` remains
for a plain mirror at a second provider.

**Railway buckets are not backed up by Railway** (no automatic backups or snapshots, no versioning, no object lock;
Railway docs, *Storage Buckets*). A deleted or overwritten object is gone. Copy the bucket to a second bucket at
another provider (any S3-compatible service; who must act: you choose the provider and create its credentials).

The copy uses [rclone](https://rclone.org) from the pinned image
`rclone/rclone:1.75.2@sha256:2687085f718d3c628f7fdfb77c52a1d344332aed543110bb88088f2c70d43eb5`. The two remotes
`src` and `dst` are defined **only by environment variables** (`RCLONE_CONFIG_<REMOTE>_<OPTION>`): no rclone config
file holds a secret, and the script passes the variables to the container by name, never as arguments.

```bash
# Source: the Railway bucket (its Credentials tab: ENDPOINT, BUCKET, ACCESS_KEY_ID, SECRET_ACCESS_KEY, REGION).
export RCLONE_CONFIG_SRC_TYPE=s3 RCLONE_CONFIG_SRC_PROVIDER=Other
export RCLONE_CONFIG_SRC_ENDPOINT=https://t3.storageapi.dev RCLONE_CONFIG_SRC_REGION=auto
export RCLONE_CONFIG_SRC_FORCE_PATH_STYLE=false        # virtual-hosted; true for older buckets the tab says need path-style
export RCLONE_CONFIG_SRC_ACCESS_KEY_ID=… RCLONE_CONFIG_SRC_SECRET_ACCESS_KEY=…   # from your password manager
# Destination: a bucket at a second provider (with versioning on there, if it offers it).
export RCLONE_CONFIG_DST_TYPE=s3 RCLONE_CONFIG_DST_PROVIDER=Other
export RCLONE_CONFIG_DST_ENDPOINT=https://<second provider endpoint> RCLONE_CONFIG_DST_REGION=<region>
export RCLONE_CONFIG_DST_ACCESS_KEY_ID=… RCLONE_CONFIG_DST_SECRET_ACCESS_KEY=…
uv run python scripts/platform_backup.py bucket-sync --src-bucket <railway bucket name> --dst-bucket studio-objects-copy \
  --backup-dir "studio-objects-archive/$(date -u +%Y%m%d)"
```

What it does: `rclone sync src:<bucket> dst:<copy> --checksum` (the copy becomes identical to the source, **including
deletions**), then `rclone check --one-way` (every source object is in the copy with the same hash; exit non-zero
otherwise), then prints the copy's object count and bytes. `--backup-dir` (a different bucket, or a prefix outside
the copy) receives every object the sync would delete or overwrite in the copy, so an object deleted by mistake at
the source survives in the archive of that day. Without it, a sync after an accidental delete removes the copy too.
Keep the archive bucket under a lifecycle rule at the second provider (e.g. expire after 90 days).

Equivalent with the AWS CLI (also pin its version): `aws s3 sync s3://<src> s3://<dst>` needs two profiles and
cannot copy between two endpoints in one command, so it needs a local staging directory; rclone streams between the
two providers directly.

On Railway itself, the same copy can run as a cron service from the rclone image (start command
`sync src:<bucket> dst:<copy> --checksum --backup-dir dst:<archive>/latest`, the `RCLONE_CONFIG_*` variables on that
service). This is **not tested** on Railway (no Railway project was used in this phase).

Restoring is the same command with the remotes swapped (`src` = the copy, `dst` = a new Railway bucket), then
pointing `QSTUDIO_S3_*` at the new bucket. Objects encrypted with Storage's SSE key (Storage is off in the beta
production profile) need that key as well.

## 8. How this is tested

| Test | What it proves | Where it runs |
|---|---|---|
| `tests/unit/test_backup.py` (26) | The scheduled backup and restore (§1-§3, §5): the CI-scale drill; envelope encryption round trips at chunk boundaries; a changed, truncated or foreign file refused; incremental by key and fingerprint, contents stored once; an edited manifest (HMAC) or object content fails verification; restore refuses live data and a non-empty directory, `--confirm-overwrite-live` required; the CLI; the primary bucket, Storage's system bucket and an overlapping directory refused; the S3 destination's own endpoint and credentials and the ETag fingerprint (**boto3 replaced**); the PostgreSQL snapshot dump and `PGPASSWORD` off argv (**psycopg and pg_dump replaced**); retention (all, daily, weekly; newest kept), prune and its in-progress guard; the schedule (due at 6 h) and the stale alert after 8 h; `/health`; the production rules; reading after a key rotation | CI `backend` job (unit tests) |
| `tests/unit/test_ledger_check.py` (13) | §4: a clean ledger reconciles; injected drift (an updated, deleted, edited or backdated row; an org whose rows vanished; a period without its recharge; a wrongly reported level) is found, logged with `event=ledger.drift` and alerted; the settle window; the CLI (and its refusal of an unmigrated database); accepting a reviewed finding (audited); daily cadence | CI `backend` job |
| `tests/unit/test_retention.py` (10), `tests/unit/test_account_purge.py` (6) | the retention jobs and their audit rows; the purge (upload chunks, audit row, checkpoints kept) | CI `backend` job |
| `tests/unit/test_platform_backup.py` (9) | SQLite: the previous release's database (`tests/fixtures/db/c74b312.sqlite`, migrated to head) backed up while open and restored: every table's row count and the workflow documents identical; `migrate --check` at head on the restored file and *behind* on the old one; an existing target refused without `--recreate`; `--recreate` moves the old file aside; a tampered dump refused by its checksum; URLs redacted and the password passed as `PGPASSWORD` by name only; both images pinned by digest | CI `backend` job (unit tests) |
| `tests/integration/test_backup_restore.py::test_postgres_backup_restores_into_a_recreated_database` | PostgreSQL 17: an empty database migrated with `migrate_all`, populated through the product's services (3 accounts and orgs, 12 projects and folders, 36 workflows, settings, 120 runs, 75 audit rows), dumped with the script's CLI through the pinned image, a target with a leftover table refused, then restored with `--recreate`: the leftover table gone, `migrate --check` at head, **all 94 tables with identical row counts (279 rows)**, workflow documents and run results identical, the password in no output | CI `backup-restore` job (`QSTUDIO_IT_PG_URL`) |
| `tests/integration/test_backup_restore.py::test_bucket_copy_to_a_second_bucket` | Two RustFS servers (the production-like profile's pinned image) as Railway bucket and second provider; 60 objects (0 B to 6 MiB, three prefixes) copied with the pinned rclone image, remotes from environment variables only: **60 objects, 7,805,904 bytes, every key, size and MD5 identical**, `rclone check` clean; then after a delete and an overwrite at the source the copy follows (59 objects) and both old versions are kept under `--backup-dir` | CI `backup-restore` job (`QSTUDIO_IT_BUCKETS=1`) |

Local run (2026-10-29, the laptop of the stabilization report): both integration tests passed (PostgreSQL 27 s,
buckets 7 s) with the numbers above.

What is **not** tested here: the scheduled backup against a real S3 bucket or a real PostgreSQL server
(`pg_dump --snapshot`, `pg_restore` into a scratch database: written, unit-tested with fakes, **not run**: no Docker
in M6), the RTO on staging (§5), a restore on Railway (no Railway project in this phase), Railway's volume backups,
the Railway bucket's own S3 behaviour with rclone (virtual-hosted addressing against `t3.storageapi.dev`), and a
restore of a backup taken by an older release into PostgreSQL (the SQLite path of that is
`tests/unit/test_migrations_upgrade.py`).
