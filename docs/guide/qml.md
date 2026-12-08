# Quantum machine learning

> **Status: Shipped.** QML templates are verified on simulators; nothing here claims an advantage over the classical baseline shown beside each model.

The QML nodes (palette → **Quantum ML**) train quantum models on your [datasets](/guide/datasets) and evaluate them honestly, next to a classical baseline on the same rows. Every model, metric and plot is saved as an [artifact](/guide/artifacts).

A typical workflow:

```
Dataset → (Standardize) → PCA → Scale to angles → model → Evaluate
                                               ↘ Classical baseline ↗
```

Four templates show one each, on real datasets that ship with the product (three bundled with scikit-learn, and Palmer Penguins from the curated catalog):

| template | dataset | model | baseline |
|---|---|---|---|
| **VQC on Iris** | Iris | variational classifier (one-vs-rest, 3 species) | logistic regression |
| **Quantum-kernel SVM on breast cancer data** | Breast Cancer Wisconsin | QSVM on a ZZ feature map | RBF SVM |
| **QNN regression on penguin body mass** | Palmer Penguins | QNN regressor with an EfficientSU2 ansatz | ridge regression |
| **Hybrid quantum-classical classifier on wine** | Wine | hybrid head with strongly entangling layers | small MLP |

CI runs all four on MENOS. The results are what they are, and in most of them the classical baseline wins: Evaluate says so.

## Feature maps

A feature map turns one row of features into rotations. Features are the symbol `x`, one per qubit, so a model with *n* qubits takes *n* features. Scale the features to angles first (**Scale to angles**, default [0, π]). Each feature map is a unitary **subroutine**: wire it into a model's `feature_map` slot.

| node | circuit |
|---|---|
| <span id="angle-encoder">**Angle encoder**</span> | `R(scale·x_i)` on qubit *i*, with R = RY (default), RX or RZ (RZ after an H) |
| <span id="basis-encoder">**Basis encoder**</span> | `RX(π·x_i)`: binary features as a basis state |
| <span id="zz-feature-map">**ZZ feature map**</span> | H, `P(α·x_i)`, and per entangled pair `CX · P(α·(π−x_i)(π−x_j)) · CX`, repeated `reps` times; entanglement full, linear or circular |

The ZZ map's pairwise terms are bound by the model as a second symbol, `xx`. A gate angle is affine in one symbol, so the product is computed with the row's other features. The tests check this map against Qiskit's `zz_feature_map`, operator by operator.

Amplitude encoding is not offered as a feature map. It is a state preparation, which can't be compiled once and re-bound for every row, and every model here relies on that. The **Data Loader** keeps amplitude and MPS loading for a single vector.

## Ansätze

Trainable circuits, parameters `theta`. Each is a unitary subroutine: wire it into a model's `ansatz` slot.

| node | parameters |
|---|---|
| <span id="real-amplitudes">**RealAmplitudes**</span> | RY layers with CX entanglers: n·(reps+1) |
| <span id="efficient-su2">**EfficientSU2**</span> | RY and RZ layers with CX entanglers: 2n·(reps+1) |
| <span id="strongly-entangling">**Strongly entangling layers**</span> | per layer, Rot = RZ·RY·RZ on every qubit, then CNOTs to the qubit *r* ahead: 3n·layers |

The tests check these against Qiskit's `real_amplitudes` and `efficient_su2` and PennyLane's `StronglyEntanglingLayers`.

## Models

Every model trains on the **training split** of the Table on its `data` input, on the stage's backend: MENOS by default, any simulator or QPU you choose. Training goes through the variational loop, so it inherits everything that loop does:
- live iterations and metrics;
- pause, resume and cancel, with checkpoints (a cancelled run's checkpoint is an artifact you can resume from);
- time and battery caps.

Each model outputs a **Model**: parameters, circuit structure, classes, and the preprocessing its input went through. That is everything needed to predict new rows.

| node | what it learns |
|---|---|
| <span id="vqc">**VQC**</span> | a classifier: positive iff ⟨Z<sub>readout</sub>⟩ < 0, with a class-balanced squared loss. Two classes, or one-vs-rest for up to 8 (one classifier per class). |
| <span id="qnn-regressor">**QNN regressor**</span> | a regressor: the target, scaled to [−1, 1] over its training range, is read from ⟨Z<sub>readout</sub>⟩ |
| <span id="quantum-kernel">**Quantum kernel**</span> | the fidelity kernel \|⟨φ(x<sub>j</sub>)\|φ(x<sub>i</sub>)⟩\|² of the training rows (for inspection) |
| <span id="qsvm">**QSVM**</span> | a support-vector classifier on that kernel (scikit-learn's SVC with a precomputed kernel) |
| <span id="hybrid-head">**Hybrid head**</span> | ⟨Z<sub>q</sub>⟩ of every qubit feeds a classical softmax head; circuit and head train together (cross-entropy) |

**Training controls:**
- optimizer: COBYLA, L-BFGS-B, SPSA or Adam;
- iterations;
- learning rate (Adam);
- gradient rule;
- **batch size**: rows per iteration. A batch stays fixed for a whole iteration, so a gradient's evaluations see the same rows. Checkpoints keep the batch position, so a resumed run continues with the same rows;
- the seed (from the run's conditions).

The epochs completed are reported. The Run view shows:
- the loss per iteration;
- the batch accuracy (or the regressor's scaled MSE) as a second curve;
- "at this pace": the battery drain so far, scaled to the iteration cap.

**Before training**, the Run preview gives the upper bound on the stage's work, computed from the graph:
- for a trained model: at most *iterations × objective calls × rows* circuit evaluations;
- for a kernel: *m(m−1)/2* kernel circuits.

**Kernels are sampled.** Each kernel entry is the probability of measuring 0…0 after the compute-uncompute circuit U(x)·U(y)†, estimated from `shots`. So it carries shot noise, and it runs on hardware too. A kernel needs one circuit per pair of rows, so the training rows are capped (`max_train`, default 120). Subsample the Dataset node for larger data.

## Evaluate and baselines

<span id="classical-baseline">**Classical baseline**</span> trains a scikit-learn model on the **same Table and split**:
- classification: logistic regression, RBF SVM or a small MLP;
- regression: ridge, SVR or an MLP.

It stores no pickled object. It records its training split and is refitted, deterministically, whenever it predicts.

<span id="evaluate">**Evaluate**</span> computes metrics from real predictions on a held-out split (test by default):
- **classification:** accuracy; precision, recall and F1 (per class and macro); the confusion matrix; ROC curves and AUC;
- **regression:** MSE, MAE and R².

With a baseline on its `baseline` input, it evaluates both on the same rows and states which wins, quantum or classical, by how much, and on how many rows. **Decision boundary** (opt-in, `boundary_grid`): for a two-feature model, its prediction over a G×G grid with the data drawn on top. It costs G² model evaluations.

The confusion matrix, ROC curves, predicted-vs-true scatter, decision boundary and kernel matrix are saved as artifacts: SVG plots with their data beside them.

## Models after training

- <span id="predict">**Predict**</span>: a model's labels (with class probabilities) or values for every row of a split.
- <span id="load-model">**Load model**</span>: a saved model artifact, pinned by its checksum when the graph is built, so a later workflow can predict or evaluate with it.
- **Export** (Artifacts → a model → Qiskit, PennyLane, QASM 3):
  - the Python scripts run without the platform. They contain the circuit with the trained parameters bound, the decision rule, and a `preprocess(row)` that replays the recorded steps with their fitted values, so `predict(row)` takes raw columns. The tests check the exported scripts predict exactly like the platform;
  - OpenQASM 3 holds the circuit, with the features as inputs.
- **Deploy as API** (Artifacts → a model): an instance whose `POST /v1/run` takes `{"inputs": {"data": {"rows": [...]}}}` (raw columns) and returns labels and probabilities, or values. The model's preprocessing is replayed on the rows. Rows missing a column the model needs are refused, naming it. While deployed, the model artifact can't be deleted without seeing the deployment first.
