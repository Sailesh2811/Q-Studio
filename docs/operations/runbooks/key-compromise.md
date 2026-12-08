# Key compromise

Alerts: none (incident runbook)
Last exercised: not exercised (needs staging) (incident runbook; the restore steps it links were drilled in M6, `BACKUP_RESTORE.md` §5).

A secret may have leaked: found in git, a log, a screenshot, a ticket; or usage nobody explains (a spend spike, an
auth anomaly, provider usage from unknown sources). The procedures are in
[disaster-recovery.md](disaster-recovery.md) §4 (compromised secret) and §5 (compromised account); the worked example
is [`INCIDENT_EXPOSED_KEY.md`](../../release/INCIDENT_EXPOSED_KEY.md); each secret's rotation is in
[`SECRETS_ROTATION.md`](../../release/SECRETS_ROTATION.md).

## Symptoms

- A secret's value seen outside the password manager and Railway variables.
- [spend-spike.md](spend-spike.md) or [auth-anomaly.md](auth-anomaly.md) traced to a key or an account.
- Provider usage (IBM, Groq) Studio's tables do not explain (`hardware_jobs`, `aiden_usage`).

## Checks

- Which secret, since when, who could see it. JSON logs redact declared secrets, so search for effects, not values:

  ```sql
  SELECT ts, actor, org_id, action, resource_id, result FROM platform_audit WHERE ts > <leak time> ORDER BY ts;
  SELECT key, org_id, user_id, backend, created FROM hardware_jobs WHERE created > <leak time> ORDER BY created;
  SELECT id, org_id, user_id, kind, status, approved, used FROM aiden_approvals WHERE issued > <leak time> ORDER BY issued;
  ```

- The provider's own usage logs (IBM account, Groq console, Supabase logs, Railway audit).

## Fix

1. **Revoke first** at the issuer (provider console), then set the new value in Railway variables and redeploy, per
   `SECRETS_ROTATION.md`. For `QSTUDIO_SECRET_KEY`, `QSTUDIO_BACKUP_KEY` and the backup bucket's credentials, follow
   [disaster-recovery.md](disaster-recovery.md) §4 exactly (old keys go to the `_PREVIOUS` variables; take a backup
   at once).
2. Money at risk: the hardware kill switch and `QSTUDIO_AIDEN=off` ([spend-spike.md](spend-spike.md)) until the
   rotation is done.
3. A compromised account: suspend it and force its sign-out in Qaulium Admin ([disaster-recovery.md](disaster-recovery.md) §5).
4. A secret in git: `INCIDENT_EXPOSED_KEY.md` (revoke, then history; never push the history with the key).

## Verify

```bash
qstudio doctor --cloud
curl -s -o /dev/null -w '%{http_code}\n' https://<studio domain>/api/readyz
```

`scripts/verify_key_revoked.sh` for a revoked provider key where it applies; the old value is refused by the
provider; record the new rotation date in `QSTUDIO_KEY_ROTATED_ON`.

## Escalate

Always the owner. Personal data exposed: the owner decides on notifying users and authorities (legal). Record the
timeline (leak, discovery, each rotation) as `disaster-recovery.md` asks.
