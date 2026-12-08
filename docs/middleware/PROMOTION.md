# Stage promotion evidence

Measured 2026-11-04 by `scripts/promotion_evidence.py` (generated; do not edit) on 50 checked run(s) of the
bundled templates under the middleware host (physics templates left out). Nothing was promoted: promotion
changes `config/middleware.yaml` and needs approval and zero false positives (PLAN.md §15 C2).

The templates are known-good. In an `observe` stage, `failed` is what `enforce` would have blocked and
`warned` is what `warn` would have shown. Each finding is listed below to judge: a real problem in a
template is a fix to the template; anything else is a false positive that rules promotion out.

## Per stage

| stage | mode now | passed | skipped | warned |
|---|---|---|---|---|
| s0_spec | observe | 50 | 0 | 0 |
| s1_gates | observe | 45 | 0 | 5 |
| s2_load | observe | 0 | 50 | 0 |
| s3_compress | observe | 0 | 50 | 0 |
| s4_compile | observe | 50 | 0 | 0 |
| s5_suppress | observe | 0 | 50 | 0 |
| s6_bounds | observe | 50 | 0 | 0 |
| s7_execute | enforce | 50 | 0 | 0 |
| s8_post | observe | 0 | 50 | 0 |
| s8_post (after the run) | observe | 40 | 10 | 0 |
| s9_provenance | observe | 0 | 50 | 0 |

## Runs that did not succeed

None.

## Findings (failed or warned, by stage)

| stage | mode | template | backend | status | check | message |
|---|---|---|---|---|---|---|
| s1_gates | observe | bitstring-bridge | aer_shots | warning | late_bound | Stage s1 depends on upstream results; its gates are checked at run time. |
| s1_gates | observe | qml-qaoa-grover | aer_shots | warning | late_bound | Stage s1 depends on upstream results; its gates are checked at run time. |
| s1_gates | observe | qml-rule-search | aer_shots | warning | late_bound | Stage s2 depends on upstream results; its gates are checked at run time. |
| s1_gates | observe | qml-train-run | aer_shots | warning | late_bound | Stage s1 depends on upstream results; its gates are checked at run time. |
| s1_gates | observe | vqc-grover | aer_shots | warning | late_bound | Stage s2 depends on upstream results; its gates are checked at run time. |

## Phase 2.4 §0.3.2: the missing comparisons (2026-11-05)

Run one heavy job at a time, niced, ≤2 threads, on throwaway databases (`scripts/middleware_equivalence.py`).

| comparison | result |
|---|---|
| `mp-heater-placement` (4 h limit) | finished in 1 h 58 min. 18 differences, **all cache state**: the second host served the first host's sweep points from the point cache (`computed: 79 vs 0`, `220 vs 0`, and the record sizes that differ by one byte per point for the `cached` flag). No physics value differed. Cause: `no_cache` keeps the sweep-point cache on purpose, and the harness did not clear it between hosts. Fixed: `cold()` now empties the throwaway store's `sweep_points`. The 54 fast equivalence tests pass after the fix. |
| the 11 runs that timed out at 600 s | 1 of 11 replayed: identical (137 s). Stopped at the user's request on run 2; 10 left. |
| the 28 multiphysics runs | not started (stopped at the user's request). |

**Decision:** S4 and S6 **stay in observe**. Their promotion to warn needs these comparisons to finish with zero differences, and they have not. To resume:

```bash
QSTUDIO_EQUIVALENCE_PHYSICS=1 QSTUDIO_EQUIVALENCE_TIMEOUT=14400 nice -n 10 uv run --offline pytest tests/acceptance/test_middleware_equivalence.py -m slow -q -p no:randomly -k mp-heater-placement
nice -n 10 uv run --offline python scripts/middleware_equivalence.py --replay ~/.qstudio/runs.db --ids timedout_ids.json --run-timeout 3600 --report timedout.json
nice -n 10 uv run --offline python scripts/middleware_equivalence.py --replay ~/.qstudio/runs.db --physics-only --run-timeout 14400 --report physics.json
```
