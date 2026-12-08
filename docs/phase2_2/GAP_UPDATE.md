# Phase 2.2: what it closed and what it opened

This update to the "not covered" register (`docs/release/NOT_COVERED_REGISTER.md`) covers branch `phase2-2`. The
register rows it changed are A18, A19 and X01. The cloud checklist gained steps 3a, 3b and 19a.

## Closed or narrowed

| Item | Before | Now | Evidence |
|---|---|---|---|
| Real sign-in (A17/X01) | Pasted OIDC tokens, no refresh | Supabase sign-in in the browser: PKCE, refresh, verification, reset, sign out everywhere; tokens verified locally against the project's JWKS | `backend/qstudio_api/qstudio_api/supabase_auth.py`, `frontend/src/components/auth/auth-screen.tsx`, `tests/unit/test_supabase_auth.py` |
| MFA (A18) | Not built | Optional TOTP for customers, enforced server-side once enrolled; mandatory TOTP for staff in the admin app | `tests/unit/test_supabase_auth.py`, admin repo `tests/test_auth.py` |
| Account states | None | active / pending / suspended / deletion scheduled, enforced on every request within 5 s; runs of suspended accounts stop | `backend/qstudio_api/qstudio_api/account_enforcer.py`, `tests/unit/test_account_purge.py` |
| Account deletion (A19) | Not built | Scheduled through the admin contract; purged after the grace period (infrastructure first, ledger kept) | `tests/unit/test_account_purge.py`, `tests/unit/test_admin_contract.py` |
| Tokens in socket URLs | The token rode in `?token=` | Single-use, path-bound, 30-second tickets (`POST /auth/ws-ticket`); `?token=` accepted for one more release | `tests/unit/test_ws_tickets.py` |
| CLI credentials | Plain JSON file | OS keychain only; device-flow sign-in with revocable personal access tokens | `backend/qstudio_cli/qstudio_cli/credentials.py`, `tests/unit/test_cli_auth.py` |
| Admin controls | `QSTUDIO_ADMINS` email list | A separate admin app with RBAC, audit, four-eyes, metadata-only contract | `docs/architecture/ADMIN_CONTRACT.md`, the admin repository |
| Verified quantum components | Templates only | 47 components (Tier 1 and Tier 2), each with provenance, a stated tolerance and an acceptance check; 46 verified, quantum PCA experimental; one template per Tier 1 component | `docs/components/CATALOG.md`, `tests/acceptance/test_components.py` |
| Marketplace datasets | Eight CSV seeds | 13 hosted datasets (licences re-read at the source), 10 link-out cards with a size-capped, checksummed import from the source, 7 Qaulium AI-generated datasets (CC BY 4.0) reproducing byte for byte | `docs/datasets/CATALOG.md`, `docs/datasets/LICENSES.md` |

## Opened (new work or decisions)

| Item | Who acts | What |
|---|---|---|
| Supabase production setup | User | Create the customer and staff projects; the settings in checklist steps 3a and 19a |
| Email provider for Supabase | User, provider | Custom SMTP on both projects; the built-in mailer reaches only the project's team |
| Hosted end-to-end runs | User, engineering | `pytest -m supabase_e2e` (Studio) and `-m staff_e2e` (admin) need the dev projects' keys; not run yet |
| Admin app deployment | User | Its own Railway service, unexposed until the security sign-off; bootstrap of the first super admin |
| Human security review of both apps | Security reviewer | Studio's login changes and the admin app (CSP, CSRF, RBAC, contract role) before any public URL (A46) |
| CAPTCHA | User | Not wired: the widgets need a third-party script on the sign-in page. Decide whether to accept that |
| Generic OIDC redirect flow | Engineering | Only the Supabase mode has a browser flow |
| Self-service deletion and data export | User (policy), engineering | Deletion is admin-initiated only |
| Personal access token scopes | Engineering | One scope (`full`) in this release |
| Component Verified mark in the UI | Engineering | CI writes `component-verification.json` (bound to each manifest's sha256); the node catalogue does not show the mark yet |
| Not built in Part C | Engineering | ModExp; PennyLane particle-conserving U1/U2; BBQRAM and unary-iteration QROM; qubitization as its own component; complex FABLE; density-matrix exponentiation for quantum PCA |
| Link-out imports | User, engineering | No link-out offers a one-click import yet: none has a verified, table-shaped file under the cap. Imports run in the API's thread pool, not the run worker |
| Generated datasets' lineage | Engineering | Lineage (config, seed, versions, checksums) is on each card; the datasets are not yet tied to a recorded Studio run artifact |
| Licence and IP review | Lawyer | The licences of hosted datasets were read at the source (`docs/datasets/LICENSES.md`); CC BY-SA, no-licence and conflicting cases are link-out or omitted. A lawyer may want to confirm before public launch |
