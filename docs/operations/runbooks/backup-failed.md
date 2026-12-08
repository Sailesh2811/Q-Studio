# Backup failed

Alerts: `backup-failed`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: `qstudio backup run` with an unwritable `QSTUDIO_BACKUP_DIR`. Seen: `qstudio backup status --json` `last_attempt.ok: false` with the error, `qstudio alerts check --only backup-failed` exit 1 with the error text, webhook `[FIRING] [warning] backup-failed`. Fix as written (`qstudio backup run`, `verify latest`); webhook `[RESOLVED]`. Bucket-side causes and Railway commands not exercised (needs staging).

## Symptoms

- The last backup attempt failed (`meta` `backup:last_attempt` has `ok: false` and an `error`); ERROR log
  `backup failed: …` with `event=backup.failed`; `qstudio.backup.runs{result="failed"}`.
- The previous backup is still good, so the RPO is not yet at risk; after 8 h without a success `backup-stale` fires
  ([backup-stale.md](backup-stale.md)).

## Checks

```bash
qstudio backup status --json
railway logs --service scheduler | grep -A 20 'backup failed'
```

Usual causes, by the error text:

| Error | Cause |
|---|---|
| `AccessDenied`, `InvalidAccessKeyId`, `SignatureDoesNotMatch` | backup bucket credentials (`QSTUDIO_BACKUP_S3_ACCESS_KEY` / `_SECRET_KEY`) rotated or revoked |
| connection errors to the endpoint | `QSTUDIO_BACKUP_S3_ENDPOINT` wrong or the provider down |
| `pg_dump` not found, or version mismatch | the scheduler image lacks `postgresql-client` 17+, or the server was upgraded |
| a key error | `QSTUDIO_BACKUP_KEY` missing or malformed |
| `No space left on device` | the scheduler's temporary directory is too small for the dump or the largest object |
| a quota or `EntityTooLarge` | the backup bucket is full ([disk-full.md](disk-full.md)) |

## Fix

Fix the variable or the provider side (`railway variables --service scheduler`), redeploy the scheduler if a
variable changed, then:

```bash
qstudio backup run
qstudio backup verify latest
```

## Verify

`qstudio backup status --json`: `last_attempt.ok` is true; `qstudio alerts check --only backup-failed` shows `ok`.

## Escalate

Failing for more than one interval (6 h): treat as [backup-stale.md](backup-stale.md) and tell the owner.
