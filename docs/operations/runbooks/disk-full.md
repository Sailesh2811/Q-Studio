# Disk or bucket full

Alerts: `database-size`, `volume-usage`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. CLI only: `QSTUDIO_ALERT_THRESHOLDS=database-size=0.001 qstudio alerts check --only database-size` breaching (0.015 GB SQLite file). Postgres, Railway volumes and the bucket not exercised (needs staging).

## Symptoms

- `database-size`: the platform database is larger than 8 GB (set `QSTUDIO_ALERT_THRESHOLDS=database-size=<GB>` on
  `scheduler` to about 80 % of the Postgres volume).
- `volume-usage` (Railway's usage alerts, owner sets up): a volume (Postgres, `metrics`, `logs`) or the bucket is
  above 80 %.
- When full: Postgres refuses writes (every API write fails, `/readyz` may still be 200); VictoriaMetrics or
  VictoriaLogs stop ingesting (Monitor gaps, Studio keeps working); bucket writes fail (large results, datasets).

## Checks

Database size and the biggest tables:

```sql
SELECT pg_size_pretty(pg_database_size(current_database()));
SELECT relname, pg_size_pretty(pg_total_relation_size(relid)) FROM pg_catalog.pg_statio_user_tables
ORDER BY pg_total_relation_size(relid) DESC LIMIT 10;
```

Usually `runs` (events, inline results), `battery_ledger`, `aiden_usage`, `platform_audit`.

Volumes: Railway dashboard → service → *Metrics* (disk). Retention of the Monitor stores comes from
`config/platform.production.yaml` (`retention.logs_days` 7, `metrics_days` 30).

Bucket: Railway shows no bucket size alert; list the size by prefix with any S3 client using the bucket's
credentials (`blobs/`, `results/`, `compile/`, `uploads/`). The backup bucket fills with old backups if prune fails:
`qstudio backup list`, `qstudio backup prune --dry-run`.

## Fix

- **Database:** turn on the retention jobs that are off by default (`QSTUDIO_RETAIN_*_DAYS` on `scheduler`; the
  owner decides the periods), then `qstudio retention run --dry-run` and `qstudio retention run`. Grow the Railway
  volume. `VACUUM` reclaims space inside Postgres; `VACUUM FULL` locks tables (only in a maintenance window).
- **Monitor volumes:** lower the retention in `config/platform.production.yaml` (a release) or grow the volume;
  the store restarts with the new flag.
- **Bucket:** artifact retention (`retention run`, job `artifacts`); delete orphan objects only with a backup taken
  first.
- **Backup bucket:** `qstudio backup prune`; check `QSTUDIO_BACKUP_KEEP_*`.

## Verify

The size query is under the threshold; `qstudio alerts check --only database-size` shows `ok`; writes work (a run).

## Escalate

The owner for a volume or plan upgrade (cost), and for retention periods (a data decision).
