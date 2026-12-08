# Ledger drift

Alerts: `ledger-drift`, `ledger-check-stale`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. Injected: one `battery_ledger` drain row changed by -1. Seen: `qstudio ledger check` exit 1 naming the org (`tampered`), `qstudio alerts check --only ledger-drift` exit 1, webhook `[FIRING] [critical] ledger-drift`. Fix: only the accept step (`qstudio ledger check --accept <org> --reason …`; no restore comparison, no correcting rows, no second reviewer on a laptop); `qstudio ledger check` exit 0; webhook `[RESOLVED]`; `/health` ledger without alert.

## Symptoms

- `ledger-drift`: the daily Batteries ledger reconciliation found drift (`meta` `ledger:last_check` has `ok: false`;
  `/api/health` `data_safety.ledger.alert` is `ledger_drift`; ERROR log lines `event=ledger.drift`; metric
  `qstudio.ledger.drift` by kind).
- `ledger-check-stale`: no reconciliation finished for two intervals (2 x `QSTUDIO_LEDGER_CHECK_INTERVAL_HOURS`,
  48 h by default): the scheduler or its `ledger-check` loop is not running ([scheduler-down.md](scheduler-down.md)).

## Checks

```bash
qstudio ledger check --read-only --json      # each finding, writes no checkpoint
railway logs --service scheduler | grep 'ledger.drift'
```

```sql
SELECT value FROM meta WHERE key = 'ledger:last_check';
SELECT id, org_id, delta, reason, run_id, ts, meta FROM battery_ledger WHERE org_id = '<org id>' ORDER BY ts DESC LIMIT 50;
```

Kinds: `tampered` (rows up to the org's last checkpoint changed, deleted or backdated), `level_mismatch` /
`period_use_mismatch` (the code's report differs from the rows: a code bug), `period_without_recharge` (a billing
period opened without its recharge row).

## Fix

Follow [disaster-recovery.md](disaster-recovery.md) §8: compare with the newest backup taken before the finding
(`qstudio backup restore <id> --into /tmp/r`), find who changed what (Qaulium Admin audit log, `platform_audit`),
never edit ledger rows back: append correcting rows through Qaulium Admin with the reason, then accept the finding
with a second person reviewing:

```bash
qstudio ledger check --accept <org id> --reason "INC-<n>: <what happened, what was appended>"
qstudio ledger check
```

`ledger-check-stale`: fix the scheduler, then `qstudio ledger check` by hand.

## Verify

`qstudio ledger check` exits 0; `/api/health` `data_safety.ledger` has no `alert`; the alert's `resolved`
notification arrives after the next scheduled check.

## Escalate

Always tell the owner about `tampered` findings (Batteries are the money record); with signs of an intruder,
[key-compromise.md](key-compromise.md).
