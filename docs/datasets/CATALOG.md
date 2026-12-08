# Dataset catalog

Every dataset the marketplace knows about, and what it does with each: **hosted** (a small file ships with the release), **link-out** (only the data card ships; the data stays at its source) or **omitted** (not listed at all). Each listing's data card names its licence and source.

The cards are the source of truth: `templates/datasets/<id>/card.json` (format `qstudio-datacard/v2`, checked by `backend/qstudio_api/qstudio_api/marketplace/cards.py`). The tables below are copied from them.

## Rules

- **Host** only when the licence, read at the source page, is on the allowlist (`public_licenses` in `config/marketplace.yaml`). A missing, ambiguous, non-commercial or no-redistribution licence is never hosted.
- **Small subsets only.** Each hosted file stays under `seed_max_bytes` (2 MB, `config/marketplace.yaml`). Large collections are link-out whatever their licence. Nothing is mirrored wholesale.
- **Every card is complete:** source, authors, citation (BibTeX), licence with its link, the URL, date and statement of the licence check, version, files with sha256 and bytes, schema, intended use and limitations.
- **`qubits`** is computed from the data: the largest `n_qubits` value when the table has that column, otherwise one qubit per numeric feature (angle or ZZ encoding). The catalog sync refuses a card whose value differs.
- **Counters start at 0.** Downloads, uses and adds are real counts.
- **Import from the source** (link-out cards only): it is user-initiated, and fetches only the one file a card declares in `fetch_subset`, over https. The fetch is capped by the card's `max_bytes` and by `QSTUDIO_DATASET_FETCH_MAX_BYTES` (default 200 MB), and the file must match its declared sha256. It then goes through `Datasets.ingest`, and the source URL and checksum are recorded on the import and on the dataset.

## Hosted: third-party subsets

The licence of each was read at the URL shown on 2026-11-04.

| id | title | licence | licence read at | date | format | size | sha256 (data file) | qubits |
|---|---|---|---|---|---|---|---|---|
| `banknote-authentication` | Banknote Authentication | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/267/banknote+authentication | 2026-11-04 | csv | 45.1 KB | `a4e6eb57f00dc0c5696badf6553001e8871644b5b98ab1b2869054af1d255125` | 4 |
| `breast-cancer-wisconsin` | Breast Cancer Wisconsin (Diagnostic) | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/17/breast+cancer+wisconsin+diagnostic | 2026-11-04 | csv | 123.8 KB | `75b8021d12b47399e50ab6ca4fbc11a8435f91540ecb6bb2434de557a5049510` | 30 |
| `fashion-mnist-subset` | Fashion-MNIST (1,000-image test subset) | MIT | https://raw.githubusercontent.com/zalandoresearch/fashion-mnist/master/LICENSE | 2026-11-04 | npz | 442.2 KB | `6fe47a65a783c238fee04c5d0486a218c3683f6fcd6cee72916643c4eefe0323` | 784 |
| `heart-disease` | Heart Disease (Cleveland) | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/45/heart+disease | 2026-11-04 | csv | 18.5 KB | `c1a68b0099f13630967e05a357aa7f856bf0b784124f9ae4a01612d5378617a9` | 13 |
| `ionosphere` | Ionosphere | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/52/ionosphere | 2026-11-04 | csv | 77.7 KB | `8cab5a3fca774f3394646324d91c478c56def04ef8dbe5fd228859a34cb1aa7c` | 34 |
| `iris` | Iris | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/53/iris | 2026-11-04 | csv | 3.9 KB | `3c3d1995815c9d9c37c2b4c5a7f189b0dd204228fa4f6f3b935d5c12a273a431` | 4 |
| `optical-digits` | Optical Recognition of Handwritten Digits | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/80/optical+recognition+of+handwritten+digits | 2026-11-04 | csv | 828.9 KB | `76ce6df67d597c49f79e4122d02eabfad8a000eb6b31a5964dc37fefee2d7c23` | 64 |
| `palmer-penguins` | Palmer Penguins | CC0-1.0 | https://github.com/allisonhorst/palmerpenguins/blob/main/LICENSE.md | 2026-11-04 | csv | 15.2 KB | `1867a776a83379df4219f227bb1effb967da12adb13732127c8c8d120434c29b` | 5 |
| `qm9-subset` | QM9 (2,000-molecule subset) | CC0-1.0 | https://api.figshare.com/v2/articles/1057646 | 2026-11-04 | parquet | 234.8 KB | `011e5516f4fe52b4aea2b56d9b1f6007de2b52631281d4be1c6a64f9afb186d0` | 20 |
| `qplib-qubo-subset` | QPLIB QUBO instances (3 smallest unconstrained binary) | CC-BY-4.0 | https://qplib.zib.de/ | 2026-11-04 | json | 1.28 MB | `70a693660c9e1181eaf6cde2f926463b70493647819858e8a76c792974b19d46` | 200 |
| `sonar` | Connectionist Bench (Sonar, Mines vs. Rocks) | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/151/connectionist+bench+sonar+mines+vs+rocks | 2026-11-04 | csv | 88.9 KB | `1b626eb75912fa85418893ed7c544b874fe412078ae74c41baee9093bd22b9bf` | 60 |
| `wine` | Wine | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/109/wine | 2026-11-04 | csv | 10.9 KB | `333613b11fba46b8fe42a45c2ba499e2af5c43778965316553b811bdea27d8ef` | 13 |
| `wine-quality` | Wine Quality (red and white Vinho Verde) | CC-BY-4.0 | https://archive.ics.uci.edu/dataset/186/wine+quality | 2026-11-04 | csv | 384.2 KB | `124108241ce9eab9846dff270a35084efb2ecc92a9cf06375a4ae52f120de874` | 11 |

How each subset was made, and how to remake it: `scripts/fetch_seed_datasets.py` (`--check` verifies the files offline). The cards' `source_files` record the sha256 of every downloaded source file.

## Hosted: original Qaulium AI datasets (CC BY 4.0)

These are generated by `scripts/generate_qaulium_datasets.py` from fixed configurations and seeds (PLAN §10, Q3). Each card records the configuration, the package versions and the sha256 of each file. The test `tests/unit/test_marketplace_datasets.py` reruns every generator and compares the sha256. The multiphysics set is rerun in its reduced configuration (one case, about 2 s instead of 14 s), and its rows are compared with the committed ones. Each row sits beside its exact reference.

| id | title | task | size | sha256 (data.csv) | qubits | reference |
|---|---|---|---|---|---|---|
| `h2-vqe-energy-curve` | H2 VQE energy curve (STO-3G) | hamiltonian | 0.9 KB | `e7793a6503493c7ebc0dda1d6075a96924dbfd278bf220a183d3f7e5b9036aeb` | 4 | exact diagonalisation (equal to 1e-9 Ha) |
| `qaoa-maxcut-benchmark` | QAOA MaxCut benchmark (6 to 12 nodes) | circuit-benchmark | 4.8 KB | `7983cafa1954bc072c961d210f8ea9892610dfb682867cd55ae6a8ba5495fad4` | 12 | brute-force optima; p = 1 closed form |
| `grover-success-sweep` | Grover success probability sweep | circuit-benchmark | 2.8 KB | `611ae08ce973e2dfcfd22da00689ef99c58ffd1d5b2c8c73f510229b889926fd` | 7 | sin²((2k+1)θ) |
| `qpe-precision-sweep` | Quantum phase estimation precision sweep | circuit-benchmark | 3.6 KB | `b2d177f21cd8a04efb15cdcdc5792e47eee0e39c8159d21f4e817fd8d9664f6c` | 9 | Fejér kernel; 8/π² bound |
| `amplitude-estimation-sweep` | Amplitude estimation error sweep | circuit-benchmark | 2.6 KB | `f960bf9102b506c789a33b14b4a8d60fdc629e4c597580c3d11687c60f4d330a` | 9 | Fejér kernel; Brassard et al. bound |
| `quantum-kernel-gram` | Quantum-kernel Gram matrices (Iris, Banknote) | other | 222.0 KB | `9731abfb3c944404014e22ba1fc2fab4bc680e4c32037ce925fd979542162e83` | 4 | closed form (angle); Qiskit `zz_feature_map` (ZZ) |
| `multiphysics-coarse-benchmarks` | Multiphysics coarse-grid benchmarks (Phase 2.0 solvers) | other | 4.9 KB | `d7d9e8bb2c79e3a41b70f894ca8a22bd70fa2056b5a72818de1b5349d88dc3df` | 6 | frozen study values and literature references (`COARSE_CHECKS`) |

H₂ note: the Hamiltonians come from PennyLane 0.45.1's `qml.qchem`, which uses its own Hartree–Fock integrals and needs neither pyscf nor openfermion. At 0.7414 Å, the Hartree–Fock energy (−1.116684387 Ha) matches the commonly published STO-3G value. The exact ground energy of the same Hamiltonian (−1.137270175 Ha) is 1.4e-5 Ha above the commonly quoted STO-3G FCI (−1.1372838 Ha). The cause is not traced here, and the card says so.

## Link-out (only the card ships)

| id | title | licence | source | licence read | size |
|---|---|---|---|---|---|
| `hamlib` | HamLib | none stated for the data | https://portal.nersc.gov/cfs/m888/dcamps/hamlib/ | 2026-11-03 | many HDF5 files |
| `mqt-bench` | MQT Bench circuits | none stated for the data (tool MIT) | https://www.cda.cit.tum.de/mqtbench/ | 2026-11-03 | thousands of circuits |
| `pennylane-molecules` | PennyLane quantum chemistry datasets | CC BY-SA 4.0 (Q11: not hosted) | https://pennylane.ai/datasets/collection/qchem | 2026-11-03 | many HDF5 files |
| `pennylane-spin-systems` | PennyLane spin-system datasets | CC BY-SA 4.0 (Q11) | https://pennylane.ai/datasets/collection/qspin | 2026-11-03 | many HDF5 files |
| `pennylane-qml-benchmarks` | PennyLane QML benchmark datasets | CC BY-SA 4.0 (Q11) | https://pennylane.ai/datasets/collection/qml-benchmarks | 2026-11-03 | one HDF5 per set and size |
| `the-well` | The Well | CC BY 4.0 on 16 of 20 repos, none on 4 | https://github.com/PolymathicAI/the_well | 2026-11-03 | about 15 TB |
| `pdebench` | PDEBench | CC BY 4.0 | https://darus.uni-stuttgart.de/dataset.xhtml?persistentId=doi:10.18419/darus-2986 | 2026-11-04 | 336 files, most 1 to 8 GB |
| `qdataset` | QDataSet | none stated for the data | https://github.com/eperrier/QDataSet | 2026-11-03 | about 14 TB compressed |
| `tsplib` | TSPLIB | none stated | http://comopt.ifi.uni-heidelberg.de/software/TSPLIB95/ | 2026-11-03 | hundreds of instances |
| `qasmbench` | QASMBench | Battelle BSD-style (Q12: not hosted) | https://github.com/pnnl/QASMBench | 2026-11-03 | hundreds of .qasm files |

**No link-out declares an importable subset yet.** The import mechanism is built and tested against a local HTTP server, but none of these sources has a verified, table-shaped file under the cap. PDEBench's smallest file, `Sod6.hdf5` (4.9 MB, CC BY 4.0), holds arrays of 201, 202 and 1,024 rows, which one Studio table cannot ingest. Each card links to its source instead ("Open the source").

## Omitted (not listed)

| dataset | reason |
|---|---|
| MNIST | Its licence is inconsistent across mirrors (CC BY-SA 3.0 in the Keras docs, MIT on Hugging Face), and the original page states nothing. |
| Gset | The source page failed its TLS certificate check, and no licence was found anywhere, so it is unverifiable. |
| PennyLane Low-Depth Image Circuits, MNISQ, QSVT phase angles, HamLib and MQT Bench re-hosts on PennyLane | These are not listed separately. The image sets encode MNIST, CIFAR-10 or Imagenette, whose upstream licences are inconsistent or unverified. The re-hosts relabel upstream data that has no licence. The phase angles are covered by the PennyLane link-outs above. |
