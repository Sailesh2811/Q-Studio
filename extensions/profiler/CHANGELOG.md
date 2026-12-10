# Changelog

## 2.0.0 (2026-12-09)

- Dependency-graph timeline with per-instruction slack and critical path; interactive per-qubit and per-instruction views with predecessor and successor highlighting, idle gaps, feed-forward intervals and zoom.
- Idle analysis (what each interval waited for, latest-start opportunity), concurrency over time, dependency layers, independent qubit blocks, measurement timing.
- Hardware-aware figures: gate durations as scheduled, qubit utilisation, connectivity against the device, calibration and its age, measurement constraints, parallel capacity.
- Bottleneck rules with value, threshold and evidence; optimisation opportunities; what each compiler pass changed.
- Quantum resource roofline (parallel-capacity roof, coherence wall, error wall) with an SVG chart and the model and assumptions stated; estimates labelled.
- Comparison of levels, as-authored vs compiled, compilers, targets, routing and layout strategies, calibration snapshots; two stored runs side by side; stored programs profiled without re-running.
- Reports saved as HTML (inline SVG) and JSON with reproducibility metadata (versions, seeds, circuit and target hashes, timestamp, thresholds).
- The analysis moved into `qaulium_sdk.profiling`.

## 1.0.0

- First release: profile, timeline, bottlenecks, comparison, efficiency view, MENOS runtime of a stored run, MENOS run with measured counters, reports.
