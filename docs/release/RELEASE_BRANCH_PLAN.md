# Release branch plan (Phase 2.5)

Two **independent** repositories. They are never merged into each other: no merge, cherry-pick, subtree,
submodule, symlink, shared package or copied code (rule S2). The only link is the versioned data contract
(admin contract **2.0.0**), which each side implements on its own; both repositories' separation checks fail on any
reference to the other's code.

Nothing here has been pushed. The owner runs every remote command; see `PUSH_PLAN.md`.

## Qaulium Studio (`qstudio/`, remote `origin` = the Studio GitHub repository)

| Ref | Where it is | Notes |
|---|---|---|
| `origin/main` | `4ed4814` | last pushed state (Phase 1.11) |
| `main` (local) | `fe4b980` | fast-forwarded in Phase 2.5 Step A (153 commits ahead of `origin/main`, 0 behind) |
| `phase2-4-complete` (tag, local) | `fe4b980` | annotated; message lists the three known bugs fixed on `release-hardening` |
| `backup/pre-merge-20261109` (tag, local) | `b33d1d8` | `main` before Step A |
| `v0.9.0-beta.1` (tag, local) | `b33d1d8` | Phase 1.12 seal, never pushed |
| `release-hardening` | worktree `qstudio-rh` | Phase 2.5; `main` is its ancestor, so Step B is a fast-forward unless `main` moves |

The chain merged into `main` so far: `release/phase1` → `phase2` → `phase2-1-aiden` → `phase2-2` → `phase2-3` (all but
its last commit, whose content is already in `phase2-4`) → `phase2-4`. Branches outside the chain stay listed and
unmerged (`MERGE_PLAN.md`): `phase2-3`'s extra commit `6083409` (content already present) and three
`worktree-agent-*` branches from Phase 2.3 (their work landed through other commits).

### Step B (after go/no-go only)

Run in a temporary worktree, never in a shared checkout:

```bash
git -C qstudio tag backup/pre-merge-<date> main
git -C qstudio worktree add ../qstudio-merge main
cd ../qstudio-merge
git merge --ff-only release-hardening          # stop and report if this is not a fast-forward
scripts/release_check.sh                       # the full list, slow suite and end-to-end included
python scripts/check_admin_separation.py --check   # S2: no Qaulium Admin code in the tree
git diff --stat <old main> HEAD                # compare with the prediction recorded in MERGE_PLAN.md
cd - && git -C qstudio worktree remove ../qstudio-merge
```

The release-candidate tag is created **only after the owner approves its name** (the release notes draft says
"release candidate (name to be approved by the owner)").

## Qaulium Admin (`qualium-admin/`, no remote configured on this machine)

| Ref | Where it is | Notes |
|---|---|---|
| `main` | `365bc14` | Phase 2.2–2.3 |
| `release-hardening` | worktree `qualium-admin-rh`, 8 commits on `main` | naming, contract 2.0.0, sign-off lock, proxy trust, attack-test fixes, supply chain, docs |

Its own Step B: in a temporary worktree of the admin repository, fast-forward `main` to `release-hardening`, run
its `make release-check` (with PostgreSQL), tag with a name the owner approves. The directory and the remote keep
the old spelling until the owner renames them (owner action; `NAMING.md`).

## Contract lockstep

Studio `release-hardening` generates `contracts/admin_contract_v2.sql` (contract 2.0.0, role
`qaulium_admin_contract` with a rename guard). Qaulium Admin `release-hardening` vendors the same file (its
sha256 is pinned in its `CONTRACT.md`) and refuses to start against any other version. Deploy order: Studio's
release step (which applies the contract) first, then Qaulium Admin. The role rename is applied only to databases
the owner chooses (never to a shared development database by an agent).
