# Security policy: Qaulium Studio

## Reporting a vulnerability

Email **security@qauliumai.com** (a hosted Studio shows its own address, `QSTUDIO_SECURITY_CONTACT_EMAIL`, at
`GET /health` under `contacts`). Please include what you found, how to reproduce it, and what it affects. Do
not open a public issue, and do not access other people's data or degrade the service while testing.

What happens next:

| Step | When |
|---|---|
| We confirm we received the report | within 2 working days |
| We give a first assessment and a severity | within 5 working days |
| We tell you when it is fixed, and credit you if you want | when the fix ships |

We will not pursue anyone who reports in good faith and follows this page.

> The mailbox must exist and be monitored before any public launch (docs/release/CLOUD_CONFIG_CHECKLIST.md).

## Severity and fix times

Severity follows CVSS 3.1, adjusted for how Studio is deployed. Target times from confirmation to a fix
available for deployment:

| Severity | Examples | Target |
|---|---|---|
| Critical | cross-tenant data access, remote code execution outside the sandbox, spend on someone else's account or credentials | 2 days |
| High | authentication or authorization bypass within a tenant, stored XSS, secret disclosure | 7 days |
| Medium | denial of service by one user, information disclosure without secrets | 30 days |
| Low | hardening gaps without a demonstrated impact | next release |

## Supported versions

Only the latest release receives security fixes. Releases are listed in `CHANGELOG.md`.

## Dependency updates

Python and JavaScript dependencies are locked (`uv.lock`, `frontend/package-lock.json`). CI audits them on
every change (`pip-audit`, `npm audit`), scans images (Trivy) and scans the whole git history for secrets
(gitleaks; `scripts/check_secrets.py`). Locked versions are reviewed at least monthly, and at once for a
published vulnerability that affects Studio.

## Scope of the sign-off

Public URLs and the Qaulium Admin application stay locked until a named reviewer signs
`docs/SECURITY_SIGNOFF.md` (see `docs/release/SECURITY_SIGNOFF_PACKAGE.md`).
