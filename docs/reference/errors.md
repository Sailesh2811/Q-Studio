# Error codes

> Collected from the server code
> (`backend/qstudio_api/qstudio_api/`). An error with a code answers with a JSON body
> `{"detail": {"code": "…", "message": "…", …}}`; the message says what happened in plain words, and some bodies carry
> more fields (a `hint`, the estimate, the cap's value). Build and validation codes (`errors[].code` from
> `/graphs/*`) are listed in [Troubleshooting](/project/troubleshooting#validation-build-error-codes).

## Not offered on this server

| Code | HTTP | Meaning | What to do |
|---|---|---|---|
| `not_in_this_release` | 404 | The feature is not in this release: instances, "deploy as predictor", the code-import sandbox, Amazon Braket, experimental templates. The body has a `hint` | Nothing: the feature is not in this release ([status](/guide/status)) |
| `not_enabled` | 404 | A deployment-platform service (Storage, Compute, Databases, Functions) is not in this release | Same as above |
| `hardware_disabled` | 503 | Real-hardware runs are not enabled for your organization | Use a simulator, or contact support to enable them ([Hardware runs](/guide/hardware)) |
| `kill_switch` | 503 | The platform's hardware kill switch is on | Use a simulator |
| `kill_switch_org` | 503 | Hardware was switched off for your organization | Use a simulator; ask Qaulium AI support |

## Sign-in and accounts

| Code | HTTP | Meaning | What to do |
|---|---|---|---|
| `email_unverified` | 403 | The email address is not verified yet | Open the link in the verification email |
| `signups_closed` | 403 | New accounts cannot be created on this server now | Sign in with an existing account |
| `consent_required` | 403 | The Terms of Service and Privacy Policy were not accepted | Tick the box on the consent screen ([Sign in](/guide/sign-in)) |
| `mfa_required` | 403 | Two-step sign-in is on and this session did not pass it | Enter the code from your authenticator app |
| `token_signed_out` | 401 | The session was signed out (on this or another device) | Sign in again |
| `token_invalid`, `token_expired`, `token_revoked` | 401 | The token is not valid (a CLI personal access token, or a session token) | Sign in again; for the CLI, `qstudio login` |
| `auth_unavailable` | 503 | The sign-in service (Supabase) did not answer | Try again in a few seconds |
| `session_required` | 403 | This action needs a browser session, not a token | Use the web app |
| `authorization_pending`, `slow_down` | 400 | CLI device sign-in: not approved yet / polling too fast | Approve in the browser; the CLI waits |
| `expired_token`, `access_denied`, `invalid_grant` | 400 | CLI device sign-in expired, was refused or is invalid | Run `qstudio login` again |
| `code_unknown`, `code_used` | 404, 409 | The CLI approval code does not exist or was used | Run `qstudio login` again |

## Batteries and plans

| Code | HTTP | Meaning | What to do |
|---|---|---|---|
| `battery_empty` | 402 | The battery is empty; new runs are refused (cache hits still work) | Wait for the monthly recharge, or ask an admin for a plan or a gift |
| `insufficient` | 402 | Not enough charge for this run's estimate | Same as above, or make the run smaller |
| `budget_reached` | 402 | A monthly budget for the workspace or for you is used up | An org admin raises the budget |
| `plan_limit` | 402 | Your plan does not include this (more qubits, private library items, real-QPU backends, more seats…). The message names the plan that does | Ask for a plan change (staff assign plans) |
| `concurrency` | 429 | Your organization already has as many runs queued or running as its plan allows | Wait for one to finish |
| `confirm_drain` | 409 | The run needs your confirmation of its cost; for a hardware run, your approval of its estimate. The body has the drain and, for hardware, the estimate | Press **Confirm and run** in the Run view |
| `qpu_unpriced` | 402 | The QPU vendor has no price yet, so the run cannot be costed | Use a simulator, or contact support |

No money is ever charged: these codes are about Batteries ([Batteries and plans](/guide/batteries)).

## Hardware runs

| Code | HTTP | Meaning | What to do |
|---|---|---|---|
| `byok_required` | 409 | Your organization has not stored its own IBM key | An org admin stores the org secret `QISKIT_IBM_TOKEN` |
| `cap_shots_per_job` | 422 | More shots than the server allows per QPU job | Lower the shots |
| `cap_user_daily`, `cap_org_daily`, `cap_global_daily` | 429 | Today's QPU seconds for you, your organization or the platform are used up | Wait for the next UTC day |
| `approval_not_user` | 403 | A hardware approval can only come from a person pressing the confirm button | Press the confirm button yourself |
| `approval_invalid` | 403 | The approval does not exist or is not yours | Confirm the run again |
| `approval_mismatch` | 409 | The graph, the settings or the estimate changed since the approval | Confirm the new estimate |
| `approval_expired`, `approval_used` | 409 | The approval expired (15 minutes as shipped) or was already used | Confirm the run again |
| `auth_expired`, `rate_limited`, `maintenance`, `provider_outage`, `result_timeout`, `partial_results`, `job_failed` | (in the run) | IBM-side failures during a run | See [Hardware runs](/guide/hardware#when-something-goes-wrong) |

## Requests

| Code or status | HTTP | Meaning | What to do |
|---|---|---|---|
| `queue_full` | 429 | Studio's run queue is full right now (`scope: platform`), or your organization already holds its fair share of it (`scope: org`: at most half of the slots the other organizations leave, never fewer than 2). Nothing was started or charged. The `Retry-After` header gives the seconds (10 as shipped) | Try again after that long; start fewer runs at once |
| (plain text "too many requests") | 429 | A rate limit per address or per credential (sign-in, runs, deploys, multiphysics). The `Retry-After` header gives the seconds | Wait that long ([limits](/reference/limits)) |
| (no code) | 413 | The request body is larger than the server allows (16 MB for JSON, 64 MB for upload parts as shipped) | Send less, or upload in parts |
| `idempotency_key_reused` | 422 | The `Idempotency-Key` header was used for a different request | Use a new key for a new request |
| `idempotency_in_progress` | 409 | The first request with this key is still being handled | Retry shortly; you get the first request's answer |
| `/readyz` 503 | 503 | The server is not ready or is draining (shutting down) | Retry; another instance takes the request |

## Deployment platform

Storage, Compute, Databases, Functions and instances are not in this release: their routes answer `not_enabled` or
`not_in_this_release`.
