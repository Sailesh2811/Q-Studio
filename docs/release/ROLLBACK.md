# Rolling back a release

Phase 1.12 M5, for `v0.9.0-beta.1` and the releases after it. How to go back to the previous release on Railway
and on a Docker Compose host, using the backup and restore procedure that CI tests (`BACKUP_RESTORE.md`). Write the
plan down before launch (`CLOUD_CONFIG_CHECKLIST.md` step 20) and keep it next to the alert phone.

How this page is tested: the restore drill at the end runs in the backend CI job (`scripts/doc_tests.py`, offline,
SQLite). The PostgreSQL commands are the ones `tests/integration/test_backup_restore.py` runs in the CI
`backup-restore` job (dump through the pinned image, restore into a recreated database, `migrate --check`, every
table's row count equal). The rollback from this release to the previous one (`c74b312`) was tested in M1 on SQLite
and PostgreSQL (`STABILIZATION_REPORT.md`, "Rollback"; `tests/unit/test_migrations_upgrade.py`). Commands that need
your deployment are marked `skip` with the test that covers them.

## 1. Which rollback

| What went wrong | Rollback | Data written since the release |
|---|---|---|
| The new code misbehaves, and the release added **no migration step** | redeploy the previous code (section 3 or 4, "code only") | kept |
| The new code misbehaves, and the release **added migration steps** | restore the pre-release backup, then the previous code (section 3 or 4, "with a schema change") | **lost** (everything after the dump) unless you keep the new database aside for a manual merge |
| A setting is wrong | fix the variable and redeploy; no rollback | kept |
| `QSTUDIO_SECRET_KEY` was changed by mistake | put the old key back (it is the one the database's key check accepts); **never** "roll back" by changing the key: a key without rotation stops every service (fail closed) | kept |
| The site must go offline now | remove the custom domain from `web` (Railway) or stop `web` (Compose); Studio keeps running privately | kept |

Does a release add migration steps? `contracts/migrations.json` lists every step per namespace; compare the two
tags (`git diff v<previous> v<new> -- contracts/migrations.json`). `v0.9.0-beta.1` adds steps over the pre-1.11
releases (`UPGRADE.md`), so rolling it back to them is a restore.

What a rollback never undoes: objects written to the bucket since the release (they stay; the restored database
does not reference them), deployed instances (they keep their own images and versions), queued runs in Redis
(stop the workers first), and any change you made at the identity provider or Railway.

## 2. Before every release (the rollback depends on it)

1. **Check where the pre-migrate backup will go.** `qstudio migrate` (the `api` pre-deploy command) dumps the
   database before it applies a step (KI-DB-3 fixed; `BACKUP_RESTORE.md`, *Before a release*): to
   `QSTUDIO_MIGRATE_BACKUP_DIR`, else the bucket under `backups/pre-migrate/`. In production it refuses to migrate
   when it cannot, so the deploy stops instead of migrating without a backup. A second, independent copy is still
   worth taking by hand before a release with migration steps:

<!-- doctest: skip reason="needs your database; tests/integration/test_backup_restore.py runs this backup in the CI backup-restore job" -->
```bash
uv run python scripts/platform_backup.py backup --db "$PGURL" --out "backups/platform-$(date -u +%Y%m%dT%H%M%SZ).dump"
```

   `PGURL` is the database's URL: on Railway its `DATABASE_PUBLIC_URL` (a temporary TCP proxy; `BACKUP_RESTORE.md`),
   on Compose `postgresql://qstudio:$POSTGRES_PASSWORD@127.0.0.1:5432/qstudio`. Keep the dump and its `.sha256`
   off the host, encrypted.
2. **Take a scheduled-format backup now** (Phase 2.5 M6): the database and the bucket's objects, encrypted, to the
   backup bucket, in the format `qstudio backup restore` reads (`BACKUP_RESTORE.md` §1-§3). The scheduler takes one
   every 6 hours anyway; one taken right before the deploy loses nothing written in between. Check that the last
   one verifies:

<!-- doctest: skip reason="needs the deployment's database, bucket and backup key; tests/unit/test_backup.py runs the same backup, verify and restore" -->
```bash
qstudio backup run
qstudio backup verify latest --sample 50
```

   (`bucket-sync`, `BACKUP_RESTORE.md` §7, remains for a plain mirror at a second provider.)
3. **Write down what you would go back to:** on Railway, each service's current deployment (the *Deployments* tab)
   or, with release images, each image digest from the previous `images-<version>.txt`; on Compose, the previous
   tag.
4. Keep `QSTUDIO_SECRET_KEY` (and any previous key during a rotation) in your password manager: a dump's sealed
   secrets cannot be read without it.

## 3. Railway

### Code only (no migration step in the release)

1. In each service that changed, open *Deployments* and **redeploy the previous successful deployment**, `api`
   first, then `scheduler`, `worker-sim`, `worker-qpu`, `web`, then Monitor's services if they changed. With
   release images (route B in `DEPLOY_TO_RAILWAY.md`), set each service's image back to the previous digest
   instead. The `api` pre-deploy command runs `qstudio migrate` of the previous code: with nothing to apply, it
   exits 0. Migrations are append-only and forward-safe (`COMPATIBILITY.md`), so the previous code runs on the same
   schema.
2. Check, in the `api` service's shell, then from your machine:

```text
qstudio migrate --check
qstudio doctor --cloud
uv run qstudio doctor --cloud --url https://<hostname>
```

### With a schema change

1. **Stop the writers:** remove the active deployments of `api`, `scheduler`, `worker-sim` and `worker-qpu` (or set
   their replicas to 0). `web` may stay; it answers 502 for `/api` meanwhile.
2. **Restore the pre-release dump into a recreated database.** Either the backup of §2 step 2 (`qstudio backup
   restore <id> --into /tmp/r --target-db "$PGURL" --confirm-overwrite-live` into a recreated or new database;
   `BACKUP_RESTORE.md` §3), or the pre-migrate dump as below (the script refuses a database that has tables unless
   `--recreate`; `pg_restore --clean` alone would leave the tables the new release added). The dump is the
   pre-migrate backup the release's own `qstudio migrate` took: its key is in the `api` deployment's pre-deploy log
   (`pre-migrate backup written: backups/pre-migrate/<database>.pre-migrate-core<N>-<time>.dump`). Copy it out of the
   bucket first (any S3 client, with the bucket's credentials), or use the dump you took by hand:

<!-- doctest: skip reason="needs your database; tests/integration/test_backup_restore.py::test_postgres_backup_restores_into_a_recreated_database runs it in CI" -->
```bash
uv run python scripts/platform_backup.py restore --db "$PGURL" --in backups/platform-<time>.dump --recreate
```

   It checks the dump's checksum, restores in one transaction and runs `qstudio migrate --check` against the result.
   Run it from a checkout of the **previous** tag (`git checkout v<previous version> && uv sync`), so the check
   compares the restored schema with the code that will run and exits 0. Run from the new release's checkout, it
   reports *behind* and exits 1 after restoring, which is expected there.
3. **Redeploy the previous deployments** (or image digests) of `api` (its pre-deploy migrates nothing), `scheduler`,
   the workers and `web`.
4. **Check:** `qstudio migrate --check` and `qstudio doctor --cloud` in the `api` shell (both exit 0 with the
   previous code), `doctor --cloud --url` from your machine, and a sign-in and a run by hand.
   From this release on, code older than the database's schema **refuses to start** (`SchemaAheadError`, KI-DB-1
   fixed): redeploying the previous code without restoring the database fails at start-up with a message naming
   this procedure, instead of running on a schema it does not know.
5. **Keep the failed release's data** if you may need it: before step 2, restore the new state into a second database
   instead (`--db` with another database name) or keep the dump you take of it.

## 4. Docker Compose (a single host)

The laptop and self-hosted stack, `docker-compose.yml`. Its PostgreSQL is published on `127.0.0.1:5432`.

### Code only

<!-- doctest: skip reason="changes the checkout and rebuilds the stack; the same steps are docs/deploy/operators/upgrades.md 'Roll back'" -->
```bash
git checkout v<previous version>
uv sync
docker compose build
docker compose up -d --wait
```

The API of a pre-1.12 release migrates on start; with nothing to apply it starts as before.

### With a schema change

<!-- doctest: skip reason="needs a running compose stack and a dump; the restore is the one tests/integration/test_backup_restore.py runs in CI" -->
```bash
set -a; . ./.env; set +a
docker compose stop api worker worker-loop worker-sweep worker-gpu
uv run python scripts/platform_backup.py restore \
  --db "postgresql://qstudio:$POSTGRES_PASSWORD@127.0.0.1:5432/qstudio" --in backups/platform-<time>.dump --recreate
git checkout v<previous version>
uv sync
docker compose build
docker compose up -d --wait
```

Then `qstudio doctor --url http://localhost:8080/api` and a run by hand. `docs/deploy/operators/upgrades.md` has the
laptop's upgrade and rollback runbook; `docs/deploy/operators/backup-dr.md` the laptop's other backups.

### The production-like profile

`DEPLOY_TO_RAILWAY.md` section 11 rehearses a code-only rollback on the production-like profile (the API recreated
on the same schema becomes ready without migrating); CI runs it.

## 5. The restore drill (monthly, and before launch)

A rollback is only as good as the last restore that worked. Since Phase 2.5 M6 the drill of record is the
scheduled backup's (`BACKUP_RESTORE.md` §5): it restores into a scratch directory, verifies every check (hashes,
rows per table, ledger, schema, a sealed secret, every object) and prints the times. On staging, fill in the RTO
worksheet of `BACKUP_RESTORE.md` §5 while you do it.

<!-- doctest: skip reason="needs the deployment's backup destination and key; tests/unit/test_backup.py::test_restore_drill_sqlite_and_local_objects runs it in CI" -->
```bash
qstudio backup drill --into "/tmp/drill-$(date -u +%Y%m%dT%H%M%SZ)"
qstudio backup restore latest --into /tmp/restore-check --pg-scratch-url "$SCRATCH_PGURL"
```

The manual drill with `platform_backup.py` below still works for its own dumps. The drill restores the latest dump into a **scratch**
database and compares it with the source; nothing live changes. On PostgreSQL:

<!-- doctest: skip reason="needs two PostgreSQL databases; tests/integration/test_backup_restore.py runs the same restore and counts in CI" -->
```bash
uv run python scripts/platform_backup.py restore --db "$SCRATCH_PGURL" --in backups/platform-<time>.dump --recreate
uv run python scripts/platform_backup.py counts --db "$PGURL" --db "$SCRATCH_PGURL"
```

The same drill on a SQLite database (a laptop, `qstudio serve`): back it up while the API runs, restore it into a
scratch file (`restore` also runs `qstudio migrate --check` on it), and compare every table's row count:

<!-- doctest: offline expect="identical" -->
```bash
src="${QSTUDIO_DB:-$HOME/.qstudio/runs.db}"
drill="$(mktemp -d)"
uv run python scripts/platform_backup.py backup --db "$src" --out "$drill/runs.sqlite"
uv run python scripts/platform_backup.py restore --db "$drill/restored.db" --in "$drill/runs.sqlite"
uv run python scripts/platform_backup.py counts --db "$src" --db "$drill/restored.db" && echo "row counts identical"
rm -rf "$drill"
```

Write down the date and the result. A drill that fails is an incident: fix the backup before the next release.
