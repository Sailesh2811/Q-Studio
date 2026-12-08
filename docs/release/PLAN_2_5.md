# Phase 2.5 plan: production packaging

Status: **for owner approval.** No code changes beyond these documents until it is approved.
Branch `release-hardening` in worktree `qstudio-rh` (see `WORKTREE_ISOLATION.md`), base `fe4b980` (proposed).
Written 2026-11-09.

## 1. Where we stand (from the M0 documents)

| Document | What it says |
|---|---|
| `FEATURE_DISPOSITION.md` | About 200 capabilities. Most code works and has tests; the gaps are staging, runbooks, metrics and docs. 8 areas are already off in production and should be formally Closed. QEC, Node Forge, an MCP server, GPU workers and payments **do not exist** (the brief assumes some of them). |
| `BUG_TRIAGE.md` | 42 items: **2 P0, 7 P1**, 19 P2, 14 P3. No TODO/FIXME markers; 43 skipped test sites, all for missing infrastructure; 1 known flaky test. |
| `RISK_REGISTER.md` | 73 risks; **41 High or Critical** (9 Critical). 16 of the 41 have no mitigation in code; 35 have no test or only a partial one. |
| `NAMING.md` | A misspelling of the company name appears 126 times in Studio and 67 times in the admin repo, all from Phase 2.2. A canonical form is proposed for confirmation (decided 2026-11-09 and applied; see `NAMING.md`). |

**The release blockers, in one list** (P0, P1 and Critical risks, merged and de-duplicated):

1. **Hardware spend is not capped** (BT-01, MON-2): a variational loop on IBM is estimated at 0 batteries and is never stopped mid-run; no shot, iteration, QPU-second, per-org or global cap; no kill switch (MON-8).
2. **Orgs can spend the platform's IBM token** (MON-1): with no org secret, the worker falls back to the server's environment token (`ibm.py:100-107`, verified).
3. **QPU jobs escape cancellation and crashes** (BT-02, BT-03, MON-5, MON-6, AV-2): failed or cancelled stages are not charged, IBM jobs are never cancelled, the job id is saved only after the result arrives, and the result wait has no timeout.
4. **Aiden can start runs without a recorded approval** (SEC-3, SEC-4, MON-10): `@requires_approval` exists but is applied to no tool (verified); a `qstudio-run` block in model text starts a run in the browser.
5. **Runs stuck "running" after a worker dies** on Redis queues (BT-04, KI-RUN-1), which can lock an org out of new runs.
6. **Data safety** (DAT-1, DAT-2, DAT-3, KI-DB-3): `migrate` takes no backup, there are no down-migrations, no scheduled backups, no bucket backup, no restore drill on Railway.
7. **Admin app exposure depends on settings** (SEC-7) and the in-Studio `/admin/orgs` routes change plans and batteries with no four-eyes approval or audit.
8. **Secrets:** a Groq key is still in git history (KI-SEC-1, owner must revoke it); CI has no secret scanning; Actions are not pinned by SHA (SEC-1, SEC-2, SEC-10).
9. **CI has not run since 2026-10-30** (BT-05, GitHub billing), and 7 image-scan acceptances expire on 2026-11-23 (BT-06).
10. **Hosted sign-in never tested end to end** (BT-07), and the production identity mode is undecided (`oidc` in the Railway file, Supabase in the Phase 2.2 decision).
11. **Legal:** no Terms of Service or Privacy Policy (LEG-1); charging is on with placeholder prices while several docs still say it is off (MON-13).

## 2. Milestones

Each milestone ends with: the full local CI list green, a demo script, a known-issues update, and no open P0 or P1. Every bug fix starts with a regression test that fails before the fix.

| | Milestone | Main work | Done when |
|---|---|---|---|
| **M0** | Inventory, triage, risk register, plan | These documents | Owner approves this plan |
| **M1** | Bug fixes and regression gates | Fix P1 items not owned by a later milestone (BT-04 lease/reaper, BT-08 doc drift, the P2 race items: concurrent runs passing the battery check, concurrent gifts); flaky-test detector (repeat runs); migration tests from `v0.9.0-beta.1` and from empty, on SQLite **and** PostgreSQL; a local runner for the whole CI list so CI's absence stops hiding failures | No open P1 outside M3/M6; every fix has a red-then-green test |
| **M2** | Closures and finishes | Apply the approved Close list (flag off, hidden, typed 404/501, CLI hidden, reachability tests); Finish items that are only a missing test or doc page; FEATURE_FLAGS.md complete; PROMOTION.md current | Reachability tests prove no entry point to Closed features |
| **M3** | Hardware path | Server-side caps (shots, iterations, QPU seconds; per run, per user, per org, global) from config; hybrid loops estimated and stopped at the cap; global and per-tenant kill switch; **no environment-token fallback in production**; job id persisted at submit; idempotency key on submission; cancel at IBM; result timeout; reconciliation and an orphan reaper; charge for partial and cancelled QPU work; approvals recorded on the server and tied to the exact estimate; backoff for rate limits; all on recorded fixtures | Approval-bypass, double-submit, crash-mid-job and cap tests pass on fixtures |
| **M4** | Security | Update the threat model; attack tests for tenant isolation (every object type), auth (token, expiry, unknown key ids, fail closed), CSRF, CORS, SSRF, stored XSS, uploads and archive bombs, sandbox escape, prompt injection and exfiltration canaries; apply `@requires_approval` to every side-effecting Aiden tool and remove the browser-side run path; canary-secret leak tests; secret scanning, SAST, dependency and image scans in CI; Actions pinned by SHA with least permissions; rate limit keyed on the real client address behind the edge; importer time limit; security headers verified; `SECURITY.md`, SBOM, licence report, `NOTICE`; `SECURITY_SIGNOFF_PACKAGE.md` | All attack suites pass; scans clean per policy; lock on public URLs untouched |
| **M5** | Services | `SERVICES.md`; `/healthz` and `/readyz` everywhere; graceful shutdown and draining; fail-fast config validation and one config table; timeouts, bounded retries with jitter, circuit breakers; idempotency keys on mutating endpoints; queue acknowledgement and run leases; migrations as an explicit release step; failure injection (kill worker mid-run, restart control plane mid-reconcile, provider outage); `qstudio verify-deploy` | Failure-injection tests pass; verify-deploy passes on the production-like profile |
| **M6** | Data safety | Backup before every migration; scheduled encrypted database and bucket backups; automated restore drill (small scale in CI, full procedure documented); retention and deletion jobs with audit entries; daily ledger reconciliation with a drift alert; DR runbook | Restore drill passes with measured RPO and RTO |
| **M7** | Observability | Metrics, structured logs with correlation ids across API, workers, Aiden and providers; alerts with runbooks; load and soak tests on the production-like profile | Each alert fired once in a drill and its runbook followed |
| **M8** | Docs | User, reference, operator and project docs per brief §9; every command sample executed in CI; link and spelling checks; a status (Shipped, Experimental, Not in this release) on every feature page | Doc checks green |
| **M9** | Naming and polish | Apply the confirmed name with `scripts/check_naming.py` in CI; error, empty and loading states; accessibility (axe plus a manual checklist); responsive widths; browser matrix; bundle budget; remove dead controls | Naming check green; end-to-end matrix finds no dead control |
| **M10** | Release engineering and admin repo | Changelog, release notes, upgrade and rollback notes, `GO_NO_GO.md`, `RELEASE_BRANCH_PLAN.md` with a dry-run merge; the admin repo pass (its own worktree and branch, same security and service standards, its own sign-off package, contract tests at release versions) | Go/no-go package complete; the owner tags `rc1` |

Order: M1 and M3 first (they hold the money and data blockers), then M4, M5, M6 in that order, then M7 to M10. Heavy suites run one at a time, niced, 2 threads.

## 3. Test strategy

- **Every fix:** a regression test that fails before the fix.
- **Contracts:** OpenAPI and admin-contract freeze checks, golden-run equivalence, migration tests (from beta.1 and empty; SQLite and PostgreSQL in a throwaway container under compose project `qstudio-rh`).
- **Generated tests:** schema-based API fuzzing from the OpenAPI spec with auth variants; property-based tests for QASM, IR, `.qgraph.yaml`, dataset loaders and provenance manifests; upload fuzzing.
- **Mutation testing** on auth and authorization, entitlements, the Batteries ledger, approvals, provenance and signing, sandbox policy and the cost gate; scores published, surviving mutants killed.
- **Concurrency, time and crash tests:** double submit, parallel approvals and ledger writes, cancel during start, token expiry, clock skew, recharge rollover across DST, worker killed mid-run.
- **End to end:** each persona from a fresh account on the production build (Playwright), plus the dead-control matrix.
- **Hardware and model APIs:** recorded fixtures only. No live call in CI.

## 4. Tools, with licence review

All run as development or CI tools and are not shipped in the product.

| Purpose | Tool | Licence | Note |
|---|---|---|---|
| API fuzzing | Schemathesis | MIT | |
| Property-based tests | Hypothesis | MPL-2.0 | Test dependency only |
| Mutation testing | mutmut | BSD-3-Clause | |
| Python static analysis | Bandit | Apache-2.0 | |
| JavaScript and Python static analysis | Semgrep Community Edition | engine LGPL-2.1; rules under the Semgrep Rules License | Rules may not be used to offer a competing service; fine for internal CI. Use only rules whose licence allows this |
| Secret scanning (CI and history) | Gitleaks | MIT | Output kept out of the repo |
| Dependency audit | pip-audit (in CI already), npm audit (in CI already), OSV-Scanner | Apache-2.0 | |
| Image scanning | Trivy (in CI already) | Apache-2.0 | Acceptances expire 2026-11-23 |
| SBOM | Syft (CycloneDX output) | Apache-2.0 | |
| Dynamic scan | OWASP ZAP baseline | Apache-2.0 | Against the local production-like profile only |
| Load and soak | Locust | MIT | Chosen over k6 (AGPL-3.0) to avoid copyleft questions |
| Accessibility | axe-core with Playwright (already used) | MPL-2.0 | |
| Links and spelling | lychee; codespell | MIT/Apache-2.0; GPL-2.0 | codespell runs in CI only and is not distributed |
| Stronger sandbox isolation (document as an option) | gVisor | Apache-2.0 | Only where the host supports it |

## 5. Proposed targets (owner decides)

**Service levels** (measured monthly on production):

| SLO | Proposal |
|---|---|
| API availability (non-5xx share of requests, excluding planned maintenance) | 99.5% |
| API latency, reads | p95 under 300 ms |
| Time from Run to the first stage starting on the simulator | p95 under 10 s |
| Simulator run success (runs that fail for platform reasons, not user errors) | 99% |
| Hardware submission success (accepted by the provider once submitted) | 98% |
| Error budget | 0.5% of the month (about 3.6 hours); a freeze on risky deploys when spent |

**Recovery:**

| Target | Proposal |
|---|---|
| Database recovery point (RPO) | 24 hours with daily backups; 1 hour if Railway point-in-time recovery is available on the plan |
| Bucket recovery point | 24 hours |
| Recovery time (RTO), database or bucket loss | 4 hours |
| Backup retention | daily for 14 days, weekly for 8 weeks |

## 6. What will be Closed and why (pending your Finish-or-Close calls)

| Close | Why |
|---|---|
| Storage and the S3 gateway, Compute, Databases, Functions, the code sandbox | Already off in production; infrastructure not ready |
| Kubernetes drivers, GPU workers, the native Build Factory | Never run on real infrastructure |
| Amazon Braket | A stub that is always unavailable |
| SMTP alarm email, ClamAV scanning | Untested, or off in both profiles |
| 5 of 6 multiphysics templates | Marked experimental; never Verified |
| In-Studio `/admin/orgs` routes (production only) | Bypass the admin app's roles, approvals and audit |
| The always-disabled WebM export button, the Top up button | Dead controls (Remove needs approval) |
| Middleware S2, S3, S5 | Not closed: shipped as observe-only and labelled honestly, since they run but never act on templates |

## 7. Questions for the owner

1. **Base commit:** branch from `fe4b980` (the tip of `phase2-4`, everything to date)?
2. **Names:** the company's spelling, the product name, the admin app's name, whether to rename the admin repository and its database role now (a contract v2) or later, whether we own the misspelled `.ai` domain used in an admin example, and whether dataset citations with the misspelling were shared outside. **Answered 2026-11-09:** company **Qaulium AI**, product **Qaulium Studio**, admin app **Qaulium Admin**, domain `qauliumai.com`; the database role is renamed in admin contract 2.0.0; the repository directory keeps its name; the misspelled domain is not ours and is removed. See `NAMING.md`.
3. **Targets:** approve or change the SLOs and RPO/RTO in §5.
4. **Finish or Close:**
   - instances in production (verify the Railway driver on staging, or Close in production);
   - the in-Studio `/admin/orgs` routes (Close in production);
   - home page layout (keep Classic, Start, or both);
   - Aiden at 14/19 (ship it labelled beta, or Close for this release);
   - the 5 experimental physics templates (hide, or keep with the "Experimental" label);
   - "Dress Aiden".
5. **Removals:** may I remove the WebM export button and the unused plugin-slot registry?
6. **Hardware:** for this release, should orgs bring their own IBM token only (no platform-paid hardware), with the environment-token fallback refused in production? Do you want to run the optional live smoke test after M3, and with what cap (proposal: 1 circuit, 100 shots, a 60-second cap)?
7. **Staging:** will you provide the staging Railway project, and should verify-deploy run against it with a spend cap (proposal: no paid add-ons, cap $10)?
8. **Identity:** hosted Supabase or generic OIDC in production?
9. **Charging:** keep `charge: true` for launch with the placeholder prices, or launch with metering only until prices are set?
10. **Security sign-off:** who is the external reviewer, and by what date?
11. **Owner actions needed regardless:** revoke the Groq key in its console (KI-SEC-1); restore GitHub Actions billing so CI runs again (BT-05) before 2026-11-23, when the scan acceptances expire (BT-06); arrange Terms of Service and a Privacy Policy (LEG-1).
12. **QEC and Node Forge:** confirm they stay out of this release (they were never built).
