# Go / no-go: Qaulium Studio release candidate (Phase 2.5)

Status: **NO-GO today** (2026-11-10). The engineering work of Phase 2.5 is done on `release-hardening`; what remains
needs Docker, a staging deployment, or the owner. Each unmet item below has an owner and the evidence that would
close it. Nothing has been pushed (`PUSH_PLAN.md`).

Branch under review: `release-hardening` (worktree `qstudio-rh`). Qaulium Admin is reviewed separately in its own
repository (branch `release-hardening`, its own `docs/SECURITY_SIGNOFF_PACKAGE.md`).

## Local gate evidence

`scripts/release_check.sh --fast` on the merged branch (all milestones; run of 2026-11-10, logs under
`~/.qstudio-rh/rc4`):

| Gate | Result |
|---|---|
| Static checks (mocks, providers, service key, admin separation, banned names, naming, secrets, drift, component docs, schemas, reference docs, doc tests, template metadata, register, version, environment, Aiden fixtures, frozen contracts on SQLite, NOTICE) | pass |
| Backend unit and conformance | **3954 passed, 157 skipped, 0 failed** |
| Frontend type-check, lint, unit tests, build, production bundle (nothing closed), size budgets | pass |
| Docs site build and link check | failed in that run (two markup errors from the M7/M9 merges); fixed in `91508d7`: 285 pages, links OK |
| Admin contract SQL (PostgreSQL), platform suite, Caddy parse | **skipped: Docker is off** |
| Spelling (codespell) | **skipped: not installed offline** (CI step exists) |
| Slow acceptance suite, end-to-end (Playwright) | not in `--fast`; run before Step B |

## Acceptance criteria (brief §13)

| # | Criterion | Status | Evidence | Open, owner |
|---|---|---|---|---|
| 1 | Every capability dispositioned; Close items unreachable; Ship items meet the Definition of Done | **Partly met** | `FEATURE_DISPOSITION.md`; `tests/unit/test_closed_in_production.py` (149 route-method pairs), `test_cli_closed.py`, `closed-areas.test.tsx`, `frontend/scripts/check_bundle.mjs`; `DEAD_CONTROLS.md` (755 controls) | Definition of Done needs staging for every Ship row (owner: staging) |
| 2 | Zero open P0/P1; regression test per fix; mutation scores; fuzzing, race, crash and time tests | **Partly met** | `BUG_TRIAGE.md`: BT-01..BT-04, BT-10, BT-16/17, KI-DB-1/3 fixed with failing-first tests; race tests (`test_admission_races`, queue last-slot race); crash recovery (`test_run_queue_reliability.py`) | **P1 BT-05/BT-06** (CI billing; scan acceptances expire 2026-11-23) and **BT-07** (hosted sign-in never tested end to end): owner. **Mutation testing and schema-based API fuzzing were not run** (tools not installed offline): engineering, with network |
| 3 | Risk register complete; every High/Critical mitigated and tested, or accepted by the owner | **Partly met** | `RISK_REGISTER.md` (80+ rows, each with its alert); owner-accepted: Qaulium Admin R-A1..R-A7, backup retention, Supabase re-link gap | Rows still "needs staging" (AV-1 proxy address, DAT restore timing, metric names) |
| 4 | Hardware path: confirmation, caps, kill switch, idempotency, reconciliation, encrypted credentials, approval-bypass tests on fixtures | **Met on fixtures** | `tests/unit/test_hardware.py`, `test_hardware_regressions.py`, `test_live_smoke_script.py`; `LIVE_SMOKE_IBM.md` | Live smoke (1 circuit, 100 shots, 60 s): **owner**; hardware stays off in production until it passes |
| 5 | Security: threat model, attack suites, scans, SBOM, sign-off package; public URLs and Admin locked | **Partly met** | `THREAT_MODEL.md`, `SECURITY_SIGNOFF_PACKAGE.md`, `SECURITY.md`, `INCIDENT_EXPOSED_KEY.md`; Aiden approvals (SEC-3/4), SEC-20 sign-off gate; Admin attack tests (21) | Image and dependency scans need network/Docker; external penetration test and **named reviewer + date: owner**; **Groq key revocation: owner** |
| 6 | Services: health/readiness, shutdown, fail-fast, restart recovery, idempotency, retries, backpressure; no dev-only dependencies | **Met locally** | `SERVICES.md`; `test_worker_drain.py`, `test_fail_fast_roles.py`, `test_resilience.py`, `test_queue_cap.py`, `production_gate.py --only images` | Railway honouring healthchecks/drain: staging |
| 7 | Production-like profile and verify-deploy pass; migrations forward/backward; rollback tested; staging steps complete | **Not met** | `qstudio verify-deploy` passes against a local server; migration tests from empty and from v0.9.0-beta.1 (SQLite); `DEPLOY_TO_RAILWAY.md` §15 | **The production-like profile's scheduler lacks the backup destination and alert webhook settings required since M6/M7** (fix when Docker is on: engineering); PostgreSQL migrations and the profile itself: Docker (owner starts it); staging verify-deploy: owner |
| 8 | Backup and restore drills with measured RPO/RTO; retention and deletion jobs; ledger reconciliation | **Partly met** | `BACKUP_RESTORE.md`; `test_backup.py`, `test_ledger_check.py`, `test_retention.py`, `test_backup_first_run.py`; laptop drill timings | **RTO measured on staging** (owner); backup provider, bucket and two key holders (owner); retention periods for runs/logs/chats (owner; today: keep) |
| 9 | SLOs approved; metrics, alerts, runbooks exercised; load and soak recorded | **Partly met** | `config/alerts.yaml` (alerts as code), `docs/operations/runbooks/`, `config/slo.yaml`, `SLO_RESULTS.md`, `LOAD_AND_SOAK.md` | **Nominal-load read p95 failed on the laptop (1,060 ms vs 300 ms; burst 1,689 ms vs 1 s)**: decided on staging at the planned size. **Queue cap (laptop: 8) must be re-measured on staging.** **6 metric alerts unverified** until `qstudio alerts verify-metrics` passes on staging (go/no-go blocker by owner decision). Outside checks: owner (`OWNER_ACTIONS.md`) |
| 10 | Docs complete, executed in CI, link-checked, naming-consistent; status on every page | **Met locally** | `docs/guide/status.md`; doc tests 25 passed; site link check OK; naming check 0 findings | codespell not run locally |
| 11 | Canonical product name with a CI check; no competitor names | **Met** | `NAMING.md`, `scripts/check_naming.py` (both repositories), `check_banned_names.py` | Directory and remote renames of the admin repository: owner |
| 12 | Earlier acceptance tests pass; GO_NO_GO complete | **Partly met** | this file | Slow suite and end-to-end on the final commit; three end-to-end tests that expected old behaviour are being updated (M9 follow-up) |

## Owner actions that block launch

From `OWNER_ACTIONS.md` (steps and "what working looks like" are there):

1. Revoke the exposed Groq key; then `scripts/verify_key_revoked.sh` must print "Revoked". Blocks any push.
2. Restore GitHub Actions billing before **2026-11-23** (image-scan acceptances expire that day).
3. Publish the Terms of Service and Privacy Policy; set `TERMS_URL`/`PRIVACY_URL` (production refuses open sign-up without them).
4. Google OAuth client and the Supabase provider (if Google sign-in is wanted at launch).
5. Staging project ($10 cap, no paid add-ons), then: verify-deploy, restore drill (RTO), nominal-load test, queue-cap measurement, `alerts verify-metrics`, the AV-1 client-address check.
6. Backup provider, bucket and two key holders; the alert webhook (production refuses to start without it).
7. Outside checks: uptime, health keyword, TLS expiry, Railway usage alerts, key-rotation dates.
8. IBM live smoke test (hardware stays off until it passes).
9. A new Groq key to re-measure Aiden (m7), then close the capabilities that fail.
10. Named security reviewer and date; external penetration test; signed `docs/SECURITY_SIGNOFF.md` (public URLs and Qaulium Admin stay locked until then).
11. Manual accessibility checks (screen reader, 200%/400% zoom) and a Safari pass (`ACCESSIBILITY.md`, `BROWSER_SUPPORT.md`).
12. Start Docker so the PostgreSQL, platform, Caddy and production-like gates can run.

## Decisions recorded

Phase 2.5 owner answers are recorded in `PLAN_2_5.md` (Q1–Q12) and the follow-ups in this phase's commits: names
(S1), two repositories (S2), closed means closed (S3), targets (RPO 6 h, RTO 4 h), Finish/Close calls, BYO IBM key,
no money charged, Supabase only, hardware caps and kill switches, lease 120 s, alert webhook required, queue cap
with fair share, nominal load definition, first backup at start with a 30-minute grace, Aiden's dollar cap kept.

## Still to decide

- Release-candidate tag name.
- Whether `frontend/src/components/auth/live-run.tsx` (unused) may be deleted.
- Retention periods for runs, run logs, Aiden chats and caches.
