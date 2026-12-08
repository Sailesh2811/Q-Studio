# Competitive scorecard (internal)

**Internal only.** This file is excluded from the docs site (`srcExclude` in `docs/.vitepress/config.mts`). Nothing here appears in the product UI. Showing any comparison with Haiqu to users needs explicit approval, and a measured, fair, reproducible comparison.

**Where the figures come from:**
- *Ours:* measured by `bench/competitive/run.py` on this laptop, on MENOS. The tables at the end are generated from `bench/competitive/results/*.json` by `bench/competitive/scorecard.py`.
- *Haiqu:* only from their public papers and abstracts, cited per row. Where we found no public figure, the cell says so; nothing is estimated on their behalf.

## Side by side
| capability | Qaulium Studio (measured here) | Haiqu (public sources only) | comparable? |
|---|---|---|---|
| **Shallow data loading (MPS layers)** | 12-qubit Gaussian: 1 layer, 32 two-qubit gates, depth 65, fidelity 0.99829 (exact loading: 4,094 two-qubit gates); log-normal and Lévy alike, see the loading table | 15-qubit normal and Lévy, 2 layers: ~28 and ~27 CNOTs, depth ~41, KL divergence 0.00046 and 0.00149 on an ideal simulator; 1 layer gives infidelity ≲ 10⁻³ for a truncated normal [1] | **Partly.** Same family of method (MPS layers, Ran 2020), different sizes (12 vs 15 qubits) and different measures (fidelity vs KL divergence). A fair comparison needs the same distributions, sizes and metric. |
| **Data loading on real hardware** | not run. QPU access is not configured here, and simulators only were used | sampled on IBM devices: up to 25 qubits on ibm_torino passing a KS test (5,000 shots); up to 64 qubits on ibm_marrakesh, qualitatively, no longer passing the tests because of noise [1] | **No:** we have no hardware run |
| **Large-scale loading (> 20 qubits)** | not yet. Our MPS loading starts from the full 2ⁿ vector (≤ 20 qubits) | Tensor Cross Interpolation to build the MPS without the full vector (50- and 64-qubit circuits) [1] | **No:** a capability we don't have |
| **Circuit compression of a given circuit** | MPS resynthesis from the output state (≤ 20 qubits) with a measured fidelity; Qiskit approximate synthesis; pytket passes; see the Ising and QAOA tables | no public figure found for compressing arbitrary circuits | — |
| **Transpilation reuse** | content-addressed compile cache: an identical compile (same circuit, compiler, options, target, versions) is never repeated, and a loop compiles once and binds per iteration | Rivet transpiler: reuses previously transpiled sub-circuits; "up to 600% improvement in transpilation time" for layerwise learning [2] | **No:** different mechanisms (whole-compile cache vs sub-circuit reuse), no shared benchmark |
| **Kicked-Ising dynamics, QAOA MaxCut** | measured, see the tables below | no public figure found | — |
| **Error mitigation on real hardware** | **not yet** | not cited here: no public, quantitative source was checked for this file | — |

**Sources:**
1. V. Bohun, I. Lukin, M. Luhanko, G. Korpas, P. De Brouwer, M. Maksymenko, M. Koch-Janusz, *Scalable and shallow quantum circuits encoding probability distributions informed by asymptotic entanglement analysis*, arXiv:2412.05202 (2024), <https://arxiv.org/abs/2412.05202>. Haiqu (with HSBC); reported by The Quantum Insider, 2024-12-10. Related: M. Maksymenko (Haiqu), *Efficient utility-scale encoding of data and distributions on a Quantum Computer*, APS Global Physics Summit 2025 (abstract, no figures).
2. A. Kaczmarek, D. Dulal, *Accelerating Transpilation in Quantum Machine Learning with Haiqu's Rivet-transpiler*, arXiv:2508.21342 (2025), <https://arxiv.org/abs/2508.21342>.

## What would make a comparison fair
- **The same inputs:** the same distributions (their normal and Lévy parameters), at the same sizes (15 qubits; 25 and 50+ for hardware), with the same metrics (KL divergence and KS test on samples, as well as fidelity).
- **The same conditions:** the same ideal simulator conditions, and the same hardware with the same shot counts.
- **Code that can be run:** our side is `bench/competitive/run.py`. Their side, as far as public: the paper's methods section.

## What our numbers say
- **Data loading is where compression pays.** One MPS layer loads smooth and heavy-tailed densities at fidelity ≥ 0.998 with tens of two-qubit gates, where exact loading needs thousands (12 qubits: 32 vs 4,094).
- **Kicked Ising and QAOA don't compress this way.** Their circuits are already shallow (one gate per bond or edge). MPS resynthesis of their entangled output states needs many more gates (Ising, 20 qubits: 684 vs 76; QAOA, 12 nodes: 394 vs 18) and adds error.
- **Qiskit approximate synthesis at degree 0.95 is unsafe here.** It badly distorts the QAOA result (cut ratio 0.56 vs 0.62). The platform measures every approximate compile's fidelity before it runs, and refuses one below its target.
- **No compression above 20 qubits:** MPS resynthesis needs the exact state. Those rows say so instead of showing a number.
- **pytket on MENOS:** it doubles QAOA's two-qubit gates. It writes each ZZ rotation as two CX, where Qiskit uses one controlled-phase gate, which MENOS runs natively.
- **The simulation times** are MENOS's on this laptop and include its planning. The Ising runs take ~18 s at every width, so they are dominated by something other than width; this isn't investigated here.

## Measured (ours)
<!-- BEGIN measured -->

Measured 2026-10-23 on this laptop (x86_64, Python 3.12.13), MENOS 1.2.0; battery cost at 0.01 per simulator second.

### kicked-Ising Floquet, 1-D (4 kicks, <Z> of the middle qubit)

| size | compile | 2-qubit gates | depth | ⟨Z⟩ | error vs exact | simulate (s) | batteries | note |
|---|---|---|---|---|---|---|---|---|
| 20 qubits | qiskit L1 (default) | 76 | 16 | -0.00891 | 0.000000 | 17.8500 | 0.178500 | — |
| 20 qubits | qiskit L3 | 76 | 16 | -0.00891 | 0.000000 | 19.0108 | 0.190108 | — |
| 20 qubits | pytket L2 | 76 | 17 | -0.00891 | 0.000000 | 19.2494 | 0.192494 | — |
| 20 qubits | MPS resynthesis, fidelity ≥ 0.99 | 684 | 247 | -0.02027 | 0.011362 | 0.9477 | 0.009477 | — |
| 20 qubits | Qiskit approximate, degree 0.95 | 76 | 17 | -0.00891 | 0.000000 | 18.4862 | 0.184862 | — |
| 40 qubits | qiskit L1 (default) | 156 | 16 | -0.00891 | 0.000000 | 18.1346 | 0.181346 | — |
| 40 qubits | qiskit L3 | 156 | 16 | -0.00891 | 0.000000 | 18.3388 | 0.183388 | — |
| 40 qubits | pytket L2 | 156 | 17 | -0.00891 | 0.000000 | 18.5023 | 0.185023 | — |
| 40 qubits | MPS resynthesis, fidelity ≥ 0.99 | — | — | — | — | — | — | MPS resynthesis needs the exact output state: at most 20 qubits, this stage has 40 |
| 40 qubits | Qiskit approximate, degree 0.95 | 156 | 17 | -0.00891 | 0.000000 | 18.7845 | 0.187845 | — |
| 60 qubits | qiskit L1 (default) | 236 | 16 | -0.00891 | 0.000000 | 17.8800 | 0.178800 | — |
| 60 qubits | qiskit L3 | 236 | 16 | -0.00891 | 0.000000 | 17.8632 | 0.178632 | — |
| 60 qubits | pytket L2 | 236 | 17 | -0.00891 | 0.000000 | 17.9090 | 0.179090 | — |
| 60 qubits | MPS resynthesis, fidelity ≥ 0.99 | — | — | — | — | — | — | MPS resynthesis needs the exact output state: at most 20 qubits, this stage has 60 |
| 60 qubits | Qiskit approximate, degree 0.95 | 236 | 17 | -0.00891 | 0.000000 | 18.0684 | 0.180684 | — |

### QAOA MaxCut p=1, random 3-regular (seed 7)

| size | compile | 2-qubit gates | depth | expected cut | ratio to max cut | error vs exact | simulate (s) | batteries | note |
|---|---|---|---|---|---|---|---|---|---|
| 12 nodes | qiskit L1 (default) | 18 | 21 | 9.9426 | 0.6214 | 0.000000 | 0.0354 | 0.000354 | — |
| 12 nodes | qiskit L3 | 18 | 18 | 9.9426 | 0.6214 | 0.000000 | 0.0336 | 0.000336 | — |
| 12 nodes | pytket L2 | 36 | 32 | 9.9426 | 0.6214 | 0.000000 | 0.0457 | 0.000457 | — |
| 12 nodes | MPS resynthesis, fidelity ≥ 0.99 | 394 | 195 | 9.8091 | 0.6131 | 0.133542 | 1.5361 | 0.015361 | — |
| 12 nodes | Qiskit approximate, degree 0.95 | 18 | 21 | 9.0000 | 0.5625 | 0.942606 | 0.0349 | 0.000349 | — |
| 20 nodes | qiskit L1 (default) | 30 | 21 | 16.5710 | 0.6373 | 0.000000 | 0.0700 | 0.000700 | — |
| 20 nodes | qiskit L3 | 30 | 19 | 16.5710 | 0.6373 | 0.000000 | 0.0688 | 0.000688 | — |
| 20 nodes | pytket L2 | 60 | 32 | 16.5710 | 0.6373 | 0.000000 | 0.0924 | 0.000924 | — |
| 20 nodes | MPS resynthesis, fidelity ≥ 0.99 | 682 | 247 | 16.2563 | 0.6252 | 0.314738 | 27.9549 | 0.279549 | — |
| 20 nodes | Qiskit approximate, degree 0.95 | 30 | 19 | 15.0000 | 0.5769 | 1.571010 | 0.0696 | 0.000696 | — |

### data loading (amplitude encoding of a density)

| data | loading | 2-qubit gates | depth | fidelity | simulate (s) | batteries |
|---|---|---|---|---|---|---|
| 8 qubits, gaussian | exact amplitude | 254 | 362 | 1.000000 | 0.0032 | 0.000032 |
| 8 qubits, gaussian | MPS, 1 layer(s) | 20 | 41 | 0.998295 | 0.0010 | 0.000010 |
| 8 qubits, gaussian | MPS, 2 layer(s) | 37 | 49 | 0.999682 | 0.0013 | 0.000013 |
| 8 qubits, gaussian | MPS, 4 layer(s) | 73 | 71 | 0.999923 | 0.0029 | 0.000029 |
| 8 qubits, log-normal | exact amplitude | 247 | 495 | 1.000000 | 0.0046 | 0.000046 |
| 8 qubits, log-normal | MPS, 1 layer(s) | 20 | 41 | 0.998948 | 0.0011 | 0.000011 |
| 8 qubits, log-normal | MPS, 2 layer(s) | 40 | 51 | 0.999755 | 0.0016 | 0.000016 |
| 8 qubits, log-normal | MPS, 4 layer(s) | 73 | 73 | 0.999945 | 0.0025 | 0.000025 |
| 8 qubits, levy (heavy tail) | exact amplitude | 247 | 495 | 1.000000 | 0.0059 | 0.000059 |
| 8 qubits, levy (heavy tail) | MPS, 1 layer(s) | 16 | 33 | 0.998822 | 0.0007 | 0.000007 |
| 8 qubits, levy (heavy tail) | MPS, 2 layer(s) | 35 | 49 | 0.999407 | 0.0012 | 0.000012 |
| 8 qubits, levy (heavy tail) | MPS, 4 layer(s) | 72 | 71 | 0.999734 | 0.0023 | 0.000023 |
| 10 qubits, gaussian | exact amplitude | 1,022 | 1,245 | 1.000000 | 0.0121 | 0.000121 |
| 10 qubits, gaussian | MPS, 1 layer(s) | 26 | 53 | 0.998293 | 0.0019 | 0.000019 |
| 10 qubits, gaussian | MPS, 2 layer(s) | 48 | 61 | 0.999681 | 0.0029 | 0.000029 |
| 10 qubits, gaussian | MPS, 4 layer(s) | 91 | 83 | 0.999923 | 0.0033 | 0.000033 |
| 10 qubits, log-normal | exact amplitude | 1,013 | 2,027 | 1.000000 | 0.0843 | 0.000843 |
| 10 qubits, log-normal | MPS, 1 layer(s) | 26 | 53 | 0.998942 | 0.0017 | 0.000017 |
| 10 qubits, log-normal | MPS, 2 layer(s) | 52 | 63 | 0.999752 | 0.0029 | 0.000029 |
| 10 qubits, log-normal | MPS, 4 layer(s) | 97 | 85 | 0.999945 | 0.0040 | 0.000040 |
| 10 qubits, levy (heavy tail) | exact amplitude | 1,013 | 2,027 | 1.000000 | 0.0221 | 0.000221 |
| 10 qubits, levy (heavy tail) | MPS, 1 layer(s) | 22 | 45 | 0.998708 | 0.0012 | 0.000012 |
| 10 qubits, levy (heavy tail) | MPS, 2 layer(s) | 46 | 61 | 0.999302 | 0.0020 | 0.000020 |
| 10 qubits, levy (heavy tail) | MPS, 4 layer(s) | 87 | 81 | 0.999616 | 0.0039 | 0.000039 |
| 12 qubits, gaussian | exact amplitude | 4,094 | 4,368 | 1.000000 | 0.1053 | 0.001053 |
| 12 qubits, gaussian | MPS, 1 layer(s) | 32 | 65 | 0.998293 | 0.0029 | 0.000029 |
| 12 qubits, gaussian | MPS, 2 layer(s) | 58 | 73 | 0.999681 | 0.0044 | 0.000044 |
| 12 qubits, gaussian | MPS, 4 layer(s) | 116 | 95 | 0.999923 | 0.0086 | 0.000086 |
| 12 qubits, log-normal | exact amplitude | 4,083 | 8,167 | 1.000000 | 0.1797 | 0.001797 |
| 12 qubits, log-normal | MPS, 1 layer(s) | 32 | 65 | 0.998941 | 0.0034 | 0.000034 |
| 12 qubits, log-normal | MPS, 2 layer(s) | 62 | 75 | 0.999752 | 0.0047 | 0.000047 |
| 12 qubits, log-normal | MPS, 4 layer(s) | 116 | 97 | 0.999944 | 0.0079 | 0.000079 |
| 12 qubits, levy (heavy tail) | exact amplitude | 4,083 | 8,167 | 1.000000 | 0.1771 | 0.001771 |
| 12 qubits, levy (heavy tail) | MPS, 1 layer(s) | 28 | 57 | 0.998687 | 0.0027 | 0.000027 |
| 12 qubits, levy (heavy tail) | MPS, 2 layer(s) | 57 | 73 | 0.999280 | 0.0043 | 0.000043 |
| 12 qubits, levy (heavy tail) | MPS, 4 layer(s) | 110 | 93 | 0.999608 | 0.0076 | 0.000076 |

<!-- END measured -->
