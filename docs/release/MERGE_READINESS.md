# Merge readiness (Phase 2.5)

Two independent repositories (rule S2): nothing is merged between them. Each has its own Step B, after the owner's
go/no-go (`GO_NO_GO.md`). Plans and commands: `RELEASE_BRANCH_PLAN.md`; pushing: `PUSH_PLAN.md`.

## Qaulium Studio: `release-hardening` → `main`

| Check | State |
|---|---|
| Fast-forward possible | yes: `main` (`fe4b980`, tag `phase2-4-complete`) is an ancestor of `release-hardening` |
| Branches merged into `release-hardening` | naming, hardware (M3), closures (M2), docs (threat model, sign-off package, services, legal inputs), queue and data (M1), Aiden approvals (M4), services (M5), backups (M6), observability (M7) and the owner's follow-ups, documentation (M8), polish (M9) |
| Merge conflicts met while merging | only generated or shared documents (ENVIRONMENT.md, registers, SERVICES.md); resolved and regenerated; code merge fixes recorded in the merge commits (loop heartbeats for M6 jobs; test fixtures for closed OIDC; lease-dependent test) |
| Local gate on the merged branch | backend 3954 passed / 0 failed; frontend and docs pass (`GO_NO_GO.md`) |
| Not yet run on the final commit | slow acceptance suite, end-to-end, Docker-only gates |
| Separation (S2) | `scripts/check_admin_separation.py --check`: 0 references |
| Secrets | `scripts/check_secrets.py --check`: only the revoked-key fingerprint and reviewed test fakes are allow-listed |
| Other sessions' work | the main checkout's uncommitted files (another session's) are not part of any merge |

Branches outside the chain stay unmerged unless the owner decides otherwise: `phase2-3`'s last commit (content
already present) and three Phase 2.3 `worktree-agent-*` branches (`MERGE_PLAN.md`).

## Qaulium Admin: `release-hardening` → `main` (its own repository)

| Check | State |
|---|---|
| Commits on `release-hardening` | 8 (naming, contract 2.0.0, sign-off lock, proxy trust, attack-test fixes, deployment as code, supply chain, docs, separation) |
| Its gate (`make release-check`) | 188 passed / 1 skipped with a local PostgreSQL; INCOMPLETE overall because the dependency audit (network) and the image build (Docker) did not run |
| Contract | vendors Studio's `contracts/admin_contract_v2.sql` (sha256 pinned in its `CONTRACT.md`); refuses any other version |
| Remote | none configured on this machine; the owner creates the repository (`PUSH_PLAN.md`) |

## Deploy order

Studio's release step first (it applies admin contract 2.0.0, including the guarded role rename), then Qaulium
Admin. The rename is applied only to databases the owner chooses.
