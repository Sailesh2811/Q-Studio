# Key rotation due

Alerts: `key-rotation-due`
Last exercised: 2026-11-09, laptop (`python -m qstudio_api.start all` on 127.0.0.1:8931, SQLite, local objects and backup directory, `QSTUDIO_AUTH=dev`, a local webhook receiver; no Redis, no Docker, no metrics store), not staging. CLI only: `QSTUDIO_KEY_ROTATED_ON=QSTUDIO_SECRET_KEY=2026-07-01,…` made `qstudio alerts check --only key-rotation-due` exit 1 (131 days, oldest `QSTUDIO_SECRET_KEY`); with today's date it was `ok`. No key was rotated (not on a laptop).

## Symptoms

- A key or provider token listed in `QSTUDIO_KEY_ROTATED_ON` was last rotated more than 76 days ago (the policy is
  90 days, `SECRETS_ROTATION.md`; the alert gives 14 days' notice). The alert's value is the oldest age in days.
- Studio does not know when a key was created: the dates are what the operator records in
  `QSTUDIO_KEY_ROTATED_ON` on `scheduler`, e.g.
  `QSTUDIO_KEY_ROTATED_ON="GROQ_API_KEY=2026-11-01,QSTUDIO_S3_SECRET_KEY=2026-10-20,QSTUDIO_BACKUP_S3_SECRET_KEY=2026-10-20"`.
  Without it the alert reports `no_data` and never fires. Signing keys of Supabase rotate at Supabase (JWKS) and are
  not tracked here.

## Checks

```bash
qstudio alerts check --only key-rotation-due --json   # which name and how old
railway variables --service scheduler | grep QSTUDIO_KEY_ROTATED_ON
```

## Fix

Rotate the named secret following its row in `SECRETS_ROTATION.md` (accepting side first, then presenting side,
then remove the old value; `QSTUDIO_SECRET_KEY` has its own procedure with `QSTUDIO_SECRET_KEY_PREVIOUS` and
`qstudio keys rotate`; `QSTUDIO_BACKUP_KEY` moves the old key to `QSTUDIO_BACKUP_KEY_PREVIOUS` and takes a backup at
once). Then update the date in `QSTUDIO_KEY_ROTATED_ON` and redeploy `scheduler`.

## Verify

```bash
qstudio doctor --cloud
qstudio alerts check --only key-rotation-due
```

`/api/readyz` 200; the alert shows `ok`.

## Escalate

A secret that cannot be rotated without downtime (`QSTUDIO_WORKLOAD_SECRET`, bucket credentials on Railway): plan a
quiet window with the owner. A suspected leak is not a rotation: [key-compromise.md](key-compromise.md).
