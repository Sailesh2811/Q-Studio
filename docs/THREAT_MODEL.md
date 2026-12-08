# Threat model

**What this is for:** the evidence a human security reviewer reads before signing `docs/SECURITY_SIGNOFF.md`. Until that file names a reviewer and a date, public URLs stay locked, and so does Qaulium Admin (see `docs/release/SECURITY_SIGNOFF_PACKAGE.md`, which also holds the penetration test plan).

**How this file is organised.**

1. **System view (Phase 2.5, new).** One section per component of the whole system, as it ships in Phase 2.5: assets, trust boundaries, entry points, threats by STRIDE (Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege), the controls in place with file references, and the gaps, linked to `docs/release/RISK_REGISTER.md` IDs.
2. **Detailed threats T1 to T25 (Phase 1.6 to 1.12, kept).** Each row names the test that holds it. Unchanged except where marked *2.5*.
3. **Open items and how to sign off** (the last sections of part 2).

Rows or sentences marked **(2.5)** changed in Phase 2.5. Paths without a directory are under `backend/qstudio_api/qstudio_api/`; `ADM/` is the Qaulium Admin repository (a separate repository). Line numbers are at `2681daa` and drift.

Every row in part 2 names the test that holds it. `uv run pytest tests/unit/test_security.py tests/unit/test_sandbox.py tests/unit/test_instances.py` runs them, and CI runs them on every push. **(2.5)** CI has not run since 2026-10-30 (BT-05, GitHub billing); `scripts/release_check.sh` runs the same gates locally.

---

# Part 1. System view (Phase 2.5)

## 1.1 What is in the system, and what is not

| Component | In this release | Where it runs |
|---|---|---|
| Studio web (Caddy) | yes | `web` service, the only public entry point (after sign-off) |
| Studio API, including Aiden | yes | `api` service (2 replicas); Aiden is in process, there is no separate Aiden gateway service |
| Scheduler | yes | `scheduler` service (exactly 1) |
| Workers: simulator and hardware | yes | `worker-sim`, `worker-qpu` services |
| Data stores | yes | Railway Postgres, Redis (Valkey-compatible), one bucket |
| Monitor stores and collector | yes | `metrics`, `logs`, `otel-collector` services (private) |
| Hardware path (IBM Quantum) | yes, **off by owner decision until the capped live smoke test passes**; no switch in code yet (MON-8) | `worker-qpu` → IBM over the internet |
| Identity provider | hosted Supabase (customer project); Google sign-in through Supabase. **Owner decision (2.5):** generic OIDC is closed in production. **Not yet enforced in code:** `settings.py:702-712` still accepts `QSTUDIO_AUTH=oidc` and `deploy/railway/.railway/railway.ts:38` still sets it | Supabase (third party) |
| Qaulium Admin | yes, a **separate repository and service**, own staff Supabase project, own database. **Locked** (unexposed) until the sign-off | its own Railway service |
| Functions, the code-import sandbox, Compute, Databases, Storage gateway | **closed in production** (`config/platform.production.yaml`; `QSTUDIO_SANDBOX=off` required) | none |
| Instances (deployed workflows) | **closed in production** (`QSTUDIO_INSTANCES_DRIVER=none`) | none |
| In-Studio `/admin/orgs` | **closed in production (2.5)**: 404 `not_in_this_release` (`main.py:2065-2070`) and left out of the production bundle (`frontend/scripts/check_bundle.mjs`) | laptop only |
| Node Forge | **does not exist** in this release (no code; only a plan document) | — |
| MCP server | **does not exist** in this release (no package, no route, no dependency) | — |
| QEC | **does not exist** in this release | — |
| Payments | **do not exist.** Batteries are spent at beta prices but no money is charged; production refuses `billing.beta: false` (`settings.py:742-755`) | — |

## 1.2 Trust boundaries

| ID | Boundary | Crossed by |
|---|---|---|
| TB1 | Internet ↔ `web` (Railway edge terminates TLS, then Caddy) | every browser and CLI request |
| TB2 | `web` ↔ `api` (Railway private network) | proxied `/api`, `/i`, `/s`, `/s3` |
| TB3 | `api` ↔ tenant data (org scoping in code) | every authenticated request (A1) |
| TB4 | `api`/workers ↔ data stores (Postgres, Redis, bucket) | service credentials from the environment |
| TB5 | `api` ↔ Supabase (JWKS fetch, Auth server); browser ↔ Supabase directly | sign-in, token verification |
| TB6 | `api` (Aiden gateway) ↔ Groq model API | prompts and tool context |
| TB7 | model output ↔ Studio actions (Aiden tools, fenced blocks) | anything the model writes |
| TB8 | `worker-qpu` ↔ IBM Quantum | circuits, the org's IBM token |
| TB9 | Qaulium Admin ↔ Studio database (`qaulium_admin_contract` role, `admin_contract` schema only) | staff actions |
| TB10 | staff browser ↔ Qaulium Admin | staff sign-in, actions |
| TB11 | Qaulium Admin ↔ customer Supabase project (secret key) | password resets, Auth-user deletion |
| TB12 | developer / CI ↔ repository, images, Railway | commits, builds, deploys |

```mermaid
flowchart LR
  U[Browser / CLI] -->|TB1 HTTPS| W[web: Caddy]
  U -->|TB5 sign-in| SB[(Supabase customer project)]
  W -->|TB2 private| A[api + Aiden]
  A -->|TB5 JWKS| SB
  A -->|TB6| G[Groq]
  A -->|TB4| PG[(Postgres)]
  A -->|TB4| R[(Redis)]
  A -->|TB4| B[(Bucket)]
  S[scheduler] --> PG
  S --> R
  WS[worker-sim] --> R
  WS --> PG
  WS --> B
  WQ[worker-qpu] --> R
  WQ --> PG
  WQ -->|TB8| IBM[IBM Quantum]
  ST[Staff browser] -->|TB10| ADM[Qaulium Admin]
  ADM -->|TB9 contract role| PG
  ADM -->|TB11 secret key| SB
  ADM --> SSB[(Supabase staff project)]
```

## 1.3 Attackers (in addition to A1 to A10 in part 2)

| ID | Attacker | Can |
|---|---|---|
| A11 | Someone who controls text Aiden reads: a shared workflow, a dataset card, a marketplace listing, the screen context, a saved note | inject instructions into the model's input (TB7) |
| A12 | A customer who wants hardware time without paying, or on someone else's IBM account | submit hardware runs, cancel, crash-loop, race confirmations |
| A13 | A malicious or compromised staff member of Qaulium Admin, or a stolen staff session | call contract functions within the staff role |
| A14 | Someone who learns the customer Supabase secret key (held only by Qaulium Admin) | create, change or delete any customer identity |
| A15 | A compromised GitHub Action, dependency or base image, or a leaked deploy token | change what is built or deployed |

---

## 1.4 Studio web and API

**Assets.** Every org's projects, workflows, runs, results, datasets, sealed secrets (including org IBM tokens), the battery ledger, Aiden memory, the audit trail; `QSTUDIO_SECRET_KEY`, `QSTUDIO_WORKLOAD_SECRET`, service credentials.

**Entry points.** `web` routes: the static app, `/docs`, `/api/*`, `/i/*`, `/s/*`, `/s3*` (`deploy/railway/Caddyfile:59-94`). API: every route in the OpenAPI schema, WebSockets (`/runs/{id}/log`, `/workflows/{id}/watch`), `/auth/*`, `/healthz`, `/readyz`, `/health`, the marketplace report queue (`/v1/marketplace/admin/reports`).

| STRIDE | Threat | Control (evidence) | Gap (risk) |
|---|---|---|---|
| S | Forged, expired or foreign-project token | Supabase tokens verified locally with the project's JWKS: ES256/RS256 only, `aud=authenticated`, issuer pinned, `exp/iat/sub/iss/aud` required (`supabase_auth.py:37,162-177`); HS256 and `alg=none` refused (`test_alg_none_and_hs256_are_never_accepted`); empty or unreachable JWKS refuses start (`test_startup_refuses_unreachable_or_empty_keys`) | generic OIDC still accepted in production (owner decision says closed; new, proposed **SEC-18**) |
| S | Unverified email signs in, or sign-up without consent **(2.5)** | `email_unverified` 403 (`auth.py:231`); new accounts need `user_metadata.terms_accepted` matching the current `TERMS_URL`/`PRIVACY_URL` (`legal.py:38-47`, `auth.py:233-238`); production refuses open sign-up without both URLs (`test_production_refuses_open_sign_up_without_terms_and_privacy`, `test_a_new_account_needs_consent_to_the_current_documents`, `test_closed_sign_ups_refuse_new_accounts_only`) | consent is self-asserted user metadata (the browser writes it with `auth.updateUser`, `frontend/src/components/auth/auth-screen.tsx:1206`); Studio keeps no copy (LEG-1) |
| S | Account with MFA enrolled signs in with password only | aal2 required once a factor is enrolled (`auth.py:255`, `test_an_enrolled_authenticator_requires_aal2_tokens`) | customer MFA is optional (accepted by design; candidate for acceptance) |
| T | Changing another org's resources | org scoping on every row, 404 for foreign ids (T3, T16) | tested on SQLite only, not on PostgreSQL (DAT-4) |
| T | Changing plans or batteries through Studio's own admin routes **(2.5)** | `/admin/orgs*` answer 404 in production (`main.py:2065-2070`, `test_the_in_studio_admin_routes_are_closed_in_production`); not in the production bundle | — |
| T | Ledger rewritten | append-only by code scan (`test_ledger_is_append_only_in_code`) | no database trigger (MON-14) |
| R | A platform admin takes down a marketplace listing and denies it | the report row records `reviewer` and `resolved` (`marketplace/service.py:419-437`) | no audit row, and admins are an email list (`QSTUDIO_ADMINS`, `batteries.py:951-956`); the queue stays in Studio until Qaulium Admin has moderation (owner decision; proposed **SEC-19**) |
| I | Cross-tenant reads | T3, T16, T17 tests | DAT-4 (SQLite only) |
| I | Secrets in logs or responses | T10, T19; JSON log redaction (`telemetry.py:69-95`) | bare JWTs and `qsp_` tokens not redacted (SEC-15) |
| I | Session theft through XSS | enforced CSP, no inline script (`deploy/csp.json`, `frontend/e2e-prod/csp.spec.ts`) | tokens in `localStorage` (SEC-9) |
| I | Visitor IPs to Google Fonts | — | LEG-2 |
| I | Email shown publicly as a listing's publisher | — | `marketplace/service.py:504` defaults `publisher` to the user's email (new, proposed **LEG-7**) |
| D | Request floods, sign-in lockout | per-IP and per-credential limits (`hardening.py`, HARDENING §5); **(2.5)** Caddy now forwards the visitor address (`deploy/railway/Caddyfile:15`, AV-1) | not verified on Railway (AV-1); fail open when Redis fails (AV-10) |
| D | Code import pins a thread **(2.5)** | loop-iteration cap (`importers.py`, `test_a_loop_that_emits_nothing_cannot_pin_the_server`) | AV-5 now mitigated; wall-clock limit not added |
| D | SSRF from Monitor targets into the private network | private ranges blocked, no redirects | DNS rebinding, fail-open on DNS errors, CGNAT (SEC-8) |
| E | Auth off in production | production refuses `off` and `dev` (`settings.py:702-704`, `test_api_refuses_to_start_with_development_settings`) | `off` on a non-loopback bind outside production (SEC-12) |
| E | A public URL before review | the lock (T23; `security_gate.py`) | the gate parses only `Reviewer:` and `Date:`; a file whose decision is "rejected" still unlocks (new, proposed **SEC-20**); the signed file does not reach the Railway image (register X07) |

## 1.5 Workers (simulator and hardware) and the queue

**Assets.** Run inputs and results, the org's IBM token while a hardware job runs, compute time.
**Boundaries.** TB4 (Redis queue, Postgres, bucket), TB8 for `worker-qpu`.
**Entry points.** Redis lists `qstudio:queue:<kind>[:priority]` (`jobs.py:169-185`); there is no HTTP API except `/healthz`.

| STRIDE | Threat | Control (evidence) | Gap (risk) |
|---|---|---|---|
| S | A forged job pushed into Redis | Redis is private with a password (`settings.py:662-665`); workers read the run record from Postgres | anyone with Redis access can enqueue (accepted: Redis is inside TB4) |
| T | A run's graph changed between admission and execution | the worker loads the stored run | — |
| R | A run that ran on IBM with no trace | job id stored only on success (`qstudio_exec/ibm.py:236-241`) | TR-6, MON-5 |
| I | One org's run sees another org's data | runs execute one at a time per process; results stored under the org's prefix | no process isolation between consecutive runs (low; accepted candidate) |
| D | Worker crash loses the job; runs stuck `running` lock the org | SIGTERM finishes the run in hand (`worker.py:104-110`) | no ack, no lease, no reaper (AV-3, BT-04); oversized simulations (AV-7) |
| E | Simulation code escapes to the host | simulators run in process on trusted engines; user code import is static (no execution) | — |

## 1.6 Scheduler

**Assets.** Battery recharge, retention and Trash sweeps, account policy (stops runs of suspended accounts, purges accounts), reconciler. **Entry points.** `/healthz`, `/readyz` only (`scheduler.py:21-34`; no OpenAPI).

| STRIDE | Threat | Control (evidence) | Gap (risk) |
|---|---|---|---|
| T | Two schedulers double the recharge | `numReplicas: 1` (`railway.ts:84-85`) | no lock or leader election (AV-4) |
| R | A purge with no record | `purged_accounts` tombstone, `admin_contract_audit` row from the request | the purge itself writes only a log line (`account_enforcer.py:186,196`) |
| D | Scheduler down: suspended accounts keep running | sign-in refusal is in the API (`auth.py:188-189`), cached ≤ `QSTUDIO_AUTH_STATUS_TTL` (5 s) | no loop heartbeat (AV-11) |

## 1.7 Aiden (assistant)

**Assets.** Chat messages, notes, episodes (`assistant_*`, `aiden_*` tables), the Groq key, the org's tool permissions, model spend.
**Boundaries.** TB6 (Groq), TB7 (model output to actions).
**Entry points.** `POST /v1/assistant/chat`, Aiden settings and memory routes (`aiden/api.py`), proposal routes (`aiden/proposals_api.py`); tools (17, `assistant/tools.py:628-665`, `assistant/physics.py:467-471`); fenced blocks in model text (`assistant/actions.py`).

| STRIDE | Threat | Control (evidence) | Gap (risk) |
|---|---|---|---|
| S | Aiden acts as another user | memory, proposals and usage keyed by org and user (`test_the_api_shows_exports_and_clears_only_your_own_memory`, `test_another_persons_proposal_is_not_found_before_any_body_is_read`) | — |
| T | Prompt injection (A11) changes a workflow or starts a run | `InjectionDefense` on tool output (`aiden/middleware.py:351-389`); argument checks and loop breaker; cost class per tool (`test_a_tool_without_its_cost_class_cannot_be_registered`); run tools only on "run now" (`test_run_tools_come_only_with_an_instruction_to_run_now`); Aiden's run tool reaches simulators only | screen context and notes not scrubbed (SEC-5). Closed in M4: the `qstudio-run` block goes through the gateway and only offers (SEC-3); spend tools are `@requires_approval` and runs start only from the person's recorded Run it press (SEC-4, SEC-6; `test_aiden_approvals.py`) |
| R | A tool action with no record | action tools audit-logged (`test_action_tools_are_audited_and_reads_are_not`) | none known: the fenced run is a `run_workflow` call, audited (M4); approvals are rows in `aiden_approvals` |
| I | Secrets or tenant data sent to Groq | secrets masked in every message (`test_secrets_never_leave_in_any_message`); third-party tracing refused in production (`test_third_party_tracing_is_refused_in_production_unless_the_owner_accepts_it`) | personal data (names, emails, chat text) is not redacted and goes to Groq (LEG-2); chats and notes have no retention (DAT-11) |
| D | Model spend or provider quota exhausted | per-principal rate limit; per-reply cap of 5 requests; daily token ledger; kill switch `QSTUDIO_AIDEN=off` (`test_the_kill_switch_stops_a_request_before_the_provider_is_built`) | ledger per process (MON-11) |
| E | Aiden reaches hardware | hardware needs the person's confirmation of an inexact estimate (`test_a_per_second_qpu_price_is_estimated_and_always_confirmed`) | the confirmation is a recomputable number (MON-10) |

## 1.8 Node Forge and an MCP server

**Neither exists in this release.** No code, no route, no service, no dependency (`FEATURE_DISPOSITION.md` §B6; `pyproject.toml` and `uv.lock` have no MCP package; `assistant/physics.py:1` says "not an MCP server"). There is nothing to attack. If either is built later, it needs its own section here before it ships: Node Forge runs user-authored code (the sandbox threats T11 to T13 and T21 to T22 apply), and an MCP server is a new authenticated entry point for agents (TB7 applies to every client).

## 1.9 Functions and the sandbox (closed in production)

Closed: `features.functions: false`, `QSTUDIO_SANDBOX=off` (required in production, `settings.py:818-820`), drivers `none` (`platform/drivers/select.py`). Routes answer 404 `not_enabled` and the sandbox 503 (`test_off_services_answer_the_documented_off_response`, `test_off_services_get_no_driver_and_start_nothing`, `test_off_switch`). The threats and tests for the laptop profile are T11 to T13 and T19 to T22 below. Residual risk for self-hosting: the API container holds the Docker socket (SEC-14).

## 1.10 Hardware path (IBM Quantum)

**Owner decisions (2.5).** Each org brings its own IBM key (an org secret). No platform hardware credential in production. Hardware is off in production until the owner's capped live smoke test passes.

**Assets.** Org IBM tokens (sealed with AES-GCM under `QSTUDIO_SECRET_KEY`, AAD `org:name`, `vault.py:71-100`), the org's IBM account balance, batteries.
**Boundaries.** TB8. **Entry points.** `POST /runs` with a hardware backend; the `worker-qpu` queue.

| STRIDE | Threat | Control (evidence) | Gap (risk) |
|---|---|---|---|
| S | An org runs on the platform's IBM token | per-run org credentials win (`qstudio_exec/ibm.py:100-107`) | the worker still falls back to `QISKIT_IBM_TOKEN`/`IBM_QUANTUM_API` from its environment and production does not refuse them (MON-1, LEG-3). Operational control until M3: never set them on `worker-qpu` |
| T | A run larger than confirmed | exact-estimate confirmation (`test_qpu_run_needs_a_price_then_exact_confirmation`); QPU perk off on the free plan (`test_qpu_access_is_a_perk`) | no shot, iteration or QPU-second caps; hybrid loops estimated at 0 (MON-2, BT-01); confirmation is a number (MON-10) |
| R | IBM usage with no matching run | — | job id stored after the result only; no reconciliation (MON-5, MON-7, TR-6) |
| I | The org's IBM token leaks | write-only secrets, redacted logs (T10) | — |
| D | One long IBM queue blocks every hardware run | — | `job.result()` with no timeout (AV-2); cancel does not cancel at IBM (MON-6) |
| E | Hardware reachable in production before the smoke test | plan perk only | **no off switch** (MON-8). Until M3: run zero `worker-qpu` replicas (`docs/release/SERVICES.md`) |

## 1.11 Qaulium Admin

A separate FastAPI and Jinja application in its own repository, with its own database, its own staff Supabase project, and the Studio database reached only through the `qaulium_admin_contract` role (admin contract 2.0.0).

**Assets.** The customer Supabase secret key (the only place it exists), the contract role's password, staff sessions, the staff audit log, every customer's account record (masked emails), plans, batteries, suspension and deletion.
**Boundaries.** TB9, TB10, TB11. **Entry points.** About 20 routes: `/login`, `/mfa`, `/reauth`, `/auth/confirm`, `/set-password`, accounts, actions, approvals, access, plans, staff, audit and export, `/healthz`.

| STRIDE | Threat | Control (evidence, `ADM/`) | Gap (risk) |
|---|---|---|---|
| S | A customer token or another project's token signs in | staff project must differ from the customer project (`admin/config.py:84-86`); tokens verified against the staff JWKS, asymmetric only (`admin/identity.py:144-191`); a staff row is required (`test_a_person_without_a_staff_row_cannot_get_in`, `test_a_token_from_another_project_never_passes`) | — |
| S | Password alone | TOTP mandatory, aal2 required for any session (`admin/app.py:179-204`, `admin/sessions.py:296-315`; `test_mfa_is_mandatory_password_alone_opens_nothing`) | — |
| T | CSRF or cross-origin form posts | HMAC CSRF token plus Origin or Referer check (`admin/app.py:93-99`, `admin/security.py:202-210`); `__Host-` cookie, HttpOnly, Secure, SameSite=Strict (`test_post_without_csrf_or_from_another_origin_is_refused`, `test_session_cookie_is_strict_and_http_only`) | — |
| T | One staff member deletes an account or grants many batteries alone (A13) | four-eyes: deletion and battery adjustments ≥ 1000 need a second approver with the same permission and a fresh code; self-approval refused; atomic claim (`admin/actions.py:105-177`; `test_deletion_needs_reauth_and_a_second_super_admin`, `test_small_battery_adjustments_run_large_ones_need_a_second_admin`) | approval requests never expire; plan grants, suspensions and entitlement grants are single-approver |
| T | The admin app writes outside the contract | the role reaches only `admin_contract` (`test_the_role_reaches_only_the_contract`); allow-listed functions (`admin/contract.py:196-208`); version check at start (`test_the_app_refuses_to_start_on_another_contract_version`) | contract drift checked by version string only (OPS-1) |
| R | A staff action with no record | append-only `audit_log` with triggers (`test_the_audit_log_is_append_only`); Studio keeps `admin_contract_audit` too; email reveals audited (`test_emails_are_masked_and_revealing_one_is_audited`) | — |
| I | Customer content exposed to staff | no impersonation and no customer-content routes (`test_no_impersonation_and_no_customer_content_routes`); masked emails; strict CSP, no inline script (`test_templates_have_no_inline_script_or_style`) | — |
| D | Sign-in brute force | 10/min on sign-in routes (`test_sign_in_is_rate_limited`) | limits in memory per process (SEC-7) |
| E | Reached from the internet before review | `ADMIN_IP_ALLOWLIST` (`test_ip_allowlist`); docs say keep it on the private network | **no lock in code**: the app does not check a sign-off file (SEC-7); behind Railway's proxy the allow-list sees the proxy unless `FORWARDED_ALLOW_IPS` is set (`ADM/Dockerfile:22`, untested); admin CI pins Actions by tag, not SHA (SEC-10 for the admin repo) |

## 1.12 Identity provider (Supabase)

**Assets.** Customer identities, password hashes (Studio never sees passwords), MFA factors, Google identities, `user_metadata` (`full_name`, `terms_accepted`).
**Boundaries.** TB5, TB11. **Entry points.** Supabase Auth endpoints called by the browser (PKCE flow, `frontend/src/lib/supabase.ts:87-94`); Google OAuth through Supabase.

| STRIDE | Threat | Control | Gap (risk) |
|---|---|---|---|
| S | Token from another Supabase project | issuer and JWKS pinned to `QSTUDIO_SUPABASE_URL` | — |
| S | Supabase service-role key on a Studio service | production refuses it (`settings.py:733-735`) | — |
| T | A user edits their own metadata | Studio reads only `full_name` and `terms_accepted` from metadata; roles and admin rights never come from metadata (`QSTUDIO_ADMINS` is server-side) | consent can be rewritten by the user (LEG-1) |
| R | Revoked access persists | tokens expire in 600 s (checklist §3a); "sign out everywhere" honoured (`auth.py:214`); suspension cached ≤ 5 s | — |
| D | Supabase outage | tokens already verified keep working; JWKS cached 600 s | AV-8 |
| E | Customer secret key leaks (A14) | held only by Qaulium Admin | rotation procedure and alert on Auth admin calls not written (OPS-4) |

## 1.13 CI/CD and supply chain

**Assets.** Source, build pipeline, images, Railway deploy tokens. **Entry points.** pushes and pull requests, GitHub Actions, base images, Python and npm packages, Railway builds from the repository.

| STRIDE | Threat | Control (evidence) | Gap (risk) |
|---|---|---|---|
| T | A compromised Action **(2.5)** | every Action pinned by commit SHA; top-level `permissions: contents: read` in `ci.yml` (`5e8e2bf`) | `docs-release.yml` has no `permissions:` key (SEC-10); admin repo pins by tag |
| T | A vulnerable dependency or image | `pip-audit`, `npm audit`, `trivy` gate (T15, T25); images pinned by digest; `uv sync --locked` | acceptances expire 2026-11-23 (SEC-11, BT-06) |
| I | A secret committed **(2.5)** | gitleaks 8.28.0 with checksum, full history, in CI (`secrets` job) and pre-commit (`scripts/check_secrets.py`, `.gitleaksignore`) | the exposed Groq key is not yet revoked (SEC-1, `docs/release/INCIDENT_EXPOSED_KEY.md`) |
| T | Caddyfile drift breaks the edge **(2.5)** | CI `edge-config` runs `caddy validate` on both Caddyfiles | — |
| R | Unreviewed change reaches production | — | no branch protection is recorded here; CI has not run since 2026-10-30 (BT-05) |
| E | Deploy token misuse | Railway tokens in Railway variables only | rotation is manual (OPS-4) |

## 1.14 Gaps found while writing this (not yet in the register)

Proposed IDs for the register owner; nothing has been added to `RISK_REGISTER.md`.

| Proposed ID | Gap | Needs |
|---|---|---|
| SEC-18 | Production still accepts generic OIDC, and `railway.ts` sets `QSTUDIO_AUTH=oidc`, against the owner's decision | code: refuse `oidc` in production; change `railway.ts` to `supabase` |
| SEC-19 | Marketplace moderation by `QSTUDIO_ADMINS` emails with no audit row | code: audit each takedown and restore |
| SEC-20 | The sign-off gate ignores the decision line: a signed file that rejects the release still unlocks public URLs | code: require `Decision: approved` in `security_gate.py` |
| SEC-21 | Qaulium Admin has no sign-off lock in code | code (admin repo): refuse to serve beyond `/healthz` until signed, or document private-network-only as the control and test it |
| LEG-7 | A listing's publisher defaults to the user's email (`marketplace/service.py:504`), shown publicly | code: default to the org or display name |
| DAT-13 | Account purge leaves `assistant_messages` of the user's chats in shared orgs (`account_enforcer.py:87-96`: messages are deleted only through org-owned chats, while chats in shared orgs are deleted as personal rows) | code: delete messages by the user's chat ids |

---

# Part 2. Detailed threats and tests (Phase 1.6 to 1.12, kept)

Scans:
- `uv run python scripts/security_scan.py` checks the Python and npm dependencies and the platform images;
- CI runs the same scan in the *Security scans* job.

### What is protected
| asset | where it lives | why it matters |
|---|---|---|
| An org's graphs, workflows, runs and results | Postgres (`runs`, `workflows`, …); large results in S3 | other orgs' work and data |
| Secrets (`/secrets`, e.g. an IBM token) and environment variables | Postgres, sealed with AES-GCM under `QSTUDIO_SECRET_KEY`, bound to org and name | access to paid hardware and third-party services |
| Instance API keys | Postgres, SHA-256 hashes only; the key is shown once | calling a deployed workflow drains its owner's batteries |
| `QSTUDIO_SECRET_KEY` | the API's and workers' environment | unseals every secret; derives instance tokens and webhook secrets |
| The battery ledger | Postgres, append-only | billing integrity: drains, gifts, grants |
| Compute | workers, instances, the sandbox | abuse (mining, denial of service) is paid for by someone |

### Who could attack, and from where
| attacker | can | trust boundary they cross |
|---|---|---|
| **A1:** a signed-in user of another org | call every API route with their own valid token | API ↔ data of other orgs |
| **A2:** anyone on the network | call routes without a token, or with forged or expired tokens | network ↔ API |
| **A3:** a holder of one instance's API key (or a leaked one) | call that instance through the gateway | internet ↔ gateway ↔ instance |
| **A4:** uploaded Qiskit code (import from code) | run arbitrary Python inside the sandbox | API ↔ sandbox container |
| **A5:** a share-link holder | read and fork one snapshot | share token ↔ that snapshot |
| **A6:** a compromised or malicious dependency | run inside our build or our images | supply chain ↔ platform |
| **A7:** an instance replica (holds its own instance token) | call the control plane's `/internal/instances/<its id>/…` | instance ↔ control plane |

### Threats, what stops them, and the test that holds it
| # | threat | mitigation | evidence |
|---|---|---|---|
| T1 | A2 calls a protected route without a valid token | every route needs a principal unless it is in the reviewed public list (catalogue reads, health, sign-in, share read, token-checked internal routes). Missing, garbage, forged (wrong key) and expired tokens all answer 401 | `test_every_route_needs_a_principal_or_is_public_on_purpose` (fails if a new route is neither), `test_no_route_answers_without_a_valid_token` (every protected route × 4 token kinds) |
| T2 | A2 opens a live socket (run log, workflow watch) | the socket closes with 1008 after one error message; no data is sent | `test_websockets_send_nothing_without_a_valid_token` |
| T3 | A1 reads, changes, deletes, runs, reruns, diffs, exports, cancels, pauses or deploys another org's resources | every row carries `org_id` and every read checks it; a foreign id answers 404 like an unknown one (403 where the route names an org the caller is not in), and no response carries the other org's data | `test_one_org_cannot_reach_anothers_resources`: every protected route with a resource in its path, called by another org with real ids; listings checked for foreign ids |
| T4 | A1 overwrites another org's secret or variable by name | names live inside an org: the same name in another org is another secret | same test: the first org's sealed value is unchanged |
| T5 | A5 revokes or alters a shared snapshot | a share token is a read-and-fork capability; only its owner deletes it | `test_a_share_link_is_a_capability_and_only_its_owner_revokes_it` |
| T6 | A3 uses one instance's key on another instance, or on the platform API | keys are per instance (hash lookup scoped by instance); they are not platform credentials | `test_an_instance_key_opens_only_its_instance` |
| T7 | A3 floods an instance | per-key rate limit at the gateway (`rate_limit_per_minute`); revoked keys answer 401 at once | `test_rate_limit_and_revoked_keys` (`test_instances.py`) |
| T8 | A3 reaches an instance directly, bypassing keys and metering | instances refuse any request without the instance token the gateway adds | `test_instances_refuse_calls_that_bypass_the_gateway` |
| T9 | A7 (or A2) writes usage, jobs or sweep points for another instance | `/internal/instances/<id>/…` checks the HMAC-derived token of that id | `test_internal_routes_need_the_instance_token` |
| T10 | secrets leak through responses, run records, events, deployment views or logs | values are write-only (never returned); runs receive them at execution only and never store them; deployments pass variables to the container environment only | `test_secrets_never_appear_in_logs_or_responses`: a canary secret and variable, a run, a deployment and an instance call; every response, the stored run and all captured logs (DEBUG) are grepped |
| T11 | A4 reaches the network | `--network none` | `test_no_network` |
| T12 | A4 writes outside its scratch space or escalates | read-only root, 16 MB `/tmp`, user `nobody`, all capabilities dropped, `no-new-privileges`; no Docker socket; no platform secrets in its environment | `test_read_only_and_unprivileged`, `test_the_limits_are_enforced_by_the_kernel` (reads `CapEff = 0`, `NoNewPrivs = 1`, no socket, environment) |
| T13 | A4 exhausts the host | 1 CPU, 512 MB (no swap), 128 processes, a wall-clock limit; checked from inside through the cgroup files, not only configured | `test_the_limits_are_enforced_by_the_kernel` (`cpu.max`, `pids.max`, `memory.max`), `test_a_fork_bomb_is_contained`, `test_cpu_exhaustion_gets_one_cpu` (four busy processes get ~1 CPU), `test_memory_limit`, `test_time_limit` |
| T14 | the public tunnel exposes an instance before anyone reviewed this | the tunnel is locked until `docs/SECURITY_SIGNOFF.md` names a reviewer and a date; the UI says why | `test_instances.py` (tunnel lock) |
| T15 | A6: a vulnerable dependency or base image | `pip-audit` (pinned) over every locked Python package, `npm audit` over the app and docs, `trivy` (pinned by digest, given image archives, never the Docker socket) over the API, web and sandbox images. High and critical findings with a fix fail unless accepted below (reason and expiry date; an expired or incomplete entry fails the scan). Base-image packages with no fixed version released are reported in their own section. The API image is built in two stages, so the installer (uv) is not in it | `scripts/security_scan.py`, the CI *Security scans* job |

### Deployment platform (Phase 1.11)
Storage, Functions, Databases, Compute and Monitor add new assets and doors. `uv run pytest tests/unit/test_m9_security.py tests/unit/test_storage_gateway.py tests/unit/test_compute_api.py tests/unit/test_databases_api.py` runs the unit rows below; the Docker rows run with `-m integration` (the CI *Platform* job).

**What is protected (added):** objects in an org's buckets; function code, versions and their secrets; database contents, generated passwords and backups; container replicas, volumes and job logs; an org's metrics, logs, traces and alarms; access keys (`qsa_…` secrets, shown once, stored as a hash plus a sealed copy for request signing).

**Who could attack (added):**

| attacker | can | trust boundary they cross |
|---|---|---|
| **A8:** a holder of an access key (or a leaked one) | sign S3 requests to the Storage gateway | internet ↔ gateway ↔ another project's or org's buckets |
| **A9:** a function's code (the user's own, or a dependency it installed) | run arbitrary code in a worker | worker ↔ host, Docker, other scopes, the metadata service, the private network |
| **A10:** a member of an org who is not an admin | use the console, exec and the API with a member's role | member ↔ admin-only operations |

| # | threat | mitigation | evidence |
|---|---|---|---|
| T16 | A1 reads or changes another org's buckets, functions, databases, services, volumes, jobs, alarms, uptime checks, dashboards, variables or keys by id | every platform route looks the resource up by id **and** org; a foreign id answers 404, the same answer (and code) as an id that does not exist | `test_another_orgs_ids_answer_404_on_every_platform_route`: every `/v1/platform/…` route of the OpenAPI schema with a path parameter (144 calls), called by org B with org A's real ids of each kind; no 2xx, no 5xx, no A data in any answer. `test_reads_with_another_orgs_ids_are_404_exactly` |
| T17 | A1 reads another org's metrics, logs or traces | every Monitor query is scoped to the caller's org by the server (a filter naming another org is 422; a raw query gets the org matcher added) | `test_monitor_api.py` (`test_resource_filters_and_other_orgs_resources`, `test_alarms_list_and_other_orgs`, the raw-query scope assertion) |
| T18 | A8 uses a key outside what it was given | the key's org must own the scope; a project-bound key must match the project; a bucket's service key reaches only its bucket; the policy (deny wins) must allow the action on `bucket/<name>/<key>` | `test_storage_gateway.py`: `test_project_bound_keys_and_bucket_service_keys_stay_in_their_scope`, `test_policies_deny_what_they_do_not_allow`, `test_an_unbound_key_is_org_wide_by_design_and_never_crosses_orgs`, the cross-org and forged-scope cases |
| T19 | secrets (a secret variable's value, an access key's secret, a database's generated passwords) leak through responses or logs | write-only values; outputs and exports carry vault references, never values; database passwords are sealed in `database_state` and shown only by the connection endpoint to the org | `test_secrets_never_in_responses_or_logs`: a canary secret variable referenced by a function and a service, a key and a database; list, get, export, plan, events, audit and keys responses and every captured log record (DEBUG) are grepped. `test_secrets_are_injected_at_start_never_in_the_image` (Docker: not in the function image's layers or config) |
| T20 | A10 writes through the SQL console or the key-value console, or grants itself exec | console write mode and exec grants are for org admins (403 `admins_only`); read mode connects as a read-only database user; exec needs an admin or an admin's grant and is audited | `test_console_write_mode_and_exec_grants_are_for_org_admins`, `test_compute_api.py` (exec refused for a member until granted) |
| T21 | A9 escapes the worker: Docker socket, host paths, privileged system calls, the host's processes | read-only root, `/tmp` a size-limited tmpfs, a non-root user, all capabilities dropped, `no-new-privileges`, no binds, its own PID namespace, CPU, memory and process limits | `test_sandbox_escape_attempts_are_refused` (Docker): from inside, `CapEff = 0`, `NoNewPrivs = 1`, no Docker socket, no host mounts, `EROFS` on `/etc` and `/opt`, `EPERM` for `mount`, raw sockets, `setuid(0)`, `chroot` and `mknod`; from the engine, `Privileged=false`, `CapDrop=[ALL]`, `ReadonlyRootfs`, no binds |
| T22 | A9 reaches the cloud metadata service, the host, the private network or another project | the function network is `internal` with no host address (no route anywhere); the only way out is the scope's egress gateway, which refuses metadata and private ranges unless the function's `egress` list names them; scopes are separate networks | `test_egress_blocks_metadata_and_private_ranges_unless_allowed` (5 runs in a row in M9, all passed), `test_projects_get_separate_networks_and_cannot_reach_each_other` |
| T23 | a service, database or function is exposed to the internet before the review | public services, custom domains, public HTTP triggers, the database public proxy, Caddy's on-demand TLS ask and the instance tunnel all answer 423 until `docs/SECURITY_SIGNOFF.md` names a reviewer and a date | `test_public_url_gate_is_locked_on_every_path` (asserts the repository has no sign-off, then each path answers 423, including a plan and an update) |
| T24 | A1 exhausts the host or its Docker address pools | the capacity governor refuses what the host cannot hold (with numbers); plan limits are enforced server-side; unused project and function networks are removed (`netgc`), and `qstudio doctor` counts the pools | `test_capacity_refuses_with_numbers_and_options`, `test_plan_limits_are_enforced_on_create`, `test_m9_fixes.py` (network release, pool hint, doctor check) |
| T25 | A6 through an engine or runtime image the platform starts for users | the engine, runtime and store images are pinned by tag; `scripts/security_scan.py --engines --pull` scans them in CI with the same rules. Images of features that are off in the production profile (`config/platform.production.yaml`: Databases, Functions, Compute) are reported, not gated; the Monitor stores and the laptop stack's own stores gate (Phase 1.12 decision 8) | `scripts/security_scan.py --engines`, the CI *Security scans* job, `tests/unit/test_security_scan_gate.py` |

**Access keys without a project (M9 decision).** M2 noted that a key not bound to a project reaches a same-named bucket in every project and environment of its org. That is the documented key model (an unbound key is an org-wide key, and its policy names buckets, not projects; [Storage](./deploy/STORAGE.md)), not a gap in it: it never crosses orgs (T18), and a project-bound key or a bucket's own service key stops at its scope. The tests now hold the model in both directions. Whether policies should be able to name a project (`project/<p>/bucket/<name>`) is an open decision for the user, below.

### Accepted findings (reviewed, with an expiry)
Listed in `config/security-accepted.yaml`. An acceptance past its expiry fails the scan, even when its finding is gone, so it is renewed with a reason or removed.

The file holds the current list, each entry with:
- its advisory ID;
- why it does not reach production (for example, tooling that runs only at build time or on a developer's machine);
- `expires`, the date it lapses (required);
- optionally `images`, the images it applies to (the same advisory in another image is not accepted by it).

### Open items for the reviewer
These are known and not hidden. Each needs a decision, not a test.

- **`QSTUDIO_AUTH=off`:** every request is the single local user. It's meant for one person on their own machine with the API on 127.0.0.1. The API does not refuse to start this way on another address. A deployment must use `supabase` **(2.5: the owner closed generic `oidc` in production; the code still accepts it, SEC-18 proposed)**.
- **`QSTUDIO_AUTH=dev`:** anyone can sign in as any email. It's meant for tests and local multi-user trials, never a shared server.
- **Rate limits (Phase 1.12 M4)** exist per client IP and per credential on sign-in, failed credentials, run submission, deploys and the AI endpoints (`hardening.py`, `docs/release/HARDENING.md`), counted in Redis in production. Other routes are limited only by plan concurrency. On Railway the per-IP dimension depends on the forwarded client address, which is unverified until the first live run: the per-credential limits are the control that holds there. **(2.5)** `deploy/railway/Caddyfile` now trusts the edge's `X-Forwarded-For` (`trusted_proxies`, AV-1); a staging check must still show distinct client addresses.
- **The bearer token lives in the browser's `localStorage`** (`frontend/src/lib/auth.ts`). Any script running in the app's origin can read it, so an XSS is a token theft. The enforced CSP (`deploy/csp.json`: scripts only from the app's own origin, no `eval`, no inline script) is the mitigation; styles allow `'unsafe-inline'` (CodeMirror and React Flow inject them) and Google Fonts. Moving the session to an `HttpOnly; Secure; SameSite` cookie (with CSRF protection then) is a feature, in the not-covered register.
- **`?token=` on WebSocket URLs** (`/runs/{id}/log`, `/workflows/{id}/watch`, Compute exec): browsers cannot set headers on a WebSocket. Since M4 the API accepts a query token **only** on WebSockets (HTTP calls need the header), and `token=` (and `access_token`, signatures, credentials) is redacted from the API's JSON logs (`telemetry.redact`) and from the Railway web service's access log (`deploy/railway/Caddyfile`). The laptop Caddyfile writes no access log. The token can still appear in a browser's network tools and in any proxy log outside ours.
- **CSRF** does not apply while every credential is sent explicitly (an `Authorization` header, or a WebSocket query token a page must know): a browser attaches neither on its own. The only cookie is Compute's sticky-routing cookie (`HttpOnly`, `SameSite=Lax`, `Secure` behind HTTPS), which authenticates nothing (`test_hardening.py`). Cross-site WebSocket hijacking needs the token too. If cookie sessions are ever added, CSRF tokens or `SameSite=Strict` and an `Origin` check come with them.
- **`QSTUDIO_SECRET_KEY` rotation** works with key IDs and `qstudio keys rotate` (decision 7e, `docs/deploy/operators/secret-key-rotation.md`); the procedure for every other secret is `docs/release/SECRETS_ROTATION.md`.
- **The Docker socket is mounted in the API container** (for instances and the sandbox). Anyone who controls the API process controls the host's Docker. A Kubernetes driver, or a separate builder service, would remove that.
- **Caddy 2.11.7 (the latest release) is built with Go 1.26.8.** Four Go standard-library findings are fixed in newer Go but not in any Caddy release yet, and they are accepted until 2026-11-23. The remedy is building Caddy ourselves (xcaddy, patched Go and `golang.org/x/net`), or a new Caddy release.
- **Base-image packages:** the latest scan lists 88 high findings in Debian packages (util-linux, ncurses, systemd libraries, perl-base) with no fixed version released. The containers don't use them for anything an attacker controls (no mount helpers, no privileges), and the next image build picks up the fixes once Debian ships them.
- **Org-wide access keys (Phase 1.11).** An access key without a project reaches same-named buckets in every project of its org (T18, documented). Binding keys to a project is the recommended use; policies that name a project are not built.
- **Function and database containers share the host kernel** (namespaces, cgroups, the default seccomp profile, T21). As with the sandbox, a kernel escape is outside what these tests can show.
- **Engine images (T25) are scanned in CI** (`--engines --pull`, Phase 1.12 decision 8). Run of 2026-10-29 (trivy 0.75.0, 16 images, every engine tag re-pulled that day): **0 failing**, 38 accepted, 88 with no fix released (base-image packages), 306 high/critical rows reported for the engines of Databases, Functions and Compute, which are off in the production profile. No engine pin could move: every tag in use is the latest release of its line (PostgreSQL 17.11, MariaDB 11.8.9, Node 22.23.4, WAL-G 3.0.9, PgBouncer 1.26.1, VictoriaLogs 1.53.0), and the fixable findings sit in Go binaries the upstream images ship (gosu 1.19 built with Go 1.24.6 in the PostgreSQL and MariaDB images; WAL-G's Go modules; VictoriaLogs' Go 1.27.1) or in npm's bundled packages in `node:22`. Those that gate (the compose `postgres:17.11-alpine`, `qstudio-logs`) are accepted with a reason until 2026-11-23; those of features off in production are reported and must be fixed or accepted before such a feature is switched on in production. The only pin with a fixed release was graphql-core (dev-only, 3.2.8 → 3.2.12).
- **The sandbox** isolates with the container runtime (namespaces, cgroups, seccomp default). A kernel escape is outside what these tests can show; gVisor or a microVM would raise the bar.

### How to sign off
1. Read this file and run the tests and the scan.
2. Create `docs/SECURITY_SIGNOFF.md`:

```markdown
Reviewer: <name>
Date: <YYYY-MM-DD>
Scope: <what was reviewed, e.g. this file at commit …>
```

The tunnel unlocks once both lines parse. The file is never created by a tool or a test.

**(2.5)** The full template, with organisation, scope, findings summary and decision, is in `docs/release/SECURITY_SIGNOFF_PACKAGE.md` §10. Two cautions for the reviewer:

- The code reads only the `Reviewer:` and `Date:` lines (`security_gate.py:21-48`). It does not read the decision. Do not create the file at all unless the decision is to approve (proposed SEC-20).
- The same file is also the gate for exposing Qaulium Admin, but that app does not check it in code (proposed SEC-21). The operator keeps it on the private network until then.

### Aiden (Phase 2.1)

Aiden's controls (what leaves the server, who sees what, what Aiden may do, and failing safe) are listed with their tests in [Aiden: security, privacy and reliability](./aiden/SECURITY.md).

