# Incident: Groq API key exposed in git history (KI-SEC-1)

| | |
|---|---|
| Status | **Open: waiting for the owner to revoke the key** |
| Severity | P0 (credential exposure; the history is on a remote) |
| Opened | 2026-10-26 (exposure); recorded 2026-11-09 |
| Key | A Groq API key: 56 characters, prefix `gsk_`, ending `…dvJf`. **The value is not written anywhere in this document.** |
| Treat as | **Compromised.** Do not use it anywhere, in any environment. |

## What happened

The file `backend/qroq.api` (a misspelling of "groq") was committed with a live Groq API key in commit `c74b312` ("Modified", 2026-10-26). It was untracked and added to `.gitignore` (`*.api`) in `fe6e5b9` (2026-11-06), but it remains in the history of every branch cut after 2026-10-26.

## Where it appears (scanned 2026-11-09)

| Place | Result |
|---|---|
| Commits whose content contains the key (`git log --all -S`) | `c74b312` (added), `fe6e5b9` (removed). No others. |
| Local branches containing `c74b312` | `main`, `phase2`, `phase2-1-aiden`, `phase2-2`, `phase2-3`, `phase2-4`, `release-hardening`, `release/phase1`, and three old `worktree-agent-*` branches |
| Tags containing it | `v0.9.0-beta.1`, `backup/pre-merge-20261109` |
| **Remote branches containing it** | `origin/main`, `origin/phase2`, `origin/release/phase1`: **the key has been pushed** and must be assumed seen |
| Working trees (`qstudio`, `qstudio-rh`, `qstudio-merge`, `qualium-admin`, excluding `.git`, `node_modules` and `.venv`) | not present |
| Data directories (`~/.qstudio`, `~/.qstudio-rh`) including logs, run records and artifacts | not present |
| The current `qstudio/.env` | holds a **different** key (not this one) |
| Other Groq keys anywhere in history | none (only this one) |
| Admin repository history | no secrets found (gitleaks 8.28.0, all refs) |

## Full-history scan for other secrets

gitleaks 8.28.0 (MIT licence), all refs, 274 commits, 34.9 MB. It found 15 hits:

| Hits | What they are | Verdict |
|---|---|---|
| 1 | `backend/qroq.api`: this incident | real, covered here |
| 14 | Deliberate fakes in tests of redaction and secret scanning: `tests/unit/test_provenance.py` (`FAKE_PAT`, `"sk-" + "Zz9" * 10`), `test_aiden_gateway.py` (fake bearer token and secret), `railwaykit.py` (`rw-test` token), `test_monitor_core.py` and `test_monitor_api.py` (log-redaction inputs), `test_storage_sigv4.py` (an assertion line), `docs/guide/self-host.md` (prose matched by a generic rule) | false positives, allow-listed by fingerprint in `.gitleaks.toml` with this document as the reason |

## Actions

| # | Action | Owner | Status |
|---|---|---|---|
| 1 | Revoke the key in the Groq console | Owner | **pending** |
| 2 | Verify the revoked key no longer works: one unauthenticated-cost call to the models list endpoint with the old key must return 401. The script reads the key from history into memory and never prints it: `scripts/verify_key_revoked.sh` | Claude, after (1) | pending |
| 3 | Create new keys: **one per environment** (development, staging, production), each with a spending limit set in the Groq console, supplied only through the environment (`GROQ_API_KEY`) | Owner | pending |
| 4 | Secret scanning in pre-commit and in CI (gitleaks, pinned version, checksum verified), plus `scripts/check_secrets.py` in `make release-check` | Claude | done in this phase (see `PUSH_PLAN.md`) |
| 5 | History rewrite to remove the blob | Owner decision | **not done.** No history rewrite or force-push without the owner's approval. Revocation (1) makes the exposed value useless, so rewriting is optional. |

## Before any push

`PUSH_PLAN.md` requires a full-history scan in which the only real finding is this key, allow-listed by its fingerprint with a reference to this document, **and** the owner's confirmation that action (1) is done.
