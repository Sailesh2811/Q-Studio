# Provenance and clean-room note (Phase 1.8, Part B)

Internal document, not published with the docs site.

## The reference site

qml.qvertex.tech belongs to a third party (decided on 2026-10-24).

**Nothing from it is in this repository:** no code, text, images, icons, layouts, styling, branding, trademarks or data. It was visited once, as an anonymous visitor. Only its sign-in page was visible, so no feature of it was observed (see `FEATURE_MATRIX.md`). The QML module was built from the Phase 1.8 prompt's checklist, in our own design and code:
- the encoders, ansätze and models are standard constructions from the open literature;
- they are written here from their mathematical definitions:
  - the angle, basis and ZZ feature maps;
  - RealAmplitudes, EfficientSU2 and strongly entangling layers;
  - the variational classifier and regressor;
  - the compute-uncompute fidelity kernel;
  - a precomputed-kernel SVM.

**Review checklist item.** Every change to the QML module is reviewed for this, and the check is enforced by `tests/unit/test_qml.py::test_no_reference_site_material`:

> No code, text, images, styling or branding from third-party reference sites.

## Third-party libraries used

| library | version | license | used for |
|---|---|---|---|
| scikit-learn | 1.9.1 | BSD-3-Clause | classical baselines (logistic regression, SVM, MLP), the SVM of the QSVM node, bundled datasets for templates |
| NumPy | 2.5.4 | BSD-3-Clause | numerics |
| Qiskit, PennyLane | as pinned | Apache-2.0 | export targets |

## Datasets used by the QML templates

The templates import these from the copies that ship inside scikit-learn (no download). They are real datasets, imported as ordinary dataset versions, with this provenance recorded in each dataset's description.

| dataset | origin | license / terms |
|---|---|---|
| Iris | R. A. Fisher (1936), via the UCI Machine Learning Repository | CC BY 4.0 (UCI, doi:10.24432/C56C76; checked on the source page in Phase 1.9) |
| Breast Cancer Wisconsin (Diagnostic) | W. H. Wolberg, W. N. Street, O. L. Mangasarian (1995), UCI | CC BY 4.0 (UCI) |
| Wine | M. Forina et al. (1991), UCI | CC BY 4.0 (UCI) |
| Diabetes | B. Efron, T. Hastie, I. Johnstone, R. Tibshirani (2004) | shipped inside scikit-learn (BSD-3-Clause for the package); the original data states no licence, so it is not in the Phase 1.9 public marketplace catalog |
