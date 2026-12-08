# Phase 2.4: merge readiness (Part 0)

> **Design record.** QEC and Node Forge, planned for Phase 2.4, are **not in this release**: they were never built. What ships: [What is in this release](/guide/status).

Nothing has been pushed or merged into `main`.

## Branch chain

`main` ← `phase2-3` (Phase 2.3 middleware, follow-ups, login) ← `phase2-4` (Part 0 below).

| commit | what |
|---|---|
| `2f4ae05` | S0 and S1 to warn; a late-bound stage is a note, not a warning; the A/B gate's default is asserted on |
| `a4dba7f` | replay `--ids`, `--physics-only`, `--report`; the equivalence timeout comes from the environment |
| `e3049ee` | `docs/phase2_4/PLAN.md` and `EVIDENCE_LEDGER.md` (awaiting approval) |
| `9f7d192` | the regenerated API reference (the same content as `6083409` on `phase2-3`) |
| (this commit) | the sweep-point cache is cleared between hosts; PROMOTION.md results; this file |

`phase2-4` contains all of `phase2-3`, so moving to it loses nothing.

## State

- S0 and S1 are in warn. S4 and S6 stay in observe (the comparisons did not finish; see `docs/middleware/PROMOTION.md`). S2, S3 and S5 stay in observe.
- Parts A–C are not built: they wait for approval of `PLAN.md` and answers to Q1–Q6.
- Tests: the 54 fast middleware equivalence tests pass.

## Commands for you (when you choose)

```bash
git switch main
git merge --no-ff phase2-4      # brings in phase2-3 and phase2-4
git push origin main            # only when you decide to
```
