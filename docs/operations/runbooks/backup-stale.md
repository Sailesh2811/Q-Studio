# Backup stale

Alerts: `backup-stale`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: `meta` `backup:last_success` set 9 h back. Seen: `qstudio backup status` exit 1 (`STALE: … 9.0 h ago`), `qstudio alerts check --only backup-stale` exit 1, `/health` `data_safety.alerts: ["backup_stale"]`, webhook `[FIRING] [critical] backup-stale` within one evaluation (10 s). Fix as written (`qstudio backup run`, `qstudio backup verify latest` exit 0); verify as written; webhook `[RESOLVED]`. Railway log commands not exercised (needs staging).

## Symptoms

- The last successful backup (`meta` `backup:last_success`) is older than `QSTUDIO_BACKUP_ALERT_HOURS` (8 h), or
  there is none **and** the 30-minute startup grace of a fresh deploy is over (`QSTUDIO_BACKUP_STARTUP_GRACE_MIN`,
  counted from `meta` `backup:first_looked`). The RPO is 6 h: past 8 h it is at risk. On a fresh deploy the
  scheduler takes the first backup at start, so this firing 30 minutes after a first deploy means the first backup
  failed: `backup-failed` will have fired already, with the error.
- `/api/health` `data_safety.backup.alert` is `backup_stale` (the outside `health-alerts-present` check fires too);
  `qstudio backup status` exits 1; ERROR logs `event=backup.stale` on every scheduler look (5 min);
  `qstudio.backup.age` gauge above 28,800 s.

## Checks

```bash
qstudio backup status --json      # last success, its age, the last attempt and its error
qstudio backup list               # what is at the destination
railway logs --service scheduler | grep -E 'backup (failed|is stale)'
```

```sql
SELECT key, value FROM meta WHERE key IN ('backup:last_success', 'backup:last_attempt', 'backup:first_looked', 'leader:scheduler');
```

- Last attempt failed: [backup-failed.md](backup-failed.md).
- No attempt for hours: the scheduler or its `backup` loop is not running ([scheduler-down.md](scheduler-down.md));
  `QSTUDIO_BACKUP=off` set by mistake (refused in production).

## Fix

Fix the cause, then take one now and check it:

```bash
qstudio backup run
qstudio backup verify latest
```

## Verify

`qstudio backup status` exits 0 (`ok: last backup <id>, 0.0 h ago`); `/api/health` `data_safety.alerts` no longer
lists `backup_stale`.

## Escalate

The owner when the RPO (6 h) was exceeded: it is a go/no-go item for the next release, and the window of data at
risk is recorded. Full procedures: [disaster-recovery.md](disaster-recovery.md) §9, `BACKUP_RESTORE.md`.
