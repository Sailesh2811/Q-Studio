# Middleware benchmarks

Measured 2026-11-04 on Linux x86_64, 16 CPUs, Python 3.12.13 by `bench/middleware/overhead.py` (generated; do not edit).

**What is measured:** the time a checked run spends before it is handed to the runner (the pipeline's own
timestamp of the execute event), on every bundled template, with its first backend and a fixed seed.
Cold: the first run of the template in a fresh process (nothing reused, nothing warm). Cached: the same request again.
Each template and host is measured in its own process. Nothing is skipped to save time.

## Against the budget (PLAN.md §15 Q3, simulator runs)

| | budget (p95) | middleware p50 | middleware p95 | max | within budget |
|---|---|---|---|---|---|
| cold | 1500 ms | 469.0 ms | 635.8 ms | 1271.7 ms | yes |
| cached | 200 ms | 4.0 ms | 5.0 ms | 5.3 ms | yes |

## Middleware vs legacy host (the middleware also runs the tier 1–3 gates, S2–S6)

| | legacy p50 | legacy p95 | middleware p50 | middleware p95 |
|---|---|---|---|---|
| cold | 469.9 ms | 641.4 ms | 469.0 ms | 635.8 ms |
| cached | 1.9 ms | 3.1 ms | 4.0 ms | 5.0 ms |

## Templates over the cold budget

None.

## Not timed

- The physics templates (`mp-*`): classical solvers that run for minutes; the budget covers circuit runs on simulators.

## Templates whose checks stop the run (not timed)

None.

## Per template (ms)

| template | backend | legacy cold | middleware cold | legacy cached | middleware cached |
|---|---|---|---|---|---|
| amplitude-amplification | aer_shots | 501 | 482 | 2 | 5 |
| amplitude-embedding | aer_shots | 475 | 490 | 2 | 4 |
| amplitude-estimation-iterative | aer_shots | 58 | 70 | 2 | 4 |
| bernstein-vazirani | aer_shots | 471 | 463 | 1 | 4 |
| bitstring-bridge | aer_shots | 474 | 473 | 2 | 4 |
| custom-oracle-grover | aer_shots | 492 | 502 | 2 | 4 |
| draper-adder | aer_shots | 495 | 466 | 2 | 4 |
| dynamic-feedforward | aer_shots | 469 | 468 | 2 | 4 |
| entanglement-swapping | aer_shots | 466 | 465 | 2 | 4 |
| ghz-state | aer_shots | 470 | 465 | 1 | 4 |
| graph-state | aer_shots | 475 | 471 | 2 | 4 |
| grover-search | aer_shots | 482 | 473 | 2 | 4 |
| hilbert-schmidt-test | aer_shots | 479 | 471 | 2 | 4 |
| integer-comparator | aer_shots | 470 | 476 | 2 | 4 |
| iqp-embedding | aer_shots | 471 | 469 | 2 | 4 |
| iterative-qpe | aer_shots | 480 | 483 | 2 | 4 |
| pauli-feature-map | aer_shots | 474 | 470 | 2 | 4 |
| phase-adder | aer_shots | 481 | 476 | 2 | 4 |
| qaoa-embedding | aer_shots | 476 | 470 | 2 | 4 |
| qaoa-maxcut | aer_shots | 59 | 73 | 2 | 4 |
| qaoa-maxsat | aer_shots | 63 | 76 | 2 | 4 |
| qft-multiplier | aer_shots | 641 | 636 | 2 | 4 |
| qml-hybrid-wine | menos | 256 | 262 | 3 | 5 |
| qml-pegasos-qsvc | menos | 266 | 276 | 3 | 5 |
| qml-qaoa-grover | aer_shots | 63 | 76 | 2 | 5 |
| qml-qnn-classifier | menos | 265 | 275 | 4 | 5 |
| qml-qnn-penguins | menos | 77 | 93 | 3 | 4 |
| qml-qsvm-breast-cancer | menos | 270 | 279 | 3 | 5 |
| qml-quantum-kernel | menos | 263 | 277 | 3 | 5 |
| qml-rule-search | aer_shots | 65 | 75 | 2 | 4 |
| qml-train-run | aer_shots | 62 | 78 | 2 | 4 |
| qml-trainable-kernel | menos | 267 | 274 | 3 | 5 |
| qml-vqc-iris | menos | 251 | 258 | 3 | 5 |
| qpe-t-gate | aer_shots | 484 | 482 | 2 | 4 |
| quantum-counting | aer_shots | 571 | 566 | 2 | 5 |
| quantum-volume | aer_shots | 489 | 477 | 2 | 4 |
| quantum-walk | aer_shots | 501 | 496 | 2 | 5 |
| shor-15 | aer_shots | 1304 | 1272 | 2 | 4 |
| shor-nested | aer_shots | 1282 | 1267 | 2 | 4 |
| simon-mask | aer_shots | 470 | 489 | 2 | 4 |
| state-fidelity | aer_shots | 471 | 479 | 2 | 4 |
| superdense-coding | aer_shots | 469 | 472 | 2 | 4 |
| swap-test | aer_shots | 472 | 469 | 2 | 4 |
| teleportation | aer_shots | 463 | 470 | 2 | 4 |
| trotter-evolution | aer_shots | 482 | 479 | 2 | 3 |
| vqc-grover | aer_shots | 62 | 74 | 2 | 4 |
| vqd-excited-states | aer_shots | 59 | 76 | 2 | 4 |
| vqe-h2 | aer_shots | 60 | 75 | 1 | 4 |
| vqe-h2-uccsd | aer_shots | 62 | 87 | 2 | 4 |
| vqe-zz-x-field | aer_shots | 60 | 78 | 2 | 4 |

## Predicted fidelity: the predictor's measured error (S6)

P̂ against the exact success probability (⟨ψ|ρ|ψ⟩ × readout terms) under the noise model of fake_brisbane (2025-02-26T14:33:06-05:00, snapshot shipped with the SDK, not live), on 13
corpus circuits (`bench/middleware/predictor.py`). Residual = exact − P̂. P̂ is conservative (it counts every error
event as a failure): mean residual +0.092; the band S6 reports is the 5–95 % residuals
[+0.017, +0.304]. Correlated and non-Markovian errors are not in this model.

| circuit | 2q gates | depth | P̂ | exact | residual | Hellinger (reference only) |
|---|---|---|---|---|---|---|
| ghz-2 | 1 | 8 | 0.9341 | 0.9312 | -0.0030 | 0.9353 |
| ghz-3 | 2 | 11 | 0.8952 | 0.9122 | +0.0170 | 0.9177 |
| ghz-4 | 3 | 14 | 0.8263 | 0.8666 | +0.0403 | 0.8757 |
| ghz-5 | 4 | 17 | 0.7420 | 0.8167 | +0.0746 | 0.8304 |
| ghz-6 | 5 | 18 | 0.5672 | 0.6602 | +0.0930 | 0.6726 |
| qft-3 | 12 | 53 | 0.8250 | 0.8760 | +0.0511 | 1.0000 |
| qft-4 | 27 | 83 | 0.4768 | 0.7805 | +0.3037 | 0.9999 |
| qft-5 | 38 | 109 | 0.3864 | 0.7457 | +0.3593 | 0.9997 |
| layered-3x3 | 6 | 28 | 0.8224 | 0.8809 | +0.0585 | 0.9774 |
| layered-4x3 | 9 | 28 | 0.7584 | 0.8136 | +0.0552 | 0.9432 |
| layered-4x6 | 18 | 52 | 0.6353 | 0.7066 | +0.0713 | 0.9407 |
| layered-5x4 | 16 | 36 | 0.6122 | 0.6625 | +0.0503 | 0.9008 |
| layered-6x3 | 15 | 28 | 0.5384 | 0.5661 | +0.0278 | 0.8775 |

## The compile cache on variational templates (S8 of the plan's §8)

Measured 2026-11-04 by `bench/middleware/compile_cache.py`: each template run twice in one process. A loop
compiles its parametrised circuit once and binds it at every optimizer step, so parameter updates already reuse
the compiled form, and a second run hits the cache. A cache of sub-circuits was therefore not built: it would
give up optimisation across block boundaries to save at most one compile per run.

| template | backend | first run: compiles (misses) | second run: cache hits | first run (s) | second run (s) |
|---|---|---|---|---|---|
| vqe-h2 | aer_shots | 1 | 1 | 4.53 | 3.54 |
| vqe-h2-uccsd | aer_shots | 1 | 1 | 7.48 | 7.49 |
| qaoa-maxcut | aer_shots | 2 | 2 | 3.13 | 2.98 |
| vqd-excited-states | aer_shots | 2 | 2 | 11.54 | 9.15 |
