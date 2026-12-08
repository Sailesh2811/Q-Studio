# QML feature matrix (Phase 1.8, B-M1)

Internal document, not published with the docs site.

## What was observed of the reference site

| | |
|---|---|
| Site | qml.qvertex.tech (a third party's site: the full clean-room rules apply, as decided on 2026-10-24) |
| When | 2026-10-24 |
| How | One visit as an anonymous visitor: the home page, in a local headless Chromium, the way any visitor's browser loads it. No sign-in, no account, no crawling. |
| What a visitor sees | Only a sign-in screen: an email field, a password field, a sign-in button, a "forgot your password" link and a "create your account" link. |
| What the browser loaded | The page document, four script bundles from the site itself, and one web-font stylesheet. No API calls happened before sign-in. |
| Captures kept | None in this repository. A screenshot of the sign-in page was taken during the visit and kept outside the repo, because no images, text or styling of the reference site may live here (acceptance criterion 9). This page describes the visit in our own words. |

**Consequence.** Every feature of the site sits behind its sign-in, which the clean-room rules forbid getting past. On 2026-10-24 you chose: *skip parity with the site and build against the prompt's own checklist*. So:
- **every row of the checklist below is "unclear: not observable"** for the site;
- **no feature is assumed to exist there, or not to exist.**

The gap analysis compares the checklist with **our** platform only.

## Checklist status on the reference site

| # | Checklist item | On qml.qvertex.tech |
|---|---|---|
| 1 | Dataset selection and upload | unclear: not observable (behind sign-in) |
| 2 | Data encoding / feature maps (angle, amplitude, basis, ZZ-style) | unclear: not observable |
| 3 | Trainable circuits (variational ansätze) | unclear: not observable |
| 4 | QNN / VQC classifiers | unclear: not observable |
| 5 | Quantum kernels and QSVM | unclear: not observable |
| 6 | Hybrid quantum-classical models | unclear: not observable |
| 7 | Training controls (optimizer, learning rate, epochs, batch size) | unclear: not observable |
| 8 | Loss and metric displays | unclear: not observable |
| 9 | Evaluation (accuracy, confusion matrix, ROC, learning curves) | unclear: not observable |
| 10 | Classical baselines for comparison | unclear: not observable |
| 11 | Hardware vs simulator selection | unclear: not observable |
| 12 | Noise settings | unclear: not observable |
| 13 | Model save and export | unclear: not observable |
| 14 | Explanations and visualizations (circuit diagrams, Bloch spheres, decision boundaries) | unclear: not observable |
| 15 | Tutorials or templates | unclear: not observable |

User flows, technical behaviour (what runs in the browser and what on a server, file formats, response times) and quality notes for the site: **not observable**, for the same reason. Nothing is written about them here, so nothing could be a guess presented as a fact.

## Gap analysis: the checklist against our platform

"Before" is the platform at the start of Phase 1.8. "Where it fits" maps each missing or partial item to our node, edge, dataset and artifact model.

| # | Item | Before | Where it fits / what Phase 1.8 adds |
|---|---|---|---|
| 1 | Dataset selection and upload | missing | Part A: datasets (upload, versions, statistics), the **Dataset** node, `Table` edges |
| 2a | Angle encoding | partial: a builder inside the VQC, not a node | **Angle encoder** subroutine node (`x`, unitary) |
| 2b | Amplitude encoding | partial: the Data Loader prepares one vector | the Data Loader stays; amplitude encoding is a state preparation, which can't be compiled once and re-bound per sample, so it is not offered as a trainable feature map (see "Conflicts") |
| 2c | Basis encoding | partial: VQC toy data only | **Basis encoder** subroutine node (`rx(π·x)`, unitary) |
| 2d | ZZ feature map | missing | **ZZ feature map** subroutine node (pairwise terms through the `xx` feature symbol) |
| 3 | Variational ansätze | partial: RealAmplitudes builder | **RealAmplitudes**, **EfficientSU2**, **Strongly entangling layers** subroutine nodes (`theta`, unitary) |
| 4a | VQC classifier | partial: binary, inline toy data, training accuracy only | VQC v2: `Table` input, one-vs-rest multi-class, mini-batches, `Model` output, validation metrics |
| 4b | QNN regression | missing | **QNN regressor** (hybrid) |
| 5 | Quantum kernel / QSVM | missing | **Quantum kernel** (compute-uncompute fidelity, sampled) and **QSVM** (precomputed-kernel SVM) |
| 6 | Hybrid models | partial: the hybrid engine | **Hybrid head**: quantum expectation features feeding a trained classical linear/logistic head |
| 7 | Training controls | partial: optimizer, max iterations, learning rate (Adam) | adds batch size, epochs (reported) and a seed |
| 8 | Loss and metric displays | partial: live loss | live per-iteration batch metric, loss and metric curves saved as artifacts |
| 9 | Evaluation | missing | **Evaluate** node: accuracy, precision, recall, F1, confusion matrix, ROC/AUC; MSE, MAE, R² |
| 10 | Classical baselines | missing | **Classical baseline** node (logistic regression, SVM, small MLP) on the same split |
| 11 | Hardware vs simulator | have | reused: every model node runs on the stage's backend |
| 12 | Noise settings | have | reused: conditions per backend |
| 13 | Model save and export | partial: weights output, circuit export | `Model` artifacts, **Load model**, **Predict**, export (Qiskit, PennyLane, QASM 3), deploy as a predict API |
| 14 | Visualizations | partial: circuit diagrams, Bloch spheres | adds decision boundary (2-D, opt-in), kernel-matrix heatmap, confusion matrix, ROC curve, all saved as artifacts |
| 15 | Tutorials and templates | partial: 4 QML templates on toy data | templates on real datasets that ship with scikit-learn, each run in CI |

## Conflicts with our design rules (flagged)

1. **Template data.** Templates need real data that CI always has. Plan: import scikit-learn's bundled datasets (Iris, Breast Cancer Wisconsin, Wine, Diabetes) as ordinary dataset versions, labelled with their source and license (`PROVENANCE.md`). They are real data, not demo or synthetic data.
2. **Decision boundaries cost runs.** A 2-D boundary on a G×G grid is G² model evaluations. It is opt-in, with the evaluation count stated before it runs; never automatic.
3. **Amplitude encoding as a trainable feature map** would need a fresh state preparation per sample. That can't be compiled once and re-bound, which every other model here relies on, and it would break the stage's single compile. It is left out as a feature-map node, and this is recorded in the parity report. The Data Loader keeps amplitude and MPS loading for single vectors.
4. **Kernel entries are sampled.** Each fidelity is estimated from shots (compute-uncompute: P(0…0)), so the kernel has shot noise. The node states the shot count and runs on hardware too. Exact fidelities would need statevector access the hybrid context does not give.
