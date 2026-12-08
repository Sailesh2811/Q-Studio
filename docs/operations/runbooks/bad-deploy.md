# Bad deploy: roll back

Alerts: none (incident runbook)
Last exercised: not exercised (needs staging) (Railway rollback; see `docs/release/ROLLBACK.md`).

Usually reached from [api-down.md](api-down.md), [error-spike.md](error-spike.md) or
[api-latency.md](api-latency.md) when the trouble started with a deploy. The full procedure is
[`ROLLBACK.md`](../../release/ROLLBACK.md); this page is the short path.

## Symptoms

- Errors, a crash loop or wrong behaviour starting at a deploy's time (each service's *Deployments* tab).
- The `api` pre-deploy (`qstudio migrate`) failed: the deploy stopped and the previous deployment still serves
  (nothing to roll back; fix forward).

## Checks

1. Did the release add migration steps?

   ```bash
   git diff v<previous> v<new> -- contracts/migrations.json
   ```

   Empty: code-only rollback. Not empty: a rollback is a restore and loses data written since the deploy.
2. In the `api` shell: `qstudio migrate --check` (exit 0 at head); `qstudio doctor --cloud`.
3. Logs of the failing service: `railway logs --service <service> | tail -n 200`.

## Fix

- **Code only:** redeploy the previous successful deployment of each changed service, `api` first, then
  `scheduler`, `worker-sim`, `worker-qpu`, `web` (`ROLLBACK.md` §3 *Code only*).
- **A setting is wrong:** fix the variable and redeploy; no rollback.
- **A feature misbehaves and has a switch:** turn it off (`FEATURE_FLAGS.md`) instead of rolling back.
- **With a schema change:** the owner decides (data written since the deploy is lost); then `ROLLBACK.md` §3 *With a
  schema change*: stop the writers, restore the pre-release backup into a recreated database, redeploy the previous
  release.

## Verify

```bash
qstudio migrate --check
qstudio doctor --cloud
uv run qstudio verify-deploy https://<studio domain>
```

`qstudio alerts check` shows no `breaching` row; the uptime check is green.

## Escalate

The owner for any rollback that loses data, and when the previous release also fails.
