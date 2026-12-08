# Evidence ledger (Phase 2.4)

> **Design record.** The evidence for a Phase 2.4 plan that was never approved or built: **QEC and Node Forge are not in this release.** What ships: [What is in this release](/guide/status).

Every fact the Phase 2.4 plan rests on, with its class and source. Retrieval date for every source: **2026-11-04**.
Pinned stack: `qiskit` 2.5.2, `qiskit-aer` 0.18.0, `qiskit-ibm-runtime` 0.50.0, `numpy` 2.5.4, `scipy` 1.18.1,
`menos` 1.2.0. Candidates: `stim` 1.16.0, `pymatching` 2.4.0.

| Class | Meaning |
|---|---|
| **A** | A primary source was read (paper, provider or library docs for the pinned version, a LICENSE file, PyPI metadata), or the behaviour was checked in the installed package |
| **B** | Strong deduction from A sources (the deduction is written out) |
| **C** | Hypothesis or judgement |
| **D** | Prediction (e.g. a threshold our own runs have not measured yet) |
| **E** | Unknown / not verified |

**Rule (as in Phase 2.3):** nothing in the plan rests only on C, D or E. No physics, API or reference value comes
from memory. A published number is quoted only with where it was read; tests never hard-code one.

## Index (the plan cites these ids)

| id | Topic | Section | Conclusion |
|---|---|---|---|
| L-stim | Stim: licence, version, API, maintenance | §1 | Apache-2.0, 1.16.0, active; detectors, DEM, generated memory circuits (A) |
| L-pymatching | PyMatching: licence, version, API | §2 | Apache-2.0, 2.4.0; `from_detector_error_model`, `decode_batch` (A); **requires matplotlib** (A) |
| L-deps | Dependency closure licences | §3 | no GPL/AGPL (B, from PyPI metadata) |
| L-spike | Stim + PyMatching on the pinned numpy/scipy | §0 | works (A, run locally) |
| L-uf | Other decoders | §4 | skip fusion-blossom and ldpc this phase (C, reasons in A rows) |
| L-codes | Code citations ([[4,2,2]], Steane, Shor, surface, rotated) | §5.1 | verified bibliographic data (A); [[4,2,2]] = Vaidman et al. 1996 (A + B derivation) |
| L-google | What the Google surface-code papers report | §5.2 | quoted from published abstracts (A) |
| L-thr | Threshold under circuit-level noise with matching | §5.3 | 0.57 % (Fowler 2012 Fig. 4), ≈ 0.71 % (Higgott & Gidney 2025 Fig. 10), "about 1 %" (Fowler 2012 intro, citing others): a range, never one number (B) |
| L-rep | d = 3 repetition closed form | §5.4 | 3p²(1−p) + p³ by derivation (B); book passage not yet read |
| L-ibm | IBM dynamic circuits | §6 | only `if`, no nesting, no loops, Estimator unsupported; no real-time decoding documented → offline decoding (A/B) |
| L-aer | Aer stabilizer method | §7 | noisy Clifford circuits with reset and mid-circuit measurement run in 0.18.0 (A, local); no detector annotations (B) |
| L-menos | MENOS for QEC | §8 | stabilizer engine is pure-state only; no reset, mid-circuit measurement, detectors → cannot run memory experiments (A) |

## 0. Spike: the candidates on the pinned stack (L-spike)

| claim | class | evidence | notes |
|---|---|---|---|
| `stim` 1.16.0 and `pymatching` 2.4.0 install and run with `numpy` 2.5.4 and `scipy` 1.18.1 on Python 3.12 (Linux x86_64) | A | throwaway venv `~/.qstudio-p24/spike` (not the project's), 2026-11-04 | matplotlib 3.11.2 came with PyMatching; 284 MB in all |
| A d = 3, 3-round repetition-code memory (`stim.Circuit.generated("repetition_code:memory", …)`, `before_round_data_depolarization = before_measure_flip_probability = p`), decoded with `Matching.from_detector_error_model(dem).decode_batch`, 20 000 shots, seed 7: logical error 0.0001 (p = 0.001), 0.0016 (p = 0.01), 0.0338 (p = 0.05) | A | the same run | Shows the pipeline works end to end and that the logical error grows with p. Not a verified result: M1 verifies with the analytic checks (A3) and the Aer cross-check |

## Licence review (for adoption)

| Package | Version | Licence | Runtime deps (licence) | Verdict |
|---|---|---|---|---|
| stim | 1.16.0 | Apache-2.0 (LICENSE file, A) | numpy (BSD-3-Clause and others) | **acceptable**: permissive; NOTICE and licence text go in `NOTICE` / third-party notices |
| pymatching | 2.4.0 | Apache-2.0 (LICENSE file, A) | scipy (BSD), numpy, networkx (BSD-3), **matplotlib** (PSF-style matplotlib licence) + contourpy (BSD-3), cycler (BSD), fonttools (MIT), kiwisolver (BSD), pyparsing (MIT), pillow (MIT-CMU, already pinned), python-dateutil (BSD-3) | **acceptable**: permissive; matplotlib adds ~6 packages to the backend (question Q1) |
| fusion-blossom | 0.2.13 | MIT | — | not adopted (no cp312 wheel, duplicates MWPM) |
| ldpc | 2.4.1 | MIT | pytest, tqdm, stim, sinter, pymatching as runtime deps | not adopted (test tooling in production) |

Per-file licences inside the wheels were not audited (E); the CI licence check (`pip-licenses`-style) is added in M1.

## 1. Stim

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| Latest stable release on PyPI is 1.16.0, first file uploaded 2026-05-22T05:41:19 | A | https://pypi.org/pypi/stim/json | 2026-11-04 | `info.version` = 1.16.0. Dev pre-releases `1.17.devN` continue (latest 1.17.dev1793242987, 2026-10-29). |
| Recent stable releases: 1.13.0 (2024-03-18), 1.14.0 (2024-09-24), 1.15.0 (2025-05-07), 1.16.0 (2026-05-22) | A | https://pypi.org/pypi/stim/json ; https://api.github.com/repos/quantumlib/Stim/releases | 2026-11-04 | Stable cadence is roughly one minor release every 6–12 months. |
| Licence is Apache License 2.0 | A | https://raw.githubusercontent.com/quantumlib/Stim/main/LICENSE | 2026-11-04 | Full Apache-2.0 text. The GitHub API reports `Apache-2.0`. PyPI `license` field says "Apache 2". |
| Python support: `requires_python >=3.6.0`; 1.16.0 ships a cp312 wheel `stim-1.16.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` (also macOS x86_64/arm64 and win_amd64) | A | https://pypi.org/pypi/stim/json | 2026-11-04 | 21 files in total for 1.16.0. |
| That manylinux_2_27/2_28 wheel is installable on the dev host (glibc 2.43) | B | local `ldd --version` → GLIBC 2.43 | 2026-11-04 | Not install-tested (no pip install allowed). |
| Runtime dependency: `numpy` only (no version bound) | A | https://pypi.org/pypi/stim/json (`requires_dist`) | 2026-11-04 | The venv has numpy 2.5.4. Whether the stim 1.16.0 binary works with numpy 2.5.x is **E** (not tested). |
| Maintained: repo not archived; last push 2026-10-29; non-bot commits in October 2026 from Craig Gidney and others (e.g. 2026-10-27 "Build Python 3.15 wheels (#1127)", 2026-10-09 "Improve sampling speed ...") | A | https://api.github.com/repos/quantumlib/Stim ; https://api.github.com/repos/quantumlib/Stim/commits | 2026-11-04 | Active. |
| `stim.Circuit.generated(code_task: str, *, distance: int, rounds: int, after_clifford_depolarization: float = 0.0, before_round_data_depolarization: float = 0.0, before_measure_flip_probability: float = 0.0, after_reset_flip_probability: float = 0.0) -> stim.Circuit` | A | https://raw.githubusercontent.com/quantumlib/Stim/v1.16.0/doc/python_api_reference_vDev.md (§ `stim.Circuit.generated`, line ~2037) | 2026-11-04 | Signature is the same in the v1.16.0 tag and on main. |
| Available `code_task` values: `"repetition_code:memory"`, `"surface_code:rotated_memory_x"`, `"surface_code:rotated_memory_z"`, `"surface_code:unrotated_memory_x"`, `"surface_code:unrotated_memory_z"`, `"color_code:memory_xyz"` | A | same file, docstring of `generated` | 2026-11-04 | |
| Docstring: "The generated circuits include DETECTOR and OBSERVABLE_INCLUDE annotations so that their detection events and logical observables can be sampled." | A | same file | 2026-11-04 | Verbatim quote. |
| `after_clifford_depolarization` adds `DEPOLARIZE1(p)` after every single-qubit Clifford and `DEPOLARIZE2(p)` after every two-qubit Clifford. `before_measure_flip_probability` adds `X_ERROR(p)` before measurements (`Z_ERROR` for X-basis). `after_reset_flip_probability` adds the matching flip after resets. `before_round_data_depolarization` adds `DEPOLARIZE1(p)` on data qubits at the start of each round | A | same file | 2026-11-04 | Paraphrase of the docstring. |
| `stim.Circuit.compile_detector_sampler(self, *, seed: object = None) -> stim.CompiledDetectorSampler` | A | same file (§ `stim.Circuit.compile_detector_sampler`, line ~1070) | 2026-11-04 | Docstring: seed "PARTIALLY determines simulation results"; it must be None or an int in range(2**64). |
| `stim.CompiledDetectorSampler.sample(self, shots: int, *, separate_observables: bool = False, bit_packed: bool = False, transposed: bool = False, dets_out=None, obs_out=None)`; with `separate_observables=True` it returns `(dets, obs)` | A | same file (line ~6123) | 2026-11-04 | |
| `stim.Circuit.detector_error_model(self, *, decompose_errors: bool = False, flatten_loops: bool = False, allow_gauge_detectors: bool = False, approximate_disjoint_errors: float = False, ignore_decomposition_failures: bool = False, block_decomposition_from_introducing_remnant_edges: bool = False) -> stim.DetectorErrorModel` | A | same file (line ~1585) | 2026-11-04 | Docstring: decomposition "fails (causing this method to throw) if it's not possible to decompose large errors into simple errors that affect at most two detectors." |
| `DETECTOR` and `OBSERVABLE_INCLUDE` are documented instructions in the gate reference | A | https://raw.githubusercontent.com/quantumlib/Stim/v1.16.0/doc/gates.md (anchors `#DETECTOR`, `#OBSERVABLE_INCLUDE`) | 2026-11-04 | |
| Noisy sampling uses a Pauli-frame method: "Stim only uses expensive stabilizer tableau simulation to create an initial reference sample. Further samples are collected in bulk by using that sample as a reference for batches of Pauli frames propagating through the circuit." | A | https://arxiv.org/abs/2103.02202 (abstract, v3) | 2026-11-04 | |

## 2. PyMatching

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| Latest release on PyPI is 2.4.0, uploaded 2026-05-22T18:09:21 | A | https://pypi.org/pypi/pymatching/json | 2026-11-04 | Earlier releases: 2.2.2 (2025-04-03), 2.3.0 (2025-08-10), 2.3.1 (2025-09-25). |
| Licence is Apache License 2.0 | A | https://raw.githubusercontent.com/oscarhiggott/PyMatching/master/LICENSE | 2026-11-04 | The default branch is `master`. The GitHub API reports `Apache-2.0`. PyPI field: "Apache 2". |
| `requires_python >=3.8`; 2.4.0 ships a cp312 wheel `pymatching-2.4.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl` (also macOS x86_64/arm64 and win_amd64) | A | https://pypi.org/pypi/pymatching/json | 2026-11-04 | |
| Runtime `requires_dist`: `scipy`, `numpy`, `networkx`, `matplotlib` (plus `pytest>=6.0` under extra `test`) | A | same | 2026-11-04 | **matplotlib is a hard dependency.** See §3. |
| Maintenance: not archived; last push 2026-05-22 ("Prepare release v2.4.0 and automate PyPI publishing (#183)", "Fix CI workflow to trigger on tags (#184)") | A | https://api.github.com/repos/oscarhiggott/PyMatching/commits | 2026-11-04 | Releases are less frequent than Stim's. No commits in the 5 months before retrieval. |
| `Matching.from_detector_error_model(model: 'stim.DetectorErrorModel', *, enable_correlations: bool = False) -> 'pymatching.Matching'` (staticmethod) | A | https://raw.githubusercontent.com/oscarhiggott/PyMatching/v2.4.0/src/pymatching/matching.py (line 1241) | 2026-11-04 | The same file also has `from_stim_circuit(circuit, *, enable_correlations=False)` (line 1333) and `from_detector_error_model_file` (line 1299). |
| `Matching.decode(self, z, *, return_weight: bool = False, enable_correlations: bool = False, **kwargs)` | A | same file, line 218 | 2026-11-04 | |
| `Matching.decode_batch(self, shots: np.ndarray, *, return_weights: bool = False, bit_packed_shots: bool = False, bit_packed_predictions: bool = False, enable_correlations: bool = False)` | A | same file, line 348 | 2026-11-04 | Docstring: "A faster alternative to using `pymatching.Matching.decode` and iterating over the shots in Python." |
| PyMatching v2 implements sparse blossom ("Our implementation is open-source, and has been released in version 2 of the PyMatching library.") | A | https://arxiv.org/abs/2303.15933 (abstract) | 2026-11-04 | |

## 3. Transitive dependencies and licences

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| numpy 2.5.4: `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | A | https://pypi.org/pypi/numpy/json | 2026-11-04 | Already in venv (2.5.4). |
| scipy 1.18.1: BSD License (classifier); runtime requirement `numpy<2.8,>=2.0.0` | A | https://pypi.org/pypi/scipy/json | 2026-11-04 | Already in venv (1.18.1). |
| networkx 3.7: `BSD-3-Clause`; no mandatory runtime deps (all extras) | A | https://pypi.org/pypi/networkx/json | 2026-11-04 | Already in venv (3.7). |
| matplotlib 3.11.2: classifier "Python Software Foundation License" (matplotlib licence agreement); requires contourpy, cycler, fonttools, kiwisolver, numpy, packaging, pillow>=9, pyparsing, python-dateutil | A | https://pypi.org/pypi/matplotlib/json | 2026-11-04 | **Not in venv.** Adopting PyMatching adds matplotlib, contourpy, cycler, fonttools, kiwisolver and pyparsing. |
| contourpy 1.4.0 BSD-3-Clause; cycler 0.12.1 BSD; fonttools 4.68.0 MIT; kiwisolver 1.5.1 BSD; packaging 26.3 Apache-2.0 OR BSD-2-Clause; pillow 13.0.0 MIT-CMU; pyparsing 3.3.3 MIT; python-dateutil 4.0.0 BSD-3-Clause (venv has 2.9.0.post0); six 1.17.0 MIT | A | `https://pypi.org/pypi/{name}/json` | 2026-11-04 | Licence fields as PyPI reports them for the latest versions. The versions the resolver picks may differ. |
| No GPL/AGPL licence appears in the stim or pymatching dependency closure | B | the rows above | 2026-11-04 | Based on PyPI metadata only. Per-file licences inside wheels were not audited. |
| matplotlib 3.11.2 works with the venv's pillow 13.0.0 (`pillow>=9`) | B | matplotlib `requires_dist` | 2026-11-04 | Not install-tested. Check it against the existing Pillow pin decision. |

## 4. Optional extra decoders

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| fusion-blossom 0.2.13 (PyPI upload 2025-02-03) is MIT-licensed; summary "A fast minimum-weight perfect matching solver for quantum error correction" | A | https://pypi.org/pypi/fusion-blossom/json ; https://raw.githubusercontent.com/yuewuo/fusion-blossom/main/LICENSE | 2026-11-04 | This is an MWPM decoder, not union-find. Its only Linux x86_64 wheel is `cp37-abi3`; there is no cp312-specific wheel. |
| fusion-blossom repo: not archived; last push 2026-07-12 (docs link-fix PRs); no PyPI release since 2025-02-03 | A | https://api.github.com/repos/yuewuo/fusion-blossom ; https://api.github.com/repos/yuewuo/fusion-blossom/commits | 2026-11-04 | Low release activity. |
| ldpc 2.4.1 (uploaded 2025-12-08) is MIT (copyright 2024 Joschka Roffe). Its PyPI description lists "The union-find matching decoder (https://arxiv.org/abs/1709.06218). This is an implementation of the Delfosse-Nickerson union-find decoder ..." | A | https://pypi.org/pypi/ldpc/json | 2026-11-04 | Has a cp312 manylinux x86_64 wheel. Repo quantumgizmos/ldpc last pushed 2026-06-02 and not archived. |
| ldpc's `requires_dist` lists `pytest`, `tqdm`, `stim`, `sinter>=1.12.0` and `pymatching` as **unconditional** runtime deps | A | https://pypi.org/pypi/ldpc/json | 2026-11-04 | It pulls pytest into production. sinter 1.16.0 is Apache 2 and requires matplotlib, numpy, stim, scipy (https://pypi.org/pypi/sinter/json). |
| Recommendation: skip both for Phase 2.4. PyMatching covers MWPM for the repetition and rotated surface codes. fusion-blossom duplicates MWPM and has no cp312 wheel. ldpc drags in test tooling. Revisit ldpc only if BP+OSD or union-find becomes a teaching node | C | the rows above | 2026-11-04 | Judgement. |

## 5. Citations

### 5.1 Bibliographic data

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| C. Gidney, "Stim: a fast stabilizer circuit simulator", *Quantum* **5**, 497 (2021-07-06). DOI 10.22331/q-2021-07-06-497. arXiv:2103.02202 | A | https://api.crossref.org/works/10.22331/q-2021-07-06-497 ; https://export.arxiv.org/api/query?id_list=2103.02202 | 2026-11-04 | The arXiv journal_ref matches. |
| O. Higgott, "PyMatching: A Python Package for Decoding Quantum Codes with Minimum-Weight Perfect Matching", *ACM Transactions on Quantum Computing* **3**, pp. 1–16 (2022; Crossref print date 2022-09-30). DOI 10.1145/3505637. arXiv:2105.13082 | A | https://api.crossref.org/works/10.1145/3505637 ; arXiv API | 2026-11-04 | Crossref gives no issue/article number, only pages 1–16. The arXiv record has no journal_ref. |
| O. Higgott, C. Gidney, "Sparse Blossom: correcting a million errors per core second with minimum-weight matching", *Quantum* **9**, 1600 (2025-01-20). DOI 10.22331/q-2025-01-20-1600. arXiv:2303.15933 | A | https://api.crossref.org/works/10.22331/q-2025-01-20-1600 ; arXiv API | 2026-11-04 | Published in a journal: yes. |
| M. A. Nielsen, I. L. Chuang, *Quantum Computation and Quantum Information*, 10th Anniversary Edition, Cambridge University Press. Imprint page: "First published 2000. 10th Anniversary edition published 2010". ISBN 978-1-107-00217-3 (hardback). DOI 10.1017/CBO9780511976667 (online ISBN 9780511976667, online date 2012-06-05) | A | https://assets.cambridge.org/97811070/02173/frontmatter/9781107002173_frontmatter.pdf ; https://api.crossref.org/works/10.1017/CBO9780511976667 | 2026-11-04 | The imprint page also says "(version 16, July 2025)". |
| N&C Chapter 10 is titled "Quantum error-correction", starting p. 425. §10.1 "Introduction" p. 426; §10.1.1 "The three qubit bit flip code" p. 427; §10.1.2 "Three qubit phase flip code" p. 430; §10.2 "The Shor code" p. 432; §10.3 "Theory of quantum error-correction" p. 435 | A | frontmatter PDF above (table of contents) | 2026-11-04 | |
| A. M. Steane, "Error Correcting Codes in Quantum Theory", *Phys. Rev. Lett.* **77**, 793–797 (1996). DOI 10.1103/PhysRevLett.77.793 | A | https://api.crossref.org/works/10.1103/PhysRevLett.77.793 | 2026-11-04 | arXiv id not verified (E). |
| P. W. Shor, "Scheme for reducing decoherence in quantum computer memory", *Phys. Rev. A* **52**, R2493–R2496 (1995). DOI 10.1103/PhysRevA.52.R2493 | A | https://api.crossref.org/works/10.1103/PhysRevA.52.R2493 | 2026-11-04 | |
| A. G. Fowler, M. Mariantoni, J. M. Martinis, A. N. Cleland, "Surface codes: Towards practical large-scale quantum computation", *Phys. Rev. A* **86**, 032324 (2012). DOI 10.1103/PhysRevA.86.032324. arXiv:1208.0928 | A | Crossref ; arXiv API | 2026-11-04 | |
| E. Dennis, A. Kitaev, A. Landahl, J. Preskill, "Topological quantum memory", *J. Math. Phys.* **43**, 4452–4505 (2002). DOI 10.1063/1.1499754. arXiv:quant-ph/0110143 | A | Crossref ; arXiv API | 2026-11-04 | |
| D. Horsman, A. G. Fowler, S. Devitt, R. Van Meter, "Surface code quantum computing by lattice surgery", *New J. Phys.* **14**, 123011 (2012). DOI 10.1088/1367-2630/14/12/123011. arXiv:1111.4022. Abstract: "Those resources are further reduced by the use of a rotated lattice for the planar encoding." | A | Crossref ; https://arxiv.org/pdf/1111.4022 (abstract, p. 1) | 2026-11-04 | Suitable reference for the rotated layout. |
| H. Bombin, M. A. Martin-Delgado, "Optimal resources for topological two-dimensional stabilizer codes: Comparative study", *Phys. Rev. A* **76**, 012305 (2007). DOI 10.1103/PhysRevA.76.012305. arXiv:quant-ph/0703272. Abstract: "For planar codes, a typical value is C_s=2, while we find that the optimal values are C_s=1 ..." with C := n/d² | A | Crossref ; arXiv API | 2026-11-04 | |
| The C_s = 1 optimal planar surface code in Bombin & Martin-Delgado is the layout now called the rotated surface code (d² data qubits) | B | the row above | 2026-11-04 | The deduction rests on n/d² = 1. The abstract does not use the word "rotated". Cite Horsman et al. 2012 for the term and Bombin & Martin-Delgado 2007 for the qubit-count optimality. |
| L. Vaidman, L. Goldenberg, S. Wiesner, "Error prevention scheme with four particles", *Phys. Rev. A* **54**, R1745–R1748 (1996). DOI 10.1103/PhysRevA.54.R1745. arXiv:quant-ph/9603031 | A | Crossref ; arXiv API | 2026-11-04 | The arXiv record has no journal_ref. Crossref confirms the PRA data. |
| Vaidman et al. encode **two qubits in four particles** ("this allows us to encode one more qubit using the same four particles. The states of a system composed by two qubits can be encoded as follows: |00⟩→½(|00⟩+|11⟩)(|00⟩+|11⟩), …"; "We have shown that encoding one or two qubits in four qubits is in principle enough for the error prevention procedure.") | A | https://arxiv.org/pdf/quant-ph/9603031 (p. 3 of arXiv v2) | 2026-11-04 | The paper is framed around the Zeno effect ("error prevention"). It never uses the notation [[4,2,2]]. |
| The Vaidman et al. two-qubit code space (span of B_i⊗B_i over the four Bell states) is the +1 eigenspace of XXXX and ZZZZ, i.e. the [[4,2,2]] code | B | derivation: (XX)⊗(XX) and (ZZ)⊗(ZZ) act on B_i⊗B_i with eigenvalue (±1)² = +1; two independent stabilizers on 4 qubits give 2 logical qubits; any single-qubit Pauli anticommutes with XXXX or ZZZZ, so distance 2 | 2026-11-04 | |
| M. Grassl, Th. Beth, T. Pellizzari, "Codes for the quantum erasure channel", *Phys. Rev. A* **56**, 33–38 (1997). DOI 10.1103/PhysRevA.56.33. arXiv:quant-ph/9610042. Abstract: "four qubits are necessary and sufficient to encode one qubit and correct one erasure" | A | Crossref ; arXiv API | 2026-11-04 | This is about a **one**-qubit, four-qubit erasure code, not [[4,2,2]]. Cite Vaidman et al. 1996 for [[4,2,2]]. |
| Google Quantum AI, "Suppressing quantum errors by scaling a surface code logical qubit", *Nature* **614**, 676–681 (2023; issue date 2023-02-23). DOI 10.1038/s41586-022-05434-1. arXiv:2207.06431. 158 authors (Crossref) | A | https://api.crossref.org/works/10.1038/s41586-022-05434-1 | 2026-11-04 | The arXiv journal_ref says "678-681", which disagrees with Crossref. Use the Crossref pages 676–681. |
| Google Quantum AI and Collaborators, "Quantum error correction below the surface code threshold", *Nature* **638**, 920–926 (2025; issue date 2025-02-27). DOI 10.1038/s41586-024-08449-y. arXiv:2408.13687. PMID 39653125, PMCID PMC11864966. 256 authors (Crossref) | A | https://api.crossref.org/works/10.1038/s41586-024-08449-y ; Europe PMC REST | 2026-11-04 | |

### 5.2 What the Google papers report (from the published abstracts)

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| 2023: "We find that our distance-5 surface code logical qubit modestly outperforms an ensemble of distance-3 logical qubits on average, in terms of both logical error probability over 25 cycles and logical error per cycle ((2.914 ± 0.016)% compared to (3.028 ± 0.023)%)." | A | Crossref abstract of DOI 10.1038/s41586-022-05434-1 (published abstract, 4th sentence) | 2026-11-04 | Verbatim. nature.com redirected to a login page, so the abstract was read from Crossref's copy. |
| 2023: a distance-25 repetition code shows "a 1.7 × 10⁻⁶ logical error per cycle floor set by a single high-energy event (1.6 × 10⁻⁷ excluding this event)" | A | same, 5th sentence | 2026-11-04 | Verbatim. |
| 2023 (qualitative): the first demonstration in which QEC "begins to improve performance with increasing qubit number" | A | same, last sentence | 2026-11-04 | The published abstract says "an experimental demonstration". The arXiv v2 abstract says "the first experimental demonstration". |
| 2025: "two below-threshold surface code memories on our newest generation of superconducting processors, Willow: a distance-7 code and a distance-5 code integrated with a real-time decoder" | A | Europe PMC abstract of PMID 39653125 (published abstract, 3rd sentence) | 2026-11-04 | Verbatim. |
| 2025: "suppressed by a factor of Λ = 2.14 ± 0.02 when increasing the code distance by 2, culminating in a 101-qubit distance-7 code with 0.143% ± 0.003 per cent error per cycle" | A | same, 4th sentence | 2026-11-04 | Verbatim. |
| 2025: "beyond breakeven, exceeding the lifetime of its best physical qubit by a factor of 2.4 ± 0.3" | A | same, 5th sentence | 2026-11-04 | |
| 2025: "average decoder latency of 63 microseconds at distance 5 up to a million cycles, with a cycle time of 1.1 microseconds" | A | same, 6th sentence | 2026-11-04 | Real-time decoding was done on Google hardware. This says nothing about IBM. |
| 2025: repetition codes up to distance 29 are "limited by rare correlated error events, occurring approximately once every hour or 3 × 10⁹ cycles" | A | same, 7th sentence | 2026-11-04 | |

### 5.3 Threshold for surface code under circuit-level noise with MWPM

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| Fowler et al. 2012, discussing their Fig. 4 simulations (per-step depolarizing-style circuit noise on the Fig. 1 stabilizer circuits; the decoder is matching per the paper): "In Fig. 4, which applies to the stabilizer circuits in Fig. 1 simulated with the error sources listed above, the threshold rate is p_th = 0.57%." Fig. 4 caption: "per-step threshold error rate of p_th = 0.57% ... This threshold corresponds to roughly a 4% error rate for the entire surface code measurement cycle." | A | https://arxiv.org/pdf/1208.0928 (v2, PDF p. 11) | 2026-11-04 | Verbatim. The "MWPM" attribution in this row is B; check the paper's decoder description before citing it as A. |
| Fowler et al. 2012, introduction: "The tolerance of surface codes to errors, with a per-operation error rate as high as about 1% [22, 23], is far less stringent than ..." It also cites Raussendorf et al. "arriving at an error threshold of 0.75% per operation." | A | https://arxiv.org/pdf/1208.0928 (v2, PDF p. 2) | 2026-11-04 | Verbatim. This is the primary-source wording for "~1%". It is a summary of refs [22, 23], not Fowler's own simulation. |
| Higgott & Gidney (Sparse Blossom), Fig. 10 caption: "We use a circuit-level depolarising noise model where the probability p = 0.1% sets the strength of two-qubit depolarising noise after each CNOT gate, the probability that each reset or measurement fails, as well as the strength of single-qubit depolarising noise applied before each round. The threshold for this noise model is around 0.71%." | A | https://arxiv.org/pdf/2303.15933 (v2, PDF p. 25, Fig. 10 caption) | 2026-11-04 | Verbatim. Surface code memory with MWPM (PyMatching v2). |
| Phrase for the plan: "Thresholds of about 0.5–1% are reported for circuit-level depolarizing noise with matching decoders, depending on the noise model: 0.57% (Fowler 2012, Fig. 4), around 0.71% (Higgott & Gidney 2025, Fig. 10), 'about 1%' (Fowler 2012, introduction, citing refs 22–23)." | B | the three rows above | 2026-11-04 | Do not state a single "1%" figure as fact. Any threshold our own Stim runs show is D until we measure it. |
| The Stim paper (arXiv:2103.02202) does not state a threshold value | A | `pdftotext` of https://arxiv.org/pdf/2103.02202 searched for "threshold": no match | 2026-11-04 | |

### 5.4 Distance-3 repetition code closed form

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| With independent bit flips of probability p on 3 bits, perfect syndrome measurement and majority-vote decoding, P_L = 3p²(1−p) + p³ = 3p² − 2p³ | B | derivation (below) | 2026-11-04 | No primary source with the exact location was read. The relevant book section exists (N&C §10.1 "Introduction", p. 426; §10.1.1 "The three qubit bit flip code", p. 427, per the TOC), but its text was not read. Preskill's Ph219 chapter 7 notes (https://www.preskill.caltech.edu/ph229/notes/chap7.pdf) were fetched and searched, but no matching passage was found. Upgrade to A only after reading N&C p. 426–427. |

Derivation: majority vote fails if and only if at least 2 of the 3 bits flip. P(exactly 2) = C(3,2) p²(1−p) = 3p²(1−p). P(exactly 3) = p³. So P_L = 3p²(1−p) + p³ = 3p² − 2p³. P_L < p exactly when 3p² − 2p³ < p, i.e. (2p−1)(p−1) > 0, which for 0 < p < 1 means p < 1/2. This exact form is what a frozen test can assert, within sampling error.

## 6. Dynamic circuits on IBM

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| "IBM Quantum Compute Service currently only supports the conditional `if` statement" (of the OpenQASM 3 control-flow structures). In Qiskit this is `QuantumCircuit.if_test` | A | https://github.com/Qiskit/documentation/blob/main/docs/guides/execute-dynamic-circuits.ipynb (source of the "Execute dynamic circuits" guide; last commit 2026-11-02) | 2026-11-04 | Read from the docs repo source. The rendered page was not fetched; quantum.cloud.ibm.com returned 404 or a different page for the "considerations" URLs. |
| Backends are found with `service.backends(dynamic_circuits=True)`. The docs do not list QPU names | A | same | 2026-11-04 | |
| In installed qiskit-ibm-runtime 0.50.0, `QiskitRuntimeService.backends(..., dynamic_circuits: bool \| None = None)` filters on `"dynamic_circuits" in backend.configuration().supported_features` | A | `.venv/.../qiskit_ibm_runtime/qiskit_runtime_service.py` lines 553, 566, 660–666 | 2026-11-04 | Installed-package check. Support is a per-backend feature flag. |
| `MidCircuitMeasure` was introduced in qiskit-ibm-runtime v0.43.0 and maps to `measure_2`, which "is not supported on all backends" | A | execute-dynamic-circuits.ipynb ; installed `qiskit_ibm_runtime/circuit/library/mid_circuit_measure.py` exists | 2026-11-04 | |
| Limits stated: (a) control-electronics memory limits the number of `if` statements and operand size, "a function of the number of broadcasts and the number of broadcasted bits in a job (not a circuit)"; (b) "Nested conditionals are not allowed"; (c) "Having `reset` or measurements inside conditionals is not supported"; (d) "Arithmetic operations are not supported"; (e) "The `for`, `while`, and `switch` instructions are not supported"; (f) "Estimator does not support dynamic circuits" (use Sampler) | A | execute-dynamic-circuits.ipynb, section "Quantum Compute limitations" | 2026-11-04 | Verbatim fragments. |
| Neither IBM guide read here ("Execute dynamic circuits", "Classical feedforward and control flow") mentions real-time QEC decoding. No real-time decoding service is documented there | A | the guide above ; https://quantum.cloud.ibm.com/docs/en/guides/classical-feedforward-and-control-flow | 2026-11-04 | Absence observed in these two pages only. |
| IBM does not offer user-accessible real-time QEC decoding through qiskit-ibm-runtime 0.50. Consequence: on IBM hardware, a QEC node can only measure syndromes mid-circuit (and apply simple `if` feed-forward) and decode **offline** after the job returns | B | the rows above; the installed runtime has no QEC decoder module (its `decoders/` package decodes job results, per `decoders/runner.py`: "Decoding for results from IBM Quantum Compute jobs.") | 2026-11-04 | IBM roadmap material was not checked (E). |
| The classical-feedforward guide says Qiskit "supports four control flow constructs ... if, switch, for, and while", and points to the considerations page for hardware limits | A | https://quantum.cloud.ibm.com/docs/en/guides/classical-feedforward-and-control-flow | 2026-11-04 | Read through WebFetch (summarised by the tool, not raw text). |

## 7. Qiskit 2.5.2 / qiskit-aer 0.18.0

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| Aer docs describe `"stabilizer"` as "An efficient Clifford stabilizer state simulator that can simulate noisy Clifford circuits if all errors in the noise model are also Clifford errors." | A | https://qiskit.github.io/qiskit-aer/stubs/qiskit_aer.AerSimulator.html | 2026-11-04 | The page is for Aer **0.18.2**; the venv has 0.18.0. Behaviour was checked locally (next row). |
| Installed qiskit-aer 0.18.0, `AerSimulator(method="stabilizer", noise_model=nm)` with a 2-qubit depolarizing error on `cx` and a Pauli X error on `x`/`id` runs a 5-qubit, 2-round repetition-style syndrome circuit with mid-circuit `measure` and `reset`. Metadata reports `method: stabilizer` and the counts are noisy | A | local run, `.venv/bin/python -I` | 2026-11-04 | Supported basis includes `reset`, `if_else`, `for_loop`, `while_loop`, `pauli`, `quantum_channel`, `roerror`. |
| Aer has no DETECTOR/OBSERVABLE annotations and no detector-error-model export. Detectors would have to be computed in post-processing from measurement records | B | basis-gate list above; no such instruction in Aer | 2026-11-04 | |
| Qiskit 2.5.2 has `qiskit.quantum_info.StabilizerState` (`sample_counts`, `sample_memory`, `measure`, `probabilities_dict`) and no QEC submodule (no top-level package name containing "qec" or "error") | A | local import check | 2026-11-04 | StabilizerState is noiseless. |

## 8. Local MENOS capability (read-only inspection)

| claim | class | source URL | retrieved | notes |
|---|---|---|---|---|
| MENOS installed: `menos` 1.2.0 at `.venv/lib/python3.12/site-packages/menos/` (`_core.cpython-312-x86_64-linux-gnu.so`, `qiskit/` adapter) | A | `menos/__init__.py` (`__version__ = "1.2.0"`) | 2026-11-04 | |
| MENOS has a stabilizer engine: the planner lists `direct_stabilizer` as a candidate (60-qubit GHZ: `strategy=direct_stabilizer feasible=true`; MPS won) | A | local `menos._core.run(...).explain()` | 2026-11-04 | `backend/qstudio_exec/qstudio_exec/menos_backend.py:4` lists engines "dense, stabilizer, Pauli propagation, MPS, tensor network, cutting". |
| MENOS's stabilizer (and every other pure-state) engine rejects noise channels: the same circuit plus one 1-qubit bit-flip Kraus channel fails with `ResourceExceededError`/plan error "operation 60 is a noise channel; this engine simulates pure states only; ... density matrix: 2^120 is not representable" | A | local run | 2026-11-04 | There is no noisy stabilizer (Pauli-frame) sampling. Noise falls back to density matrix, which is infeasible at QEC sizes. |
| The MENOS circuit IR has no reset, no mid-circuit measurement, no classical control: `menos/qiskit/convert.py` lines 36–38 raise `UnsupportedFeatureError` for "reset, mid-circuit measurement, classical control, unverified noise types". `menos_backend.py` lines 9–12 say these are handed to Aer ("MENOS needs terminal measurements") | A | the files cited | 2026-11-04 | |
| MENOS has no DETECTOR/OBSERVABLE_INCLUDE equivalent: `Opcode` = {CCX, CP, CX, CZ, H, P, RX, RY, RZ, S, SWAP, SX, SXdg, Sdg, T, Tdg, U, X, Y, Z}; `Circuit` methods = append, append_batch, append_channel, append_measure, append_unitary; `NoiseMethod` = {Auto, Exact} | A | local introspection of `menos._core` | 2026-11-04 | The "observable" in `menos/qiskit/estimator.py` is a Pauli expectation observable, not a QEC logical observable. |
| Conclusion: MENOS cannot run QEC memory experiments (multi-round syndrome extraction with resets and noisy sampling). Stim, or Aer stabilizer as a fallback, is needed | B | the rows above | 2026-11-04 | |

---

## (a) Recommendation: adopt Stim + PyMatching

- **Licences:** both are Apache-2.0 (A). Their dependency closure is BSD/MIT/PSF-style/Apache, with no GPL or AGPL (B, from PyPI metadata). Both are compatible with a proprietary product, provided the Apache-2.0 NOTICE/attribution obligations are met. Include the licence texts in third-party notices.
- **Maintenance:** Stim is active (stable 1.16.0 released 2026-05-22, commits through 2026-10-29, cp315 wheel work underway) (A). PyMatching is maintained but slower (2.4.0 released 2026-05-22, no commits since) (A). Both have cp312 manylinux x86_64 wheels (A).
- **Fit:** Stim provides exactly the features MENOS lacks (A/B): noisy Pauli-frame sampling, DETECTOR/OBSERVABLE_INCLUDE, DEM export, and generated repetition/rotated-surface memory circuits. `Matching.from_detector_error_model` plus `decode_batch` closes the loop (A).
- **Risks:**
  1. PyMatching hard-requires matplotlib (A), which adds about 6 packages to the backend. Check this against the Pillow pin. Consider making QEC an optional extra (`qstudio[qec]`) (C).
  2. numpy 2.5.4 binary compatibility of the stim 1.16.0 and pymatching 2.4.0 wheels is untested (E). Do a spike install in a throwaway venv before committing to pins.
  3. PyMatching's bus factor is low: the maintainers are essentially Higgott and Gidney (C).
  4. Stim's API reference is published as "vDev". Pin `stim==1.16.0` and `pymatching==2.4.0` and freeze the tests against those versions (C).
- **Do not add:** fusion-blossom or ldpc (see §4).
- **IBM hardware:** treat it as mid-circuit syndrome measurement with offline decoding only. No real-time decoding is documented (B).

## (b) Not verified (E) or needing upgrade

1. The exact text of N&C §10.1 for P_L = 3p²(1−p) + p³. Only the TOC was read; the formula is currently class B by derivation.
2. Rendered IBM pages `quantum.cloud.ibm.com/docs/.../execute-dynamic-circuits` and `.../dynamic-circuits-considerations`. The first was read from the docs repo source (main, 2026-11-02). The second returned 404 or another page.
3. IBM roadmap or any IBM real-time decoding offering beyond the two guides read.
4. Binary compatibility of the stim/pymatching wheels with numpy 2.5.4 and scipy 1.18.1 in our venv (no install permitted).
5. Which decoder Fowler et al. 2012 used for Fig. 4. MWPM is assumed (B); read their §on the decoding algorithm before citing it as MWPM.
6. Steane PRL 1996 arXiv id.
7. The nature.com landing pages, which redirect to a login. Abstracts were taken from Crossref (2023) and Europe PMC (2025) copies of the published abstracts.
8. Licence files inside the wheels (per-file third-party code) were not audited; only PyPI metadata and repo LICENSE files were read.
