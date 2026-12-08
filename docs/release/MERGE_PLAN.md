# Merge plan: Studio branch chain into `main` (local only)

Written 2026-11-09T12:48Z. Authorized by the owner (answer Q12). Studio repository only: Qaulium Admin is a separate repository and is never part of this merge (rule S2). Nothing is pushed.

## Worktrees

```
/home/hari/QauliumAI/Development/Studio/qstudio                                           fe4b980 [phase2-4]
/home/hari/QauliumAI/Development/Studio/qstudio-rh                                        10bf2cc [release-hardening]
/home/hari/QauliumAI/Development/Studio/qstudio/.claude/worktrees/agent-a320acc4aa902ad9c 8287b73 [worktree-agent-a320acc4aa902ad9c]
/home/hari/QauliumAI/Development/Studio/qstudio/.claude/worktrees/agent-a603daed8676d2b19 1474f11 [worktree-agent-a603daed8676d2b19]
/home/hari/QauliumAI/Development/Studio/qstudio/.claude/worktrees/agent-aa786d8fd82119e46 309a8c7 [worktree-agent-aa786d8fd82119e46]
```

`main` is not checked out in any worktree. The main checkout (`qstudio/`, on `phase2-4`) has uncommitted files from another session (`assistant/prompt.py`, `evals/aiden/budgets.yaml`, `tests/unit/test_assistant_v2.py`, `prompt.txt`); they are not commits and are not touched.

## Branches not merged into `main` (`b33d1d8`)

| Branch | Commits not in main | Last commit | Author | In the chain? |
|---|---|---|---|---|
| `phase2` | 76 | 2026-11-02 18:11:42 +0530 | Nandhan Golla | yes: ancestor of `fe4b980` |
| `phase2-1-aiden` | 91 | 2026-11-03 11:45:47 +0530 | Nandhan Golla | yes: ancestor of `fe4b980` |
| `phase2-2` | 119 | 2026-11-04 03:36:36 +0530 | Nandhan Golla | yes: ancestor of `fe4b980` |
| `phase2-3` | 138 | 2026-11-04 21:58:03 +0530 | Nandhan Golla | **no**: 1 commit(s) not in `fe4b980` |
| `phase2-4` | 153 | 2026-11-09 17:29:25 +0530 | Nandhan Golla | yes: ancestor of `fe4b980` |
| `release-hardening` | 154 | 2026-11-09 17:57:06 +0530 | Nandhan Golla | **no**: 1 commit(s) not in `fe4b980` |
| `release/phase1` | 14 | 2026-10-30 20:16:22 +0530 | Nandhan Golla | yes: ancestor of `fe4b980` |
| `worktree-agent-a320acc4aa902ad9c` | 122 | 2026-11-04 13:00:47 +0530 | Nandhan Golla | **no**: 1 commit(s) not in `fe4b980` |
| `worktree-agent-a603daed8676d2b19` | 122 | 2026-11-04 12:51:43 +0530 | Nandhan Golla | **no**: 1 commit(s) not in `fe4b980` |
| `worktree-agent-aa786d8fd82119e46` | 122 | 2026-11-04 12:54:32 +0530 | Nandhan Golla | **no**: 1 commit(s) not in `fe4b980` |

`release-hardening` is this phase's branch; it is merged only in Step B.

### Branches with commits outside the chain (listed, not merged)

| Branch | Commit | What it is | Decision |
|---|---|---|---|
| `phase2-3` | `6083409` Regenerate the API reference (dev sign-in's local option) | `phase2-4` was cut from `cff481d` before this commit. `fe4b980` already has the same content in `docs/reference/api.md` (the `local` field), regenerated independently. | Not merged; nothing is lost. |
| `worktree-agent-a320acc4aa902ad9c` | `8287b73` M6 error control library | A sub-agent branch from Phase 2.3; the work landed in `phase2-3` through other commits. | Not merged; owner approval needed to merge or delete. |
| `worktree-agent-a603daed8676d2b19` | `1474f11` M4 provenance bundles | Same. | Same. |
| `worktree-agent-aa786d8fd82119e46` | `309a8c7` M5 Device Profiles library | Same. | Same. |

## Step A (now): `main` → `fe4b980`

`main` is an ancestor of `fe4b980`, so this is a **fast-forward** (no merge commit). Predicted result: 153 commits, `git diff --stat main fe4b980` = 974 files changed, 178,637 insertions, 13,504 deletions.

1. Backup tag `backup/pre-merge-20261109` at `b33d1d8`.
2. Temporary worktree `../qstudio-merge` on `main`; `git merge --ff-only fe4b980`.
3. Full suite in that worktree (own `.venv`, niced, 2 threads, throwaway `QSTUDIO_DB`): backend including slow tests, the frontend CI list, every `--check` script.
4. S2 check: no Qaulium Admin code in the tree.
5. Tag `phase2-4-complete`; remove the temporary worktree.

## Step B (after go/no-go only)

Merge `release-hardening` into `main` in a temporary worktree, with a backup tag first; rerun everything; tag the release candidate only after the owner approves the tag name. No push: see `PUSH_PLAN.md`.

## Result of Step A (2026-11-09)

- `backup/pre-merge-20261109` → `b33d1d8` (the old `main`).
- `main` fast-forwarded to `fe4b980` in the temporary worktree `../qstudio-merge`: 153 commits, 974 files changed,
  178,637 insertions, 13,504 deletions, exactly as predicted. No merge commit.
- S2 check (`scripts/check_admin_separation.py --check`): passed; no Qaulium Admin code in the tree.
- Gate run on `fe4b980`:

| Gate | Result |
|---|---|
| Checks (mocks, providers, service key, separation, banned names, drift, component docs, schemas, register*, version, env, Aiden fixtures, NOTICE) | pass, except the register (*) |
| Frozen contracts | OpenAPI snapshot stale (additive: dev sign-in `local`); fixed on release-hardening `ccfb058` |
| Backend fast suite | 3518 passed, 12 failed |
| Backend slow suite | 281 passed, 13 failed |
| Middleware cold overhead | 1418 ms vs 1272 ms limit, under heavy load (legacy 1434 ms at the same time); re-measure idle |
| Frontend type-check, lint, tests (519), build | pass |
| PostgreSQL contracts, platform suite | not run (Docker off, owner's choice) |

All 25 test failures come from three bugs, each fixed on `release-hardening` with a regression test: the
environment-dependent backends page (`ec79e6a`), the release docs citing a file no clean checkout has (`3a62595`),
and a same-bytes dataset upload reusing a lost blob (`8ec083e`). `main` itself is left at `fe4b980`.

- Tag `phase2-4-complete` on `fe4b980` (annotated; the message lists the above), by the owner's choice.
- The temporary worktree was removed afterwards. Nothing was pushed.
