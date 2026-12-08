# Appendix C verification (Phase 2.2, C1, initial)

All sources below were retrieved 2026-11-03 unless a row says otherwise.

## How verified

- **Package metadata**: PyPI JSON API (`https://pypi.org/pypi/<name>/json`), using `info.version`, `info.requires_dist`, `info.license_expression` and the upload time of the latest release file.
- **Release notes**: GitHub release pages for `qiskit-community/qiskit-algorithms`, `qiskit-machine-learning` and `qiskit-nature`, read with WebFetch. The GitHub REST API refused the requests (rate limit), so the release pages were read as HTML instead.
- **Runtime check**: I built a throwaway venv in the session scratchpad, outside the repo, and installed qiskit 2.5.2, qiskit-algorithms 0.4.0, qiskit-machine-learning 0.9.1, qiskit-nature 0.8.0 and pennylane 0.45.1. In it I imported the classes named below and ran two smoke tests:
  - IterativeAmplitudeEstimation on `RY(2·0.5236)` gave 0.251; the exact value is sin²(0.5236) = 0.25.
  - VQE with `real_amplitudes` and COBYLA on `ZZ + 0.5·XI` gave −1.118, which equals the NumPy exact value of −1.118.
  - I also built a qiskit-nature `UCCSD`. No Studio code was written or changed.
- **Qiskit names**: I instantiated each name in qiskit 2.5.2 with every warning captured and recorded any `DeprecationWarning`. I also cross-checked the IBM API docs page.
- **Papers**: arXiv export API (`https://export.arxiv.org/api/query?id_list=...`) for title, authors, journal_ref and DOI. Crossref (`https://api.crossref.org/works/<doi>`) for DOIs that are not on arXiv or where arXiv's journal_ref looked wrong.
- **What was not checked**: what each paper says inside its body. I checked only the bibliographic identity and the claimed topic from title and abstract. The one exception is the LANL paper, whose table of contents I read from the arXiv PDF.

## 1. Library compatibility (pinned: qiskit 2.5.2, qiskit-aer 0.18.0, pennylane 0.45.1)

| Package | Latest (date) | `requires_dist` (qiskit) | Release-note statement | Works with qiskit 2.5.2? | Licence |
|---|---|---|---|---|---|
| qiskit-algorithms | 0.4.0 (2025-08-29) | `qiskit>=1.0`, `scipy>=1.4`, `numpy>=1.17` | 0.4.0: "These changes allow for qiskit-algorithms to now support Qiskit 2.x while maintaining support for the 1.x cycle." V1 primitives dropped in favour of V2. README: "**Qiskit Algorithms is no longer officially supported by IBM** … it is under your own risk." | **Yes, empirically.** It installs, imports and runs (VQE, IAE). It emits Qiskit 2.1 deprecation warnings from inside the library (`GroverOperator` class, `MCXGate.get_num_ancilla_qubits`), so it **will break at Qiskit 3.0**. No release in 14 months. | Apache-2.0 |
| qiskit-machine-learning | 0.9.1 (2026-08-19) | `qiskit>=2.0`, `numpy>=2.0`, `scipy>=1.4` | 0.9.0: "Migrated to Qiskit 2.0 and updated internal integrations to the newer primitives stack". It ported QGT/QFI from qiskit-algorithms. 0.8.0: "will no longer depend on Qiskit Algorithms". | **Yes.** Install and import OK: FidelityQuantumKernel, TrainableFidelityQuantumKernel, QSVC, QSVR, PegasosQSVC, VQC, VQR, EstimatorQNN, SamplerQNN, QBayesian, ComputeUncompute. Python ≥ 3.10. | Apache-2.0 |
| qiskit-nature | 0.8.0 (2026-06-01) | `qiskit<3.0,>=1.4`, **`qiskit-algorithms>=0.4.0`**, `numpy>=2` | 0.8 release page: "To run Nature you need a minimum Qiskit version of 1.4 and **maximum 2.0**." | **Ambiguous.** The metadata allows 2.5 and pip resolves it. In my test, import and `UCCSD`/`HartreeFock`/`JordanWignerMapper` construction worked on 2.5.2. The release note's "maximum 2.0" contradicts the metadata, so support beyond 2.0 is untested upstream. It pulls in the unsupported qiskit-algorithms plus h5py and sympy. | Apache-2.0 |
| qiskit | 2.6.1 (2026-10-22) | — | — | The pin (2.5.2) is one minor release behind. | Apache-2.0 |
| qiskit-aer | 0.18.2 (2026-10-26) | `qiskit<3,>=1.1.0` | — | The pin (0.18.0) is two patch releases behind. | Apache 2.0 |
| pennylane | 0.45.1 (2026-06-26) | `numpy>=2.0`, `scipy` | — | This is the latest release, so the pin is current. Python ≥ 3.11. | Apache-2.0 |
| mqt.bench | 2.3.0 (2026-09-12) | `qiskit[qasm3-import]>=2.1` | — | Compatible per metadata (not installed). | MIT |

Sources: https://pypi.org/pypi/qiskit-algorithms/json, https://pypi.org/pypi/qiskit-machine-learning/json, https://pypi.org/pypi/qiskit-nature/json, https://pypi.org/pypi/qiskit/json, https://pypi.org/pypi/qiskit-aer/json, https://pypi.org/pypi/pennylane/json, https://pypi.org/pypi/mqt.bench/json, https://github.com/qiskit-community/qiskit-algorithms/releases, https://github.com/qiskit-community/qiskit-machine-learning/releases, https://github.com/qiskit-community/qiskit-nature/releases (all retrieved 2026-11-03).

**PennyLane 0.45.1 names confirmed present** by attribute check in the installed package: TrotterProduct, AmplitudeAmplification, iterative_qpe, QuantumPhaseEstimation, UCCSD, ParticleConservingU1, ParticleConservingU2, AllSinglesDoubles, Adder, PhaseAdder, ModExp, Multiplier, OutAdder, OutMultiplier, SemiAdder, QuantumMonteCarlo, QAOAEmbedding, IQPEmbedding, Angle/Amplitude/BasisEmbedding, Qubitization, PrepSelPrep, Select, FABLE, BlockEncode, QSVT, qsvt, GQSP, QROM, BBQRAM, HybridQRAM, SelectOnlyQRAM, CommutingEvolution, QDrift, HilbertSchmidt, LocalHilbertSchmidt, Reflection, MPSPrep, Superposition. One caveat: `import pennylane.labs` fails without `jax`, so avoid labs.

## 2. Qiskit 2.5 circuit-library names

These were checked in installed qiskit 2.5.2. The IBM docs page (https://quantum.cloud.ibm.com/docs/en/api/qiskit/circuit_library, retrieved 2026-11-03) documents "latest", which is 2.6. It lists the same functions and gates and recommends the Gate forms over the QuantumCircuit forms.

| Use this (2.5, no warning) | Deprecated name (warning text in 2.5.2) | Notes |
|---|---|---|
| `n_local` | `NLocal`: deprecated 2.1, removal 3.0, "applies to NLocal subclasses too" | |
| `efficient_su2` | `EfficientSU2`: deprecated 2.1 | |
| `real_amplitudes` | `RealAmplitudes`: deprecated 2.1 | |
| `excitation_preserving` | `ExcitationPreserving`: deprecated 2.1 | |
| `pauli_two_design` | `PauliTwoDesign`: deprecated 2.1 | |
| `zz_feature_map` | `ZZFeatureMap`: deprecated 2.1 | |
| `pauli_feature_map` | `PauliFeatureMap`: deprecated 2.1 | |
| `z_feature_map` | `ZFeatureMap`: deprecated 2.1 | |
| `qaoa_ansatz` | `QAOAAnsatz`: deprecated via NLocal (2.1) | |
| `evolved_operator_ansatz` | `EvolvedOperatorAnsatz`: deprecated via NLocal (2.1) | |
| `PauliEvolutionGate` + `qiskit.synthesis.LieTrotter` / `SuzukiTrotter(order=…)` / `QDrift` / `MatrixExponential` | — | `SuzukiTrotter(order=4, reps=2)` built without warning. Suzuki orders must be 1 or even. |
| `quantum_volume` | `QuantumVolume`: deprecated **2.2** | |
| `iqp`, `random_iqp` | `IQP`: deprecated 2.1 | |
| `hidden_linear_function` | `HiddenLinearFunction`: deprecated 2.1 | |
| `fourier_checking` | `FourierChecking`: deprecated 2.1 | |
| `GraphStateGate` | `GraphState`: deprecated 2.1 | |
| `QFTGate` | `QFT` (circuit): deprecated 2.1 | |
| `phase_estimation` | `PhaseEstimation`: deprecated 2.1 | |
| `grover_operator` | `GroverOperator`: deprecated 2.1 | qiskit-algorithms 0.4.0 still uses the class internally. |
| `IntegerComparatorGate` | `IntegerComparator`: deprecated 2.1 (BlueprintCircuit) | |
| `ModularAdderGate`, `HalfAdderGate`, `FullAdderGate` (`AdderGate` family) | `DraperQFTAdder`, `CDKMRippleCarryAdder`, `VBERippleCarryAdder`: deprecated 2.1 ("Use the adder gates provided in qiskit.circuit.library") | Pick Draper or ripple-carry through synthesis plugins and HighLevelSynthesis, not through the class. |
| `MultiplierGate` | `RGQFTMultiplier`, `HRSCumulativeMultiplier`: deprecated 2.1 | |
| `unitary_overlap` | `UnitaryOverlap`: deprecated 2.1 | Useful for item 16. |

All deprecated names say they will be removed in Qiskit 3.0. None is removed in 2.5.2.

## 3. The 29 Appendix C items

"EXT" means the item already exists in the library: extend it, do not duplicate it.

| # | Item | Claim checked | Finding | Status | Sources (retrieved 2026-11-03) |
|---|---|---|---|---|---|
| 1 | Simon | Simon 1997, SIAM J. Comput. 26 | D. R. Simon, "On the Power of Quantum Computation", SIAM J. Comput. **26(5)**, 1474–1483, Oct 1997 | Confirmed | https://api.crossref.org/works/10.1137/S0097539796298637 (the epubs.siam.org landing page returned 403) |
| 2 | Teleportation / superdense / swapping | Nielsen & Chuang | Nielsen & Chuang, *Quantum Computation and Quantum Information*, CUP (10th-anniversary ed., DOI 10.1017/CBO9780511976667). I confirmed the book's identity only; I did not check section content. | Confirmed (identity) | https://api.crossref.org/works/10.1017/CBO9780511976667 |
| 3 | Iterative phase estimation | qiskit-algorithms `IterativePhaseEstimation`; PennyLane `iterative_qpe` | Both exist and import in the pinned or compatible versions. A suitable primary paper, not in the claim: Dobšíček et al., PRA 76, 030306 (2007), arXiv:quant-ph/0610214. EXT of textbook QPE. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=quant-ph/0610214 ; installed packages |
| 4 | Quantum counting | (no source given) | No Qiskit or PennyLane class found, so it must be built on Studio primitives (QPE of the Grover operator). Primary source: Brassard, Høyer, Tapp, "Quantum Counting", ICALP 1998, LNCS 1443, 820–831, arXiv:quant-ph/9805082. EXT of Grover + QPE. | Confirmed (source added); EXT | https://export.arxiv.org/api/query?id_list=quant-ph/9805082 |
| 5 | AE variants | Grinko 1912.05559; Suzuki 1904.10246; Nakaji 2003.02417 | IAE: Grinko, Gacon, Zoufal, Woerner, npj Quantum Inf 7, 52 (2021). MLAE: Suzuki et al., "Amplitude estimation without phase estimation", QIP 19, 75 (2020). FAE: Nakaji, QIC 20 (2020). All three classes are in qiskit-algorithms 0.4.0; IAE ran on 2.5.2. EXT of canonical AE. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=1912.05559,1904.10246,2003.02417 |
| 6 | Generalized amplitude amplification | BHMT quant-ph/0005055; PennyLane AmplitudeAmplification | "Quantum Amplitude Amplification and Estimation", Brassard, Høyer, Mosca, Tapp; AMS Contemp. Math. 305:53–74 (2002). PennyLane `AmplitudeAmplification` exists in 0.45.1. EXT of Grover. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=quant-ph/0005055 |
| 7 | Trotter–Suzuki orders 1, 2, 4 | PennyLane TrotterProduct; Qiskit PauliEvolutionGate | Both exist. Qiskit `LieTrotter` gives order 1 and `SuzukiTrotter(order=2/4)` gives orders 2 and 4. | Confirmed | installed packages |
| 8 | Quantum walks | LANL paper section | The LANL paper has a section titled "Quantum Random Walks" (subsections: background, example, "Algorithm implementation using Qiskit on IBM Q"). | Confirmed | https://arxiv.org/pdf/1804.03719v3 (table of contents) |
| 9 | UCCSD, ExcitationPreserving, U1/U2, AllSinglesDoubles | PennyLane templates | PennyLane has `UCCSD`, `ParticleConservingU1`, `ParticleConservingU2` and `AllSinglesDoubles`. Qiskit has `excitation_preserving` as a function (the class is deprecated). qiskit-nature `UCCSD` also works on 2.5.2 but see §1. | Confirmed | installed packages |
| 10 | VQD | Higgott, Wang, Brierley, Quantum 2019, arXiv:1805.08138 | "Variational Quantum Computation of Excited States", Quantum 3, 156 (2019), DOI 10.22331/q-2019-07-01-156. `VQD` is in qiskit-algorithms. EXT of VQE. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=1805.08138 |
| 11 | QAOA custom cost/mixer + builders | — | `qaoa_ansatz(cost_operator, …, mixer_operator=…)` exists in 2.5 (the `QAOAAnsatz` class is deprecated). EXT of QAOA/qaoa_qubo. | Confirmed; EXT | installed qiskit 2.5.2 |
| 12 | Kernels: fidelity, QSVC/QSVR, Pegasos, trainable | Pegasos: Gentinetta et al. **arXiv:2209.08293?** | **arXiv:2209.08293 is wrong.** It is "Locally cyclic extensions with Galois group GL₂(p)" (Arias-de-Reyna, König), a number-theory paper. The correct paper is Gentinetta, Thomsen, Sutter, Woerner, "The complexity of quantum support vector machines", **arXiv:2203.00031**, Quantum 8, 1225 (2024), DOI 10.22331/q-2024-01-11-1225. The `PegasosQSVC` docstring itself cites Shalev-Shwartz et al., "Pegasos: Primal Estimated sub-GrAdient SOlver for SVM". All classes exist in qiskit-machine-learning 0.9.1. EXT of quantum_kernel/qsvm. | **Discrepancy**; EXT | https://export.arxiv.org/api/query?id_list=2209.08293 ; https://export.arxiv.org/api/query?id_list=2203.00031 ; installed qiskit-machine-learning 0.9.1 |
| 13 | EstimatorQNN / SamplerQNN, VQC / VQR | — | All exist in qiskit-machine-learning 0.9.1, which requires qiskit>=2.0. EXT of VQC / QNN regressor. | Confirmed; EXT | installed package |
| 14 | Encodings incl. IQP (Havlíček 2019 Nature 567), QAOA embedding | Havlíček et al. | "Supervised learning with quantum enhanced feature spaces", Nature 567, 209–212 (2019), arXiv:1804.11326. PennyLane has `IQPEmbedding` and `QAOAEmbedding`. EXT of the angle/basis/ZZ/amplitude encodings. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=1804.11326 |
| 15 | Arithmetic: Draper adder etc. | Draper quant-ph/0008033 | "Addition on a Quantum Computer", T. G. Draper (2000), arXiv preprint with no journal_ref. Use `ModularAdderGate` / `MultiplierGate` / `IntegerComparatorGate`, because the `DraperQFTAdder` and `RGQFTMultiplier` classes are deprecated (§2). PennyLane has `Adder`, `PhaseAdder`, `ModExp` and `Multiplier`. | Confirmed (with naming caveat) | https://export.arxiv.org/api/query?id_list=quant-ph/0008033 |
| 16 | Swap test, Hilbert–Schmidt test, fidelity | Buhrman et al. 2001; Khatri et al. 1807.00800 | Buhrman, Cleve, Watrous, de Wolf, "Quantum fingerprinting", PRL 87, 167902 (2001), arXiv:quant-ph/0102001. Khatri et al., "Quantum-assisted quantum compiling", Quantum 3, 140 (2019). PennyLane has `HilbertSchmidt` and `LocalHilbertSchmidt`; Qiskit has `unitary_overlap`; qiskit-machine-learning has `ComputeUncompute`. Partial EXT, since the qsvm fidelity kernel overlaps. | Confirmed | https://export.arxiv.org/api/query?id_list=quant-ph/0102001,1807.00800 |
| 17 | QV, IQP, HLF, Fourier checking, GHZ, graph states | Cross 1811.12926; Bravyi–Gosset–König Science 2018; Aaronson 0910.4698 | Cross et al., PRA 100, 032328 (2019). Bravyi, Gosset, König, "Quantum advantage with shallow circuits", Science 362, 308–311 (2018), arXiv:1704.00690. Aaronson 0910.4698 is titled **"BQP and the Polynomial Hierarchy"**; it is the paper that introduces Fourier checking, but the title does not name it, so cite it by its real title. All Qiskit functions exist (§2). | Confirmed | https://export.arxiv.org/api/query?id_list=1811.12926,1704.00690,0910.4698 |
| 18 | HHL + caveats | PRL 103, 150502 (2009), 0811.3171; Aaronson Nat. Phys. 2015 | Crossref: "Quantum Algorithm for Linear Systems of Equations", PRL **103(15)**, 150502 (2009). (arXiv's journal_ref is garbled as "vol. 15, no. 103"; the DOI and Crossref are correct.) Aaronson, "Read the fine print", Nature Physics **11**, 291–293 (2015), DOI 10.1038/nphys3272. **No HHL class exists in qiskit-algorithms 0.4.0, Qiskit 2.5 or PennyLane 0.45.1**, so it must be built on Studio primitives (QPE + controlled rotation). | Confirmed | https://api.crossref.org/works/10.1103/PhysRevLett.103.150502 ; https://api.crossref.org/works/10.1038/nphys3272 (nature.com redirected to a login page) |
| 19 | Block encodings Select / PrepSelPrep / Qubitization / FABLE | Camps & Van Beeumen 2205.00081 | "FABLE: Fast Approximate Quantum Circuits for Block-Encodings", published at IEEE QCE 2022, DOI 10.1109/QCE53715.2022.00029. All four PennyLane templates exist. | Confirmed | https://export.arxiv.org/api/query?id_list=2205.00081 |
| 20 | QSVT | Gilyén, Su, Low, Wiebe 1806.01838 | STOC 2019, pp. 193–204, DOI 10.1145/3313276.3316366. PennyLane has `QSVT` / `qsvt` (and `GQSP`). | Confirmed | https://export.arxiv.org/api/query?id_list=1806.01838 |
| 21 | qDRIFT, CommutingEvolution | Campbell PRL 2019, 1811.08017 | "A random compiler for fast Hamiltonian simulation", PRL 123, 070503 (2019). Qiskit `qiskit.synthesis.QDrift`; PennyLane `QDrift` and `CommutingEvolution` exist. | Confirmed | https://export.arxiv.org/api/query?id_list=1811.08017 |
| 22 | VarQITE / VarQRTE, p-VQD | McArdle 1804.03023; Yuan et al. Quantum 2019; Barison 2101.04579 | McArdle et al., npj Quantum Inf 5, 75 (2019). Yuan, Endo, Zhao, Li, Benjamin, "Theory of variational quantum simulation", Quantum 3, 191 (2019), arXiv:1812.08767 (that arXiv id was not in the claim). Barison, Vicentini, Carleo, Quantum 5, 512 (2021). `VarQITE`, `VarQRTE` and `PVQD` are in qiskit-algorithms 0.4.0, which is unsupported. | Confirmed | https://export.arxiv.org/api/query?id_list=1804.03023,1812.08767,2101.04579 |
| 23 | ADAPT-VQE | Grimsley et al. Nat. Commun. 2019, 1812.11173 | Nature Communications 10, 3007 (2019). `AdaptVQE` is in qiskit-algorithms. EXT of VQE. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=1812.11173 |
| 24 | QMC amplitude estimation | Montanaro 1504.06987; PennyLane QuantumMonteCarlo | "Quantum speedup of Monte Carlo methods", Proc. R. Soc. A 471, 20150301 (2015). `QuantumMonteCarlo` exists. EXT of AE. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=1504.06987 |
| 25 | Hamiltonian phase estimation | — | `HamiltonianPhaseEstimation` is in qiskit-algorithms 0.4.0. EXT of QPE + item 7 evolution. | Confirmed; EXT | installed package |
| 26 | Quantum Bayesian inference | Low, Yoder, Chuang PRA 2014 | "Quantum inference on Bayesian networks", PRA **89**, 062315 (2014), arXiv:1402.7359. qiskit-machine-learning 0.9.1 ships `QBayesian`, which cites this paper. | Confirmed | https://api.crossref.org/works/10.1103/PhysRevA.89.062315 |
| 27 | qPCA; partition function | Lloyd, Mohseni, Rebentrost Nat. Phys. 2014; LANL | "Quantum principal component analysis", Nature Physics 10, 631 (2014), arXiv:1307.0401. The LANL table of contents has "Quantum Principal Component Analysis" and "17 Quantum Partition Function". | Confirmed | https://export.arxiv.org/api/query?id_list=1307.0401 ; https://arxiv.org/pdf/1804.03719v3 |
| 28 | State prep, QROM, BBQRAM | Babbush et al. 2018; Giovannetti, Lloyd, Maccone 2008 | Babbush et al., "Encoding Electronic Spectra in Quantum Circuits with Linear T Complexity", PRX 8, 041015 (2018), arXiv:1805.03662; this is the QROM paper. Giovannetti, Lloyd, Maccone, "Quantum random access memory", PRL 100, 160501 (2008), arXiv:0708.1879. PennyLane has `QROM` and `BBQRAM`. EXT of state_prep / data_loader. | Confirmed; EXT | https://export.arxiv.org/api/query?id_list=1805.03662,0708.1879 |
| 29 | Dürr–Høyer; adiabatic | quant-ph/9607014; quant-ph/0001106 / 0104129 | Dürr & Høyer, "A Quantum Algorithm for Finding the Minimum" (1996, preprint). Farhi, Goldstone, Gutmann, Sipser, "Quantum Computation by Adiabatic Evolution" (2000, preprint). Farhi et al., "A Quantum Adiabatic Evolution Algorithm Applied to Random Instances of an NP-Complete Problem", Science 292, 472–475 (2001). Dürr–Høyer is EXT of Grover. | Confirmed | https://export.arxiv.org/api/query?id_list=quant-ph/9607014,quant-ph/0001106,quant-ph/0104129 ; https://api.crossref.org/works/10.1126/science.1057726 |

## 4. Sources (Appendix C.1)

| Source | Finding | Status | URL (retrieved 2026-11-03) |
|---|---|---|---|
| (a) Abhijith J. et al., "Quantum Algorithm Implementations for Beginners" | ACM TQC 3(4), article 18, pp. 1–92, published 2022-07-07, DOI 10.1145/3517340, arXiv:1804.03719 (v3). Has 34 authors; the abstract says it surveys 20 algorithms. | Confirmed | https://arxiv.org/abs/1804.03719 ; https://api.crossref.org/works/10.1145/3517340 |
| (a) lanl/quantum_algorithms LICENSE | "BSD-3 license", Copyright (c) 2020, Triad National Security, LLC; LA-CC-16-032. The licence includes a no-endorsement clause and requires keeping the notice. The repo holds QASM and subroutines folders only. | Confirmed | https://github.com/lanl/quantum_algorithms ; https://raw.githubusercontent.com/lanl/quantum_algorithms/master/LICENSE.md |
| (b) Dalzell, McArdle, Berta et al. | arXiv:2310.03011 (13 authors). Published by Cambridge University Press as *Quantum Algorithms: A Survey of Applications and End-to-end Complexities*, 2025 (online dates 24 Apr / 3 May 2025), DOI 10.1017/9781009639651. **Open access under CC BY-NC-ND 4.0**: cite it, do not adapt its text. | Confirmed | https://export.arxiv.org/api/query?id_list=2310.03011 ; https://www.cambridge.org/core/product/identifier/9781009639651/type/book |
| (c) MQT Bench | Quetschlich, Burgholzer, Wille, Quantum 7, 1062 (2023-07-20), DOI 10.22331/q-2023-07-20-1062. The article is CC BY 4.0. The tool is **MIT** licensed (© TUM Chair for Design Automation, Munich Quantum Software Company). | Confirmed | https://quantum-journal.org/papers/q-2023-07-20-1062/ ; https://pypi.org/pypi/mqt.bench/json ; https://raw.githubusercontent.com/munich-quantum-toolkit/bench/main/LICENSE |
| (d) qiskit-machine-learning paper | Sahin, Altamura, Wallis, Wood, Dekusar et al., "Qiskit Machine Learning: an open-source library for quantum machine learning tasks at scale on quantum hardware and classical simulators", arXiv:2505.17756 (2025-05-23); no journal_ref found. | Confirmed (preprint) | https://export.arxiv.org/api/query?id_list=2505.17756 |
| (e) Quantum Algorithm Zoo | Maintained by Stephen Jordan; GitHub repo stephenjordan/stephenjordan.github.io. No licence or reuse terms in the first 100k characters, and no last-updated date. | Partially verified (licence **unverifiable**: treat as citation only) | https://quantumalgorithmzoo.org/ |
| (f) PennyLane, Qiskit licences | Both report `license_expression: Apache-2.0` on PyPI. qiskit-algorithms, qiskit-machine-learning and qiskit-nature are also Apache-2.0; qiskit-aer reports "Apache 2.0". | Confirmed | https://pypi.org/pypi/pennylane/json ; https://pypi.org/pypi/qiskit/json |

## 5. Discrepancies and tier suggestions

1. **Item 12 citation is wrong.** arXiv:2209.08293 is a number-theory paper, not Pegasos QSVC. Replace it with Gentinetta, Thomsen, Sutter, Woerner, arXiv:2203.00031, Quantum 8, 1225 (2024). Add Shalev-Shwartz et al. for the Pegasos algorithm itself; that is the reference qiskit-machine-learning uses.
2. **qiskit-algorithms is officially unsupported by IBM.** Its last release was 2025-08-29, and it already triggers Qiskit 2.1 deprecations internally, so expect breakage at Qiskit 3.0. It works on 2.5.2 today.
   - Suggestion: keep the existing approach and implement items 3, 5, 10, 22, 23 and 25 on Studio primitives.
   - At most, use qiskit-algorithms as an optional dev or test-only reference oracle. Do not make it a runtime dependency.
   - Do not move these items down a tier because of the library, since they do not need it.
3. **qiskit-nature compatibility is contradictory.** Metadata says `qiskit<3.0,>=1.4`, but the 0.8 release note says "maximum 2.0". It also hard-depends on qiskit-algorithms.
   - Suggestion: for item 9, use the PennyLane `UCCSD`/`AllSinglesDoubles` templates plus Qiskit `excitation_preserving`.
   - Keep qiskit-nature optional, or out of scope. Molecular integrals would also need pyscf, which is not installed.
4. **qiskit-machine-learning 0.9.1 is compatible** (`qiskit>=2.0`, migrated to Qiskit 2.0). It is the only Qiskit add-on that is safe as an optional dependency, for items 12, 13 and 26.
5. **Deprecated Qiskit class names** appear in the claims for items 15 and 17: `DraperQFTAdder`, `RGQFTMultiplier`, and implicitly `QuantumVolume`, `IQP`, `HiddenLinearFunction`, `FourierChecking` and `GraphState`. Use the function or Gate forms in §2.
6. **Item 18 (HHL)** has no library implementation in any pinned or compatible package. It needs a from-primitives build. Keep it at a lower or "educational" tier with the Aaronson caveats (Nat. Phys. 11, 291–293, 2015).
7. **Item 17 wording.** Aaronson arXiv:0910.4698 is titled "BQP and the Polynomial Hierarchy". Cite it by that title, not as a "Fourier checking" paper.
8. **Licence notes, not errors.**
   - Dalzell et al. is CC BY-NC-ND 4.0, so cite only.
   - LANL code is BSD-3, so keep the notice if any code is reused (clean room preferred).
   - Quantum Algorithm Zoo has no licence found.
9. **Version drift, informational.** qiskit 2.6.1 and qiskit-aer 0.18.2 are released; the pins are 2.5.2 and 0.18.0. This has no impact on the findings above.

## Added while building (2026-11-04)

| Item | Source checked | Result |
|---|---|---|
| 7 (Trotter–Suzuki) | Crossref for the primary papers the component cites: H. F. Trotter, "On the product of semi-groups of operators", Proc. Amer. Math. Soc. 10, 545–551 (1959), doi 10.1090/S0002-9939-1959-0108732-6; M. Suzuki, "General theory of fractal path integrals with applications to many-body theories and statistical physics", J. Math. Phys. 32, 400–407 (1991), doi 10.1063/1.529425 | Confirmed (the brief cited only the library implementations) |

| 18 (HHL) | arXiv API for quant-ph/0407010: M. Möttönen, J. J. Vartiainen, V. Bergholm, M. M. Salomaa, "Transformation of quantum states using uniformly controlled rotations", Quant. Inf. Comp. 5, 467 (2005). Used for the exact, invertible preparation of \|b> (and in rows 19, 24, 26–28) | Confirmed |
| 19 (block encodings) | arXiv API for 1202.5822: A. M. Childs, N. Wiebe, "Hamiltonian Simulation Using Linear Combinations of Unitary Operations", Quantum Inf. Comput. 12, 901–924 (2012). Its listed DOI 10.26421/QIC12.11-12 names the journal issue: Crossref returns no title for it, so the component cites the arXiv id only | Confirmed (arXiv); DOI is an issue DOI |
| 20 (QSVT) | Crossref and arXiv for the phase-angle method: Y. Dong, X. Meng, K. B. Whaley, L. Lin, "Efficient phase-factor evaluation in quantum signal processing", Phys. Rev. A 103, 042419 (2021), doi 10.1103/PhysRevA.103.042419, arXiv:2002.11649. The component computes its angles by this optimisation approach (least squares at Chebyshev nodes) | Confirmed |
| 21 (qDRIFT) | Crossref: doi 10.1103/PhysRevLett.123.070503, PRL 123, 070503 (2019-08-14). The published title is "Random Compiler for Fast Hamiltonian Simulation"; the arXiv title starts "A random compiler…" | Confirmed (title differs by the article) |
| 22 (variational evolution) | Crossref DOIs for the three papers in the row: npj Quantum Inf. 5, 75 (2019), doi 10.1038/s41534-019-0187-2; Quantum 3, 191 (2019), doi 10.22331/q-2019-10-07-191; Quantum 5, 512 (2021), doi 10.22331/q-2021-07-28-512 | Confirmed |
| 23 (ADAPT-VQE) | Crossref: Nat. Commun. 10, 3007 (2019), doi 10.1038/s41467-019-10988-2 | Confirmed |
| 24 (QMC) | Crossref: Proc. R. Soc. A 471, 20150301 (2015), doi 10.1098/rspa.2015.0301. Added the source of the confidence interval: G. Brassard, P. Høyer, M. Mosca, A. Tapp, "Quantum amplitude amplification and estimation", Contemp. Math. 305, 53–74 (2002), doi 10.1090/conm/305/05215, arXiv:quant-ph/0005055 | Confirmed |
| 25 (Hamiltonian phase estimation) | The row gave no primary source. Added D. S. Abrams, S. Lloyd, "A Quantum Algorithm Providing Exponential Speed Increase for Finding Eigenvalues and Eigenvectors", PRL 83, 5162–5165 (1999), doi 10.1103/PhysRevLett.83.5162 (Crossref), and A. Yu. Kitaev, "Quantum measurements and the Abelian Stabilizer Problem", arXiv:quant-ph/9511026 (arXiv API) | Confirmed (added) |
| 27 (qPCA) | Crossref: Nature Physics 10, 631–633 (2014), doi 10.1038/nphys3029 | Confirmed |
| 28 (QROM) | Crossref: PRX 8, 041015 (2018), doi 10.1103/PhysRevX.8.041015; PRL 100, 160501 (2008), doi 10.1103/PhysRevLett.100.160501 | Confirmed |
| 29 (Dürr–Høyer) | arXiv API for quant-ph/9605034: M. Boyer, G. Brassard, P. Høyer, A. Tapp, "Tight bounds on quantum searching", Fortschr. Phys. 46, 493–506 (1998): the exponential search Dürr–Høyer relies on when the number of marked items is unknown | Confirmed (added) |

### Tier 2 build notes (2026-11-04)

Rows 18–29 are in `backend/qstudio_nodes/qstudio_nodes/library/advanced.py`, each checked against numpy or scipy by `tests/acceptance/test_components.py`. What differed from the brief while building:

- **Row 18:** HHL is built from Studio primitives, as the row says: Trotter exp(iAt), signed phase estimation, a uniformly controlled RY and uncomputation. Aaronson's caveats are in the component's limits.
- **Row 19:** FABLE is exact by default. Its compression (dropping small Walsh–Gray angles) is an option, checked against the bound of half the sum of the dropped angles. Complex matrices are not covered (the paper adds an RZ layer).
- **Row 22:** real-time McLachlan cannot leave a point where the metric is singular. From all-zero parameters on the 2-site Ising chain it reaches only fidelity 0.71; from generic parameters it reaches 0.99999. The check starts from generic parameters, and the limit is stated.
- **Row 23:** ADAPT needs a reference in the ground state's symmetry sector. On the XXZ chain, \|000> is an eigenvector, so every gradient vanishes.
- **Row 25:** the most likely energy is one of the two grid points around an off-grid eigenvalue, not always the nearest one, because Trotter error moves it slightly. The stated tolerance is one grid step.
- **Row 27:** quantum PCA is **experimental**. The eigenvalue read-out passes, but exp(-i rho t) is built from rho's classical Pauli decomposition rather than by density-matrix exponentiation over copies of rho. The partition function is computed for classical Ising models by Montanaro's Monte Carlo estimator, with E(x) tabulated.
- **Row 28:** the plain lookup QROM is used, one multi-controlled X per set bit, not Babbush et al.'s unary iteration. Bucket-brigade QRAM is not included. State preparation **extends** the existing State Prep node with a `rotations` mode, a unitary gate circuit, rather than adding a node.
| 3 (iterative phase estimation) | arXiv API for A. Yu. Kitaev, "Quantum measurements and the Abelian Stabilizer Problem", quant-ph/9511026; Crossref for doi 10.1103/PhysRevA.76.030306: Dobšíček, Johansson, Shumeiko, Wendin, "Arbitrary accuracy iterative quantum phase estimation algorithm using a single ancillary qubit: A two-qubit benchmark", Phys. Rev. A 76, 030306 (2007) | Confirmed. The arXiv title of quant-ph/0610214 is shorter ("Arbitrary accuracy iterative phase estimation algorithm as a two qubit benchmark"); the component cites the published title |
| 14 (QAOA embedding) | arXiv API for S. Lloyd, M. Schuld, A. Ijaz, J. Izaac, N. Killoran, "Quantum embeddings for machine learning", 2001.03622 (the paper PennyLane's QAOAEmbedding cites) | Confirmed (preprint; no journal_ref on arXiv) |
| 14 (amplitude encoding) | arXiv API for M. Möttönen, J. J. Vartiainen, V. Bergholm, M. M. Salomaa, "Transformation of quantum states using uniformly controlled rotations", quant-ph/0407010, journal_ref Quant. Inf. Comp. 5, 467 (2005) | Confirmed |
| 15 (phase adder, multiplier) | arXiv API for S. Beauregard, "Circuit for Shor's algorithm using 2n+3 qubits", quant-ph/0205095, journal_ref Quantum Inf. Comput. 3(2), 175–185 (2003); L. Ruiz-Perez, J. C. Garcia-Escartin, "Quantum arithmetic with the Quantum Fourier Transform", 1411.5949, Quantum Inf. Process. 16, 152 (2017), doi 10.1007/s11128-017-1603-1 | Confirmed |
| 17 (quantum volume) | arXiv API for F. Mezzadri, "How to generate random matrices from the classical compact groups", math-ph/0609050, journal_ref Notices of the AMS 54, 592–604 (2007) (the Haar sampling the component uses) | Confirmed |
| 11 (QAOA, builders) | arXiv API for E. Farhi, J. Goldstone, S. Gutmann, "A Quantum Approximate Optimization Algorithm", 1411.4028; S. Hadfield et al., "From the Quantum Approximate Optimization Algorithm to a Quantum Alternating Operator Ansatz", 1709.03489, Algorithms 12(2), 34 (2019), doi 10.3390/a12020034; A. Lucas, "Ising formulations of many NP problems", 1302.5843, Frontiers in Physics 2, 5 (2014), doi 10.3389/fphy.2014.00005 | Confirmed |
| 9 (chemistry ansätze) | arXiv API for J. Romero et al., "Strategies for quantum computing molecular energies using the unitary coupled cluster ansatz", 1701.02691 (no journal_ref on arXiv); J. M. Arrazola et al., "Universal quantum circuits for quantum chemistry", 2106.13839, Quantum 6, 742 (2022); P. Kl. Barkoutsos et al., 1805.04340, Phys. Rev. A 98, 022322 (2018). Also checked: `pennylane.qchem.molecular_hamiltonian` in 0.45.1 builds H2 (4 qubits) and LiH (6 qubits, 2 active electrons in 3 orbitals) with its own differentiable Hartree–Fock, without pyscf or openfermion | Confirmed; row 9 is buildable without new dependencies |
| 12 (kernels) | Crossref for doi 10.22331/q-2024-01-11-1225 (Gentinetta, Thomsen, Sutter, Woerner, "The complexity of quantum support vector machines", Quantum 8, 1225) and doi 10.1007/s10107-010-0420-4 (Shalev-Shwartz, Singer, Srebro, Cotter, "Pegasos: primal estimated sub-gradient solver for SVM", Mathematical Programming 127(1), 3–30, published online 2010, issue dated 2011); arXiv API for T. Hubregtsen et al., "Training Quantum Embedding Kernels on Near-Term Quantum Computers", 2105.02276, Phys. Rev. A 106, 042431 (2022), and M. Schuld, N. Killoran, "Quantum machine learning in feature Hilbert spaces", 1803.07128, PRL 122, 040504 (2019) | Confirmed. The Pegasos-QSVC citation is arXiv:2203.00031, as corrected in row 12 above |
| 13 (QNNs) | arXiv API for M. Schuld, A. Bocharov, K. Svore, N. Wiebe, "Circuit-centric quantum classifiers", 1804.00633, PRA 101, 032308 (2020); M. Schuld, V. Bergholm, C. Gogolin, J. Izaac, N. Killoran, "Evaluating analytic gradients on quantum hardware", 1811.11184, PRA 99, 032331 (2019); K. Mitarai, M. Negoro, M. Kitagawa, K. Fujii, "Quantum Circuit Learning", 1803.00745, PRA 98, 032309 (2018) | Confirmed |
