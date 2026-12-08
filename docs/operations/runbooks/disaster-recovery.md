# Disaster recovery

Phase 2.5 M6. What to do when something Studio depends on is lost or compromised, who does it, and the commands.
Keep a printed or offline copy next to the password manager: some of these situations take this site down too.

**Targets (owner-approved, internal):** RPO 6 h (backups every 6 h; alert after 8 h) and RTO 4 h (from declaring
the incident to Studio serving again). Each section ends with what to record. How backups work:
[`BACKUP_RESTORE.md`](../../release/BACKUP_RESTORE.md). Going back to a previous release:
[`ROLLBACK.md`](../../release/ROLLBACK.md). Alerts and the other runbooks: [`README.md`](README.md).

## Roles

| Role | Who (fill in before launch) | Holds |
|---|---|---|
| **Incident lead** | the operator on call | decides, keeps the timeline, talks to users |
| **Operator** | a second engineer with Railway access | runs the commands |
| **Key holder** (two named people) | | offline copies of `QSTUDIO_SECRET_KEY`, `QSTUDIO_BACKUP_KEY`, `QSTUDIO_WORKLOAD_SECRET` and the backup bucket's credentials |
| **Staff admin** | a super admin in Qaulium Admin | account suspension and deletion (four-eyes) |
| **Owner** | | decisions about data loss, user notification and the go/no-go |

The commands run from an operator's machine with this checkout (`uv sync`) and the production variables of the
`scheduler` service exported (database URL, `QSTUDIO_S3_*`, `QSTUDIO_BACKUP_*`, `QSTUDIO_SECRET_KEY`), or in the
`scheduler` service's shell on Railway. Never paste a key into a ticket or chat.

## Before anything: the first ten minutes

1. Declare the incident; start a timeline (UTC times, who did what).
2. If data may be getting worse (a bad migration, a runaway job, an intruder): **stop the writers** — remove the
   active deployments of `api`, `scheduler`, `worker-sim`, `worker-qpu` (Railway), or `docker compose stop api
   worker worker-loop worker-sweep worker-gpu`. `web` can stay to show the error page.
3. Note the newest good backup: `qstudio backup list` (and `qstudio backup status`). Do not prune.

## 1. Loss of the database

*Symptoms:* `/readyz` 503 with `database`; the Postgres service or its volume is gone or corrupted.
*Owner role:* incident lead; operator runs it.

1. Stop the writers (above).
2. Create a **new, empty** PostgreSQL 17 database (Railway: a new `Postgres` service; keep the broken one for
   analysis if it still exists).
3. Choose the backup (`qstudio backup list`; the newest unless corruption predates it) and restore it into scratch
   first, verifying everything, then into the new database:

   ```bash
   qstudio backup restore <id> --into /tmp/restore-<id> --pg-scratch-url "$SCRATCH_PGURL"
   qstudio backup restore <id> --into /tmp/restore-<id>-live --target-db "$NEW_PGURL" --confirm-overwrite-live
   ```

   (A Railway volume backup of the old service is an alternative when it is newer: restore it from the service's
   *Backups* tab.)
4. `QSTUDIO_DATABASE_URL=$NEW_PGURL qstudio migrate --check` (run `qstudio migrate` if the backup is from an older
   release and reports *behind*).
5. Point `api`, `scheduler` and the workers at the new database (`QSTUDIO_DATABASE_URL`), deploy them.
6. Verify: `qstudio doctor --cloud --url https://<studio>`, a sign-in, a run, `qstudio ledger check`.
7. Re-apply deletions made since the backup: `qstudio retention run`; scheduled account purges re-run by
   themselves; account deletions *requested* after the backup must be requested again in Qaulium Admin (the admin
   app's audit log has them).
8. Tell users what was lost: everything written between the backup's `created_iso` and the incident.

*Record:* backup id, its age at the incident (RPO), the time from step 1 to step 6 (RTO), the checks' results.

## 2. Loss of the bucket

*Symptoms:* run results, datasets or artifacts fail to download (`/readyz` `objects` 503); the Railway bucket is
deleted or emptied. Railway does not back buckets up.
*Owner role:* incident lead; operator.

1. Create a new bucket (Railway: a new bucket; its *Credentials* tab).
2. Restore the objects of the newest backup into it (the database is untouched: pass the *current* database as
   the target only if it is also being restored; otherwise restore objects alone by pointing `QSTUDIO_S3_*` at the
   new bucket and copying from the scratch directory):

   ```bash
   qstudio backup restore latest --into /tmp/objects-restore
   QSTUDIO_S3_BUCKET=<new bucket> uv run python - <<'PY'
   from pathlib import Path
   from qstudio_api.objects import LocalObjectStore, open_objects
   src, dst = LocalObjectStore("/tmp/objects-restore/objects"), open_objects()
   for prefix in ("blobs", "results", "compile", "uploads"):
       for key in src.keys(prefix):
           dst.put_file(key, Path(src.root) / key)
   PY
   ```

3. Set `QSTUDIO_S3_BUCKET` (and the credentials) on `api`, `scheduler` and the workers to the new bucket; deploy.
4. Objects written after the backup are lost; runs whose result is missing show an error when opened. List them:
   runs created after the backup's time.
5. Check `qstudio backup run` succeeds against the new bucket (the backup bucket is separate and unaffected).

*Record:* objects restored, bytes, minutes; the window of lost objects.

## 3. Loss of the identity provider (Supabase)

*Symptoms:* nobody can sign in; `/readyz` fine; the API logs fail to fetch the signing keys
(`QSTUDIO_AUTH=supabase`). Data is safe: Studio's database holds the accounts; Supabase holds only identities.
*Owner role:* incident lead; owner decides on communication.

1. Check Supabase's status page and the project (paused for inactivity? billing?). Restore the project there if it
   was paused; nothing in Studio changes.
2. If the project is lost for good: create a new Supabase project, configure it exactly as
   `CLOUD_CONFIG_CHECKLIST.md` §3 (SMTP, Google, redirect URLs, MFA), and point `QSTUDIO_SUPABASE_URL` and
   `QSTUDIO_SUPABASE_PUBLISHABLE_KEY` at it on `api` and `web`.
3. A new project issues new identities: Studio knows a user by the provider's subject (`users.subject`), so each
   person signing in to the new project would get a new, empty Studio user while their old user keeps the content.
   **Re-linking old users to new subjects is not built** (an owner decision; until then, keep the Supabase project
   on a paid plan with its own backups, and treat its loss as a long outage rather than a re-signup).
4. Do **not** switch `QSTUDIO_AUTH` to `dev` or `off` in production (refused at start, by design).

*Record:* outage minutes; for a new project, every re-linked account.

## 4. Compromised secret

*Covers:* `QSTUDIO_SECRET_KEY`, `QSTUDIO_WORKLOAD_SECRET`, `QSTUDIO_BACKUP_KEY`, the bucket or backup bucket keys,
the database password, `GROQ_API_KEY`, the Supabase keys. *Owner role:* incident lead; key holders.

1. Rotate the secret at its source first (provider console), then in Railway variables, following
   `SECRETS_ROTATION.md` (and `docs/deploy/operators/secret-key-rotation.md` for `QSTUDIO_SECRET_KEY`: new key in
   `QSTUDIO_SECRET_KEY`, old in `QSTUDIO_SECRET_KEY_PREVIOUS`, restart, `qstudio keys rotate`).
2. **`QSTUDIO_BACKUP_KEY`:** set a new key, move the old one to `QSTUDIO_BACKUP_KEY_PREVIOUS`, then take a backup
   at once (`qstudio backup run`) so a backup exists under the new key. Backups made with the leaked key are
   readable by whoever holds it **and** the backup bucket's credentials: if both leaked, rotate the bucket
   credentials too, and consider deleting the old backups once the new ones verify (`qstudio backup verify
   latest`), accepting the shorter history.
3. **Backup bucket credentials:** create new credentials at the provider, revoke the old ones, update
   `QSTUDIO_BACKUP_S3_ACCESS_KEY`/`_SECRET_KEY` on `scheduler`; `qstudio backup run`.
4. A key found in git: `INCIDENT_EXPOSED_KEY.md` is the worked example (revoke first, then history).
5. Check the audit trails for use of the leaked secret (`platform_audit`, the admin app's audit log, the provider's
   logs).

*Record:* when the leak happened, when it was found, when each rotation finished, what the audit trails show.

## 5. Compromised account

*Symptoms:* a user reports activity they did not do; abuse from one account; a staff account misused.
*Owner role:* staff admin (four-eyes for deletion); incident lead.

1. **Suspend** the account in Qaulium Admin (status `suspended`): every request is refused at once, and the account
   policy loop stops its queued and running runs within `QSTUDIO_ACCOUNT_POLICY_INTERVAL` seconds.
2. End its sessions: **Force sign-out** in Qaulium Admin (`admin_contract.force_sign_out`: Studio refuses every
   session that signed in before that moment; Supabase alone cannot end them). Have the person reset the password
   and re-enrol MFA. Revoke instance API keys (`qstudio keys revoke`) and access keys its orgs created.
3. Review what it did: `platform_audit` (org's audit log), runs and the Batteries ledger of its orgs
   (`qstudio ledger check` confirms the ledger itself is intact), its org secrets (rotate them at their providers:
   a run of the attacker could have read them).
4. Restore single items it deleted from the newest backup taken before the damage: restore into scratch
   (`qstudio backup restore <id> --into /tmp/r`) and copy the rows or objects back by hand, with a second person
   checking. Never restore the whole database for one account.
5. Re-activate (status `active`) when the person has a new password and MFA; or delete via the four-eyes flow.
6. A **staff** account: disable it in the staff Supabase project, rotate the admin contract role's password
   (`qstudio admin-contract disable-login` / `enable-login`), review the admin app's audit log.

*Record:* the account, what it did, what was restored, the users told.

## 6. Bad migration

*Symptoms:* the `api` pre-deploy (`qstudio migrate`) fails, or succeeds and the new code misbehaves on the new
schema; data looks wrong after a release with migration steps. *Owner role:* incident lead; operator.

1. A **failed** migration rolled back by itself (each step runs in a transaction) and the deploy stopped at its
   pre-deploy step: the previous deployment keeps serving. Fix forward and redeploy. Nothing to restore.
2. A migration that **succeeded but is wrong**: stop the writers, then restore the pre-migrate dump the release
   took (its key is in the pre-deploy log: `pre-migrate backup written: …`) or the scheduled backup taken just
   before the deploy (`ROLLBACK.md` §2 step 2), into a recreated database, and redeploy the previous release:
   `ROLLBACK.md` §3 *With a schema change*.
3. Code older than the schema refuses to start (`SchemaAheadError`): that is the guard working, not a new problem.

*Record:* the release, the step, the backup used, data lost (written between the dump and the stop).

## 7. Bad release (no data damage)

*Symptoms:* errors or wrong behaviour after a deploy; data intact. *Owner role:* incident lead; operator.

1. No migration step in the release (`git diff v<previous> v<new> -- contracts/migrations.json` is empty): redeploy
   the previous deployments, `api` first (`ROLLBACK.md` §3 *Code only*). No data is lost.
2. With migration steps: decide whether to fix forward (usually, if the data is fine) or roll back with a restore
   (§6, loses data written since the deploy). The owner decides when data would be lost.
3. Turn a misbehaving feature off with its switch where one exists (`FEATURE_FLAGS.md`) instead of rolling back.

*Record:* the release, the decision, the minutes.

## 8. Ledger drift

*Symptoms:* `/health` `data_safety.ledger.alert` is `ledger_drift`; ERROR logs `event=ledger.drift`; the metric
`qstudio.ledger.drift`. *Owner role:* incident lead; owner (Batteries are the product's money record).

1. `qstudio ledger check --json` shows each finding: `tampered` (rows up to the org's last checkpoint changed:
   updated, deleted or inserted with a past time), `level_mismatch` / `period_use_mismatch` (what the code reports
   differs from the rows: a code bug), `period_without_recharge` (a billing period opened without its recharge row).
2. `tampered`: find what changed by comparing with the newest backup taken before the finding:
   `qstudio backup restore <id> --into /tmp/r`, then compare `battery_ledger` rows of that org between
   `/tmp/r/database.sqlite` (or the scratch PostgreSQL) and live. Check the admin app's audit log and the database's
   own logs for who changed them. Do **not** edit the ledger back: append correcting rows (a grant or a deduction
   through Qaulium Admin, with the reason) so the history shows the incident.
3. The alert repeats daily for that org until the cause is understood: its checkpoint is kept on purpose. When the
   correcting rows are appended and the cause is recorded, accept the finding (a second person reviews it):

   ```bash
   qstudio ledger check --accept <org id> --reason "INC-<n>: <what happened, what was appended>"
   qstudio ledger check        # must pass from the new checkpoint on
   ```

   The acceptance is a `ledger.checkpoint.accept` row in `platform_audit` with the reason and the findings.

*Record:* the org, the rows, the cause, the correcting entries.

## 9. Stale backups

*Symptoms:* `/health` `data_safety.backup.alert` is `backup_stale`; `qstudio backup status` exits 1; ERROR logs
`event=backup.stale` / `backup.failed`. *Owner role:* operator.

1. `qstudio backup status --json` shows the last attempt's error. Usual causes: the backup bucket's credentials or
   endpoint, a full bucket, `pg_dump` missing or older than the server, `QSTUDIO_BACKUP_KEY` unset or malformed,
   the scheduler not running (no leader: check `/healthz` `"leader": true` on `scheduler`).
2. Fix it, then `qstudio backup run` and `qstudio backup verify latest`.
3. If the RPO (6 h) was exceeded, it is a go/no-go item for the next release.

## After every incident

Write a short report (timeline, RPO and RTO reached, what went well, what to change), update this runbook, and run
a restore drill (`qstudio backup drill`) if any backup or restore step was involved.
