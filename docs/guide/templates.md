# Templates

> **Status: Shipped.** Limit: five multiphysics templates are Experimental and not in this release on hosted Studio (below).

A **template** is a workflow that ships with the release: a saved workflow file in `templates/workflows`. Templates are read-only. To use one, you copy it into your project as your own workflow.

New projects start **empty**. Nothing is added to them for you; the templates wait in the gallery.

## Open the gallery

- **Browse templates…** in the top bar's File menu;
- **From a template…** in the Project panel's **+** menu, or **Browse templates** when the project has no workflows;
- **Browse templates** in the [command palette](/guide/code-view#the-command-palette).

Type in **Search templates** to filter. It matches the title, the description, what the template demonstrates, and its tags.

## A template card

Each card shows:

| part | where it comes from |
|---|---|
| title and description | the template file |
| **✓ Verified *date*** | only in a release build, see [Verified](#verified) |
| **Shows** | what the template demonstrates (editorial, in the template file) |
| **Qubits** | derived: the widest circuit the graph builds (a quantum stage's width, or a node's `n`) |
| **Backends** | derived: the backends CI runs it on |
| **Version** | the template's version, for example `1.0.0` |
| tags | editorial, such as `grover`, `qml`, `dataset` |
| **Use template** | copies it into this project |

What each template demonstrates and the backends it is tested on are written into the template file (see the [table](#the-templates)). Qubits and backends are **derived, never typed**: `scripts/template_metadata.py --write` computes them, and CI fails (`--check`) when a file is not current.

## Use a template

**Use template** copies the template into the current project as a new workflow of your own, and opens it.

- The copy records where it came from: the template's id, version and title ("Created from template *X* v*N*"). The platform stores this with the workflow and returns it as `template`; in the Project panel the workflow carries a small *template* tag, and its tooltip names the template and version.
- The copy is yours. You can edit, rename or delete it like any other workflow.
- Later releases may update a template; that **never changes copies** already made from it.

The templates that use data (tag `dataset`) read a sample dataset that ships with scikit-learn. It is imported into your workspace the first time the workflow uses it.

## Verified

A card shows **✓ Verified *date*** only when both are true:

1. The app is a **release build**. A local or development build shows no Verified mark at all.
2. **All** of that template's acceptance tests passed in CI, on every backend listed for it, for **that exact version** of the template.

How it works:

- The `backend` job in `.github/workflows/ci.yml` runs the acceptance tests (`tests/acceptance/test_templates.py`) with `TEMPLATE_VERIFICATION_OUT` set. Each test checks the template's purpose, not only that it runs: for example, that Grover's marked state comes out on top, or that Shor finds the factors 3 and 5.
- A hook in `tests/conftest.py` writes `template-verification.json`: for each template whose tests all passed (none failed or skipped, and every listed backend ran), its version, the commit, the CI run and the date.
- The `release-build` job builds the app with that file embedded, then checks that every verified template's mark is in the bundle. It fails if no template was verified.

Hover the mark for the date, the CI run and the commit. A template edited since (with a new version) shows no mark until CI passes that version.

## Experimental templates

> **Status: Not in this release** on hosted (production) Studio: the five multiphysics templates marked
> *experimental* (`mp-channel-mixing-reaction`, `mp-heated-cavity`, `mp-heater-placement`,
> `mp-lid-driven-cavity`, `mp-lid-driven-cavity-3d`) are never Verified, so production builds leave them out of
> the gallery and production servers out of template listings. They stay in `templates/workflows` and in a
> development build, with their *Experimental* label. `mp-heated-cavity-3d` is verified and ships.

## The templates

| category | id | title | demonstrates | qubits | tested on |
|---|---|---|---|---|---|
| Algorithms | `amplitude-amplification` | Amplitude amplification | Amplitude amplification of an arbitrary state preparation. | 2 | `aer_shots`, `pennylane_default` |
| Algorithms | `bayesian-network` | Bayesian network inference | Probabilistic inference by sampling a Bayesian network. | 3 | `aer_shots`, `pennylane_default` |
| Algorithms | `bernstein-vazirani` | Bernstein–Vazirani | Recovering a hidden bit string with one query. | 4 | `aer_shots`, `pennylane_default` |
| Algorithms | `bitstring-bridge` | Bitstring → Grover Bridge | Turning measured bitstrings into a phase oracle, so one stage's result drives a Grover search. | 3 | `aer_shots`, `pennylane_default` |
| Algorithms | `custom-oracle-grover` | Custom Oracle → Grover | A hand-built oracle block plugged into Grover's slot. | 4 | `aer_shots`, `pennylane_default` |
| Algorithms | `deutsch-jozsa` | Deutsch–Jozsa | Telling a constant function from a balanced one with a single query. | 3 | `aer_shots`, `pennylane_default` |
| Algorithms | `dynamic-feedforward` | Dynamic circuit · feed-forward | A mid-circuit measurement steering a later gate (a dynamic circuit). | 2 | `aer_shots` |
| Algorithms | `grover-search` | Grover Search | Amplitude amplification with a built-in phase oracle: the marked item comes out on top. | 3 | `aer_shots`, `pennylane_default` |
| Algorithms | `hhl-linear-solver` | HHL linear solver | Solving a linear system with the HHL algorithm. | 5 | `aer_shots`, `pennylane_default` |
| Algorithms | `hilbert-schmidt-test` | Hilbert–Schmidt test | How close two gates are, from one circuit. | 2 | `aer_shots`, `pennylane_default` |
| Algorithms | `amplitude-estimation-iterative` | Iterative amplitude estimation | Amplitude estimation without phase estimation, with a confidence interval. | — | `aer_shots`, `pennylane_default` |
| Algorithms | `iterative-qpe` | Iterative phase estimation | Phase estimation with one reused ancilla and feed-forward (a dynamic circuit). | 2 | `aer_shots` |
| Algorithms | `monte-carlo-option-pricing` | Option pricing by amplitude estimation | Estimating an expectation value with quadratically fewer samples. | 9 | `aer_shots`, `pennylane_default` |
| Algorithms | `qpe-t-gate` | Phase Estimation · T gate | Phase estimation reading the T gate's phase (1/8) exactly. | 4 | `aer_shots`, `pennylane_default` |
| Algorithms | `quantum-counting` | Quantum counting | Counting the marked items by phase estimation of the Grover iterate. | 6 | `aer_shots`, `pennylane_default` |
| Algorithms | `quantum-volume` | Quantum volume circuit | A quantum-volume model circuit and its heavy outputs. | 3 | `aer_shots`, `pennylane_default` |
| Algorithms | `quantum-walk` | Quantum walk on a cycle | A discrete-time quantum walk on a cycle. | 4 | `aer_shots`, `pennylane_default` |
| Algorithms | `shor-15` | Shor (N=15) | Shor's period finding factoring 15. | 12 | `aer_shots`, `pennylane_default` |
| Algorithms | `shor-nested` | Shor · nested composites | The same factoring, built from nested composite blocks. | 12 | `aer_shots`, `pennylane_default` |
| Algorithms | `simon-mask` | Simon's algorithm | Simon's algorithm: a hidden XOR-mask from a few queries and a GF(2) solve. | 6 | `aer_shots`, `pennylane_default` |
| Algorithms | `state-fidelity` | State fidelity | The overlap of two prepared states by compute-uncompute. | 1 | `aer_shots`, `pennylane_default` |
| Algorithms | `swap-test` | Swap test | The overlap of two states from one ancilla. | 3 | `aer_shots`, `pennylane_default` |
| States and protocols | `circuit-assertions` | Circuit with assertions | Testing a circuit with probability and expectation assertions. | 3 | `aer_shots`, `pennylane_default` |
| States and protocols | `entanglement-swapping` | Entanglement swapping | Entangling two qubits that never interact (a dynamic circuit). | 4 | `aer_shots` |
| States and protocols | `ghz-state` | GHZ state | A GHZ state: all zeros or all ones, never in between. | 4 | `aer_shots`, `pennylane_default` |
| States and protocols | `graph-state` | Graph state | A graph state from Hadamards and CZs. | 4 | `aer_shots`, `pennylane_default` |
| States and protocols | `superdense-coding` | Superdense coding | Two classical bits through one qubit of a shared Bell pair. | 2 | `aer_shots`, `pennylane_default` |
| States and protocols | `teleportation` | Teleportation | Teleporting a qubit with real feed-forward corrections (a dynamic circuit). | 3 | `aer_shots` |
| Arithmetic | `draper-adder` | Draper QFT adder | Addition in the Fourier basis, without carry qubits. | 4 | `aer_shots`, `pennylane_default` |
| Arithmetic | `integer-comparator` | Integer comparator | Comparing a register with a constant, with no ancilla. | 4 | `aer_shots`, `pennylane_default` |
| Arithmetic | `phase-adder` | Phase adder | Adding a constant in the Fourier basis. | 3 | `aer_shots`, `pennylane_default` |
| Arithmetic | `qft-multiplier` | QFT multiplier | Multiplying two registers in the Fourier basis. | 8 | `aer_shots`, `pennylane_default` |
| Machine learning | `amplitude-embedding` | Amplitude embedding | Data loaded into amplitudes, padded and normalised. | 2 | `aer_shots`, `pennylane_default` |
| Machine learning | `iqp-embedding` | IQP embedding | The IQP feature map on fixed features, checked against PennyLane. | 3 | `aer_shots`, `pennylane_default` |
| Machine learning | `pauli-feature-map` | Pauli feature map | A Pauli feature map with Z and XY terms, checked against Qiskit. | 2 | `aer_shots`, `pennylane_default` |
| Machine learning | `qaoa-embedding` | QAOA embedding | The QAOA embedding with fixed weights, checked against PennyLane. | 2 | `aer_shots`, `pennylane_default` |
| Machine learning | `qml-quantum-kernel` | QML · Fidelity kernel matrix | A fidelity kernel matrix, symmetric and positive semidefinite. | 2 | `menos` with its sample dataset |
| Machine learning | `qml-hybrid-wine` | QML · Hybrid quantum-classical classifier on wine | A hybrid model: a parameterised circuit feeding a classical head, on three classes. | 3 | `menos` with its sample dataset |
| Machine learning | `qml-pegasos-qsvc` | QML · Pegasos QSVC | A quantum-kernel SVM trained by Pegasos sub-gradient steps. | 2 | `menos` with its sample dataset |
| Machine learning | `qml-qaoa-grover` | QML · QAOA agent → Grover | QAOA proposes good cuts; Grover amplifies the best ones. | 4 | `aer_shots`, `pennylane_default` |
| Machine learning | `qml-qnn-penguins` | QML · QNN regression on penguin body mass | QNN regression on a real dataset, with R² and error against a linear baseline. | 2 | `menos` with its sample dataset |
| Machine learning | `qml-qsvm-breast-cancer` | QML · Quantum-kernel SVM on breast cancer data | A quantum-kernel SVM (ZZ feature map) after PCA, against a classical SVM. | 2 | `menos` with its sample dataset |
| Machine learning | `qml-qnn-classifier` | QML · Sampler QNN classifier | A sampler-style QNN classifier on real data. | 2 | `menos` with its sample dataset |
| Machine learning | `qml-trainable-kernel` | QML · Trainable quantum kernel | A quantum kernel trained for kernel-target alignment, then an SVM on it. | 2 | `menos` with its sample dataset |
| Machine learning | `qml-vqc-iris` | QML · VQC on Iris, against a classical baseline | A variational classifier on a real dataset, scored on held-out rows against a classical baseline. | 2 | `menos` with its sample dataset |
| Machine learning | `qml-rule-search` | QML · learn a rule, then search | Learning a rule with a VQC, then searching for the states that satisfy it. | 3 | `aer_shots`, `pennylane_default` |
| Machine learning | `qml-train-run` | QML · train a circuit, then run it | A training loop whose trained circuit is then run and measured. | 3 | `aer_shots`, `pennylane_default` |
| Machine learning | `vqc-grover` | VQC → Grover Bridge | A trained variational classifier becomes an oracle; Grover then finds the inputs it accepts. | 4 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `commuting-evolution` | Commuting evolution | Exact time evolution of a Hamiltonian whose terms commute. | 2 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `hamiltonian-phase-estimation` | Hamiltonian phase estimation | Measuring the energy spectrum of a Hamiltonian. | 7 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `thermal-partition-function` | Thermal partition function | Computing a thermal property with amplitude estimation. | 9 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `trotter-evolution` | Trotter–Suzuki evolution | Hamiltonian time evolution by a Trotter–Suzuki product formula. | 2 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `vqd-excited-states` | VQD excited states | Excited-state energies by variational quantum deflation. | 2 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `vqe-h2-uccsd` | VQE H2 with UCCSD | VQE for H2 with the UCCSD ansatz from the Hartree–Fock state. | 4 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `vqe-h2` | VQE · H₂ molecule | VQE reaching the H₂ molecule's ground energy. | 2 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `vqe-zz-x-field` | VQE · ZZ + X field | VQE on a two-qubit ZZ coupling in a transverse X field. | 2 | `aer_shots`, `pennylane_default` |
| Chemistry and simulation | `qdrift-evolution` | qDRIFT evolution | Randomised Hamiltonian simulation (qDRIFT). | 2 | `aer_shots`, `pennylane_default` |
| Optimisation | `adiabatic-ising` | Adiabatic optimisation | Adiabatic evolution to the ground state of an optimisation problem. | 3 | `aer_shots`, `pennylane_default` |
| Optimisation | `minimum-finding` | Minimum finding (Dürr–Høyer) | Grover-based optimisation: finding a minimum. | — | `aer_shots`, `pennylane_default` |
| Optimisation | `qaoa-maxsat` | QAOA Max-3-SAT | QAOA on a satisfiability problem built from its clauses. | 5 | `aer_shots`, `pennylane_default` |
| Optimisation | `qaoa-maxcut` | QAOA · MaxCut on a square | QAOA solving MaxCut on a 4-node square. | 4 | `aer_shots`, `pennylane_default` |
| Physics | `mp-heated-cavity` | Physics · Differentially heated cavity | Natural convection (flow and heat, two-way coupled) checked against de Vahl Davis's benchmark, with a three-grid uncertainty. | — | `menos` (in-process) |
| Physics | `mp-heated-cavity-3d` | Physics · Differentially heated cube (3D) | 3D natural convection (D3Q19 flow, D3Q7 temperature) checked against a published 3D benchmark, with a three-grid uncertainty. | — | `menos` (in-process) |
| Physics | `mp-heater-placement` | Physics · Heater placement (QAOA vs exhaustive) | A coupled simulation → QUBO → QAOA pipeline, measured against the exhaustive truth (298 heat-transfer simulations, each cached by content), with the best placement and each method's pick simulated again to watch. | 12 | `menos` (in-process) |
| Physics | `mp-lid-driven-cavity` | Physics · Lid-driven cavity | A lattice Boltzmann flow solver checked against a published benchmark, with a three-grid uncertainty on every value. | — | `menos` (in-process) |
| Physics | `mp-lid-driven-cavity-3d` | Physics · Lid-driven cube (3D) | A 3D lattice Boltzmann flow solver (D3Q19) checked against a published 3D benchmark, with a three-grid uncertainty. | — | `menos` (in-process) |
| Physics | `mp-channel-mixing-reaction` | Physics · Mixing and reaction in a channel | Flow carrying a reacting species: outlet mixing, conversion and pressure drop, each with a grid-convergence uncertainty. | — | `menos` (in-process) |

The templates that use a dataset are tested on `menos`; the others on `aer_shots` and `pennylane_default`. `pennylane_default` refuses the four that need dynamic circuits (`dynamic-feedforward`, `teleportation`, `entanglement-swapping`, `iterative-qpe`) by design, and the test checks that it says so. The gallery groups the templates by category and shows every file in `templates/workflows`.

### Renamed templates

`vqe-demo` is now **`vqe-zz-x-field`**. The old id still works: it finds the same template, for example for an older copy of it.

`qml-qnn-diabetes` is now **`qml-qnn-penguins`**: the QNN regression template learns penguin body mass from the Palmer Penguins data (CC0) instead of the Diabetes study, whose source states no licence. The old id finds the new template. Copies made from the old one keep working: the Diabetes sample is still there for them.
