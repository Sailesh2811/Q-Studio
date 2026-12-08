# Reliability Analyzer

How reliable a workload is likely to be on a target, and how reliable its results have been.

- **Noise**: build a noise model (from the target's calibration, or one channel you choose: depolarizing, two-qubit depolarizing, bit flip, phase flip, amplitude damping, phase damping, thermal relaxation, readout error) and simulate it exactly on MENOS. Shows both distributions, their total variation distance and Hellinger fidelity, and the model as reusable JSON. Leakage and crosstalk onto qubits a gate does not act on cannot be represented and are not offered.
- **Error budget**: the contributions of single-qubit gates, two-qubit gates, readout, decoherence over the run, and the extra gates from translation and routing, from the target's calibration. **Every figure is an estimate**: errors are not always additive, and multiplying gate fidelities is not a universally valid prediction. Crosstalk and control errors are shown as "not available": a target description has no data for them.
- **Resources**: near-term counts for the compiled circuit; T-count and T-depth only where the circuit has an exact Clifford+T form (checked); a fault-tolerant surface-code estimate where **you** give every constant (physical error rate, threshold, prefactor, target logical error, cycle time), using the formula of Fowler, Mariantoni, Martinis & Cleland, Phys. Rev. A 86, 032324 (2012).
- **Verify**: the compiled circuit against its source (Studio's compile check), measured distributions of both on MENOS, and two circuits of yours for exact equivalence.
- **Reliability across runs**: for runs you pick, the most frequent outcome with 95% Wilson intervals, a chi-squared homogeneity test, and drift (from five runs on).
- **Recommendations**: fixed rules over the budget's numbers, each with its evidence.
- **Report**: budget, resources and verification saved as HTML and JSON.

Permissions: read the open workflow, compile circuits, run circuits on MENOS, read your runs.
