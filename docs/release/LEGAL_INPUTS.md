# Legal inputs: Qaulium Studio and Qaulium Admin

> **Inputs for the lawyer, not legal text.** This document describes what the software does today, so that a
> lawyer can write the Terms of Service, the Privacy Policy and any processing agreements. Nothing here is a
> policy, a promise to users, or legal advice. Where the code and a plan differ, the code is described and the
> plan is labelled "proposed".

Written 2026-11-09 from the code at `2681daa` (branch `rh-docs`), for Phase 2.5. Company **Qaulium AI**, product
**Qaulium Studio**, staff tool **Qaulium Admin** (a separate application), domain `qauliumai.com`. Paths without
a directory are under `backend/qstudio_api/qstudio_api/`; `ADM/` is the Qaulium Admin repository. Line numbers
drift; they are there so an engineer can check a statement.

Related: `docs/release/RISK_REGISTER.md` §7 (legal risks LEG-1 to LEG-6), `docs/release/NOT_COVERED_REGISTER.md`
(rows A19, A35, A48, A49), `docs/THREAT_MODEL.md`.

## 1. The service in one paragraph

Qaulium Studio is a web application for building and running quantum and simulation workflows. People sign in
with an email and password or with Google (both through Supabase). They work inside organisations ("orgs").
They can upload datasets, publish dataset listings to a marketplace, run simulations on our servers, and run
circuits on IBM Quantum hardware with their own IBM key. An assistant, Aiden, answers questions and edits
workflows; it sends text to a third-party model provider (Groq). Usage is metered in "batteries". **No money is
charged in this release:** there is no payment provider, and the software refuses to start in production with
non-beta prices (`settings.py:742-755`). Staff manage accounts with Qaulium Admin, a separate application that
cannot read customer content.

## 2. Data inventory and PII map

"Personal data" below means anything that identifies a person or is linked to their user id. All Studio tables
live in one PostgreSQL database on Railway (region chosen at deploy time; the bucket is in `iad`, US East,
`deploy/railway/.railway/railway.ts:25`).

### 2.1 Account and identity

| Data | Where stored | Why | Retention today | Deletion path |
|---|---|---|---|---|
| Email, password hash, MFA factors, Google identity, `full_name`, consent record (`terms_accepted`) | Supabase customer project (third party). Studio never sees the password | sign-in | until the Supabase user is deleted | staff delete the Supabase user from Qaulium Admin after the purge (§5, step 8) |
| User id, Supabase subject, email, display name, MFA flag, last check time | `users` table (`store.py:144-146, 427-429`) | the account record; emails are how members are added and how platform admins are named | life of the account | account purge |
| Personal org name (named after the person) | `orgs` | workspace | life of the org | purge when the person is its only member |
| Org membership and role | `memberships` | access control | life of the membership | purge removes it |
| Account status, reason, who changed it, purge date | `account_status` | suspension and scheduled deletion | until purge | removed at purge |
| CLI tokens (hash and prefix only), last used | `personal_tokens` | command-line access | expire after 90 days by default (max 365, `cli_auth.py:36-37`); **rows are not deleted** on expiry | purge |
| Invite emails | `invites` (`admin_contract/schema.py:33`) | invite-only sign-up | no retention | purge removes the invite for the person's email |
| Deleted-account tombstone: user id, Supabase subject, staff email who deleted the Auth user | `purged_accounts` | lets staff finish the deletion at Supabase | **kept indefinitely** | none |

### 2.2 Content a person creates

| Data | Where stored | Why | Retention today | Deletion path |
|---|---|---|---|---|
| Projects, workflows, runs (graph, options, results), snippets, shares, forks, library blocks, verifications | `projects`, `workflows`, `runs`, `snippets`, `shares`, `forks`, `library`, `verifications`; large results in the bucket under `results/<org>/` | the product | runs are **never deleted**; plans only hide older runs (`config/plans.yaml` `history_days`: 14 / 180 / 365); Trash purged after 30 days (`projects/service.py:27`) | user deletes items; purge deletes the org's rows when the person is its only member |
| Uploaded datasets (file bytes, file names, metadata, who uploaded) | `datasets`, `dataset_versions`, `uploads`; bytes in the bucket under `blobs/<org>/` | the product | no time limit | user deletes; purge (sole-member orgs) |
| Artifacts (run outputs, names, tags) | `artifacts`, bucket | the product | per org or workflow policy: keep all (default), keep last N, or expire after N days; swept hourly (`artifacts/service.py:454-530`) | policy or user; purge |
| Org secrets (for example the org's IBM key) | `secrets`, `project_secrets`, `env_variables`, sealed with AES-GCM | hardware access | until deleted | user deletes; purge |
| Marketplace listings: title, description, citation author names, **publisher** | `listings` | public catalogue | no time limit | publisher withdraws; purge (sole-member orgs) |
| Marketplace abuse reports: reporter id and org, reason, reviewer, notes | `listing_reports` | moderation | no retention | **not removed** with the reporter's account |
| Spec history with actor and approver ids | `spec_versions` | change history | no retention | not removed in shared orgs |

**Note for the lawyer.** If a person leaves the "publisher" field empty, a listing shows their **email address**
publicly (`marketplace/service.py:504`). This is flagged for a code change (proposed LEG-7 in
`docs/THREAT_MODEL.md` §1.14).

### 2.3 Aiden (assistant)

| Data | Where stored | Why | Retention today | Deletion path |
|---|---|---|---|---|
| Chats: titles, every message, model "thinking" text, rolling summaries | `assistant_chats`, `assistant_messages` (`assistant/memory.py:69,109,173`) | conversation history | **no time limit** | user deletes a chat; purge (see the gap in §5) |
| Notes ("remember that…"), up to 60 per person | `assistant_notes` | personalisation | no time limit | user deletes; purge |
| Short-term facts | `aiden_buffer` | context | 7 days (`aiden/memory.py:38`) | automatic; purge |
| Episodes (summaries of past tasks) | `aiden_episodes` | memory | 180 days by default, an org may set 1 to 3,650 days; at most 2,000 (`aiden/memory.py:39,56`) | automatic; purge |
| Proposals | `aiden_proposals` | suggested changes | no time limit | not removed in shared orgs |
| Usage (tokens, cost, chat id) | `aiden_usage` | metering | no time limit | not removed in shared orgs |

A person can export their Aiden memory (`GET /v1/aiden/memory/export`, `aiden/api.py:94`). That is the **only
personal data export** in the product.

### 2.4 Billing (batteries)

| Data | Where stored | Why | Retention today | Deletion path |
|---|---|---|---|---|
| Ledger rows: org, user id, amount, reason, metadata | `battery_ledger`, `battery_periods` | usage record (no money) | append-only, **kept indefinitely** | **kept after purge**, with the user id no longer resolving to a person |
| Budgets, alerts, gifts and boosts between users (with a note) | `battery_budgets`, `battery_alerts`, `gifts`, `boosts` | limits and transfers | no retention | purge (personal rows and sole-member orgs) |
| Plan assignment, who assigned it | `org_plans` | entitlement | no retention | purge with the org |

### 2.5 Audit and security records

| Data | Where stored | Why | Retention today | Deletion path |
|---|---|---|---|---|
| Studio audit trail: actor (user id), org, detail | `platform_audit` | security and accountability | **kept indefinitely** | kept after purge |
| Staff actions on accounts: staff email, target user id, before/after values, reason, arguments (may include an invite email) | `admin_contract_audit` in Studio's database | accountability for staff actions | **kept indefinitely** | kept after purge |
| Qaulium Admin audit log: staff email and role, action, customer user id, before/after, reason, **IP and user agent** | Qaulium Admin's own database, `audit_log` (`ADM/migrations/0001_admin.sql:28-56`) | accountability | append-only, enforced by database triggers; **no retention** | cannot be deleted |
| Qaulium Admin sessions: staff IP, user agent, encrypted Supabase tokens | Qaulium Admin `sessions` | staff sign-in | sessions end after 30 min idle or 8 h; expired rows are deleted only when next touched, so **abandoned rows stay** (a cleanup function exists but nothing calls it, `ADM/admin/sessions.py:142-147`) | none scheduled |
| Qaulium Admin approvals queue | Qaulium Admin `approvals` | four-eyes approval | no retention | none |

### 2.6 Logs and telemetry

| Data | Where | Retention today |
|---|---|---|
| Web access log (Caddy): **client IP, user agent, referrer, URL**; Authorization, cookies and token query values are removed (`deploy/railway/Caddyfile:23-45`) | stdout, kept by Railway | Railway's own retention (not set by us; register A39) |
| API access log (uvicorn): **client IP**, method, path, status; tokens redacted | stdout, kept by Railway | Railway's own |
| API JSON logs: run id, org id, some user ids (for example the purge log line, `account_enforcer.py:186,196`); secrets redacted, personal data not | stdout, kept by Railway | Railway's own |
| Monitor log store and traces (org id, route; no prompt text) | `logs` service volume, `monitor_spans` | 7 days (`config/platform.production.yaml:19-25`) |
| Monitor metrics, uptime and alarm history (alarm email addresses in `monitor_deliveries`) | `metrics` service volume, database | 30 days |
| Rate-limit counters keyed by IP and by a hash of the credential | Redis, memory | the counting window (seconds to minutes) |

Studio stores **no IP address or user agent in its own database**. Qaulium Admin does, for staff only.

### 2.7 Backups

Backups contain everything above, including sealed secrets (`docs/release/BACKUP_RESTORE.md`). **Since Phase 2.5
M6 the software schedules them:** every 6 hours (the owner's RPO), the database and the bucket's objects, encrypted
(AES-256-GCM, a key only the operators hold), to a separate backup bucket the operator chooses (provider and region:
an owner input, §3; it is a new processor if it is not Railway). Retention: every backup for 48 hours, then one a day
for 14 days, then one a week for 8 weeks; older ones are deleted automatically.

**How deletions reach backups.** Nothing is deleted *inside* a backup. Data deleted in Studio (an account purge, a
retention job, a Trash purge) stays in the backups taken before the deletion until those backups expire under the
retention above: **at most 8 weeks plus up to 6 days** after the deletion. Backups are restored only to recover from
an incident, and the runbook then re-applies the purges and retention jobs before the service reopens
(`docs/operations/runbooks/disaster-recovery.md` §1). Suggested wording for the privacy notice: "Deleted data is
removed from our backups within 9 weeks." Railway's own volume backups, if turned on, keep 6 or 27 days; the
pre-migrate dumps before each release are kept until an operator removes them (`BACKUP_RESTORE.md` §6).

## 3. Third-party services and what each receives

| Service | Role | What it receives | Where configured | Notes |
|---|---|---|---|---|
| **Supabase** (customer project) | identity provider | email, password, display name, consent record, MFA factors, Google identity; the browser talks to it directly | `QSTUDIO_SUPABASE_URL`, publishable key on `api` and `web` | sends sign-up, confirmation and reset emails through our SMTP provider. Qaulium Admin holds this project's secret key (resets, Auth-user deletion) |
| **Supabase** (staff project) | identity for Qaulium Admin staff | staff emails, passwords, TOTP factors | Qaulium Admin settings | separate project; invite-only |
| **Google** (sign-in) | social sign-in, through Supabase | the Google account's email, name, profile picture URL (scopes `openid`, `email`, `profile` only; `CLOUD_CONFIG_CHECKLIST.md` §3a) | Google Cloud OAuth client; secret stored only in Supabase | Studio never talks to Google directly |
| **Google Fonts** | web fonts | every visitor's **IP address** and user agent, on every page load (`frontend/index.html:6-9`) | frontend | can be removed by self-hosting the fonts (LEG-2) |
| **Groq** | the model behind Aiden | the person's message, up to 24 previous turns plus a summary, relevant notes, and a context block describing the open workflow, its problems and its last run (`assistant/context.py`). **Secrets are masked; names, emails and other personal data in that text are not** (`aiden/middleware.py:211-227`) | `GROQ_API_KEY` on `api` | US company. Aiden can be switched off platform-wide (`QSTUDIO_AIDEN=off`) or per org. No third-party tracing of prompts in production (`settings.py:636-639`) |
| **IBM Quantum** | quantum hardware | compiled circuits and run options, sent with **the org's own IBM key** | org secret | owner decision: each org brings its own key; hardware stays off in production until a capped live test passes. The code can still fall back to a platform key from the server environment (risk MON-1, LEG-3); operators must not set one |
| **Railway** | hosting | everything: database, Redis, bucket, logs, all service traffic | Railway project | US region for the bucket (`iad`); database region set at deploy time |
| **Backup bucket provider** (not chosen yet; Phase 2.5 M6) | backups | the encrypted database and objects every 6 h (§2.7); it holds ciphertext only, the key stays with the operators | `QSTUDIO_BACKUP_S3_*` on `scheduler` | a second S3-compatible provider is recommended (`BACKUP_RESTORE.md` §1); its region and terms are an owner input |
| **Email (SMTP) provider** | delivery of Supabase auth emails; optional Monitor alarm emails | auth emails: recipient address and the link; alarm emails: recipient addresses, alarm name, project, metric value (`platform/services/monitor/actions.py:95-117`) | Supabase custom SMTP; `QSTUDIO_SMTP_URL` | provider not chosen yet (`CLOUD_CONFIG_CHECKLIST.md` §4). Alarm email is untested and proposed Closed (`FEATURE_DISPOSITION.md`) |
| **GitHub** | source hosting and CI | source code, no customer data | — | — |

Not used: analytics, advertising, error-tracking services (`QSTUDIO_ERROR_TRACKING_DSN` is validated but no SDK is
wired), payment providers. A search of the frontend for common analytics libraries found none.

## 4. Retention: as implemented and as proposed

Since Phase 2.5 M6 every period below is enforced by a scheduled job (`backend/qstudio_api/qstudio_api/retention.py`)
that writes an audit row (`platform_audit`, action `retention.<job>`) whenever it deletes something. Where no period
has been approved, the job exists but is **off** (keep): the operator turns it on with the setting named, once the
owner and the lawyer choose the period. Nothing changed for the user until then.

| Data | As implemented | Setting (M6) | Proposed (for the lawyer and the owner to decide) |
|---|---|---|---|
| Account record | until purge (audited since M6: `account.purge`) | grace period per request (default 30 days) | until purge |
| Runs and results | never deleted (only hidden by plan) | `QSTUDIO_RETAIN_RUNS_DAYS` (off) | delete after the plan's history window plus a grace period, or keep and state it |
| Run event logs | kept with the run | `QSTUDIO_RETAIN_RUN_LOGS_DAYS` (off) | a fixed period |
| Aiden chats and notes | no limit; deleted with the account | `QSTUDIO_RETAIN_AIDEN_CHATS_DAYS` (off) | a fixed period (for example 90 days) (DAT-11) |
| Aiden episodes | 180 days default (the org's setting); since M6 swept daily, not only when read | the org's `retention_days` | keep |
| Caches (results, stages, middleware) | no limit | `QSTUDIO_RETAIN_CACHE_DAYS` (off) | a fixed period |
| Trash (projects, workflows) | 30 days, then purged | `QSTUDIO_TRASH_DAYS` (30) | keep |
| Artifacts | each workflow's retention policy | the policy (`/v1/retention`) | keep |
| Datasets and listings | no limit | — | until the owner deletes them or the account is purged |
| Battery ledger | indefinite, kept after purge | — | a fixed period once there is a legal basis to keep it (it is not a financial record while no money is charged) |
| Studio and staff audit logs | indefinite | — | a fixed period (for example 2 years), then delete or anonymise |
| Abuse reports | indefinite, kept after the reporter's purge | — | anonymise the reporter at purge |
| Admin sessions | abandoned rows kept | — | delete on expiry (scheduled cleanup) |
| Expired CLI tokens | rows kept | — | delete after expiry |
| Railway stdout logs (IPs, user agents) | Railway's retention, unknown | — | set and state a period; confirm with Railway |
| Monitor logs / metrics | 7 / 30 days | — | keep |
| Backups | every 6 h; all for 48 h, then daily for 14 days, then weekly for 8 weeks (M6, §2.7) | `QSTUDIO_BACKUP_KEEP_ALL_HOURS`, `_DAILY_DAYS`, `_WEEKLY_WEEKS` | state the period (at most 9 weeks); a deleted account leaves backups when they age out |
| Supabase Auth user after purge | stays until staff delete it by hand | — | delete in the same step as the purge |

## 5. Account deletion as implemented

There is **no self-service deletion**. A person cannot delete their own account from Studio's interface or API
(register A19). The path is through staff:

1. The person writes to support (`QSTUDIO_SUPPORT_EMAIL`; the mailbox must exist before launch).
2. A staff member with the super-admin role requests deletion in Qaulium Admin, with a reason and a fresh
   authenticator code (`ADM/admin/actions.py:113-116`).
3. **Four-eyes:** a second super admin must approve; self-approval is refused (`ADM/admin/actions.py:105-177`;
   on by default, `ADMIN_APPROVAL_DELETE`).
4. Qaulium Admin calls `admin_contract.request_account_deletion` with a grace period of 0 to 365 days; the form
   defaults to **30 days** (`ADM/admin/actions.py:192-193`). The account becomes "scheduled for deletion"; its
   runs are cancelled (`account_enforcer.py:34-56`) and every request is refused with the date and the support
   address (`auth.py:188-189`). Staff can restore it during the grace period.
5. After the date, the scheduler purges it (`account_enforcer.py:115-198`):
   - orgs where the person is the **only member**: deployed resources are torn down, bucket objects under
     `blobs/<org>/` and `results/<org>/` are deleted, then every row carrying that org's id, then the org;
   - orgs **shared with others**: only the membership and the person's own rows in these tables are deleted:
     chats, notes, snippets, settings, profile, CLI tokens, WebSocket tickets, battery alerts, Aiden short-term
     facts and episodes, forks. **Their other content in a shared org stays with that org** (runs, datasets,
     listings, proposals, usage);
   - then the invite, the status row and the user row are deleted, and a tombstone with the user id and the
     Supabase subject is written.
6. **Kept after purge:** the battery ledger, its periods and reconciliation checkpoints, `platform_audit` (which
   since M6 records the purge itself: `account.purge`), `admin_contract_audit`, the tombstone, Qaulium Admin's audit
   log, abuse reports the person filed, and backups until they expire (§2.7: at most 9 weeks). Since M6 the purge
   also removes the org's unfinished upload chunks (`uploads/<org>/`, DAT-14).
7. **Fixed (DAT-13, 2026-11-09):** in shared orgs, the person's chat messages are now purged with their chats.
8. **The Supabase identity (email, consent record) is not deleted automatically.** A staff member must press
   "Delete Auth user" in Qaulium Admin, which calls Supabase and records `confirm_auth_deleted`
   (`ADM/admin/actions.py:234-238`).

No export of a person's whole account exists (only Aiden memory, §2.3).

## 6. Cookies and browser storage used by the web app

Studio sets **no cookies** for sign-in: the API uses a bearer token sent in a header (`hardening.py:390`). Caddy
sets no cookies. Google Fonts is a third-party request (IP address), not a cookie we set.

| Kind | Name | What it holds | Purpose | Essential? |
|---|---|---|---|---|
| localStorage | `qstudio.supabase.auth` | the Supabase session: access and refresh tokens, the user's email and metadata (`frontend/src/lib/supabase.ts:90`) | stay signed in | yes |
| localStorage | `qstudio.auth.v1` | token, email, org (only in non-Supabase sign-in modes) (`frontend/src/lib/auth.ts:14`) | stay signed in | yes |
| localStorage | `qstudio.auth.org.v1` | active org id | remember the workspace | yes |
| localStorage | `qstudio.cache.v2.<projectId>` | an offline copy of a project's workflows and documents (`frontend/src/hooks/use-workspace.ts:101-112`) | speed and offline editing | functional |
| localStorage | `qstudio.projects.v1[:<user id>]`, `qstudio.project.<id>.v1`, `qstudio.workflows.v1`, `qstudio.import.v1:<user id>`, `qstudio.triage.v1:<user id>` | older local projects and their import progress | migrating local drafts | functional |
| localStorage | `qstudio.upload:<file name>:<size>:<modified>` | resume state of an upload; **the key contains the file name** | resumable uploads | functional |
| localStorage | `qstudio.theme`, `qstudio.nodeStyle`, `qstudio.assistant.mode`, `qstudio.assistant.panel`, `qstudio.notebook.outline`, `qstudio.rail.<workflowId>`, `qstudio.workflow-sort`, `qstudio.commands.recent`, `qstudio.flamebot.v2`, `qstudio.mascot-photosafe` | display preferences and recent commands | preferences | functional |
| sessionStorage | `qstudio.assistant.chat-id` | the open Aiden chat | continuity in a tab | functional |
| sessionStorage | `qstudio.aiden-arrived` | a flag | one-time animation | functional |
| sessionStorage | `qstudio.pending-consent` | the Terms and Privacy URLs during a Google sign-up (`frontend/src/components/auth/auth-screen.tsx:1058`) | carry consent across the Google redirect | yes |
| Cookie (only for a Compute service, which is off in production) | `qs_sticky` | an HMAC of the chosen replica; HttpOnly, SameSite=Lax, Secure | routing | n/a in production |
| Cookie (Qaulium Admin, staff only) | `__Host-qa_session` | a random session id; HttpOnly, Secure, SameSite=Strict | staff sign-in | yes |

No IndexedDB, no analytics or advertising storage. Browser storage is not cleared by the account purge; signing
out clears the session keys.

## 7. Consent mechanism

- **Settings.** `TERMS_URL` and `PRIVACY_URL` (https) on the `api` service. Production **refuses to start** with
  sign-up open unless both are set (`legal.py:50-63`); `QSTUDIO_SIGNUP_ENABLED=off` closes sign-up while
  existing accounts still sign in.
- **What the person sees.** The sign-up form (email) and a "One more step" screen after a first Google sign-in
  show both links and a box that must be ticked.
- **What is recorded.** In the person's Supabase user metadata:
  `terms_accepted = {"terms_url": <TERMS_URL>, "privacy_url": <PRIVACY_URL>, "at": <ISO time>}`.
  - The time comes from the **browser's clock**.
  - There is **no version number**: the URL is the version, so a new version needs a new URL.
  - Studio's own database keeps **no copy**.
  - The person can technically rewrite their own metadata (Supabase lets a signed-in user update it).
- **What the server checks.** When an account is **first created**, the server requires `terms_accepted` with
  both URLs equal to the current settings and a time present; otherwise it refuses with `consent_required`
  (`auth.py:233-238`, `legal.py:38-47`). Tests: `test_a_new_account_needs_consent_to_the_current_documents`,
  `test_existing_accounts_are_not_asked_again`, `test_closed_sign_ups_refuse_new_accounts_only`,
  `test_production_refuses_open_sign_up_without_terms_and_privacy` (`tests/unit/test_supabase_auth.py`).
- **Existing accounts are not asked again** when the documents change (`legal.py:11`).
- **No separate consent** is asked for Aiden sending text to Groq, for Google Fonts, or for marketing (there is
  no marketing email).

## 8. Open questions for the lawyer

1. **Roles.** Is Qaulium AI the controller for account data and a processor for the content customers upload
   and the circuits they run? Do business customers need a data processing agreement?
2. **Sub-processors.** Supabase, Groq, Railway, Google (sign-in and Fonts), IBM Quantum (on the customer's own
   key), the SMTP provider (not chosen). How should they be listed, and is IBM a sub-processor when the customer
   uses their own IBM account?
3. **International transfers.** Groq, Railway's US region and Google are in the United States. Which transfer
   mechanism should the policy name, and should EU customers get an EU region?
4. **Aiden.** Is the current notice enough, or must people opt in before their chat text (which may include
   personal data) goes to Groq? Should Aiden be off by default for orgs?
5. **Consent record.** Is a browser-timestamped entry in Supabase metadata, with the URL as version, an adequate
   record? Should Studio keep its own immutable copy with a server time and a version? Must existing users
   re-accept when the documents change?
6. **Retention periods.** What periods should apply to runs, Aiden chats, audit logs, the battery ledger (which
   is not a money record while no money is charged: batteries are spent, nothing is paid), web logs with IP addresses, and backups (§4)?
7. **Right to erasure.** Is staff-mediated deletion with a 30-day default grace period acceptable, or is
   self-service deletion required at launch? What about content a person created in an org shared with others,
   which stays with that org today?
8. **Right of access and portability.** Only Aiden memory can be exported. Is an account-wide export required at
   launch?
9. **Audit logs after erasure.** Studio and Qaulium Admin keep audit rows that name a deleted person's user id
   (and staff emails). Is that justified by a legitimate interest, and for how long?
10. **Public email in the marketplace.** A listing can show the publisher's email by default. Should the terms
    cover it, or must the default change before launch (proposed LEG-7)?
11. **Google Fonts.** Is loading fonts from Google acceptable with notice, or should the fonts be self-hosted
    before launch (LEG-2)?
12. **Batteries.** Batteries are spent but no money is charged. What must the terms say so that batteries are
    not read as money, a voucher or a stored-value product? What happens to unused batteries when an account
    closes?
13. **Hardware.** Customers use their own IBM keys. What should the terms say about IBM's own terms, costs IBM
    charges the customer directly, and results from hardware we do not control? (LEG-3)
14. **Claims.** "Verified" labels, fidelity figures and cost estimates appear in the product. What disclaimers
    are needed (LEG-6)?
15. **Uploads.** Uploaded files are checked for archive bombs and unsafe formats but not scanned for malware
    (ClamAV is off). Should the terms say so (SEC-13)?
16. **Licences and export control.** Copyleft components in shipped images, a dataset under a non-commercial
    licence in the repository, trademarks and export control of quantum software are open (LEG-4, LEG-5).
17. **Security contact and disclosure.** `SECURITY.md` promises acknowledgement within 2 working days and names
    `security@qauliumai.com`. Is a safe-harbour statement for good-faith researchers appropriate as written?
18. **Staff data.** Qaulium Admin keeps staff IP addresses and user agents in an audit log that cannot be
    deleted. What notice do staff need?
19. **Children.** There is no age check. Should the terms set a minimum age?
