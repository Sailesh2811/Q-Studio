# Phase 2.2 plan: Supabase login, a separate admin repository, verified components, more datasets

> **Design record (Phase 2.2).** What ships: [What is in this release](/guide/status); sign-in: [Sign in](/guide/sign-in).

Status: **approved 2026-11-03** (all recommendations accepted; see §10). Branch `phase2-2` (cut from `phase2-1-aiden` at `5550633`). Nothing is pushed.

**"Supervisor" means Supabase.** Throughout the brief, the dictated word "supervisor" is read as **Supabase**, the hosted Postgres + Auth platform. Every Part A and Part B step below assumes Supabase Auth.

Companion documents written in this step:

- [`docs/components/DISCREPANCIES.md`](../components/DISCREPANCIES.md): each Appendix C item checked against its primary source.
- [`docs/datasets/LICENSES.md`](../datasets/LICENSES.md): each Appendix D licence read at its source page, with a decision of host, link-out or omit.

Every external claim below cites a page fetched on **2026-11-03** (see §9, Sources).

---

## 0. Decisions already taken (this round)

| # | Decision | Effect on the brief |
|---|---|---|
| D1 | **Supabase fully hosted.** No local Supabase stack and no Docker images: the machine is short on disk. You create the projects and give me the URLs and keys. | The brief's "local stack" e2e tests (A2, A3 item 5) run against a **hosted development project** instead. I get email-verification and reset links from the Auth admin `generateLink` call: these are real links issued by the real Auth server, and nothing is mocked. The built-in mailer only delivers to project team members, 2 per hour, so e2e tests cannot use a real inbox (§9 [S12]). **This changes the brief's wording** and needs your confirmation (§8 Q1). |
| D2 | **Staff identity is a second, separate hosted Supabase project**: invite-only, MFA mandatory, short sessions. | B3, as the brief recommends. |
| D3 | **Admin stack: Python, FastAPI + server-rendered Jinja templates + htmx**, with a server-only `psycopg` client. | B5, justified in §4.1. |
| D4 | **Admin repo at `/home/hari/QauliumAI/Development/Studio/qualium-admin`**, a sibling of `qstudio`, with its own `git init`. | B1. |
| D5 | **Postgres for contract tests without local Docker:** the existing `QSTUDIO_CONTRACTS_PG_URL` pattern. GitHub CI keeps its Postgres service. Locally, the URL points at a throwaway database in the dev project, and each run creates and drops its own schema. | B2. |

---

## 1. What exists today (audit)

**Auth** (`backend/qstudio_api/qstudio_api/auth.py`)
- `QSTUDIO_AUTH` takes `off`, `dev` or `oidc`.
- `oidc` verifies RS256/ES256 tokens with pyjwt 2.15.1 `PyJWKClient`, checking `iss`, `aud`, `exp` and `sub`.
- The JWKS URL comes from `{issuer}/.well-known/openid-configuration`.
- `Accounts.user_for_subject` creates a user, a personal org and an admin membership on first sight.
- **Gaps:**
  - email and name are never re-synced;
  - there is no account status, deletion or purge;
  - `email_verified` is never checked;
  - `QSTUDIO_ADMINS` (`batteries.py:932`) trusts the email claim.

**Frontend** (Vite 7 + React 19 single-page app)
- The token sits in `localStorage` (`lib/auth.ts`) and is never refreshed.
- `sign-in.tsx` offers a dev email or a pasted token.

**Transports**
- HTTP uses the `Authorization` header only (`principal_dependency`).
- SSE uses fetch with headers.
- WebSockets (`/runs/{id}/log`, `/workflows/{id}/watch`, compute exec) read `?token=`.

**Separate machine credentials** (unchanged by this phase): instance `qsk_` keys, `QSAK`/`qsa_` access keys, workload tokens, instance tokens, Monitor ingest, share tokens, signed blob URLs.

**CLI**
- `qstudio login` (dev, or a pasted token) writes JSON with mode 0600.
- There is no keychain, PAT, logout or device flow.

**Production checks**
- `settings.py:672` requires `QSTUDIO_AUTH=oidc` with an issuer and audience in production.
- `doctor_cloud.py:152` has an `oidc` check.
- `production_gate.py` runs the db, strings and dist checks.
- `tests/unit/test_security.py` `PUBLIC` lists every unauthenticated route.

**Batteries**
- `plan_of()` lazily creates an `org_plans` row (`default_plan: free`).
- The ledger is `battery_ledger` (append-only `write()`). Perks come from `plans.yaml` merged with boosts (`merge_perks`, `perks()`).
- There is no separate entitlements table.

**Nodes**
- 60 manifests on Qiskit **2.5.2**, Aer 0.18.0 and PennyLane 0.45.1.
- `qiskit-algorithms`, `qiskit-machine-learning`, `qiskit-nature`, `openfermion` and `pyscf` are **not installed**.
- Manifest `metadata` is closed (no provenance field).
- The "Verified" badge exists for templates only (`tests/acceptance/test_templates.py` `CHECKS` → `template-verification.json`).

**Marketplace**
- Seeds are `templates/datasets/<id>/{card.json,data.csv}`: CSV only, sha256-checked, with license, BibTeX and source on the card. `fits_qubits` comes from the feature count.
- `listings.dataset_id` is `NOT NULL`, so a link-out listing cannot exist.
- There is no on-demand fetch.
- Already shipped: Iris, Wine, Breast Cancer, optical digits, banknote, ionosphere, sonar, penguins.

---

## 2. Part A: login for Studio

### 2.1 Mode and configuration

New mode **`QSTUDIO_AUTH=supabase`**. `oidc` stays for other providers.

| Variable | Where | Meaning |
|---|---|---|
| `QSTUDIO_SUPABASE_URL` | api, web build | `https://<ref>.supabase.co` |
| `QSTUDIO_SUPABASE_PUBLISHABLE_KEY` | api, web build | Publishable key (safe in browsers by design) |
| `QSTUDIO_SUPABASE_JWT_MODE` | api | `asymmetric` (default) or `legacy-hs256` |
| `QSTUDIO_AUTH_STATUS_TTL` | api | Seconds an account status is cached (default **5**) |
| `QSTUDIO_SOCIAL_PROVIDERS` | web build | e.g. `github,google`. Empty means **no social buttons are rendered** |
| `QSTUDIO_CAPTCHA_PROVIDER` / `QSTUDIO_CAPTCHA_SITE_KEY` | web build | `hcaptcha` or `turnstile`. Only the site key; the secret lives in the Supabase dashboard |

**Never in Studio:**
- `SUPABASE_SERVICE_ROLE_KEY`, or any `sb_secret_…` key.
- The e2e harness reads it from **its own** env var `QSTUDIO_E2E_SUPABASE_SERVICE_KEY`. The Studio runtime never imports the harness.
- A CI scanner (§2.9) fails the build if the name or the key's shape appears in Studio runtime code, config, the frontend bundle or Dockerfiles.

### 2.2 Token verification (backend)

- **JWKS URL:** `QSTUDIO_SUPABASE_URL + /auth/v1/.well-known/jwks.json`, called directly with no discovery step [S1][S2].
- **Checks:**
  - **algorithm allow-list** `ES256, RS256` (from the key, never from the token header alone);
  - signature, `kid`, `exp`, `iat`;
  - `iss == <url>/auth/v1`;
  - `aud == "authenticated"`;
  - `role == "authenticated"`;
  - `is_anonymous` is false;
  - `sub` and `session_id` are present [S2][S3].
- **Key cache:**
  - `PyJWKClient` with a **10-minute lifespan**, matching Supabase's own edge cache [S1].
  - An **unknown `kid` forces one refetch** (rate-limited to once per 30 s), then rejects.
  - This handles rotation, where a standby key becomes current [S1].
- **No hand-written crypto:** pyjwt + `cryptography` (both already locked) do the work.
- **`legacy-hs256` mode:**
  - Shared-secret projects are verified **through the Auth server**, `GET /auth/v1/user` with `apikey` + `Bearer`, as the docs advise [S1].
  - Results are cached per token hash until `exp` (max 60 s).
  - `qstudio doctor --cloud` flags this mode as a warning.
- **Errors:** every failure is `401` with a typed `code` (`token_missing`, `token_expired`, `token_invalid`, `token_audience`). The UI maps codes to messages, so no raw pyjwt text is shown.

### 2.3 Account mapping and verified email

- `sub` maps to `users.subject = "supabase:<sub>"`. On first sight Studio creates:
  - the user;
  - the personal org with an admin membership;
  - the default plan and its starting Batteries via the existing `plan_of()` and `plans.yaml` rules.

  No new plan logic is added.
- **Supabase JWTs have no `email_verified` claim** [S3]. Studio therefore:
  1. relies on the project setting "Confirm email" (doctor checks it, §2.8), so password sessions are only issued after confirmation;
  2. **on first mapping, and whenever email changes**, calls `GET /auth/v1/user` (publishable key + the user's own token) and stores `email_confirmed_at`.

  Until the email is confirmed, the account is not created; the UI shows "Verify your email".
- **Email and name re-sync:** they re-sync from the verified user record when the claim's email differs. This fixes today's never-re-synced gap.
- **`QSTUDIO_ADMINS`:** in `supabase` mode it matches only **confirmed** emails, so an unverified claim can never grant platform admin.

### 2.4 Account status and access mode

New table `accounts_status`, a Studio-owned migration:

| Column | Type |
|---|---|
| `user_id` | PK |
| `status` | `active \| pending \| suspended \| deletion_scheduled` |
| `reason` | text |
| `changed_at` | timestamp |
| `changed_by` | text |
| `purge_after` | null, or a time |

- **Every request** checks the status after the token is verified, through a per-process cache with TTL `QSTUDIO_AUTH_STATUS_TTL` (default 5 s, so a suspension bites within seconds).
- Refusal is `403` with code `account_pending`, `account_suspended` or `account_deleted`. The UI shows one screen per state (§2.6).
- **Access mode** comes from `admin_contract.settings` (Part B): `open` (default until B ships), `invite_only` or `approval_required`.
  - `approval_required`: a new account starts `pending`.
  - `invite_only`: a sign-up without a matching invite is created `pending` with reason `no_invite`. It never becomes silently active.
- **Suspension stops running jobs by policy:**
  - the scheduler's existing cancel path cancels the account's queued and running runs;
  - the user is billed only for work done (the existing partial-charge logic);
  - each cancelled run gets a log line `cancelled: account suspended`.
- **Deletion:**
  - `request_account_deletion` sets `deletion_scheduled`, with `purge_after = now + grace` (default 30 days, from config).
  - A new **purge worker** job, run on the scheduler tick, deletes the account's projects, workflows, runs, artifacts, datasets, blobs, keys and memberships.
  - It keeps the ledger rows unchanged (the ledger is append-only); their opaque `user_id` resolves to nobody once the user row is gone.
  - It then calls the Auth admin delete. That call **comes from the admin app**, because Studio has no service-role key (§3.3).
  - Tests prove that nothing of the account remains except the ledger and the audit trails.

### 2.5 Frontend session

- **`@supabase/supabase-js` v2** (new dependency, needs your approval: §8 Q4).
  - Settings: `flowType: 'pkce'`, `autoRefreshToken: true`, `persistSession: true`, `detectSessionInUrl: true` [S4][S5].
  - The PKCE code is single-use and valid for 5 minutes [S5].
- **`@supabase/ssr` is not used.** It serves server-rendered frameworks with cookie sessions; Studio is a static single-page app served by Caddy, with no server render.
- **"Tokens are not exposed to third-party scripts"** is met by:
  - **no third-party scripts at all**, enforced by the existing CSP `script-src 'self'`, which the build test already asserts;
  - session storage in the app's own origin.

  A cookie-holding backend-for-frontend is the stronger alternative but changes the public API, so it is not proposed (§8 Q5).
- **Sign-out everywhere:**
  - `signOut({ scope: 'global' })` revokes every refresh token [S6].
  - `onAuthStateChange` (`SIGNED_OUT`) plus a `BroadcastChannel` clears every tab's local state: React Query cache, stored org and drafts.
  - Supabase docs: an access token **stays valid until it expires** [S6][S7]. Studio's default JWT lifetime is 1 hour; we recommend **10 minutes** for this project (§8 Q6).
  - Studio additionally refuses a token whose `session_id` was signed out, via the status cache, because the Studio sign-out endpoint records the session id.
- **Transports:**
  - every `fetch` and SSE call sends `Authorization: Bearer <access_token>` from `supabase.auth.getSession()`, which refreshes the token first if needed;
  - a `401 token_expired` triggers one refresh, then a retry.
- **WebSockets:**
  - a browser cannot set headers, so today the token rides in `?token=`, where it lands in proxy logs.
  - Proposed: `POST /auth/ws-ticket` returns a **single-use, 30-second ticket** bound to the user, the org and the socket path, and the socket uses `?ticket=`.
  - This is a **public API addition** (§8 Q7). `?token=` stays accepted for one release, with a deprecation log.

### 2.6 Screens (A1)

The sign-in route replaces `sign-in.tsx` when the mode is `supabase`. It is minimal, in the welcome-screen style: logo, one form, nothing decorative. It supports both themes, uses the existing `Button`/`Input`/`Spinner` components, and is fully keyboard accessible with labelled fields, visible focus and `aria-live` errors.

| View | Behaviour |
|---|---|
| Sign in | Email + password. Shows social buttons only for providers listed in `QSTUDIO_SOCIAL_PROVIDERS`. Shows CAPTCHA only if configured. |
| Sign up | Email + password. The response is always "Check your email", so the page **never reveals whether the email exists**. |
| Verify email | Landing page for the PKCE redirect. "Resend verification" is rate-limited client-side to 1 per 60 s, matching the server limit [S8]. |
| Forgot password | Sends the reset email. Same never-reveal wording. |
| Reset password | Handles the `PASSWORD_RECOVERY` event [S4] and sets the new password. |
| Pending | "Your access is waiting for approval." Offers sign out only. |
| Suspended | "Your account is suspended; contact support." Offers sign out only. |
| Deletion scheduled | Shows the purge date and a support contact. Offers sign out only. |
| Account settings → Security | Optional TOTP MFA: enroll (QR code + secret), verify, list factors, remove. Uses `mfa.enroll`/`challenge`/`verify`/`getAuthenticatorAssuranceLevel` [S9]. When the user has a verified factor, sign-in asks for the code (`aal2`). |

**Error wording:**
- "Email or password is wrong."
- "Verify your email first."
- "Too many attempts, try again in a minute" (mapped from Supabase 429).

After sign-in the user lands on the existing welcome/projects screen.

### 2.7 CLI login (device flow built by Studio, plus PATs)

Supabase Auth's OAuth 2.1 server documents the authorization-code + PKCE grant. It **does not document a device grant** [S10]. Studio therefore implements a device flow itself, on top of the user's real Supabase session.

```
qstudio login                         Studio API                        Browser (signed in via Supabase)
  │ POST /cli/device ───────────────▶ device_code, user_code (8 chars),
  │                                   verification_uri, expires 10 min
  │ prints code + opens browser ────────────────────────────────────▶ /cli/approve?code=ABCD-EFGH
  │                                                                    user confirms "Allow CLI on <host>"
  │                                   ◀── POST /cli/device/approve (Bearer = Supabase token)
  │ poll POST /cli/device/token ────▶ (every 5 s) → PAT  qsp_…  (hashed at rest, scoped, 90-day expiry)
  │ stores PAT in OS keychain (keyring)
```

- **PATs** (`qsp_` prefix):
  - only the sha256 is stored;
  - they are listed and revocable in Account settings → Tokens;
  - each carries the user id, an optional org restriction, scopes `read`/`run`, an expiry and its last use;
  - a PAT is refused when the account is not `active`.
- **`qstudio login --token`** accepts a PAT created in the UI, for headless machines.
- **Storage:** `keyring` (already in the lock as a transitive dependency; it becomes a direct dependency, §8 Q4), service `qstudio`, key = API URL.
  - If no keychain backend exists (a headless Linux box), the CLI **refuses to store a token** and says to use `QSTUDIO_TOKEN` in the environment. **It never falls back to plain text.**
  - The old `~/.config/qstudio/credentials.json` is migrated into the keychain once, then deleted.
- **`qstudio logout`:** revokes the PAT server-side (`DELETE /cli/tokens/self`) and removes it from the keychain.
- **Public API additions** (§8 Q7): `/cli/device`, `/cli/device/approve`, `/cli/device/token`, `/cli/tokens`, `/auth/ws-ticket`, `/auth/signed-out`. Each is added to `test_security.py` `PUBLIC` only if it is unauthenticated by design (`/cli/device`, `/cli/device/token`).

### 2.8 Production gate and doctor

`settings.py` production rules:
- `QSTUDIO_AUTH` must be `supabase` or `oidc`;
- in `supabase` mode, the URL and publishable key must be set;
- **the JWKS must be reachable at startup with ≥1 key**, otherwise the app refuses to start with one clear message;
- no `dev` secret may be present;
- `QSTUDIO_E2E_SUPABASE_SERVICE_KEY` must **not** be set in a production environment.

`qstudio doctor --cloud` gains these Supabase checks:

| Check | How |
|---|---|
| URL reachable | `GET /auth/v1/health` |
| JWKS reachable, key algorithm | Fetch the JWKS; warn on HS256 |
| Signing-key mode | `QSTUDIO_SUPABASE_JWT_MODE` vs the JWKS contents |
| Email confirmation required | `GET /auth/v1/settings` (public) `mailer_autoconfirm == false` |
| Sign-up / providers | `GET /auth/v1/settings` `external.*` vs `QSTUDIO_SOCIAL_PROVIDERS` |
| Email provider | Manual: custom SMTP is configured (the built-in mailer is test-only, 2 per hour, team-only [S12]). Reported as **"not checkable without the Management API"** unless you provide a Management API token (§8 Q8) |
| Redirect URLs | Manual item, listing the exact URLs to allow (§2.10) |
| CAPTCHA | Site key set ⇔ provider set. Server-side enablement is a manual dashboard item [S11] |

### 2.9 Abuse protection and secret scanning

- **Supabase's limits apply** [S8]: sign-up/in 30 per 5 min per IP, token refresh 150 per 5 min, MFA 15 per min, 1 OTP per 60 s, and 30 emails per hour with custom SMTP [S12].
- **CAPTCHA** via `options.captchaToken` when configured [S11].
- **Studio's own endpoints:**
  - per-IP token-bucket limits on `/cli/device*` and `/auth/ws-ticket`, through the existing rate-limit middleware;
  - device codes are single-use and expire in 10 minutes.
- **Never reveal account existence:** identical responses for sign-up, reset and resend.
- **`scripts/check_no_service_key.py`**, run in CI and the production gate:
  - it fails on `service_role`, `SUPABASE_SERVICE_ROLE_KEY`, `sb_secret_`, or a JWT whose payload has `"role":"service_role"`;
  - it scans `backend/qstudio_api/qstudio_api/**`, `frontend/src/**`, `frontend/dist/**`, `deploy/**` and `*.env.example`;
  - it allows the e2e harness directory `tests/e2e_supabase/` and docs.

### 2.10 Branded email templates

`supabase/templates/{confirm_signup,invite,magic_link,change_email,reset_password,reauthentication}.html` and `supabase/README.md`.

::: v-pre
- Templates use the documented variables only: `{{ .ConfirmationURL }}`, `{{ .Token }}`, `{{ .TokenHash }}`, `{{ .SiteURL }}`, `{{ .RedirectTo }}`, `{{ .Email }}` [S13].
- **Link prefetching:** some mail scanners (e.g. Safe Links) consume links before the user clicks [S13]. Each template therefore also shows the 6-digit `{{ .Token }}`, which the verify page accepts via `verifyOtp`.
:::
- **Applying them to a hosted project:**
  - by hand in the dashboard (Email Templates); or
  - by `scripts/supabase_apply_templates.py`, via `PATCH /v1/projects/{ref}/config/auth` (`mailer_*` keys) [S13].

  The script needs a Management API token (§8 Q8). It runs only when you run it.
- `supabase/` holds **no** `config.toml`, because there is no local stack (D1). It holds templates and the SQL migrations only.

**Redirect URLs to allow** [S14]:
- the Site URL (production web origin, exact);
- `https://<web>/auth/callback`;
- `http://localhost:3000/**` and `http://127.0.0.1:3000/**`, in the **dev project only**.

### 2.11 Part A tests (no auth mocks)

**Unit tests (offline, real crypto)**
- The tests generate real ES256 and RS256 keys with `cryptography` and serve a JWKS from a local HTTP fixture.
- They check rejection of:
  - a missing token;
  - an expired token;
  - a tampered payload;
  - a tampered signature;
  - a wrong `aud`;
  - a wrong `iss`;
  - `alg: none`;
  - HS256 under asymmetric mode;
  - an unknown `kid` (one refetch, then accept after rotation, else reject);
  - `is_anonymous`.
- This is real verification against keys we generate; it is not a mock of Supabase.

**Route sweep**
- An extension of `test_security.py`: **every** protected HTTP route, every SSE route and every WebSocket route rejects missing, expired, tampered and wrong-audience tokens.

**Status**
- A suspended or pending account is blocked within TTL + 1 s.
- Running jobs are cancelled on suspension.
- The purge leaves only the ledger (unchanged) and the audit trails.

**e2e (hosted dev project; `pytest -m supabase_e2e`; skipped unless `QSTUDIO_E2E_SUPABASE_URL` is set)**
- The harness holds the service key in its own env and uses it only for the Auth admin API: `generateLink`, user create/delete, ban.
- The suite:
  1. sign up;
  2. verify via the `generateLink` signup link;
  3. sign in;
  4. create a project;
  5. run a workflow on MENOS;
  6. global sign-out, then refresh fails in a second "tab" session;
  7. password reset via the recovery link;
  8. a pending account is blocked;
  9. a suspended account is blocked;
  10. an expired token is refused;
  11. a wrong audience is refused;
  12. a tampered token is refused;
  13. rotation with an unknown `kid` (this needs you to rotate a standby key in the dashboard; it is marked a **manual e2e step** because rotation is dashboard-only for us without a Management token).
- **Each run deletes the users it created.**
- **CI:** the job runs only when the dev-project secrets are configured in GitHub. CI is currently blocked by billing (Phase 2.0), so locally `uv run pytest -m supabase_e2e` is the gate.

**Playwright UI test:** the sign-in → verify → welcome path, plus the state screens, against the dev project.

---

## 3. Part B: the data contract (in Studio) and the admin app (separate repo)

### 3.1 The `admin_contract` schema (Studio migration `0xx_admin_contract.sql`, Postgres only)

Locally on SQLite the contract does not exist, and the admin app requires Postgres. Studio's own tables gain:

- `accounts_status` (§2.4);
- `entitlement_grants`: grant id, org id, perk key, value JSON, expires, granted by, reason, created. These feed `perks()` alongside plans and boosts; expired grants are ignored. `merge_perks` already defines the merge rule.
- `platform_settings`: one row holding `access_mode`.
- `invites`: email hash, created by, expires, used.
- `admin_contract_audit`: append-only. It holds the request id, actor, function, arguments (redacted), and before and after values, so **Studio** keeps its own audit trail of contract writes.

**Read-only views** (metadata only; they run with their owner's rights, the migration role, so the contract role reads them without any right on the tables underneath. Built: see `docs/architecture/ADMIN_CONTRACT.md`):

| View | Columns |
|---|---|
| `accounts_v1` | user_id, email, display_name, status, status_reason, created_at, last_active_at, personal_org_id, plan, mfa_enabled (bool), project_count, instance_count, storage_bytes, api_key_count |
| `battery_balances_v1` | org_id, balance, monthly_allowance, next_recharge_at, spend_cap |
| `battery_usage_daily_v1` | org_id, day, service, backend, batteries_used, runs |
| `plan_assignments_v1` | org_id, plan, assigned_at, assigned_by |
| `entitlement_grants_v1` | grant_id, org_id, perk, value, expires_at, granted_by, reason, created_at |
| `usage_summary_v1` | org_id, period, runs, sim_seconds, qpu_seconds, datasets, artifacts_bytes |
| `aiden_usage_daily_v1` | org_id, day, requests, input_tokens, output_tokens, batteries |
| `plans_v1` | plan id, name, monthly batteries, perks JSON (as Studio loaded them from `plans.yaml`; read-only) |
| `access_settings_v1` | access_mode, updated_at, updated_by |

- **Never exposed:** workflow JSON, dataset rows or blobs, run results, artifact contents, secrets, API key values or hashes, PAT hashes, Aiden message text.
- **A test enumerates every column** of every view against an allow-list and fails on anything new (B6 item 5).

**Functions** (`SECURITY DEFINER`, `search_path` pinned to `pg_catalog, admin_contract, public`):
- all arguments are validated;
- each takes `p_actor text, p_reason text, p_request_id uuid` and **requires a non-empty reason**;
- each writes `admin_contract_audit`.

| Function | Effect |
|---|---|
| `contract_version() → text` | `'1.0.0'` |
| `grant_plan(org, plan, actor, reason, request_id)` | Same rule as `Batteries.set_plan`. Plan must exist in `plans_v1` |
| `set_account_status(user, status, actor, reason, request_id)` | Valid transitions only (e.g. deletion is not via this function) |
| `adjust_batteries(org, delta, actor, reason, request_id)` | **Idempotent on `request_id`**: a second call with the same id returns the first entry. Appends one `battery_ledger` row (`reason='admin:<reason>'`). Never edits a row |
| `set_entitlement_grant(org, perk, value, expires, actor, reason, request_id)` | Insert, or revoke with value `null`. Perk keys are limited to those in `plans.yaml` |
| `set_access_mode(mode, actor, reason, request_id)` | `open \| invite_only \| approval_required` |
| `request_account_deletion(user, grace_days, actor, reason, request_id)` | Sets `deletion_scheduled`, `purge_after`. Studio's purge worker does the rest |
| `create_invite(email, expires, actor, reason, request_id)` / `decide_pending(user, approve, actor, reason, request_id)` | For the invite and approval queue (B4). **Two functions beyond the brief's list**, needed for "manage invites and the approval queue" (§8 Q9) |

**Role and grants:**

```sql
CREATE ROLE qualium_admin_contract LOGIN NOINHERIT PASSWORD :'from_env';  -- password from the migration's env, never in the repo
REVOKE ALL ON SCHEMA public FROM qualium_admin_contract;
GRANT USAGE ON SCHEMA admin_contract TO qualium_admin_contract;
GRANT SELECT ON ALL TABLES IN SCHEMA admin_contract TO qualium_admin_contract;   -- views only live there
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA admin_contract TO qualium_admin_contract;
ALTER DEFAULT PRIVILEGES IN SCHEMA admin_contract REVOKE ALL ON FUNCTIONS FROM PUBLIC;
```

- Supabase's guidance is `NOINHERIT` and one role per service [S15].
- Studio's database is **Railway Postgres**, not Supabase. The role lives in Studio's database.
- **Tests:**
  - the role can read only the views and execute only the functions;
  - `SELECT` on `public.workflows` and others fails with a permission error.

**How Studio enforces the writes:**
- Plan, status, grants and access mode are read through the normal code paths: `plan_of()`, `perks()`, the §2.4 status cache, sign-up.
- The status cache TTL bounds how fast a change takes effect.

**Contract document:** `docs/architecture/ADMIN_CONTRACT.md` in Studio (the "one short contract document" the brief allows).

### 3.2 Admin repository layout (`../qualium-admin`, its own git)

```
qualium-admin/
  README.md  LICENSE-NOTICE.md (proprietary, as Studio)  CONTRACT.md  pyproject.toml  uv.lock
  Dockerfile  .github/workflows/ci.yml
  admin/            app.py (FastAPI), auth.py (staff Supabase), rbac.py, audit.py, approvals.py,
                    contract.py (psycopg, the only DB access to Studio), views/ (Jinja), static/ (htmx, CSS tokens)
  migrations/       admin-own tables (staff_roles, audit_log, approvals, settings) in the STAFF project's Postgres
  scripts/bootstrap_super_admin.py
  tests/            unit, contract (against fixtures/admin_contract_v1.sql in a throwaway schema), e2e, security
  fixtures/admin_contract_v1.sql   (vendored copy of Studio's migration; a test checks its sha matches CONTRACT.md)
  docs/DEPLOY.md  docs/OPERATIONS.md
```

**Separation checks (CI in each repo):**
- Studio fails if any file mentions `qualium-admin`, `admin/app.py`, `import admin` or the like, outside `docs/architecture/ADMIN_CONTRACT.md` and the migration.
- The admin repo fails if it contains `qstudio_api` imports or files copied from Studio. The check is by content hash of Studio source files, taken from a list in the Studio CI artifact.
- No submodules, symlinks or workspace config, in either repo.

### 3.3 Staff identity and security

**Identity**
- The second Supabase project has public sign-up **off**. Staff arrive by **invite only**: the admin calls `inviteUserByEmail` with the staff project's service key, held server-side.
- **MFA is mandatory:** every request needs `aal == "aal2"` in the verified staff JWT [S3][S9]; otherwise it redirects to enrollment or challenge.
- **Short sessions:**
  - a server-side session cookie (`HttpOnly`, `Secure`, `SameSite=Strict`, 30-min idle, 8-h absolute);
  - it maps to the Supabase session.

  Supabase's own session time-box is Pro-only [S7], so the admin enforces its own.
- **Re-authentication:** delete, battery adjustment and role change need a fresh TOTP challenge younger than 5 minutes.

**Web security**
- Optional `ADMIN_IP_ALLOWLIST` (CIDRs).
- CSP: `default-src 'self'; script-src 'self'; frame-ancestors 'none'`. htmx is vendored, with no CDN.
- CSRF: a double-submit token on every non-GET request, also checked on htmx requests.
- Rate limits per IP and per staff user.

**Bootstrap**
- `scripts/bootstrap_super_admin.py`, which **you run**, with `ADMIN_BOOTSTRAP_EMAIL`: it invites that email and assigns `super_admin`.
- It refuses if any super admin exists.
- No default password, no seed account.

**RBAC** (server-side check on every route; tests cover every deny path):

| | super_admin | billing | support | viewer |
|---|---|---|---|---|
| Read directories, dashboards | ✓ | ✓ | ✓ | ✓ |
| Plan change, grants, Batteries, spend caps | ✓ | ✓ | — | — |
| Suspend/unsuspend, force sign-out, send reset/invite, approve pending | ✓ | — | ✓ | — |
| Access mode, schedule deletion, staff and roles, thresholds | ✓ | — | — | — |
| Audit export | ✓ | — | — | — |

**Secrets** (admin server environment only, never in templates or JS):
- the customer project's service key, used for force sign-out (ban, plus `signOut` scope global), sending resets and invites, and the final Auth user delete after Studio's purge;
- the staff project's service key;
- the contract DB URL.

**Audit and approvals**
- **Audit log** in the staff project's Postgres, in an append-only table:
  - an `UPDATE`/`DELETE` revoke plus a trigger that raises;
  - each entry records who, when, what, before and after, reason, request id, IP and user agent;
  - **viewing an email in full** is audited too (emails are masked in lists by default);
  - export is CSV/JSONL.
- **Four-eyes approval:**
  - `APPROVAL_DELETE=on`, plus `APPROVAL_BATTERY_THRESHOLD` (default 1,000 batteries = $100);
  - an action above the threshold becomes a pending approval, and a **different** staff member with the needed role approves it;
  - only then does the contract function run, with the original `request_id`.
- **No impersonation; no customer content:** the views do not contain it, and no route exists for it.

### 3.4 Features (B4)

**Accounts directory**
- Search by email prefix (an index on `lower(email)`), filtering and sorting.
- **Keyset pagination**, so it stays fast at hundreds of thousands of rows. A test seeds 200k rows in the throwaway schema, **dev or CI only**, and asserts p95 < 200 ms.

**Account detail**
- Metadata, plan, grants, balance and next recharge.
- Usage history by day, backend and service.
- Counts, Aiden usage, recent admin actions.

**Actions**
- The B4 list, each with a reason, audited and four-eyes where configured.
- "Set spend caps" maps to the existing budget mechanism through `set_entitlement_grant(perk='spend_cap')`. **To confirm in B1** that this matches the existing budgets code; otherwise one more function is needed (§8 Q9).

**Access**
- Mode switch, invites, and the approval queue.

**Overview dashboard** (all from the views; honest empty states)
- Accounts by plan.
- New accounts over time.
- Batteries issued vs consumed.
- Per day, by service and backend.
- Top consumers.
- Accounts near zero.
- Recharge calendar.
- Aiden tokens.
- Suspended and pending counts.

**Plans view:** read-only from `plans_v1`.

**Settings:** staff, roles, thresholds, audit viewer and export.

**UI**
- Dense, accessible, both themes.
- Colour tokens copied from Studio, which the brief allows.
- No Studio components.

### 3.5 Part B tests

**Studio**
- The contract objects exist, with exact column allow-lists.
- Role permissions.
- Each function's effect is visible through Studio's own code: `plan_of`, `perks`, the status cache, ledger balance.
- Idempotency of `adjust_batteries`.
- The purge worker.

**Reconciliation**
- The battery balances and daily usage views equal `Batteries.balance()` and the ledger sums for 1,000 random ledger operations.

**Admin**
- Contract tests against the vendored fixture.
- A `contract_version` mismatch makes the app refuse to start.
- RBAC deny matrix.
- MFA (an `aal1` token is refused).
- CSRF, privilege escalation (a role-change request by a non-super-admin), SQL injection on search and filters (parameterised queries; payload corpus), and secret leakage (render every page and assert no key or DB URL appears in HTML or JS).
- Rate limits.
- Four-eyes flows.

**e2e (hosted staff project + dev customer project)**
- Staff sign-in with TOTP: the harness enrolls a factor and computes TOTP codes with `pyotp`, a new test-only dependency.
- Each action leaves its audit entry.
- Access-mode change is reflected in Studio sign-up.

### 3.6 Deploy and operations docs

- `qualium-admin/docs/DEPLOY.md` covers:
  - its own Railway service and domain;
  - the env vars;
  - the bootstrap;
  - backups (Postgres of the staff project);
  - rotation of both service keys and the contract password;
  - "stays unexposed until the security sign-off", the same lock as Studio's public URL.
- `docs/OPERATIONS.md` is the runbook: lost MFA, a staff member leaving, contract-version upgrade, incident response.

---

## 4. Stack justification (B5) and identity (B3)

### 4.1 Python FastAPI + Jinja + htmx

- **Server-rendered pages keep every secret on the server.** There is no client bundle that could leak a key, and CSP can be `script-src 'self'` with one vendored htmx file.
- The team already runs FastAPI, `psycopg`, pyjwt, uv and Ruff. Using the same languages and tools is not sharing code: the repos stay separate, and no package is shared.
- psycopg 3 server-side with parameterised queries only; no ORM over the contract.

### 4.2 Separate staff Supabase project

A compromise of customer auth, or a bug in customer sign-up, cannot mint a staff session. The staff project's JWKS, issuer and keys differ, and the admin accepts only its issuer.

**Free tier:** "Limit of 2 active projects", paused after 1 week of inactivity, 500 MB database per project [S17]; customer-dev + staff use both. Production customer and staff projects later either need a paid plan or replace these (§8 Q2).

---

## 5. Part C: components (summary; details in `docs/components/DISCREPANCIES.md`)

### 5.1 Library compatibility with Qiskit 2.5.2 (checked; DISCREPANCIES.md §Libraries)

Checked from PyPI metadata and release notes, plus an import and smoke test in a throwaway venv outside the repo (since deleted):

| Package | Declares | On 2.5.2 | Use |
|---|---|---|---|
| `qiskit-algorithms` 0.4.0 (2025-08-29) | `qiskit>=1.0`; notes say it "now support[s] Qiskit 2.x" | Works (VQE exact; IAE 0.251 vs 0.25). But the README says it "is no longer officially supported by IBM" and it uses deprecated classes, so it will likely break at Qiskit 3.0 | **Not a runtime dependency.** Nodes are built on Studio primitives; the package is an optional, dev-only cross-check |
| `qiskit-machine-learning` 0.9.1 (2026-08-19) | `qiskit>=2.0` | Works | Optional cross-check for rows 12, 13 and 26. Adding it at runtime needs your approval (Q4) |
| `qiskit-nature` 0.8.0 | Metadata says `qiskit>=1.4,<3.0`, but a release note says "maximum 2.0" (contradictory); it depends on qiskit-algorithms | Works | Not used. Chemistry ansätze use the PennyLane templates as the reference |

**Rule:**
- Every Tier 1 node is built directly on Studio's primitives (`ctx.evaluate`, `ctx.sample`, Fragments).
- Each is tested against analytic results, with Qiskit 2.5.2 functions or PennyLane 0.45.1 templates as references.
- Qiskit's pin does not change.
- In Qiskit 2.5, the class forms (NLocal family, feature-map classes, QFT, PhaseEstimation, GroverOperator, IntegerComparator, adders, multiplier, QuantumVolume and others) have been **deprecated since 2.1/2.2**, with removal in 3.0. New code uses only the function and Gate forms (`n_local`, `zz_feature_map`, `QFTGate`, `grover_operator`, `IntegerComparatorGate`, …).

### 5.2 Manifest schema v0.5: provenance

Add an optional `provenance` block (schema v0.5; v0.4 manifests stay valid):

```yaml
provenance:
  tier: 1 | 2
  status: verified | experimental
  experimental_reason: "…"          # required when experimental
  citations: [{ key: simon1997, text: "D. R. Simon, SIAM J. Comput. 26(5), 1997", doi: "10.1137/S0097539796298637" }]
  reference_impl: { package: pennylane, version: "0.45.1", symbol: "qml.AmplitudeAmplification" }
  checks: [component-checks id]
```

### 5.3 The "Verified" badge for components

- **`tests/acceptance/test_components.py`** holds `COMPONENT_CHECKS`: one entry per component, giving the analytic or reference check and its tolerance from the brief's verification column.
- CI writes `component-verification.json`, the same pattern as `template-verification.json`.
- The UI shows "Verified" only when:
  - the manifest says `verified`; **and**
  - the latest record has the check passing at the current manifest hash.

  Otherwise it shows "Experimental (reason)" or nothing.
- **No unverified claim reaches the UI.**

### 5.4 Tier 1 build order and node types

1. **Extend, not duplicate.** Already in the library: VQE, QAOA, Grover, QFT/IQFT, QPE, canonical QAE, BV/DJ, angle/basis/ZZ maps, ansätze, kernels/QSVM, VQC/QNN, state_prep. Rows 3, 5, 11, 12, 13 and 14 **extend** these existing nodes. They add the iterative, maximum-likelihood and faster AE variants, the iterative PE mode, custom mixers and builders, trainable/Pegasos kernels, EstimatorQNN/SamplerQNN, and amplitude/IQP/QAOA embeddings, plus Pauli/Z maps.
2. **New nodes, in order:**
   - Circuit Blocks: protocols (row 2), arithmetic (15), swap/Hilbert–Schmidt (16), benchmark circuits (17), chemistry ansätze (9).
   - Subroutines: Trotter–Suzuki and time evolution (7), generalised amplitude amplification (6).
   - Algorithms: Simon (1), quantum counting (4), random walks (8), VQD (10).
3. Each item gets:
   - a `docs/components/<id>.md` page, with original text, honest limits and citations;
   - an in-app doc;
   - one runnable template, verified in CI;
   - MENOS qubit limits, where larger sizes are refused with the planner's reason.
4. **Chemistry (rows 9, 10, 23):**
   - HamLib's data states no licence and is link-out only (LICENSES.md). PennyLane Molecules are **CC BY-SA 4.0**.
   - Tests therefore load the H₂/LiH Hamiltonians either from a hosted PennyLane subset, if you accept share-alike (Q11), or from a user-fetched copy.
   - The **reference energy is computed in the test by exact diagonalisation** of that Hamiltonian, so CI does not depend on redistributing anyone's FCI numbers.
   - No `pyscf` or `openfermion` dependency is added.

### 5.5 Tier 2

Rows 18–29 ship as **Experimental**, each with its reason, unless its tests pass. The HHL page states the caveats: state preparation, readout, and condition-number and evolution costs.

### 5.6 Licences and citation fixes

- **Code licences:**
  - Qiskit, qiskit-algorithms, qiskit-machine-learning and PennyLane are confirmed Apache-2.0.
  - MQT Bench is MIT.
  - The **LANL repository is BSD-3** (Triad National Security, with a no-endorsement clause).
  - We **clean-room** from papers and docs. `NOTICE` gains entries only for code actually reused.
- **Text licences:**
  - Dalzell et al. (the survey) is **CC BY-NC-ND 4.0**, so it is cited only and none of its text is adapted.
  - The Quantum Algorithm Zoo shows no licence, so it is cited only.
  - No text is copied from books or papers.
- **Citation fixes from DISCREPANCIES.md:**
  - Row 12 used the wrong arXiv id: 2209.08293 is a number-theory paper. It becomes Gentinetta, Thomsen, Sutter, Woerner, arXiv:2203.00031, Quantum 8, 1225 (2024), plus Shalev-Shwartz et al. for Pegasos.
  - Row 17: Aaronson arXiv:0910.4698 is cited by its real title, "BQP and the Polynomial Hierarchy".
  - Row 18: no library ships HHL, so it is built from primitives (Tier 2).

`docs/components/CATALOG.md` is generated from manifests (C3).

---

## 6. Part D: datasets (summary; details in `docs/datasets/LICENSES.md`)

- **Licence first.** Each dataset's decision is in LICENSES.md, with the source URL and retrieval date. Non-commercial, ambiguous or no-redistribution licences are **never hosted**. In summary:

| Decision | Datasets |
|---|---|
| **Host (small subsets)** | UCI Wine Quality, Heart Disease (CC BY 4.0; Breast Cancer and Iris already shipped); Fashion-MNIST subset (MIT); QM9 subset (CC0); QPLIB subset (CC BY 4.0) |
| **Host only if you accept share-alike (Q11)** | PennyLane's own datasets: Molecules, Spin Systems, the synthetic QML Benchmarks, QSVT phase angles (CC BY-SA 4.0). Hosted subsets would carry CC BY-SA 4.0 |
| **Link-out (import from source)** | HamLib (no data licence; cite the paper), MQT Bench circuits (no licence; the MIT tool can generate them), PennyLane re-hosts of third-party data, The Well (~15 TB; 16 sets CC BY 4.0, 4 unlicensed), PDEBench (CC BY 4.0, very large), QDataSet (~14 TB; no data licence), TSPLIB (no licence) |
| **Omit until resolved** | MNIST (conflicting licences); Gset (source page failed its TLS check, so unverified) |
| **Your decision (Q12)** | QASMBench: a Battelle BSD-like licence that is not the exact BSD-3 text |

- **Appendix D corrections:**
  - the CC BY 4.0 cited for HamLib and MQT Bench is the **papers'** licence, not the data's;
  - PennyLane datasets are CC BY-SA 4.0 (the appendix gave none);
  - QASMBench's journal year is 2023.

- **Schema changes (Studio marketplace):**
  - seeds may be `npz`, `parquet` or `json` beside `csv`; `card.json` gains `format`, `files[]` (each with sha256 and bytes), `schema` and `version`;
  - new tasks `circuit-benchmark` and `hamiltonian`;
  - an explicit `qubits` field, computed from real feature or qubit counts;
  - **link-out listings:** `listings.dataset_id` becomes nullable, plus `kind: hosted | link_out` and `source_url`, `fetch_subset` and `max_bytes`. This is a migration and a public API shape change (§8 Q7).
- **On-demand fetch:**
  - user-initiated ("Import from source") from a link-out card;
  - the worker downloads only the declared subset URL, enforces `max_bytes` (config `QSTUDIO_DATASET_FETCH_MAX_BYTES`, default 200 MB) and verifies the declared sha256;
  - it records the checksum and source in lineage and goes through the existing `Datasets.ingest`;
  - it never mirrors wholesale.
- **CI:** every hosted seed loads, passes its schema check, has a complete card, and has a `qubits` value equal to the computed one. Download counters start at 0.
- **Original Qaulium AI datasets (D.2):**
  - each comes from a recorded job (workflow + seed + versions) whose artifact lineage links to the dataset;
  - a **byte-for-byte reproduction test** reruns the generator and compares the sha256;
  - each carries its reference comparison (exact diagonalisation, brute-force MaxCut, the benchmark values from the Phase 2.0 verification);
  - licence **CC BY 4.0 as you proposed** (§8 Q3);
  - multiphysics sets reuse the Phase 2.0 solvers and verified benchmarks.

---

## 7. Milestones and tests

| M | Content | Exit test |
|---|---|---|
| A1 | `supabase` mode, JWKS verification, legacy HS256 path, production rule, doctor checks, service-key scanner. **Hosted dev project instead of a local stack** (D1) | Token unit suite and route sweep green; doctor passes against the dev project |
| A2 | Sign-in UI, PKCE session, refresh, sign-out everywhere, MFA, mapping + verified email + re-sync, templates in `supabase/` | Playwright sign-in path; mapping tests |
| A3 | Status table + cache, job stop, purge worker, WebSocket tickets, CLI device flow + PAT + keyring, hosted e2e | `pytest -m supabase_e2e` green against the dev project |
| B1 | `admin_contract` migration, tables, views, functions, role, Studio contract and reconciliation tests | Contract suite on Postgres |
| B2 | Admin repo skeleton, staff identity, MFA, RBAC, audit, CSRF/CSP, bootstrap | RBAC deny matrix; MFA e2e |
| B3 | Accounts directory and detail, actions, access modes, invites/approvals, four-eyes | Action e2e with audit entries; Studio reflects changes |
| B4 | Overview and plans dashboards | Reconciliation test; empty states |
| B5 | Security suite, DEPLOY.md, OPERATIONS.md, separation CI checks in both repos | All admin tests green; separation checks |
| C1 | Discrepancies finalised, schema v0.5, `COMPONENT_CHECKS` | — |
| C2 | Tier 1 components + docs + templates | All Tier 1 Verified in CI |
| C3 | Tier 2 experimental + CATALOG.md | Catalog generated; no unverified badge |
| D1 | Licence checks, data cards, schema changes | Card completeness test |
| D2 | Hosted subsets, link-outs, on-demand fetch | CI loads every hosted dataset |
| D3 | Original generated datasets | Byte-for-byte reproduction tests |
| E | `docs/phase2_2/GAP_UPDATE.md`; Supabase + admin steps in `docs/release/CLOUD_CONFIG_CHECKLIST.md` | Docs build; gate |

**Every milestone:**
- type hints;
- unit and acceptance tests;
- `ruff` and `mypy` exactly as CI runs them;
- the earlier acceptance suites and the production gate stay green;
- the public-URL lock stays in place.

---

## 8. What I need from you, and questions this brief does not cover

**To provide (via `.env` only; I never print or commit them):**

1. **Customer dev project:**
   - `QSTUDIO_SUPABASE_URL` and `QSTUDIO_SUPABASE_PUBLISHABLE_KEY`;
   - **asymmetric signing keys on** (ES256);
   - "Confirm email" on;
   - the redirect URLs from §2.10;
   - for the e2e harness only: `QSTUDIO_E2E_SUPABASE_SERVICE_KEY` (the secret or service-role key).
2. **Staff project:**
   - URL and publishable key;
   - secret key (admin server env only);
   - public sign-up off;
   - TOTP MFA on.
3. **Contract-test Postgres:** a connection string for a database where tests may create and drop schemas (`QSTUDIO_CONTRACTS_PG_URL`). This can be the dev project's database.
4. **For production later (not now):**
   - an SMTP provider (the built-in mailer cannot reach users [S12]);
   - CAPTCHA keys if wanted.

**Questions:**

- **Q1:** Hosted dev project in place of the brief's "local Supabase stack", with `generateLink` in place of a local inbox (D1). OK?
- **Q2:** The free tier allows 2 projects (customer-dev + staff). Are production projects later on a paid plan, or should these two become production?
- **Q3:** Licence for Qaulium AI-generated datasets: **CC BY 4.0** as proposed?
- **Q4:** New dependencies:
  - frontend `@supabase/supabase-js`;
  - backend direct `keyring` (already transitive);
  - test-only `pyotp`;
  - the admin repo's own (FastAPI, Jinja2, psycopg, pyjwt, htmx vendored).
- **Q5:** Keep the session in the SPA (supabase-js + strict CSP, recommended), or build a cookie backend-for-frontend? The latter is a bigger, public-API change.
- **Q6:** Set the customer project's JWT expiry to 10 minutes (recommended; tokens cannot be revoked before expiry [S6]) or keep 1 hour?
- **Q7:** Public API additions:
  - `/cli/device*`, `/cli/tokens`, `/auth/ws-ticket`, `/auth/signed-out`;
  - link-out listing fields;
  - WebSocket `?ticket=` (with `?token=` deprecated, not removed).
- **Q8:** Will you provide a Supabase **Management API token**? It would let doctor check SMTP and CAPTCHA and let the template script apply branded emails. Without it, those are manual checklist items.
- **Q9:** Contract functions beyond the brief's list: `create_invite` and `decide_pending` (needed for B4 invites and approvals), and possibly `set_spend_cap`.
- **Q10:** Purge grace period: 30 days by default?
- **Q11:** Host small subsets of PennyLane's own datasets under **CC BY-SA 4.0** (share-alike applies to those files only), or keep them link-out?
- **Q12:** QASMBench: treat its Battelle licence as BSD-style and host a subset, or link-out?

---

## 9. Sources (retrieved 2026-11-03)

- [S1] JWT signing keys: https://supabase.com/docs/guides/auth/signing-keys
- [S2] JWTs: https://supabase.com/docs/guides/auth/jwts
- [S3] JWT claims reference: https://supabase.com/docs/guides/auth/jwt-fields
- [S4] `onAuthStateChange`: https://supabase.com/docs/reference/javascript/auth-onauthstatechange
- [S5] PKCE flow: https://supabase.com/docs/guides/auth/sessions/pkce-flow ; client init: https://supabase.com/docs/reference/javascript/initializing
- [S6] `signOut` scopes: https://supabase.com/docs/reference/javascript/auth-signout
- [S7] Sessions: https://supabase.com/docs/guides/auth/sessions
- [S8] Rate limits: https://supabase.com/docs/guides/auth/rate-limits
- [S9] TOTP MFA: https://supabase.com/docs/guides/auth/auth-mfa/totp
- [S10] OAuth 2.1 server: https://supabase.com/docs/guides/auth/oauth-server
- [S11] CAPTCHA: https://supabase.com/docs/guides/auth/auth-captcha
- [S12] Custom SMTP: https://supabase.com/docs/guides/auth/auth-smtp
- [S13] Email templates: https://supabase.com/docs/guides/auth/auth-email-templates
- [S14] Redirect URLs: https://supabase.com/docs/guides/auth/redirect-urls
- [S15] Postgres roles: https://supabase.com/docs/guides/database/postgres/roles
- [S16] Auth admin `generateLink`: https://supabase.com/docs/reference/javascript/auth-admin-generatelink ; `updateUserById` (`ban_duration`, `email_confirm`): https://supabase.com/docs/reference/javascript/auth-admin-updateuserbyid ; `deleteUser`: https://supabase.com/docs/reference/javascript/auth-admin-deleteuser

- [S17] Pricing (free plan limits): https://supabase.com/pricing

The component and dataset sources are listed in their own documents.

---

## 10. Approval (2026-11-03)

You approved the plan with "do what is safe and do what is better". Where §8 offered a choice, these are the answers taken:

| Q | Answer |
|---|---|
| Q1 | Hosted dev project; real links from `generateLink` |
| Q2 | The two free projects serve dev and staff. Production projects are decided at the release step (E); nothing is created by me |
| Q3 | CC BY 4.0 for Qaulium AI-generated datasets |
| Q4 | Dependencies approved: `@supabase/supabase-js`, direct `keyring`, test-only `pyotp`, and the admin repo's own |
| Q5 | Session stays in the SPA with strict CSP; no backend-for-frontend |
| Q6 | JWT expiry of 10 minutes, set by you in the dashboard; doctor reports the value it sees in tokens |
| Q7 | API additions approved; `?token=` stays accepted for one release |
| Q8 | No Management token assumed: SMTP, CAPTCHA and template upload stay manual checklist items |
| Q9 | `create_invite`, `decide_pending` and (if needed) `set_spend_cap` added |
| Q10 | 30-day purge grace |
| Q11 | **Safer choice: PennyLane datasets stay link-out.** Chemistry tests build H₂/LiH Hamiltonians locally with PennyLane's own `qml.qchem` (Apache-2.0; no pyscf), with exact diagonalisation as the reference. No share-alike files enter the repo |
| Q12 | **Safer choice: QASMBench is link-out**, because its licence is not the exact BSD-3 text |

**Identity provider:** Supabase, as planned. If no Supabase keys arrive, Part A will be re-planned for another provider before any code depends on it. Neon is a Postgres host, not an identity provider; Firebase Auth would replace §2.2–2.7. A1's verification code is generic JWKS work, so most of it carries over.

### Build notes (A1–A3)

These are the places where the build differs from the text above, with the reason for each:

- **`@supabase/auth-js` 2.118.0, pinned exactly,** not the whole `supabase-js` SDK. It is the same library's auth client, without the database, storage, realtime and functions clients, so less code ships to the browser.
- **CSP:** the web app's `connect-src` allowed only `'self'`, which would block the browser from reaching Supabase. It now also allows exactly `{$QSTUDIO_SUPABASE_URL}`: one origin, never a wildcard. Caddy fills it from the web service's environment, so **the web service needs `QSTUDIO_SUPABASE_URL` too**.
- **Production gate, `dist`:** it now skips a bare hostname compared with `===`/`!==`. `auth-js`'s WebAuthn domain check contains `t==="localhost"`, which is not a URL. The library's own default URL (`http://localhost:9999`, never used because Studio always passes the project URL) is blanked at build time, and the build fails if that literal moves.
- **CAPTCHA:** not wired in. hCaptcha and Turnstile need a third-party script, and A2 requires that tokens are never exposed to third-party scripts. Supabase's own rate limits apply. Enabling CAPTCHA is a decision for you, at the cost of that script.
- **Sign-out everywhere:** Studio refuses any access token of the user issued before the sign-out (`users.tokens_valid_after`, 1-second resolution). This is in addition to Supabase revoking the refresh tokens.
- **MFA enforced server-side:** Studio re-reads the user's Supabase record every 10 minutes, and at once after a change in the Security dialog. With a verified factor, only `aal2` tokens are accepted.
- **Personal access tokens** have one scope (`full`) in this release. A token cannot approve a device code or mint another token.
- **Not yet:**
  - The hosted e2e suite: it needs your dev project's keys.
  - The account-deletion purge: it comes with B1, alongside `request_account_deletion`.
  - The `db-postgres` contract snapshot: it needs `QSTUDIO_CONTRACTS_PG_URL`. CI flags it as stale until it is regenerated.

### Build notes (B1–B5)

- **Contract:** 1.0.0 is in `docs/architecture/ADMIN_CONTRACT.md`. Two functions beyond §3.1:
  - `force_sign_out`: the admin app cannot revoke one user's Supabase sessions. A ban does not end them, and there is no admin sign-out by user id (checked in supabase/auth's source, 2026-11-04). Studio therefore refuses every session that signed in before the cutoff, using the token's `amr` time, which survives refreshes.
  - `confirm_auth_deleted`: after Studio's purge, the admin app deletes the Supabase Auth user, because Studio holds no secret key.
- **The ledger stays append-only:** the purge does not rewrite ledger rows. Their opaque user id resolves to nobody once the user row is gone. Studio's existing test `test_ledger_is_append_only_in_code` enforces this.
- **Fixtures for the admin repository:** `contracts/admin_contract_v1.sql` and `contracts/admin_contract_v1_tables.sql` (the shape of the Studio tables the contract reads). Both are generated, checked in CI, and vendored and pinned by sha256 in the admin repo.
- **Admin repository** `../qualium-admin` (own git; first commit `bd577a9`, not pushed):
  - FastAPI + Jinja + vendored htmx 2.0.11 (0BSD);
  - staff Supabase used server-side only;
  - 50 tests on a throwaway PostgreSQL;
  - staff sign-in tested against a local stand-in with real ES256 tokens and TOTP;
  - `-m staff_e2e` runs against the hosted staff project when its keys are set.
- **Local PostgreSQL without Docker:** a PostgreSQL 16.2 server from the `pgserver` pip wheel, in a scratch venv, bound to 127.0.0.1. CI keeps its own Postgres service.
- **Not done here:**
  - the Docker image build of the admin app (no Docker on this machine; CI builds it);
  - the hosted staff e2e (needs the staff project);
  - Studio's live check that an admin change reaches a signed-in user. It is covered in-process by Studio's tests, and on the hosted projects once both exist.

### Build notes (C, D, E)

- **Part C:** 47 components. Tier 1 rows 1–17 are all verified; Tier 2 rows 18–29 are verified except quantum PCA, which is experimental (`docs/components/CATALOG.md`).
  - Not built: ModExp, PennyLane U1/U2, BBQRAM/unary QROM, qubitization as a separate component, complex FABLE.
  - Chemistry: H₂ and LiH Hamiltonians come from `qml.qchem` without pyscf or openfermion.
  - Aiden: library components are found by name and summarised in one index line, so the Phase 2.1 prompt budget holds.
- **Part D:**
  - Data cards v2. Migration step 20 makes `listings.dataset_id` nullable; on PostgreSQL the primary key keeps its name, via an `@postgres ` statement that runs on that dialect only.
  - 5 new hosted subsets and 10 link-out cards.
  - 7 generated datasets, reproduced byte for byte in CI (the multiphysics one on a reduced configuration).
  - The import from the source is built and tested, but no link-out card declares a one-click file yet.
- **Part E:** cloud checklist steps 3a, 3b and 19a; register rows A18, A19 and X01; `GAP_UPDATE.md`.
- **Merges:** the three parts were built in parallel worktrees and merged here. The new `qpe.mode` and `quantum_kernel.enforce_psd` parameters carry no declared default, so existing workflows build byte-identical IR.
