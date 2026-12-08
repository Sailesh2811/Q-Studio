# Evidence ledger (Phase 2.3)

Every idea the middleware borrows or builds, with its evidence class and its source. Retrieval date for every
source: **2026-11-04**. Library facts were checked by importing the **pinned** packages: `qiskit` 2.5.2,
`qiskit-aer` 0.18.0, `qiskit-ibm-runtime` 0.50.0, `pennylane` 0.45.1.

**Classes:**

| Class | Meaning |
|---|---|
| **A** | A primary source was read (paper, or provider or library docs for the pinned version), or the behaviour was checked in the installed package |
| **B** | Strong deduction from A sources |
| **C** | Hypothesis |
| **D** | Prediction |
| **E** | Unknown |

**Rule:** nothing in the plan rests only on C, D or E. A row marked "own design" means Studio's own design, proven by its own tests.

> **The dossiers** (`docs/research/haiqu_dossier.md`, `docs/research/qctrl_dossier.md`) **are not in the repository**
> (searched 2026-11-04). This ledger rests on the brief's §1 notes and on primary sources. When the dossiers
> arrive, each lead in them gets a row here before anything is built on it.

## 1. Corrections already known (from the brief, §1): never used as facts

| Claim in the dossier | Status | Why |
|---|---|---|
| A paper titled "AgenticOS: Co-designing Systems and ML Foundations of an OS Layer for Agentic AI" belongs to the research-platform company | **Rejected** | Per the brief, that title belongs to a different, general NeurIPS 2026 workshop paper |
| "Verifier-gate strength σ" and "recoverability ρ" metrics | **Rejected (E)** | No source found; not used |
| A second arXiv id for the company paper (beside arXiv:2610.05304) | **Rejected** | Duplicate or erroneous id; not used |
| The error-suppression "five/six-stage pipeline" includes Pauli twirling | **Corrected (A)** | Mundada et al. (below) name four elements in the abstract and six steps in §III; twirling is **not** among them; the paper mentions it only as a possible add-on. Twirling is treated here as a separate, optional technique |
| ">1000× improvement" | **Never reused (A)** | It is the Bernstein–Vazirani success probability up to 16 qubits, relative to expert settings (Qiskit opt-level 3 SABRE, mapomatic layout, Qiskit DD, Qiskit measurement mitigation), on specific IBM devices (Lagos, Jakarta, Guadalupe). It is not a general claim, and no Studio text will quote it |
| Patent numbers, internal prompts, thresholds, "Category C/D/E" items, the "Aethelgard OS" and "Aether-Control" designs, the "predictions" | **C/D (hypotheses)** | Not used. Any technique where a patent concern is plausible is listed in §4 for legal review |
| Research platform: a graph of agent teams with dependencies, decisions and artifacts; TDD, immutable unit tests, classical baselines, critic agents, human sign-off | **Company-reported (B for the existence of the practice, not its effect)** | Used only as inspiration for Studio's own design: deterministic gates, immutable tests, human approval. No number is reused |
| Zundel-cation case study (4 of 10 standalone AI runs dropped required electrons; SQD barrier 554.8 vs 574.3 meV FCI); 3×3 Fermi–Hubbard ~75 % depth reduction | **Company-reported, single model** | Motivates the drift-injection suite (an electron-count lock) only; no number is reused |

## 2. What the middleware builds on

| # | Idea | Class | Primary source / evidence | Used for |
|---|---|---|---|---|
| 1 | Error-aware compilation, system-wide gate optimization, DD embedding, calibration-efficient measurement-error mitigation as a deterministic workflow without sampling overhead | **A** | Mundada et al., "Experimental benchmarking of an automated deterministic error-suppression workflow for quantum algorithms", Phys. Rev. Applied 20, 024034 (2023), doi 10.1103/PhysRevApplied.20.024034, arXiv:2209.06864 (v2 full text) | The shape of S4/S5: circuit-level parts only |
| 1a | Two of its six steps (pulse-level gate replacement, execution via Qiskit Pulse) | **A: not reproducible** | Same paper §III; Qiskit Pulse is removed in Qiskit 2.x | Out of scope (pulse) |
| 2 | Dynamical decoupling | **A** | Viola, Knill, Lloyd, PRL 82, 2417 (1999), doi 10.1103/PhysRevLett.82.2417 | S5 default on hardware classes |
| 2a | DD in Qiskit 2.5.2 | **A** (installed) | `PadDynamicalDecoupling(durations, dd_sequence, …, target)` after `ALAPScheduleAnalysis(durations, target)`. **Needs timing data**: tested, it fails without durations or target | S5 needs instruction durations from the Device Profile; otherwise "unsupported", never guessed |
| 2b | Context-aware DD | **A** (exists) | Qiskit `ContextAwareDynamicalDecoupling`, citing Seif et al., arXiv:2403.06852 | Optional; see the §4 legal note |
| 3 | Noise-aware layout | **A** | Murali et al., "Noise-adaptive compiler mappings for NISQ computers", ASPLOS 2019, doi 10.1145/3297858.3304075. Qiskit 2.5.2 `VF2Layout`/`VF2PostLayout` score layouts from the `Target`'s error rates (tested: a bad measure or 1-qubit error moves the layout) | S4: Studio's error-aware layout cost and the cross-check |
| 4 | Estimated success probability (product of per-operation success probabilities) as a fidelity predictor | **A** (abstract) / **B** (formula) | Nishio et al., ACM JETC 16(3), 2020, doi 10.1145/3386162, arXiv:1903.10963 ("useful but imperfect" single-number metric). The exact formula is not verified from the full text, so Studio states its **own** formula and its independence assumption, and measures its error | S6 predictive bounds |
| 5 | Matrix-free readout mitigation in the subspace of observed bitstrings (M3) | **A** | Nation et al., PRX Quantum 2, 040326 (2021), doi 10.1103/PRXQuantum.2.040326 | S5/S8 readout mitigation for distributions |
| 5a | `mthree` package | **A** (PyPI) | 3.0.0, 2025-03-27, Apache-2.0, `qiskit>=1.0`, untested with 2.5.2; adds cython, runningman, orjson, psutil | Question Q2 (dependency) |
| 6 | Twirled readout error extinction (TREX) | **A** | van den Berg, Minev, Temme, Phys. Rev. A 105, 032620 (2022), doi 10.1103/PhysRevA.105.032620, arXiv:2012.09738. **Expectation values only** | IBM Estimator option `resilience.measure_mitigation` |
| 7 | Zero-noise extrapolation | **A** | Temme, Bravyi, Gambetta, PRL 119, 180509 (2017), doi 10.1103/PhysRevLett.119.180509; Kandala et al., Nature 567, 491 (2019), doi 10.1038/s41586-019-1040-7 (pulse stretching; the circuit-level form is gate folding) | Optional S5, with overhead shown |
| 7a | `mitiq` | **A** (PyPI) | 1.1.0, **GPL-3.0**; its pins exclude ours (aer ~0.17, runtime ~0.41.1, numpy <2.3) | **Not adopted** (licence incompatible with proprietary distribution, version conflict). Studio implements gate-folding ZNE itself from the papers |
| 8 | Pauli twirling / randomized compiling | **A** | Wallman, Emerson, PRA 94, 052325 (2016), doi 10.1103/PhysRevA.94.052325. Qiskit 2.5.2 `pauli_twirl_2q_gates(circuit, twirling_gate, seed, num_twirls, target)` | Optional S5, seeded for reproducibility, overhead shown |
| 9 | IBM primitives' options (runtime 0.50.0) | **A** (installed) | Both primitives: `options.dynamical_decoupling.{enable, sequence_type ∈ XX/XpXm/XY4, extra_slack_distribution, scheduling_method, skip_reset_qubits}`, `options.twirling.{enable_gates, enable_measure, num_randomizations, shots_per_randomization, strategy}`. Estimator only: `resilience_level` 0/1/2, `resilience.measure_mitigation` (TREX), `resilience.zne_mitigation`, `resilience.zne.{amplifier, noise_factors, extrapolator}`. **`SamplerV2` has no resilience options**. IBM guide: `/docs/en/guides/error-mitigation-and-suppression-techniques` | The capability matrix: provider-native where it exists |
| 10 | Calibration data | **A** (installed) | `IBMBackend.target`, `IBMBackend.properties(refresh, datetime)` (still in 0.50.0), `target_history`. `fake_provider` ships 69 devices with recorded calibrations (e.g. FakeSherbrooke: ecr error 7.5e-3, measure error 1.1e-2, T1 381 µs) | Device Profiles from recorded data |
| 11 | Noise model from calibration | **A** (code) / **B** (omissions) | `NoiseModel.from_backend(...)`: depolarizing + thermal relaxation on gates, delay relaxation, single-qubit readout. It does **not** model crosstalk/ZZ, coherent errors, leakage, correlated readout or drift (our reading of the code, stated as such) | Rehearsals; and the honest statement that DD's and twirling's benefit **cannot be shown on this simulator** |
| 12 | Hellinger fidelity of distributions | **A** | `qiskit.quantum_info.hellinger_fidelity` (2.5.2); Hellinger, J. reine angew. Math. 136 (1909), doi 10.1515/crll.1909.136.210 (identity only) | Predictor calibration, Tier-4 checks |
| 13 | Exact reference energies without pyscf | **A** (installed) | `qml.qchem.molecular_hamiltonian` (built-in Hartree–Fock), then exact diagonalization with numpy in the right particle-number sector: H₂/STO-3G gives −1.1372702 Ha. No FCI/CASCI function exists in `qml.qchem` 0.45.1 | Tier-3 chemistry reference (ED only); everything else reports "not available" |
| 14 | Stage pipeline with deterministic gates, immutable tests, human approval, provenance | **Own design** (inspired by company-reported practice, row 1.7 above) | `pipeline.py` (Phase 1.9) already has six stages; Studio's tests | S0–S9 |
| 15 | Scientific spec locks; drift-injection catch rates | **Own design** | Studio's tests (the catch rate is measured, not claimed) | S0, M3 |
| 16 | Provenance bundles: hash manifests, verification, optional detached signatures | **Own design** on standard primitives (SHA-256; Ed25519 via `cryptography`, already locked) | Tests | S9 |

## 3. Out of scope (stated, with the reason)

| Item | Reason |
|---|---|
| Pulse-level optimal control (GRAPE/Krotov), filter functions, noise spectroscopy, hardware calibration and bring-up, control electronics | Cloud providers give no pulse access; Qiskit Pulse is removed in 2.x (row 1a) |
| Proving DD's or twirling's benefit on simulators | The simulator's noise model lacks the noise these techniques address (row 11). Their benefit is shown only on recorded or real hardware data, and real hardware needs your approval and a cap |
| `mitiq` | GPL-3.0 and version conflicts (row 7a) |

## 4. For legal review (not legal advice)

Techniques where a patent concern is **plausible**. Engineering cannot settle these, so they go to the gap register as "Needs legal review" before any is enabled by default:

| Technique | Why listed |
|---|---|
| Automated selection or ranking of error-suppression recipes per backend from calibration data | Commercial error-suppression products describe such automation; the brief notes patent numbers in the dossier (unverified) |
| Context-aware DD sequence selection | Recent published method (Seif et al. 2024) from a provider; check its terms |
| Calibration-efficient readout mitigation with constant calibration cost in qubit count | Described as a product feature in the source paper; Studio's default is the published tensored/M3-style method |
| Agent-team "verification graph" with critic agents | Company-reported practice; Studio implements deterministic gates only |
