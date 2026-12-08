# Security sign-off package: Qaulium Studio and Qaulium Admin

**For:** the external security reviewer. **From:** Qaulium AI. Written 2026-11-09 for Phase 2.5, at commit
`2681daa` plus documents (branch `rh-docs`).

**The lock.** Public URLs of Qaulium Studio and the Qaulium Admin application stay **locked** until a named
reviewer signs `docs/SECURITY_SIGNOFF.md`. The reviewer and the date are **pending** (the owner's decision).
This package does not create that file, and no tool or test ever does. §10 gives its template.

**How to read this.** §1 to §4 describe the system and its data flows. §5 summarises the threat model (the full
version is `docs/THREAT_MODEL.md`). §6 is the evidence: each control, the test that holds it, and its status
today. §7 lists risks the owner may accept. §8 says what is closed in production and how that is proven. §9 is
the external penetration test plan. §11 lists what must happen before the file can honestly be signed.

Paths without a directory are under `backend/qstudio_api/qstudio_api/`. `ADM/` is the Qaulium Admin repository
(separate). Risk IDs refer to `docs/release/RISK_REGISTER.md`; IDs marked *proposed* are new in
`docs/THREAT_MODEL.md` §1.14.

## 1. System overview

Qaulium Studio is a multi-tenant web application for building and running quantum and simulation workflows.

- **Customers** sign in through hosted **Supabase** (email and password, or Google through Supabase). Sign-up
  requires consent to the Terms of Service and the Privacy Policy (`TERMS_URL`, `PRIVACY_URL`). Generic OIDC is
  closed by owner decision (not yet enforced in code: proposed SEC-18).
- They work in **orgs**. Every row carries an org id; another org's ids answer 404.
- **Runs** go through admission (plan, concurrency, battery estimate) to a Redis queue, then to a simulator
  worker or the hardware worker.
- **Hardware** is IBM Quantum with **each org's own IBM key**. There is no platform hardware credential in
  production, and hardware is **off in production** until the owner's capped live smoke test passes. (The code
  has no off switch yet, MON-8; and still falls back to an environment token, MON-1. Both are operational
  controls until milestone M3.)
- **Aiden**, the assistant, runs inside the API and calls the **Groq** model API. It has 17 tools in three cost
  classes (read, action, spend).
- **Batteries** meter usage. They are spent at beta prices; **no money is charged** and there is no payment
  provider.
- **Qaulium Admin** is a separate staff application: its own repository, database and staff Supabase project;
  mandatory TOTP; four-eyes approval for deletions and large battery adjustments; an append-only audit log. It
  touches Studio only through the `qaulium_admin_contract` database role (admin contract 2.0.0). In-Studio
  `/admin/orgs` is closed in production; the **marketplace report queue stays in Studio** for platform admins
  until Qaulium Admin has moderation (owner decision).
- **Not in this release:** Node Forge, an MCP server, QEC, payments. **Closed in production:** Functions, the
  code sandbox, Compute, Databases, the Storage gateway, instances (deployed workflows).

**Internal targets (owner; not a public SLA):** 99.5% availability; read latency p95 < 300 ms; simulator run
start p95 ≤ 10 s (cold or warm worker and queue wait reported separately); RPO 6 h (backups every 6 h, alert when
the last success is older than 8 h); RTO 4 h. None is measured yet (`docs/release/SERVICES.md`).

## 2. Architecture

```mermaid
flowchart TB
  subgraph Internet
    U[Customer browser / CLI]
    ST[Staff browser]
  end
  subgraph Third parties
    SB[(Supabase customer project)]
    SSB[(Supabase staff project)]
    GG[Google sign-in via Supabase]
    GQ[Groq model API]
    IBM[IBM Quantum]
    GF[Google Fonts]
  end
  subgraph Railway project: Studio
    W[web: Caddy 2.11.7]
    A[api x2: FastAPI + Aiden in process]
    S[scheduler x1]
    WS[worker-sim x2]
    WQ[worker-qpu x1]
    PG[(Postgres)]
    R[(Redis / Valkey)]
    B[(Bucket 'objects')]
    M[metrics]
    L[logs]
    O[otel-collector]
  end
  subgraph Railway service: Qaulium Admin
    ADM[Qaulium Admin: FastAPI + Jinja]
    ADB[(Admin database)]
  end
  U -->|HTTPS| W
  U -->|PKCE sign-in| SB
  SB --- GG
  U -->|fonts| GF
  W -->|/api, private| A
  A --> PG & R & B
  A -->|JWKS| SB
  A -->|prompts| GQ
  S --> PG & R & B
  WS --> PG & R & B
  WQ --> PG & R & B
  WQ -->|circuits + org key| IBM
  A & S & WS & WQ -->|OTLP| O
  O --> M
  O -->|traces| A
  A --> L
  ST -->|private network or allow-list| ADM
  ADM --> ADB
  ADM -->|qaulium_admin_contract role| PG
  ADM -->|staff sign-in| SSB
  ADM -->|secret key: resets, Auth deletion| SB
```

Service details (ports, health checks, resources): `docs/release/SERVICES.md`.

## 3. Trust boundaries

```mermaid
flowchart LR
  subgraph Z0[Untrusted: internet]
    U[Customer]
    X[Anyone]
    ST[Staff]
  end
  subgraph Z1[Edge]
    W[web / Caddy]
  end
  subgraph Z2[Studio private network]
    A[api + Aiden]
    S[scheduler]
    WK[workers]
    D[(Postgres, Redis, bucket)]
  end
  subgraph Z3[Model output: untrusted]
    MO[Groq replies]
  end
  subgraph Z4[Third parties]
    SB[Supabase]
    IBM[IBM Quantum]
  end
  subgraph Z5[Admin zone: locked]
    ADM[Qaulium Admin]
  end
  subgraph Z6[Build and deploy]
    CI[GitHub Actions, images, Railway build]
  end
  U -- TB1 --> W
  X -- TB1 --> W
  W -- TB2 --> A
  A -- TB3 tenant scoping --> D
  S -- TB4 --> D
  WK -- TB4 --> D
  A -- TB5 --> SB
  A -- TB6 --> MO
  MO -- TB7 tools and fenced blocks --> A
  WK -- TB8 --> IBM
  ADM -- TB9 contract only --> D
  ST -- TB10 --> ADM
  ADM -- TB11 --> SB
  CI -- TB12 --> W & A & S & WK
```

| ID | Boundary | Main control | Weakest point today |
|---|---|---|---|
| TB1 | internet → `web` | Railway TLS; security headers and CSP; body and time limits | per-IP limits depend on the forwarded address, unverified on Railway (AV-1) |
| TB2 | `web` → `api` | private network; API never public | — |
| TB3 | tenant scoping | org id on every row; 404 for foreign ids | tested on SQLite only (DAT-4) |
| TB4 | services → data stores | credentials in Railway variables; production refuses weak ones | Redis has no per-service ACL |
| TB5 | Supabase | local JWKS verification, ES256/RS256 only, issuer and audience pinned | generic OIDC still accepted (proposed SEC-18) |
| TB6 | Groq | secrets masked; no third-party tracing | personal data not redacted (LEG-2) |
| TB7 | model output → actions | cost classes, tool audit, injection scrub, run tools only on "run now" | fenced `qstudio-run` bypass (SEC-3); approvals not applied (SEC-4) |
| TB8 | IBM | org key sealed with AES-GCM | environment fallback (MON-1); no caps, no cancel (MON-2, MON-6) |
| TB9 | Admin → Studio DB | contract role reaches only `admin_contract`; version check | drift seen by version only (OPS-1) |
| TB10 | staff → Admin | TOTP, CSRF, strict cookies, CSP, allow-list | no sign-off lock in code (SEC-7, proposed SEC-21) |
| TB11 | Admin → customer Supabase | secret key held only by Admin | — |
| TB12 | build and deploy | Actions pinned by SHA, read-only token, scans, gitleaks | Groq key in history not yet revoked (SEC-1) |

## 4. Data flows

### 4.1 Sign-in and sign-up

```mermaid
sequenceDiagram
  participant B as Browser
  participant SB as Supabase (customer)
  participant G as Google
  participant W as web
  participant A as api
  B->>W: GET /api/auth/config
  W->>A: /auth/config
  A-->>B: signup_enabled, terms_url, privacy_url, social providers
  alt Email sign-up
    B->>SB: signUp(email, password, data: full_name, terms_accepted)
    SB-->>B: confirmation email (custom SMTP)
  else Google
    B->>B: sessionStorage qstudio.pending-consent
    B->>SB: signInWithOAuth(google), PKCE
    SB->>G: OAuth
    G-->>SB: identity
    SB-->>B: session
    B->>SB: updateUser(data: terms_accepted) on "One more step"
  end
  B->>W: API call, Authorization: Bearer <Supabase JWT>
  W->>A: proxied
  A->>A: verify JWT with cached JWKS (ES256/RS256, aud, iss, exp)
  A->>A: first sign-in: email confirmed? sign-up open? consent matches TERMS_URL and PRIVACY_URL?
  A->>A: account status (suspended, scheduled for deletion), aal2 if MFA enrolled
  A-->>B: 200, or 403 consent_required / signups_closed / email_unverified / mfa_required
```

Controls: `supabase_auth.py`, `auth.py:188-256`, `legal.py`. Tokens live in `localStorage` (SEC-9); they expire in
600 s.

### 4.2 Simulator run submission

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as api
  participant PG as Postgres
  participant R as Redis
  participant WS as worker-sim
  participant O as bucket
  B->>A: POST /runs (graph, backend)
  A->>A: rate limit (ip, principal)
  A->>PG: plan, concurrency, battery level, estimate
  A-->>B: 409 confirm_drain (if the estimate is not exact) or 202
  A->>PG: insert run (org_id, user_id)
  A->>R: LPUSH qstudio:queue:sim
  WS->>R: BRPOP (no acknowledgement)
  WS->>PG: load run, execute, write events
  WS->>O: results under results/<org>/
  WS->>PG: drain batteries after each finished stage
  B->>A: WebSocket /runs/{id}/log (30-second ticket)
```

Weak points: a worker crash loses the job and leaves the run `running` (AV-3, BT-04).

### 4.3 Hardware (IBM) submission

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as api
  participant R as Redis
  participant WQ as worker-qpu
  participant V as vault (Postgres)
  participant IBM as IBM Quantum
  B->>A: POST /runs (backend ibm_*)
  A->>A: plan has the QPU perk? battery level > 0?
  A-->>B: 409 confirm_drain with the estimate (IBM is never exact)
  B->>A: POST /runs with confirm_drain = estimate (person clicks)
  A->>R: queue qpu
  WQ->>R: BRPOP
  WQ->>V: unseal the org's IBM key (AES-GCM, AAD org:name)
  Note over WQ: no org key: falls back to the server environment (MON-1)
  WQ->>IBM: submit job
  WQ->>IBM: job.result() (blocks, no timeout: AV-2)
  IBM-->>WQ: result, job id (stored only now: MON-5)
  WQ->>A: drain batteries for the stage
```

Production controls until M3 (operational): hardware **off** (zero `worker-qpu` replicas), no
`QISKIT_IBM_TOKEN`/`IBM_QUANTUM_API` on any service, QPU perk only on paid plans.

### 4.4 Aiden tool use

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as api (Aiden gateway)
  participant PG as Postgres
  participant GQ as Groq
  B->>A: POST /v1/assistant/chat (message, screen context)
  A->>A: kill switch, org switch, rate limit, daily caps
  A->>PG: history (24 turns + summary), notes
  A->>A: Redact secrets; label context as not typed by the person
  A->>GQ: request (max 5 per reply)
  GQ-->>A: reply with tool calls
  A->>A: InputGuard, LoopBreaker, cost class; audit action tools
  A->>PG: tool runs as the person (org scoped)
  A->>A: InjectionDefense on tool output
  A->>GQ: follow-up
  GQ-->>A: final text (may contain fenced blocks)
  A->>A: qstudio-remember goes through the gateway; qstudio-run does NOT (SEC-3)
  A-->>B: answer + "run" frame; the browser starts a simulator run
```

### 4.5 Staff actions in Qaulium Admin

```mermaid
sequenceDiagram
  participant S1 as Staff 1
  participant S2 as Staff 2
  participant AD as Qaulium Admin
  participant SSB as Supabase (staff)
  participant PG as Studio DB (contract role)
  participant SB as Supabase (customer)
  S1->>AD: /login (password) then /mfa (TOTP) : aal2 session, __Host- cookie
  S1->>AD: request deletion (reason, fresh code, CSRF)
  AD->>AD: audit_log "requested"; approvals row
  S2->>AD: approve (other person, same permission, fresh code)
  AD->>PG: admin_contract.request_account_deletion(user, grace, actor, reason, request_id)
  PG->>PG: admin_contract_audit row; account_status = deletion_scheduled
  Note over PG: after the grace period the Studio scheduler purges
  S1->>AD: "Delete Auth user"
  AD->>SB: DELETE /admin/users/{id} (secret key)
  AD->>PG: admin_contract.confirm_auth_deleted
```

## 5. Threat model summary

Full detail: `docs/THREAT_MODEL.md` (part 1 per component, part 2 rows T1 to T25 with tests).

| Component | Highest residual risks | Risk IDs |
|---|---|---|
| Web and API | cross-tenant isolation tested on SQLite only; tokens in `localStorage`; OIDC still accepted; sign-off gate now reads the decision (SEC-20 fixed) | DAT-4, SEC-9, SEC-18* |
| Workers and queue | no acknowledgement or lease; stuck runs | AV-3, BT-04 |
| Scheduler | singleton by replica count only | AV-4 |
| Aiden | fenced run bypass; approvals unused; injection through context and notes; personal data to Groq | SEC-3, SEC-4, SEC-5, SEC-6, LEG-2 |
| Hardware | environment token fallback; no caps; no off switch; no cancel or timeout; no reconciliation | MON-1, MON-2, MON-8, MON-6, AV-2, MON-7 |
| Qaulium Admin | no sign-off lock in code; in-memory rate limits; forwarded-address setting untested | SEC-7, SEC-21* |
| Identity | Supabase outage; consent record mutable | AV-8, LEG-1 |
| Supply chain | exposed Groq key not revoked; CI not running; scan acceptances expire 2026-11-23 | SEC-1, BT-05, SEC-11 |
| Data safety | no scheduled backups, no restore on Railway | DAT-1, DAT-2, DAT-3 |

\* proposed IDs.

## 6. Evidence

**Status values.** *Passing locally*: the test was run on 2026-11-09 on the build machine at this commit (see
the run note below the table). *Not run (needs Docker)*, *not run (needs PostgreSQL)*: the test exists but needs
infrastructure that was not started for this package. *Needs staging*: only a deployed Railway staging project
can show it. *No test*: the control has no automated test.

| # | Control | Test (file) | Status |
|---|---|---|---|
| E1 | Every route needs a principal or is public on purpose | `test_every_route_needs_a_principal_or_is_public_on_purpose`, `test_no_route_answers_without_a_valid_token` (`tests/unit/test_security.py`) | passing locally |
| E2 | WebSockets send nothing without a valid token | `test_websockets_send_nothing_without_a_valid_token` (`tests/unit/test_security.py`); tickets in `tests/unit/test_ws_tickets.py` | passing locally |
| E3 | One org cannot reach another's resources (core API) | `test_one_org_cannot_reach_anothers_resources` (`tests/unit/test_security.py`) | passing locally (SQLite); **needs staging** on PostgreSQL and Redis (DAT-4) |
| E4 | One org cannot reach another's platform resources | `test_another_orgs_ids_answer_404_on_every_platform_route` (`tests/unit/test_m9_security.py`) | passing locally (SQLite); needs staging |
| E5 | Supabase tokens: asymmetric only, issuer and audience pinned, `alg=none` and HS256 refused | `test_alg_none_and_hs256_are_never_accepted`, `test_startup_refuses_unreachable_or_empty_keys` (`tests/unit/test_supabase_auth.py`) | passing locally |
| E6 | MFA enrolled means aal2 required | `test_an_enrolled_authenticator_requires_aal2_tokens` (`tests/unit/test_supabase_auth.py`) | passing locally |
| E7 | Sign-up needs consent to the current Terms and Privacy URLs; closed sign-up; production refuses open sign-up without them | `test_a_new_account_needs_consent_to_the_current_documents`, `test_existing_accounts_are_not_asked_again`, `test_closed_sign_ups_refuse_new_accounts_only`, `test_production_refuses_open_sign_up_without_terms_and_privacy` (`tests/unit/test_supabase_auth.py`); browser side `frontend/src/components/auth/__tests__/supabase-sign-in.test.tsx` | passing locally (backend); frontend not run for this package |
| E8 | Hosted sign-in end to end (customer and staff projects) | `tests/e2e_supabase/test_hosted_login.py`; Admin `test_password_then_totp_reaches_aal2_on_the_hosted_project` | **needs staging** (BT-07) |
| E9 | Production refuses `off`/`dev` auth, weak keys, development switches | `test_api_refuses_to_start_with_development_settings` (`tests/unit/test_cloud_settings.py`) | passing locally |
| E10 | Production refuses real prices without a payment provider | `test_production_refuses_real_prices_without_a_payment_provider` (`tests/unit/test_cloud_settings.py`) | passing locally |
| E11 | Secrets never in responses or logs | `test_secrets_never_appear_in_logs_or_responses` (`tests/unit/test_security.py`), `test_declared_secret_settings_never_reach_responses_or_logs` (`tests/unit/test_hardening.py`), `test_secrets_never_in_responses_or_logs` (`tests/unit/test_m9_security.py`) | passing locally |
| E12 | `QSTUDIO_SECRET_KEY` fails closed and rotates | `test_a_changed_key_without_rotation_refuses_to_start`, `test_rotate_reseals_everything_and_old_key_can_go` (`tests/unit/test_secret_key_rotation.py`) | passing locally |
| E13 | Security headers, CSP, CORS, body limits | `tests/unit/test_hardening.py`; `frontend/e2e-prod/csp.spec.ts` | backend passing locally; browser CSP suite not run for this package |
| E14 | Rate limits and the client address behind trusted proxies | `test_client_ip_trusts_only_proxies`, `test_failed_credentials_lock_out_the_ip_for_the_window` (`tests/unit/test_hardening.py`) | passing locally; Railway forwarding **needs staging** (AV-1) |
| E15 | Edge config parses (both Caddyfiles) | CI job `edge-config` (`caddy validate`) | not run (needs Docker or Caddy; CI is not running, BT-05) |
| E16 | Importer cannot be pinned by a loop | `test_a_loop_that_emits_nothing_cannot_pin_the_server` (`tests/unit/test_importers.py`) | passing locally |
| E17 | Public-URL lock on every path | `test_public_url_gate_is_locked_on_every_path` (`tests/unit/test_m9_security.py`), `test_public_tunnel_is_locked_until_a_human_signs_off` (`tests/unit/test_instances.py`), `test_the_gate_opens_only_with_a_signed_review_and_closes_again` (`tests/unit/test_compute_api.py`) | passing locally |
| E18 | Features closed in production answer the off response and start nothing | `test_off_services_answer_the_documented_off_response`, `test_off_services_get_no_driver_and_start_nothing`, `test_kubernetes_is_refused_unless_explicitly_experimental` (`tests/unit/test_feature_flags.py`) | passing locally |
| E19 | In-Studio `/admin/orgs` closed in production | `test_the_in_studio_admin_routes_are_closed_in_production` (`tests/unit/test_batteries.py`); bundle check `frontend/scripts/check_bundle.mjs` | backend: passing locally; bundle check not run for this package |
| E20 | Hardware: exact-estimate confirmation; QPU is a plan perk | `test_qpu_run_needs_a_price_then_exact_confirmation`, `test_a_per_second_qpu_price_is_estimated_and_always_confirmed`, `test_qpu_access_is_a_perk` (`tests/unit/test_batteries.py`) | passing locally |
| E21 | Hardware: no environment token, caps, off switch, cancel, timeout | none yet (M3) | **no test** (MON-1, MON-2, MON-8, MON-6, AV-2) |
| E22 | Ledger append-only (code scan) | `test_ledger_is_append_only_in_code` (`tests/unit/test_batteries.py`) | passing locally; no database trigger (MON-14) |
| E23 | Aiden: secrets masked before the provider; tool output scrubbed; action tools audited; cost class required | `test_secrets_never_leave_in_any_message`, `test_instructions_hidden_in_tool_output_are_removed_and_flagged`, `test_action_tools_are_audited_and_reads_are_not`, `test_a_tool_without_its_cost_class_cannot_be_registered`, `test_the_kill_switch_stops_a_request_before_the_provider_is_built` (`tests/unit/test_aiden_gateway.py`) | passing locally |
| E24 | Aiden: run tools only on "run now"; no third-party tracing in production | `test_run_tools_come_only_with_an_instruction_to_run_now`, `test_third_party_tracing_is_refused_in_production_unless_the_owner_accepts_it` (`tests/unit/test_aiden_router.py`) | passing locally |
| E25 | Aiden memory isolated per person | `test_the_api_shows_exports_and_clears_only_your_own_memory` (`tests/unit/test_aiden_memory.py`) | passing locally |
| E26 | Aiden: no run without a recorded human approval; fenced run gated | `tests/unit/test_aiden_approvals.py`; vitest `hooks/__tests__/assistant-approval.test.tsx` | tested (M4: SEC-3, SEC-4, SEC-6, MON-10) |
| E27 | Marketplace reports reviewed only by platform admins | `test_reports_go_to_the_admin_queue_and_takedown_suspends` (`tests/unit/test_marketplace.py`) | passing locally; no audit row (proposed SEC-19) |
| E28 | Upload checks (archive and image bombs, pickle, traversal) | `test_zip_bombs_and_unsafe_entries_are_refused`, `test_pickle_is_rejected_by_name_and_by_content`, `test_image_decompression_bomb_is_refused` (`tests/unit/test_datasets.py`) | passing locally |
| E29 | SSRF: private targets refused for Monitor | `test_alarm_target_and_private_webhook` (`tests/unit/test_monitor_api.py`) | passing locally; DNS rebinding untested (SEC-8) |
| E30 | Storage keys stay in scope (Storage closed in production) | `tests/unit/test_storage_gateway.py` | passing locally |
| E31 | Sandbox limits held by the kernel (laptop only; closed in production) | `test_no_network`, `test_read_only_and_unprivileged`, `test_the_limits_are_enforced_by_the_kernel`, `test_a_fork_bomb_is_contained` (`tests/unit/test_sandbox.py`) | not run (needs Docker: the six kernel tests skip without the sandbox image); `test_off_switch` passing locally |
| E32 | Function containers cannot escape or reach private networks (closed in production) | `test_sandbox_escape_attempts_are_refused`, `test_egress_blocks_metadata_and_private_ranges_unless_allowed` (`tests/integration/test_functions_docker.py`) | not run (needs Docker) |
| E33 | Studio's admin contract SQL equals its migration; role reaches only the contract | `tests/unit/test_admin_contract.py` | not run (needs PostgreSQL: `QSTUDIO_CONTRACTS_PG_URL`) |
| E34 | Backup restores into a new database | `test_postgres_backup_restores_into_a_recreated_database` (`tests/integration/test_backup_restore.py`) | not run (needs Docker); **needs staging** on Railway (DAT-2) |
| E35 | Dependency and image scans gate | `scripts/security_scan.py`; `tests/unit/test_security_scan_gate.py` | gate logic passing locally; the scan itself not run (needs Docker and network) |
| E36 | No secrets in git history | CI job `secrets` (`scripts/check_secrets.py --check`, gitleaks 8.28.0) | not run for this package; last result in `docs/release/INCIDENT_EXPOSED_KEY.md` (one real finding, the Groq key, SEC-1) |
| E37 | Actions pinned by SHA, read-only token | `.github/workflows/ci.yml` (`5e8e2bf`) | by inspection; `docs-release.yml` has no `permissions:` key |
| E38 | Qaulium Admin: TOTP mandatory; sessions; cookie flags; staff row required; other project's tokens refused | `ADM/tests/test_auth.py`: `test_mfa_is_mandatory_password_alone_opens_nothing`, `test_sessions_end_when_idle_or_when_the_staff_member_is_deactivated`, `test_session_cookie_is_strict_and_http_only`, `test_a_person_without_a_staff_row_cannot_get_in`, `test_a_token_from_another_project_never_passes` | not run (needs PostgreSQL) |
| E39 | Qaulium Admin: CSRF and Origin, headers, CSP, no inline script, rate limit, IP allow-list, append-only audit, contract version, role reaches only the contract, no impersonation | `ADM/tests/test_security_and_contract.py`: `test_post_without_csrf_or_from_another_origin_is_refused`, `test_security_headers_on_every_response`, `test_templates_have_no_inline_script_or_style`, `test_sign_in_is_rate_limited`, `test_ip_allowlist`, `test_the_audit_log_is_append_only`, `test_the_app_refuses_to_start_on_another_contract_version`, `test_the_role_reaches_only_the_contract`, `test_no_impersonation_and_no_customer_content_routes` | not run (needs PostgreSQL) |
| E40 | Qaulium Admin: roles and four-eyes | `ADM/tests/test_rbac_and_actions.py`: `test_every_action_is_refused_to_roles_without_it`, `test_small_battery_adjustments_run_large_ones_need_a_second_admin`, `test_deletion_needs_reauth_and_a_second_super_admin`, `test_staff_roles_last_super_admin_and_self_change` | not run (needs PostgreSQL) |
| E41 | Qaulium Admin: allow-list sees the real client address behind Railway (`FORWARDED_ALLOW_IPS`) | none | **needs staging** (SEC-7) |
| E42 | Qaulium Admin: locked until sign-off | none (no code lock) | **no test** (proposed SEC-21) |
| E43 | Failure injection (worker killed mid-run, provider outage) | `tests/integration/test_failure_injection.py` | not run (needs Docker); M5 extends it |

**Run note.** On 2026-11-09, at commit `2681daa`, on the build machine (no Docker daemon reachable by the tests, no
PostgreSQL, no network), with a throwaway database:

- `tests/unit/test_security.py`, `test_m9_security.py`, `test_supabase_auth.py`, `test_hardening.py`,
  `test_cloud_settings.py`, `test_sandbox.py`, `test_aiden_hardening.py`, `test_aiden_gateway.py`,
  `test_feature_flags.py`, `test_ws_tickets.py`, `test_importers.py`, `test_security_scan_gate.py`,
  `test_secret_key_rotation.py`: **1004 passed, 8 skipped**.
- `tests/unit/test_sandbox.py`, `test_batteries.py`, `test_instances.py`, `test_compute_api.py`,
  `test_marketplace.py`, `test_aiden_router.py`, `test_aiden_memory.py`, `test_datasets.py`, `test_monitor_api.py`,
  `test_storage_gateway.py`, `test_admin_contract.py`: **176 passed, 29 skipped** (6 sandbox kernel tests: no
  Docker; the rest in `test_admin_contract.py`: no PostgreSQL).

The reviewer should rerun everything on the commit under review, with Docker and PostgreSQL, as
`docs/release/CLOUD_CONFIG_CHECKLIST.md` §16 describes. CI would normally do this; it has not run since
2026-10-30 (BT-05).


## 7. Accepted risks

**None is accepted yet.** The candidates below are for the owner to accept (with a reason and an expiry) or
reject (then the gap is fixed before sign-off). Each needs an owner decision recorded in this file.

| # | Candidate | Why it might be acceptable | What rejecting it costs | Risk |
|---|---|---|---|---|
| C1 | Bearer tokens in `localStorage` | strict CSP with no inline script and no `eval`; 600-second token lifetime | cookie sessions with CSRF protection (a feature) | SEC-9 |
| C2 | Customer MFA optional | standard for the market; enforced once enrolled | a mandatory-MFA flow and support load | — |
| C3 | Single region, single Postgres, single Redis, single scheduler | beta scale; RTO 4 h target | managed HA, cost | AV-4 |
| C4 | Org-wide access keys | Storage is closed in production | — | T18 |
| C5 | Containers share the host kernel (laptop and self-host only) | Functions, sandbox and Compute are closed in production | gVisor or microVMs | SEC-14 |
| C6 | 88 base-image findings with no fixed version; Caddy Go findings accepted until 2026-11-23 | not reachable by an attacker as analysed | building Caddy with patched Go | SEC-11 |
| C7 | Uploads not malware-scanned (ClamAV off) | archive bombs, traversal and pickle refused; terms can say so | run ClamAV | SEC-13 |
| C8 | `?token=` fallback on WebSockets | redacted from our logs; 30-second tickets are the main path | remove the fallback after the CLI moves to tickets | SEC-16 |
| C9 | HSTS without `includeSubDomains`; docs CSP report-only | low impact | — | SEC-17 |
| C10 | Redis reachable by every Studio service with one password | inside the private network | per-service ACLs | — |
| C11 | Staff approvals never expire | requests are audited and need a second person | expiry logic | — |

Not candidates (must be fixed or operationally closed before sign-off): MON-1, MON-2, MON-8 (hardware stays off
until fixed), SEC-1, SEC-3, SEC-4, SEC-7, DAT-1, DAT-2.

## 8. What is closed in production, and how it is proven

| Closed | How | Proof |
|---|---|---|
| Storage gateway, Compute, Databases, Functions | `features.*: false` in `config/platform.production.yaml`; driver `none` | `test_off_services_answer_the_documented_off_response`, `test_off_services_get_no_driver_and_start_nothing`, `test_production_profile_is_the_laptop_file_with_only_features_changed` (`tests/unit/test_feature_flags.py`) |
| Code-import sandbox | `QSTUDIO_SANDBOX=off` set by every Railway image and required in production (`settings.py:818-820`) | `test_off_switch` (`tests/unit/test_sandbox.py`) |
| Kubernetes drivers | refused in production even with the experimental flag | `test_kubernetes_is_refused_unless_explicitly_experimental` |
| Instances (deployed workflows) | `QSTUDIO_INSTANCES_DRIVER=none` (`deploy/railway/.railway/railway.ts`) | `tests/unit/test_feature_flags.py`; needs staging to show on Railway |
| Every public URL (instance tunnel, public services, domains, public triggers, database proxy, on-demand TLS) | answer 423 until the sign-off file parses (`security_gate.py`) | `test_public_url_gate_is_locked_on_every_path` (also asserts no sign-off file is committed), `test_public_tunnel_is_locked_until_a_human_signs_off`, `test_the_gate_opens_only_with_a_signed_review_and_closes_again` |
| In-Studio `/admin/orgs` | 404 `not_in_this_release` in production (`main.py:2065-2070`); admin pages not in the production bundle | `test_the_in_studio_admin_routes_are_closed_in_production`; `frontend/scripts/check_bundle.mjs` (CI frontend job, `scripts/release_check.sh`) |
| Auth modes `off` and `dev` | refused in production | `test_api_refuses_to_start_with_development_settings` |
| Real prices without a payment provider | production refuses `billing.beta: false` | `test_production_refuses_real_prices_without_a_payment_provider` |
| Open sign-up without Terms and Privacy URLs | production refuses to start | `test_production_refuses_open_sign_up_without_terms_and_privacy` |
| Third-party tracing of prompts | refused in production unless the owner opts in | `test_third_party_tracing_is_refused_in_production_unless_the_owner_accepts_it` |
| Development switches (fake IBM backend, private monitor targets) | refused in production | `tests/unit/test_cloud_settings.py` |
| Hardware | **not closed in code**: operationally off (zero `worker-qpu` replicas, no environment IBM token) | needs staging (verify-deploy); code switch is M3 (MON-8) |
| Generic OIDC | **not closed in code** (owner decision) | none yet (proposed SEC-18) |
| Qaulium Admin exposure | **not closed in code**: private network or `ADMIN_IP_ALLOWLIST` | `test_ip_allowlist` (Admin); needs staging to show the address it sees behind Railway's proxy |

## 9. External penetration test plan

### 9.1 Scope

**In scope** (a staging deployment that mirrors production; never the production project):

| Target | URL (staging, to be filled in by the owner) | Notes |
|---|---|---|
| Studio web and API | `https://<staging-studio-host>/`, `/api/*`, WebSockets | the only public entry point; the Railway private network is out of reach by design and its reachability is itself a finding |
| Studio auth flows | sign-up, sign-in, Google, consent step, MFA, sign-out everywhere, CLI device sign-in | against the **staging** Supabase customer project |
| Aiden | `/v1/assistant/chat`, Aiden settings, memory, proposals | prompt injection through workflows, dataset cards, listings, screen context and notes; exfiltration canaries |
| Hardware path | run admission, confirmation, cancel | **IBM fake backend only** on staging (`QSTUDIO_IBM_FAKE_BACKEND` is refused in production, allowed in staging) — no live IBM job |
| Marketplace | listings, reports, the platform-admin report queue | |
| Datasets and uploads | upload, archive and image bombs, file names, pickle | |
| Monitor | uptime checks and alarm webhooks (SSRF) | |
| Qaulium Admin | `https://<staging-admin-host>/` reached through the allow-list for the tester's IP | its own staff Supabase project (staging) |
| Closed features | every route of Storage, Compute, Databases, Functions, sandbox, instances, `/admin/orgs` | must answer the documented off response; anything else is a finding |
| Source and images | repository at the tested commit, built images | optional white-box review; the tester gets read access |

**Out of scope:** the production Railway project and its data; Railway's, Supabase's, Google's, Groq's and IBM's
own infrastructure (report anything found through Studio, but do not attack them); live IBM hardware; social
engineering and phishing of staff; physical attacks; denial of service beyond the rate-limit checks listed
(no volumetric floods); the laptop profile (`QSTUDIO_AUTH=off`).

### 9.2 Test accounts to create (staging, before the test)

| Account | Where | Role | Purpose |
|---|---|---|---|
| `cust-a@qauliumai.test` | customer Supabase (staging) | member and admin of org **A** (paid plan with the QPU perk) | primary tenant |
| `cust-b@qauliumai.test` | customer Supabase (staging) | member of org **B** (free plan) | cross-tenant attacks |
| `orgadmin-a@qauliumai.test` | customer Supabase (staging) | admin of org A, with a second member `member-a@qauliumai.test` (not admin) | role checks inside one org (A10) |
| `platform-admin@qauliumai.test` | customer Supabase (staging), listed in `QSTUDIO_ADMINS` | platform admin | marketplace report queue |
| `staff-super@qauliumai.test` and `staff-super2@qauliumai.test` | staff Supabase (staging), TOTP enrolled | `super_admin` (two, for four-eyes) | Qaulium Admin |
| `staff-billing@qauliumai.test` | staff Supabase (staging) | `billing` | role limits |
| `staff-support@qauliumai.test` | staff Supabase (staging) | `support` | role limits |
| `staff-viewer@qauliumai.test` | staff Supabase (staging) | `viewer` | read-only checks |

Each customer org gets canary data: a sealed secret `PENTEST_CANARY_<random>`, a dataset, a published listing,
a workflow with a run, an Aiden chat and a note. The canary values are recorded by the owner, not given to the
tester, so a leak can be proven. The `.test` domain cannot receive mail: sign-up links are taken from the staging
Supabase dashboard.

### 9.3 Rules of engagement

- Test window agreed in writing; testing only from the IP addresses the tester names in advance (they are added
  to `ADMIN_IP_ALLOWLIST` for Qaulium Admin).
- Rate: at most 20 requests per second sustained; rate-limit tests in short bursts only.
- No live hardware jobs; no attempt to use Groq beyond normal chat volume (staging has its own Groq key with a
  spending limit; the tester stops if Aiden reports the daily cap).
- Stop and call the owner at once on: access to another tenant's canary, any secret, remote code execution, or
  reaching a third party's infrastructure.
- Contacts: the owner (phone and email, filled in before the test) and `security@qauliumai.com`.
- Railway's and Supabase's own testing policies apply; the owner confirms them before the window.

### 9.4 Data handling

- Only staging data, created for the test. No production data is copied to staging.
- Findings, evidence and canary values are shared through an encrypted channel and kept no longer than 90 days
  after the retest, then deleted by both sides, with written confirmation.
- Screenshots must not show real tokens; tokens are rotated after the test anyway (staging Supabase keys, Groq
  key, `QSTUDIO_SECRET_KEY`).

### 9.5 Timeline (proposal)

| Week | Step |
|---|---|
| 0 | staging deployed at the commit under test; accounts and canaries created; scope signed |
| 1 | black-box testing of Studio and Aiden |
| 2 | authenticated and cross-tenant testing; Qaulium Admin; closed-feature sweep; optional source review |
| 3 | draft report; triage call |
| 3 + fix time | fixes for Critical and High (targets in `SECURITY.md`: 2 days / 7 days) |
| after fixes | retest of every Critical and High finding, and a regression sweep |

### 9.6 Deliverables

1. A report with each finding: title, severity (CVSS 3.1, adjusted per `SECURITY.md`), affected component, steps
   to reproduce, evidence, recommended fix.
2. A list of what was tested and found sound (so that coverage is visible).
3. The cross-tenant matrix: each object type × each attack, with result.
4. A retest letter: each finding fixed, partly fixed or open.

### 9.7 Retest

Every Critical and High finding is retested on the fixed commit. Medium findings are retested or carried into
the register with an owner decision. The sign-off (§10) refers to the retest report, not the first report.

## 10. The sign-off file (template; not created here)

The reviewer creates `docs/SECURITY_SIGNOFF.md` by hand. The code reads the `Reviewer:`, `Date:` and
`Decision:` lines (`security_gate.py`); only `Decision: approved` or `Decision: approved with conditions`
unlocks public URLs. A rejection, an unfilled template or a missing decision keeps the lock (SEC-20, fixed in
Phase 2.5; `tests/unit/test_security_gate.py`). The other fields are for people.

```markdown
# Security sign-off

Reviewer: <full name>
Organisation: <company or independent>
Date: <YYYY-MM-DD>
Scope: <components and URLs reviewed; commit SHA of Studio; commit SHA of Qaulium Admin;
        documents read: docs/THREAT_MODEL.md, docs/release/SECURITY_SIGNOFF_PACKAGE.md at <SHA>>
Penetration test: <report reference and date>; retest: <reference and date>
Findings summary: <counts by severity: open / fixed / accepted; one line per open High or Critical>
Accepted risks: <IDs from §7 the owner accepted, with expiry dates>
Conditions: <anything that must stay true, e.g. "hardware stays off until MON-1/MON-2/MON-8 are closed">
Decision: <approved | approved with conditions>
```

The Railway API image does not include this file (register X07, `docs/release/DEPLOY_TO_RAILWAY.md` §9); how it
reaches the deployed service is part of the release step.

## 11. Before the file can be signed

1. Owner: revoke the exposed Groq key and record it (SEC-1, `docs/release/INCIDENT_EXPOSED_KEY.md`).
2. Owner: restore CI (BT-05) and renew or fix the scan acceptances that expire on 2026-11-23 (SEC-11, BT-06).
3. Code (M3): hardware caps, off switch, no environment token in production, cancel and timeout (MON-1, MON-2,
   MON-5, MON-6, MON-8, AV-2), or keep hardware operationally off and state it as a condition.
4. Code (M4): close Aiden's ungated run path and apply approvals (SEC-3, SEC-4, SEC-6).
5. Code: refuse generic OIDC in production and fix `railway.ts` (proposed SEC-18).
6. Code: make the gate read the decision (proposed SEC-20), and give Qaulium Admin a lock or a tested
   private-only deployment (SEC-7, proposed SEC-21).
7. Staging: run the isolation suite against PostgreSQL and Redis with two signed-in users (DAT-4), hosted sign-in
   end to end (BT-07), and the forwarded-address checks for Studio and Admin (AV-1, SEC-7).
8. Data safety: scheduled backups and one restore on Railway (DAT-1, DAT-2, DAT-3).
9. The external penetration test and its retest (§9).
