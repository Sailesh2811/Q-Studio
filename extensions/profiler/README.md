# Qaulium Quantum Profiler

Why a workload costs what it does, where, and on which target (the Nsight-Compute way of asking). Status: Beta.

Everything is derived from the circuit, the compiler's records, the target's description and MENOS's own account of its runs. Where the target gives no duration or error rate, the figure is "not available" (the schedule is then in layers); estimates are labelled as estimates.

## Views

- **Profile**: compiles the open workflow for a target (nothing is run) and shows an overview: gate counts by arity, depth, parallel depth, critical path (instructions and time), measurements, resets, SWAPs, native ratio, decomposition overhead, concurrency, idle share, estimated success, roofline limit, triggered bottlenecks, and compile timings beside the scheduled time. Optional compiler, routing and layout choices. Saved as HTML (with inline SVG) and JSON in the extension's data folder, with reproducibility metadata (versions, seeds, circuit and target hashes, UTC timestamp, thresholds).
- **Timeline**: interactive SVG, per qubit or per instruction. Start, end, duration and slack for every instruction from a dependency graph over qubit and classical-bit wires; the critical path outlined; click an instruction to highlight its predecessors and successors; colour by kind, duration or slack; idle gaps; feed-forward arrows from a measurement to the instruction that uses it; readout window; zoom.
- **Parallelism and idle**: concurrency over time, time at each concurrency, instructions per dependency layer, independent qubit blocks, idle per qubit, the longest idle intervals and the instruction each waited for, and how much idle time a latest-start schedule would remove (computed on the same graph).
- **Bottlenecks**: excess depth, two-qubit bottleneck, poor mapping, excessive routing, two-qubit growth, limited parallelism, inefficient scheduling, expensive decomposition, excessive idle, measurement weight, error exposure, calibration age. Every rule shows value, threshold and evidence, or why it cannot be judged. What each compiler pass changed.
- **Roofline**: a quantum-specific resource model, not a GPU roofline. The workload is a point (critical-path duration T, native two-qubit gates N) bounded by (1) a parallel-capacity roof N <= P x T / t2q, with P the most two-qubit gates the used couplings can run at once, (2) a coherence wall T <= f x shortest T2 of the qubits used, (3) an error wall: the N at which the estimated success exp(-sum(-ln(1-e)) - idle/T2) falls to s*. f (default 0.1) and s* (default 0.5) are assumptions you can change. The chart, headroom per limit, and the model text are shown; all of it is an estimate.
- **Hardware**: gate durations as scheduled, qubit utilisation, couplings used against the device's, calibration of the qubits used and its age, measurement constraints, and what the target does not describe (shared-resource contention is reported as not available unless the target lists it).
- **Compare**: optimisation levels, as authored vs compiled, compiler A vs B, target A vs B, routing or layout strategies, calibration snapshots (as targets), side by side with differences and the better side marked, the roofline of all on one chart. A configuration that cannot compile is named; the others still compare.
- **Runs**: for a stored run, MENOS's engine and why, its time and memory, the run's compile and run timings, and the stored compiled program profiled against its target; with a second run, the two against each other. Nothing is re-run.
- **MENOS run**: runs the workflow's circuits on MENOS now with MENOS's own account and the operating system's counters for the process, each labelled for what it is.

The analysis lives in `qaulium_sdk.profiling` (reusable from other extensions); this extension is the commands and the views.

Permissions: read the open workflow, compile circuits, run circuits on MENOS, read your runs.
