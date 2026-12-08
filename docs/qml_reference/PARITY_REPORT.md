# QML parity report (Phase 1.8, B-M4)

Internal document, not published with the docs site.

**What "parity" means here.** The reference site was not observable beyond its sign-in page (`FEATURE_MATRIX.md`). As you chose on 2026-10-24, this report is **parity with the Phase 1.8 checklist**, not with the site. It makes no claim about what the site does or doesn't do.

Every "implemented" row links to a test or template that passes in CI. Paths are relative to the repository root; `::name` is a pytest test.

| # | Checklist item | Status | Proof |
|---|---|---|---|
| 1 | Dataset selection and upload | **implemented**. Formats: CSV/TSV, JSON(L), Parquet, Arrow, NPY/NPZ, HDF5, images. Resumable, checksummed, versioned, deduplicated; real statistics; Dataset node with seeded, stratified splits. | `tests/unit/test_datasets.py` (formats, rejections, resume, dedup, tenancy, quotas), `tests/unit/test_dataset_nodes.py::test_the_same_graph_gives_the_same_split_and_ir_hash` |
| 2a | Angle encoding | **implemented**: Angle encoder node | `tests/unit/test_qml.py::test_angle_and_basis_encoders` |
| 2b | Amplitude encoding | **implemented differently**: the Data Loader prepares one vector exactly (amplitude) or approximately (MPS); it is not a trainable feature map | `tests/unit/test_compression.py::test_the_data_loader_loads_each_kind`. Why: a state preparation can't be compiled once and re-bound per row, which every model relies on (FEATURE_MATRIX, conflict 3) |
| 2c | Basis encoding | **implemented**: Basis encoder node | `tests/unit/test_qml.py::test_angle_and_basis_encoders` |
| 2d | ZZ-style feature map | **implemented**: ZZ feature map, equal to Qiskit's `zz_feature_map` | `tests/unit/test_qml.py::test_zz_feature_map_equals_qiskits` |
| 3 | Variational ansätze | **implemented**: RealAmplitudes, EfficientSU2 (equal to Qiskit's), strongly entangling layers (equal to PennyLane's) | `tests/unit/test_qml.py::test_efficient_su2_and_real_amplitudes_equal_qiskits`, `::test_strongly_entangling_layers_equal_pennylanes` |
| 4a | VQC classifier | **implemented**: Table input, one-vs-rest, mini-batches, Model output | `tests/unit/test_qml.py::test_vqc_one_vs_rest_on_iris_with_a_baseline_on_the_same_split`; template `qml-vqc-iris` |
| 4b | QNN (regression) | **implemented**: QNN regressor | `tests/unit/test_qml.py::test_qnn_regression_on_diabetes_and_hybrid_head_on_wine`; template `qml-qnn-penguins` |
| 5 | Quantum kernels and QSVM | **implemented**: fidelity kernel by compute-uncompute, and an SVM on it. Entries are sampled from shots, as stated on the node. | `tests/unit/test_qml.py::test_the_kernel_circuit_measures_the_exact_fidelity`, `::test_qsvm_and_kernel_on_breast_cancer_with_a_decision_boundary`; template `qml-qsvm-breast-cancer` |
| 6 | Hybrid quantum-classical models | **implemented**: hybrid head (quantum features feeding a classical softmax, trained jointly) | `tests/unit/test_qml.py::test_qnn_regression_on_diabetes_and_hybrid_head_on_wine`; template `qml-hybrid-wine` |
| 7 | Training controls (optimizer, learning rate, epochs, batch size) | **implemented**: optimizer, iterations, learning rate, gradient rule, batch size (held per iteration; resumes exactly), epochs reported, seed | `tests/unit/test_qml.py::test_training_controls_batches_epochs_and_the_saved_loss_curve`, `::test_a_batch_is_held_for_a_whole_iteration`, `::test_batches_resume_from_a_checkpoint_exactly`, `tests/unit/test_loops.py` (optimizers, pause, resume) |
| 8 | Loss and metric displays | **implemented**: live loss and batch metric per iteration, a pace projection of the battery drain, and loss curves saved as artifacts | `tests/unit/test_qml.py::test_vqc_one_vs_rest_on_iris_with_a_baseline_on_the_same_split` (metrics on iteration events), `::test_training_controls_batches_epochs_and_the_saved_loss_curve` (curve artifact) |
| 9 | Evaluation (accuracy, confusion matrix, ROC, learning curves) | **implemented**: Evaluate node; the metrics equal scikit-learn's; plots saved from the real metrics | `tests/unit/test_qml.py::test_classification_metrics_equal_scikit_learns`, `::test_regression_metrics_equal_scikit_learns`, `::test_evaluation_plots_are_saved_from_real_metrics` |
| 10 | Classical baselines | **implemented**: logistic regression, RBF SVM, MLP (ridge, SVR, MLP for regression), on the same split; the winner is stated, whichever it is | `tests/unit/test_qml.py::test_vqc_one_vs_rest_on_iris_with_a_baseline_on_the_same_split`; `tests/acceptance/test_templates.py::test_qml_template_runs_on_menos_with_its_sample_dataset` (all four templates compare) |
| 11 | Hardware vs simulator selection | **implemented** (existing): every model trains on the stage's backend, simulator or QPU | `tests/unit/test_qpu_adapters.py`, `tests/acceptance/test_templates.py::test_qml_template_runs_on_menos_with_its_sample_dataset` |
| 12 | Noise settings | **implemented** (existing): noise conditions per backend | `tests/unit/test_aer_runtime.py::test_noise_setting_actually_degrades_results` |
| 13 | Model save and export | **implemented**: models saved automatically; Load model; export to Qiskit, PennyLane and QASM 3 (the scripts predict exactly like the platform) | `tests/unit/test_qml.py::test_a_saved_model_loads_and_predicts_exactly_as_it_evaluated`, `::test_an_exported_model_script_predicts_exactly_like_the_platform` (Qiskit and PennyLane), `::test_qasm3_export_parses_and_binds_the_trained_parameters` |
| 14 | Explanations and visualizations | **implemented**: circuit diagrams and Bloch spheres (existing notebook views); decision boundary, kernel matrix, confusion matrix and ROC (new, saved as artifacts) | `frontend/src/lib/__tests__/notebook-bloch.test.ts`, `tests/unit/test_qml.py::test_evaluation_plots_are_saved_from_real_metrics`, `::test_qsvm_and_kernel_on_breast_cancer_with_a_decision_boundary` |
| 15 | Tutorials and templates | **implemented**: four QML templates on real datasets, run end to end in CI on MENOS with their checks; the QML guide page | `tests/acceptance/test_templates.py::test_qml_template_runs_on_menos_with_its_sample_dataset`; `docs/guide/qml.md` |

## Intentionally excluded

| what | why |
|---|---|
| Observing the reference site's features | Behind its sign-in; the clean-room rules forbid getting past it. Decided 2026-10-24. |
| Amplitude encoding as a trainable feature map | See row 2b. |
| Statevector artifacts from runs | The backends return samples or exact probabilities, not amplitudes. The run report says so, and the notebook's State view computes statevectors on demand (exact debugger). |

## Clean-room check

`tests/unit/test_qml.py::test_no_reference_site_material` fails if the reference site's name appears anywhere in the repository outside these internal documents and the Phase 1.8 plan. No code, text, images, styling or branding from it is here (`PROVENANCE.md`).
