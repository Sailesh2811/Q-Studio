# Quantum Profiler

Why a workload costs what it does, where, and under which target (the Nsight-Compute way of asking).

- **Profile**: the compiled circuit's metrics (gate counts by arity, depth, two-qubit depth, critical path, measurements, resets, SWAPs, native ratio, decomposition overhead); an as-soon-as-possible schedule and per-qubit timeline from the target's own durations (in layers when it has none); idle time and utilisation per qubit; two-qubit gates per pair; error exposure from the target's calibration (labelled an estimate: summing errors is not a fidelity prediction); bottlenecks by deterministic rules with their evidence; the resource-efficiency view. Saved as HTML and JSON in the extension's folder.
- **Compare**: two targets or levels side by side.
- **MENOS runtime**: for a stored run, the engine MENOS chose and why, its time and memory, from the run's record.

The resource-efficiency view is a Qaulium model of where a workload is limited (structure, connectivity, scheduling, duration, error exposure). It is not a universal quantum roofline, and its axes are not comparable across technologies.

- **MENOS run**: runs the workflow's circuits on MENOS now, with MENOS's own account (engine, reason, time, state memory) and the operating system's counters for the process around the run (CPU time, memory, threads, I/O), each labelled for what it is.

Permissions: read the open workflow, compile circuits, run circuits on MENOS, read your runs.
