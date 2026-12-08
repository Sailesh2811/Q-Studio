# Production hardening

Phase 1.12 M4. Configuration, tests and documentation only: what is **enforced** (by code or config, with the
test that holds it) and what is **documented** (an operator must do it). Variables are declared in
`backend/qstudio_api/qstudio_api/settings.py` and listed in `.env.example`.

## 1. Security headers

| Where | Headers | Enforced by | Test |
|---|---|---|---|
| Web app (Caddy, laptop and Railway) | `Content-Security-Policy` (enforced, text in `deploy/csp.json`), `X-Frame-Options: DENY`, `Permissions-Policy` (no camera, microphone, geolocation, payment, USB), `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Server` removed | `deploy/Caddyfile`, `deploy/railway/Caddyfile` (both validated with `caddy validate` 2.11.7) | `test_hardening.py` (Caddyfiles carry exactly `deploy/csp.json`); `frontend/e2e-prod/csp.spec.ts` and the whole e2e-prod suite run the built app under the enforcing policy (`vite preview` sends the same headers, `vite.config.ts`), failing on any violation or console error |
| Docs site `/docs` | `Content-Security-Policy-Report-Only` (VitePress runs an inline theme script), `X-Frame-Options: DENY` | Caddyfiles | not enforced: report-only |
| HSTS | `Strict-Transport-Security: max-age=31536000` (`QSTUDIO_HSTS_MAX_AGE`) | Railway web service (all responses) and the API with `QSTUDIO_ENV=production`; never on the laptop (plain HTTP) | `test_hardening.py` |
| API (every response it produces) | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'` (`/docs`, `/redoc`: `frame-ancestors` only) | `hardening.py` (outermost middleware) | `test_hardening.py` |
| Gateways (`/i/…`, `<id>.localhost`, `/s/…`, `/s3`) | untouched: the response is the customer's workload | `hardening.py`, Caddy (CSP only on the app and docs handles) | `test_hardening.py` |

The app CSP: `default-src 'self'; script-src 'self'` (no inline script, no `eval`; the bundle has neither),
`style-src 'self' 'unsafe-inline' https://fonts.googleapis.com` (CodeMirror and React Flow inject styles),
`font-src 'self' data: https://fonts.gstatic.com`, `img-src 'self' data: blob:`, `connect-src 'self'`
(the API and its WebSockets are same-origin), `worker-src`/`frame-src 'self' blob:`, `object-src 'none'`,
`base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'none'`. Loading Google Fonts sends visitors' IPs to
Google: self-hosting the fonts removes that origin (register).

## 2. CORS

Exact origins from `QSTUDIO_CORS_ORIGINS` (production requires https origins, no `*`, no localhost:
`settings.py`); methods `GET POST PUT PATCH DELETE`; request headers `Authorization`, `Content-Type`,
`Accept`, `X-Qstudio-Org`, `traceparent`, `tracestate`; no credentials (auth is a header, not a cookie). The web
app is same-origin behind Caddy, so CORS matters only for other browser clients. Test: an unknown origin or an
unlisted header is refused (`test_hardening.py`).

## 3. Tokens, cookies, CSRF

- **Bearer token in `localStorage`**: the risk and mitigation are in `docs/THREAT_MODEL.md` (open items). Cookie
  sessions are a feature (register).
- **`?token=`** authenticates **WebSockets only** since M4 (HTTP routes ignore it; test). It is redacted from
  JSON logs and the Railway access log (`telemetry.redact`, `deploy/railway/Caddyfile`).
- **Cookies**: the only one is Compute's sticky-routing cookie: `HttpOnly`, `SameSite=Lax`, `Secure` behind
  HTTPS or in production. It authenticates nothing.
- **CSRF**: no route accepts an ambient credential (cookie or HTTP basic), so cross-site requests carry no
  authority. State-changing WebSocket (`/v1/platform/compute/services/{id}/exec`) needs the token in its URL,
  which another site cannot know. Downloads use the header (`fetch` + blob), not a token URL.

## 4. Request size and time limits

| Limit | Default | Setting | Where |
|---|---|---|---|
| JSON API request body | 16 MB | `QSTUDIO_MAX_BODY_MB` | API (413) |
| Upload parts (`PUT /v1/uploads/{id}/parts/{n}`, chunks of `QSTUDIO_UPLOAD_CHUNK_MB`=8) and function bundles | 64 MB | `QSTUDIO_MAX_UPLOAD_BODY_MB` | API (413); bundles also `functions.bundle_max_bytes` |
| Gateways, `/s3`, `/internal/` | their own: instance inline rows 256 KB, S3 config bodies 64 KB, function payloads per config | — | — |
| Edge body cap `/api`, `/i`, `/s` | 100 MB | `QSTUDIO_EDGE_MAX_BODY` | Caddy |
| Edge body cap `/s3` | 5 GB | `QSTUDIO_EDGE_MAX_BODY_S3` | Caddy |
| Edge timeouts | header 15 s, body `QSTUDIO_EDGE_READ_BODY_TIMEOUT` (10 m), idle 5 m, no write timeout (logs stream) | — | Caddy |
| uvicorn keep-alive / concurrency | 5 s / unlimited (503 above the limit) | `QSTUDIO_HTTP_KEEPALIVE_S`, `QSTUDIO_HTTP_LIMIT_CONCURRENCY` | `qstudio_api.start`, `qstudio serve` |
| Railway edge | 15 min per request, 5 min idle (Railway's, not configurable) | — | `DEPLOY_TO_RAILWAY.md` |

Tests: `test_hardening.py` (Content-Length and streamed bodies, per route class).

## 5. Rate limits

Fixed one-window counters per client IP and per credential (sha-256 of the bearer token or key; the token is
never stored), 429 with `Retry-After`. Redis/Valkey in production (`QSTUDIO_REDIS_URL`: shared by every API
replica), in memory otherwise. If Redis fails, each API process counts on its own until Redis answers again (Phase 2.5 M5, risk AV-10; logged once a minute).

| Class | Routes | Default (`<requests>/<seconds>`) | Setting |
|---|---|---|---|
| auth | `POST /auth/*` | ip=30/60 | `QSTUDIO_RATE_LIMIT_AUTH` |
| failed credentials | any 401 on a request that carried a credential; then every credentialled request from that IP | ip=60/300 | `QSTUDIO_RATE_LIMIT_AUTH_FAILURES` |
| runs | `POST /runs`, `/runs/data-sweep`, `/runs/{id}/rerun|resume`, `/verify`, Compute job runs | ip=600/60, principal=300/60 | `QSTUDIO_RATE_LIMIT_RUNS` |
| deploy | instance deployments, promote, rollback; artifact deploy; `POST /v1/platform/apply`; service and function rollbacks | ip=120/60, principal=60/60 | `QSTUDIO_RATE_LIMIT_DEPLOY` |
| assistant | `POST /v1/assistant/chat` (Aiden) | ip=60/60, principal=20/60 | `QSTUDIO_RATE_LIMIT_ASSISTANT` |
| multiphysics | `POST /v1/multiphysics/validate`, `/estimate`; `GET /v1/runs/{id}/frames/export` (Phase 2.0 M9) | ip=600/60, principal=300/60 | `QSTUDIO_RATE_LIMIT_MULTIPHYSICS` |
| instance API keys | deployed instances | 120/min per key | `config/instances*.yaml` `rate_limit_per_minute` (Phase 1.5) |

`QSTUDIO_RATE_LIMITS=off` turns them off (the unit-test suite does; `test_hardening.py` tests them).
Plan concurrency (`config/plans.yaml` `concurrent_runs`) still bounds work in flight.

**Client IP.** The TCP peer, or, when the peer is in `QSTUDIO_TRUSTED_PROXIES` (default loopback and private
ranges, i.e. our Caddy), the right-most `X-Forwarded-For` hop that is not trusted. On Railway, Caddy itself sees
Railway's edge as its peer and does not trust its `X-Forwarded-For` by default, so all clients may share one
"IP" until the edge's forwarding is verified (DEPLOY_TO_RAILWAY.md, open checks). Until then keep the per-IP
limits generous; the per-credential limits are the effective control.

## 6. Secrets

Sealed at rest (vault), redacted from logs, never in responses: `test_security.py`
(`test_secrets_never_appear_in_logs_or_responses`) and `test_hardening.py`
(`test_declared_secret_settings_never_reach_responses_or_logs`: every `secret=True` setting, the Railway token
included). Rotation: `SECRETS_ROTATION.md`.

## 7. Tenant isolation on the production-like profile

The isolation tests (`test_security.py` tenant section, `test_m9_security.py`) run in-process on SQLite in the
backend job. Running them against the production-like profile (PostgreSQL, Redis, bucket, OIDC) needs a
signed-in multi-user client against that stack; the cloud smoke test (`tests/integration/test_cloud_smoke.py`)
signs in one user only. **Not done in M4: carried to M7** (the final verification), noted in KNOWN_ISSUES.

## 8. Cost safety

| Control | Where | Production value |
|---|---|---|
| Deployed instances running at once (all orgs) | `config/instances.production.yaml` `max_running_instances` | 5 |
| Replicas per instance | same, `max_replicas` | 3 |
| Instance size (CPU, memory, jobs, simulation memory/time budget) | same, `sizes` | small 0.5 CPU / 768 MB / 2 jobs … large 2 CPU / 3 GB / 8 jobs |
| Idle instances sleep | same, `sleep_after_minutes` | 10 |
| Runs in flight per org | `config/plans.yaml` `concurrent_runs` | free 2, pro 6, team 20 |
| Uploads and stored bytes per org | `config/plans.yaml` `max_upload_mb`, `storage_limit_gb` | per plan |
| Simulation size per run (Phase 2.0) | `config/plans.yaml` `sim_grid_cells`, `sim_max_steps`, `sim_frames_stored`, each narrowing `config/platform.production.yaml` `multiphysics.max_grid_cells`, `max_steps`, `frames.max` (min of the two) | cells: free 16,384, pro 65,536, team 262,144; steps: 200,000 / 1,000,000 / 5,000,000; frames: 200 / 1,000 / 1,000 |
| Platform resources per org (services, functions, databases, buckets, volumes, keys) | `config/platform.production.yaml` quotas | default 10 resources (Compute, Functions, Databases, Storage are off in production) |
| Simulator size and time | `QSTUDIO_MENOS_MEMORY_MB`, `QSTUDIO_MENOS_TIME_BUDGET_S`, `QSTUDIO_MAX_SIM_QUBITS`, `QSTUDIO_SWEEP_MAX_POINTS` | defaults in code |
| Worker processes | one run at a time per worker process (`worker.py`); replicas of `worker-sim` / `worker-qpu` set per service on Railway | operator: replica count in the Railway service settings |
| HTTP concurrency | `QSTUDIO_HTTP_LIMIT_CONCURRENCY`, `WEB_CONCURRENCY` | unlimited / 1 |
| Per-service memory | production-like compose `mem_limit` (api 1.5 GB, workers 1–2 GB, …); on Railway the service's resource limits | set in the Railway dashboard (CLOUD_CONFIG_CHECKLIST) |
| Spend cap | Railway workspace usage limits (hard limit, alerts) | **operator**: set before the first deploy |
| Charging | `config/batteries.yaml` `billing.charge` (override `QSTUDIO_BATTERIES_CHARGE`) | on since 2026-11-06: usage takes batteries at the beta prices, so budgets and an empty battery stop runs; no money is charged (no payment provider) |

Gaps (register): no global cap on runs across all orgs; no per-org cap on worker CPU-time per day; the Railway
spend limit is outside the code.
