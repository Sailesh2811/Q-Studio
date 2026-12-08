# Rotating secrets

Phase 1.12 M4. One procedure per secret Studio uses in production (the list is `settings.py`'s
`secret=True` settings; `test_hardening.py` checks that none of them appears in an API response or a log
line). Rotate on a schedule (suggested: provider tokens and database passwords every 90 days), at once when
someone with access leaves, and at once when a value may have leaked (a log, a screenshot, a commit).

General rules:

- Generate values with a CSPRNG; never reuse one value for two settings (production refuses
  `QSTUDIO_WORKLOAD_SECRET == QSTUDIO_SECRET_KEY`).
- Set them as Railway variables (or your platform's secret store), never in a committed file. `.env` is for a
  laptop only; production never reads it.
- After every rotation: `qstudio doctor --cloud` (checks key strength, the key check, database, queue,
  bucket and OIDC) and `/readyz` on the API.
- Order matters where two sides share a secret: add the new value where it is **accepted** first, then where
  it is **presented**, then remove the old one.

::: v-pre

| Secret | Used for | Procedure | Impact |
|---|---|---|---|
| `QSTUDIO_SECRET_KEY` | seals stored secrets (vault), signs derived tokens and Functions bundle signatures | key IDs with old and new keys accepted during the rotation (decision 7e): set the new key and `QSTUDIO_SECRET_KEY_PREVIOUS=<old>` on api, scheduler and workers; restart; `qstudio keys rotate --dry-run`, then `qstudio keys rotate`; redeploy what holds derived secrets (instances, functions); remove `QSTUDIO_SECRET_KEY_PREVIOUS`; restart. Full text: `docs/deploy/operators/secret-key-rotation.md` | none if followed. A changed key **without** rotation fails closed at start with a message naming the fix. Losing the key makes sealed secrets unreadable (keep an offline copy) |
| `QSTUDIO_WORKLOAD_SECRET` | signs the credentials the platform gives deployed instances and function containers (call-backs to `/internal/…`) | generate (`python -c "import secrets; print(secrets.token_urlsafe(48))"`); set on api, scheduler and workers; restart; redeploy every live instance (`qstudio deploy` again, or roll forward) so it gets a credential signed with the new value | instances started before the change are refused on their call-backs (usage reports, artifacts) until redeployed: rotate in a quiet window. There is no previous-value overlap for this secret (KNOWN_ISSUES KI-SEC-3 covers derived secrets) |
| PostgreSQL password (`DATABASE_URL` / `QSTUDIO_DATABASE_URL`) | the platform database | Railway: the Postgres service's variables (`PGPASSWORD`) or `ALTER ROLE … PASSWORD` then update the variable; services referencing `${{Postgres.DATABASE_URL}}` pick it up on redeploy. Redeploy api, scheduler, workers (and the `migrate` pre-deploy runs with it) | connections made with the old password fail after the change: change, then redeploy at once |
| Redis/Valkey password (`REDIS_URL` / `QSTUDIO_REDIS_URL`) | run queues, events, rate-limit counters | as PostgreSQL: change the Redis service's password (its Variables tab; the name is not verified offline), redeploy every Studio service | queued runs stay in Redis; rate-limit windows restart |
| Bucket credentials (`QSTUDIO_S3_ACCESS_KEY`, `QSTUDIO_S3_SECRET_KEY`) | results, datasets, artifacts in the S3-compatible bucket | Railway bucket: reset the credentials in the bucket's settings (dashboard, or the GraphQL mutation `bucketCredentialsReset` named in PLAN_1_12 §9 from the M0 introspection), update the two variables, redeploy api and workers. Another provider: create a second key, switch, then delete the first (no gap) | Railway's reset invalidates the old pair at once: brief errors until the redeploy finishes. The backup bucket's own credentials (`BACKUP_RESTORE.md`) are separate and rotate the same way |
| OIDC client secret (at your identity provider) | Studio only verifies tokens (`QSTUDIO_OIDC_ISSUER`, `QSTUDIO_OIDC_AUDIENCE`); a client secret is held by whatever obtains tokens (the provider's login flow) | rotate at the provider (most allow two active secrets): add the new one, switch the client, remove the old one. Studio's settings do not change. Signing-key rollover at the provider is picked up through its JWKS (cached per process; restart the API to pick it up immediately) | none for Studio |
| `QSTUDIO_RAILWAY_TOKEN` | the `railway` instances driver (deploys customer instances) | create a new project token in Railway (project settings → Tokens), set the variable on api and scheduler, redeploy, then **revoke the old token in the Railway dashboard** (revocation is dashboard-only; `RAILWAY_DRIVER.md`) | deploys fail between the revoke and the redeploy if done in the wrong order |
| `GROQ_API_KEY` (Aiden, the assistant) and other provider keys (`IBM_QUANTUM_TOKEN`, AWS Braket, …: not read yet) | AI and QPU providers | create a new key at the provider, set it, redeploy api (and workers for QPU keys), revoke the old key at the provider. KNOWN_ISSUES KI-SEC-1 and `docs/release/INCIDENT_EXPOSED_KEY.md`: the Groq key once committed as backend/qroq.api must be revoked regardless | assistant/agent fall back to "not available" while no valid key is set |
| `QSTUDIO_MONITOR_INGEST_TOKEN` | the OTLP collector → API ingestion | change the shared variable (Railway; `DEPLOY_TO_RAILWAY.md` section 5), then redeploy `otel-collector` and the Python services together (laptop: `.env`, restart the API and the collector) | telemetry gap of the restart |
| `QSTUDIO_SMTP_URL` password | alarm e-mail | new password/app-password at the mail provider, update the URL, redeploy api and scheduler | alarm e-mails fail in between |
| `QSTUDIO_ERROR_TRACKING_DSN` | validated only (no SDK wired) | replace the value | none |
| Instance API keys, platform access keys | customers' keys | customers rotate their own: `qstudio keys create` / `revoke`, `POST /v1/platform/keys/{id}/rotate` | per key |
| `RAILWAY_TEST_TOKEN` | the optional live driver test only | never stored; revoke after the test run | none |

:::

`QSTUDIO_DEV_AUTH_SECRET` is refused in production (development sign-in only) and needs no rotation there.

## After a leak

1. Rotate the leaked value as above, revoking the old one at its issuer.
2. Search the logs for its use: JSON logs redact declared secrets, so look for the effects (sign-ins, keys
   created, deploys) in the audit log (`/v1/platform/audit`) and the provider's own logs.
3. If `QSTUDIO_SECRET_KEY` leaked together with a database copy, every sealed secret must be treated as leaked:
   rotate the key **and** have users rotate the secrets they stored.
4. Record it (incident notes; `NOT_COVERED_REGISTER.md` lists the incident-response plan as not yet written).
