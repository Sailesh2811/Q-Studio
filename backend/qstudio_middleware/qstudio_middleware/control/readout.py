"""Readout mitigation, Studio's own implementation (PLAN §15, Q2; ledger §2 row 5).

Model
-----
Each measured qubit ``i`` has a 2x2 confusion (assignment) matrix

    A_i = [[1 - p01, p10],
           [p01,     1 - p10]]

with columns = prepared state and rows = read-out state, ``p01 = P(read 1 | prepared 0)`` and
``p10 = P(read 0 | prepared 1)``. The register's model is the tensor product ``A = A_{n-1} ⊗ … ⊗ A_0``.

**Assumption (stated, not checked by the correction):** readout errors are independent between
qubits (uncorrelated readout). :func:`detect_correlated_readout` tests that assumption from joint
calibration data and warns when it does not hold.

Bit order follows Qiskit: in a bitstring ``"b_{n-1} … b_1 b_0"`` the rightmost character is
qubit (classical bit) 0. Spaces between registers are removed.

Correction
----------
The mitigated distribution solves the constrained least-squares problem

    minimise ½‖A p − q‖²  subject to  p ≥ 0,  Σ p = 1

with an accelerated projected-gradient method (FISTA with a Euclidean projection onto the
probability simplex, step 1/L where L bounds ‖A‖₂²). It stops when the largest change of any
probability in one step is below ``tol`` (default 1e-10) or after ``max_iter`` steps (default
5000); :attr:`MitigationResult.converged` says which.

Two paths, neither of which ever builds the 2^n x 2^n matrix:

* **full space** (``n ≤ FULL_SPACE_MAX_QUBITS``): ``A`` and ``Aᵀ`` are applied qubit by qubit
  to a length-2^n vector (one 2x2 contraction per axis). The output may put weight on
  bitstrings that were never observed.
* **subspace** (M3-style, Nation et al., PRX Quantum 2, 040326 (2021)): the problem is
  restricted to the ``m`` distinct observed bitstrings. The reduced m x m operator is stored
  sparse with a Hamming-distance cut-off (entries between bitstrings that differ in more than
  ``hamming_cutoff`` bits are dropped; ``None`` keeps all), and its columns are renormalised to
  sum to 1 (probability lost outside the subspace is redistributed). Used automatically above
  ``FULL_SPACE_MAX_QUBITS`` and allowed below it.

Limits (documented behaviour)
-----------------------------
* 0 measured qubits: refused (:class:`ReadoutMitigationError`, "nothing to mitigate").
* n = 1: full-space path (exact 2x2 problem).
* ``n ≤ FULL_SPACE_MAX_QUBITS`` (12): ``method="auto"`` uses the full space.
* ``FULL_SPACE_MAX_QUBITS < n ≤ HARD_MAX_QUBITS`` (64): subspace path only; forcing the full
  space is refused.
* ``n > HARD_MAX_QUBITS``: refused.
* more than ``SUBSPACE_MAX_STATES`` (2048) distinct observed bitstrings on the subspace path:
  refused (marginalise to fewer qubits or reduce the register).
* a qubit whose ``p01 + p10 ≥ 0.5`` (assignment fidelity ≤ 75 %) is refused: the
  correction would be dominated by noise. ``p01 + p10 ≥ 1`` is not invertible at all.

Uncertainty
-----------
Mitigation increases variance. The reported standard deviations come from a **parametric
bootstrap** with a fixed seed: each replicate redraws the raw counts from a multinomial with the
observed frequencies and, when the calibration's shot counts are known, redraws each qubit's
``p01``/``p10`` from a binomial; the replicate is mitigated with the same settings, and the
standard deviation over replicates is reported. The number of replicates is ``bootstrap``
(default 100); ``bootstrap=0`` turns it off (stddev then reported as ``None``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from scipy import sparse

FULL_SPACE_MAX_QUBITS = 12
HARD_MAX_QUBITS = 64
SUBSPACE_MAX_STATES = 2048
MAX_TOTAL_ERROR = 0.5
DEFAULT_TOL = 1e-10
DEFAULT_MAX_ITER = 5000
DEFAULT_BOOTSTRAP = 100
DEFAULT_SEED = 1234
DEFAULT_HAMMING_CUTOFF: int | None = 3
CORRELATION_THRESHOLD = 0.02
CORRELATION_Z = 3.0

ASSUMPTIONS: tuple[str, ...] = (
    "Readout errors are independent between qubits (tensored model); check with detect_correlated_readout.",
    "The confusion matrices do not drift between calibration and the run.",
    "Errors before measurement (gates, idling) are not corrected.",
    "Uncertainty: parametric bootstrap over multinomial resamples of the raw counts and binomial "
    "resamples of the calibration, fixed seed.",
)


class ReadoutMitigationError(ValueError):
    """The mitigation was refused; the message says why and what to do."""


@dataclass(frozen=True)
class QubitConfusion:
    """One qubit's readout errors. ``shots0``/``shots1`` are the calibration shots (``None`` if unknown)."""

    p01: float
    p10: float
    shots0: int | None = None
    shots1: int | None = None

    def __post_init__(self) -> None:
        for name, v in (("p01", self.p01), ("p10", self.p10)):
            if not (0.0 <= v <= 1.0) or math.isnan(v):
                raise ReadoutMitigationError(f"{name}={v} is not a probability")

    @property
    def matrix(self) -> np.ndarray:
        return np.array([[1.0 - self.p01, self.p10], [self.p01, 1.0 - self.p10]])

    @property
    def assignment_fidelity(self) -> float:
        return 1.0 - (self.p01 + self.p10) / 2.0


@dataclass(frozen=True)
class ReadoutCalibration:
    """Per-qubit confusion matrices; index ``i`` is classical bit ``i`` (rightmost character)."""

    qubits: tuple[QubitConfusion, ...]
    source: str = "calibration counts"

    @property
    def num_qubits(self) -> int:
        return len(self.qubits)

    def matrices(self) -> list[np.ndarray]:
        return [q.matrix for q in self.qubits]

    def marginal(self, bits: Sequence[int]) -> ReadoutCalibration:
        return ReadoutCalibration(tuple(self.qubits[b] for b in bits), self.source)


# ---------------------------------------------------------------- calibration


def _clean_key(key: str) -> str:
    k = key.replace(" ", "")
    if not k or any(c not in "01" for c in k):
        raise ReadoutMitigationError(f"bitstring {key!r} is not binary (expected characters 0/1)")
    return k


def _normalise_counts(counts: Mapping[str, int | float]) -> dict[str, float]:
    out: dict[str, float] = {}
    width: int | None = None
    for key, value in counts.items():
        k = _clean_key(key)
        if width is None:
            width = len(k)
        elif len(k) != width:
            raise ReadoutMitigationError("bitstrings have different lengths")
        if value < 0:
            raise ReadoutMitigationError(f"negative count for {key!r}")
        out[k] = out.get(k, 0.0) + float(value)
    if not out or sum(out.values()) <= 0:
        raise ReadoutMitigationError("no counts")
    return out


def _bit(key: str, i: int) -> str:
    return key[-1 - i]


def calibration_from_prep_counts(
    prep0: Sequence[Mapping[str, int]], prep1: Sequence[Mapping[str, int]]
) -> ReadoutCalibration:
    """Per-qubit calibration: ``prep0[i]``/``prep1[i]`` are the single-bit counts (``"0"``/``"1"``)
    read on qubit ``i`` after preparing 0 / 1 on it."""
    if len(prep0) != len(prep1):
        raise ReadoutMitigationError("prep0 and prep1 must cover the same qubits")
    qubits = []
    for i, (c0, c1) in enumerate(zip(prep0, prep1, strict=True)):
        n0 = _normalise_counts(c0)
        n1 = _normalise_counts(c1)
        if any(len(k) != 1 for k in (*n0, *n1)):
            raise ReadoutMitigationError(f"qubit {i}: per-qubit calibration counts must be single bits")
        s0, s1 = sum(n0.values()), sum(n1.values())
        qubits.append(QubitConfusion(n0.get("1", 0.0) / s0, n1.get("0", 0.0) / s1, int(s0), int(s1)))
    return ReadoutCalibration(tuple(qubits), "per-qubit prepare-0 / prepare-1 counts")


def calibration_from_all_states(
    counts_all_zeros: Mapping[str, int], counts_all_ones: Mapping[str, int]
) -> ReadoutCalibration:
    """Calibration from two circuits: all qubits prepared 0, and all prepared 1 (marginalised per qubit).

    This cannot see correlations; check them with :func:`detect_correlated_readout`."""
    z = _normalise_counts(counts_all_zeros)
    o = _normalise_counts(counts_all_ones)
    n = len(next(iter(z)))
    if len(next(iter(o))) != n:
        raise ReadoutMitigationError("the two calibration circuits measured different widths")
    sz, so = sum(z.values()), sum(o.values())
    qubits = []
    for i in range(n):
        p01 = sum(v for k, v in z.items() if _bit(k, i) == "1") / sz
        p10 = sum(v for k, v in o.items() if _bit(k, i) == "0") / so
        qubits.append(QubitConfusion(p01, p10, int(sz), int(so)))
    return ReadoutCalibration(tuple(qubits), "all-zeros / all-ones circuits")


# ---------------------------------------------------------------- matrix-free operators


def tensored_apply(vec: np.ndarray, mats: Sequence[np.ndarray], transpose: bool = False) -> np.ndarray:
    """Apply ``A = mats[n-1] ⊗ … ⊗ mats[0]`` (or its transpose) to a length-2^n vector, one qubit at a time.

    Vector index = integer value of the bitstring (bit i = qubit i)."""
    n = len(mats)
    t = np.asarray(vec, dtype=float).reshape((2,) * n) if n else np.asarray(vec, dtype=float)
    for i, m in enumerate(mats):
        axis = n - 1 - i  # C order: last axis is bit 0
        mm = m.T if transpose else m
        t = np.moveaxis(np.tensordot(mm, t, axes=([1], [axis])), 0, axis)
    return t.reshape(-1)


def apply_readout_noise(probs: Mapping[str, float], calibration: ReadoutCalibration) -> dict[str, float]:
    """Forward model: the distribution a readout with this calibration would produce from ``probs``
    (full space, n ≤ FULL_SPACE_MAX_QUBITS). Used for tests and rehearsals."""
    n = calibration.num_qubits
    if n > FULL_SPACE_MAX_QUBITS:
        raise ReadoutMitigationError(f"forward model limited to {FULL_SPACE_MAX_QUBITS} qubits")
    v = np.zeros(2**n)
    for k, p in probs.items():
        v[int(_clean_key(k), 2)] += p
    out = tensored_apply(v, calibration.matrices())
    return {format(i, f"0{n}b"): float(x) for i, x in enumerate(out) if x > 0}


def project_to_simplex(v: np.ndarray) -> np.ndarray:
    """Euclidean projection onto {p ≥ 0, Σp = 1} (sort-based, O(N log N))."""
    if v.size == 0:
        return v
    u = np.sort(v)[::-1]
    css = np.cumsum(u) - 1.0
    ind = np.arange(1, v.size + 1)
    rho = np.nonzero(u - css / ind > 0)[0][-1]
    theta = css[rho] / (rho + 1.0)
    return np.maximum(v - theta, 0.0)


class _FullOperator:
    def __init__(self, mats: list[np.ndarray]) -> None:
        self.mats = mats
        self.lipschitz = float(np.prod([np.linalg.norm(m, 2) ** 2 for m in mats]))
        self.inv = [np.linalg.inv(m) for m in mats]

    def matvec(self, v: np.ndarray) -> np.ndarray:
        return tensored_apply(v, self.mats)

    def rmatvec(self, v: np.ndarray) -> np.ndarray:
        return tensored_apply(v, self.mats, transpose=True)

    def start(self, q: np.ndarray) -> np.ndarray:
        return project_to_simplex(tensored_apply(q, self.inv))


class _SubspaceOperator:
    """Reduced operator over the observed bitstrings, sparse, Hamming-truncated, columns renormalised."""

    def __init__(self, keys: list[str], mats: list[np.ndarray], hamming_cutoff: int | None) -> None:
        n = len(mats)
        bits = np.array([[int(k[-1 - i]) for i in range(n)] for k in keys], dtype=np.int8)  # (m, n)
        m = len(keys)
        rows: list[np.ndarray] = []
        cols: list[np.ndarray] = []
        vals: list[np.ndarray] = []
        log_m = np.log(np.stack(mats))  # (n, 2, 2), entries > 0 checked upstream
        block = 256
        for start in range(0, m, block):
            bx = bits[start : start + block]  # (b, n) read-out bitstrings (rows)
            dist = (bx[:, None, :] != bits[None, :, :]).sum(axis=2)  # (b, m)
            # log A[x, y] = Σ_i log A_i[x_i, y_i]
            logv = np.zeros((bx.shape[0], m))
            for i in range(n):
                logv += log_m[i][bx[:, i][:, None], bits[None, :, i]]
            keep = np.ones_like(dist, dtype=bool) if hamming_cutoff is None else dist <= hamming_cutoff
            r, c = np.nonzero(keep)
            rows.append(r + start)
            cols.append(c)
            vals.append(np.exp(logv[r, c]))
        a = sparse.csr_matrix(
            (np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(m, m)
        )
        colsum = np.asarray(a.sum(axis=0)).ravel()
        a = a @ sparse.diags(1.0 / colsum)
        self.a = a.tocsr()
        self.at = self.a.T.tocsr()
        # σ_max² ≤ ‖A‖₁ ‖A‖_∞; columns sum to 1 after renormalisation.
        self.lipschitz = float(np.max(np.asarray(abs(self.a).sum(axis=1)).ravel()))

    def matvec(self, v: np.ndarray) -> np.ndarray:
        return self.a @ v

    def rmatvec(self, v: np.ndarray) -> np.ndarray:
        return self.at @ v

    def start(self, q: np.ndarray) -> np.ndarray:
        return q / q.sum()


def _solve(op: _FullOperator | _SubspaceOperator, q: np.ndarray, tol: float, max_iter: int) -> tuple[np.ndarray, int, bool]:
    step = 1.0 / op.lipschitz
    x = op.start(q)
    y = x.copy()
    t = 1.0
    for it in range(1, max_iter + 1):
        grad = op.rmatvec(op.matvec(y) - q)
        x_new = project_to_simplex(y - step * grad)
        delta = float(np.max(np.abs(x_new - x)))
        t_new = (1.0 + math.sqrt(1.0 + 4.0 * t * t)) / 2.0
        y = x_new + ((t - 1.0) / t_new) * (x_new - x)
        x, t = x_new, t_new
        if delta < tol:
            return x, it, True
    return x, max_iter, False


# ---------------------------------------------------------------- public correction


@dataclass(frozen=True)
class MitigationResult:
    probabilities: dict[str, float]
    stddev: dict[str, float] | None
    raw_probabilities: dict[str, float]
    method: str  # "full" | "subspace"
    num_qubits: int
    shots: int
    iterations: int
    converged: bool
    tol: float
    max_iter: int
    residual_norm: float
    bootstrap: int
    seed: int
    hamming_cutoff: int | None
    assumptions: tuple[str, ...] = ASSUMPTIONS
    warnings: tuple[str, ...] = ()
    # bootstrap replicates over the keys of `probabilities` (rows = replicates), for derived quantities
    _replicates: np.ndarray | None = field(default=None, repr=False, compare=False)


def _check_calibration(calibration: ReadoutCalibration) -> None:
    for i, qc in enumerate(calibration.qubits):
        total = qc.p01 + qc.p10
        if total >= 1.0:
            raise ReadoutMitigationError(f"qubit {i}: confusion matrix is not invertible (p01 + p10 = {total:.3f} ≥ 1)")
        if total >= MAX_TOTAL_ERROR:
            raise ReadoutMitigationError(
                f"qubit {i}: readout error p01 + p10 = {total:.3f} ≥ {MAX_TOTAL_ERROR}; the correction would be "
                "dominated by noise. Recalibrate or leave this qubit unmitigated."
            )


def _clip_calibration(calibration: ReadoutCalibration) -> ReadoutCalibration:
    """Zero error is physical but breaks the log-space subspace build; clip to 1e-12."""
    eps = 1e-12
    return ReadoutCalibration(
        tuple(
            QubitConfusion(min(max(q.p01, eps), 1 - eps), min(max(q.p10, eps), 1 - eps), q.shots0, q.shots1)
            for q in calibration.qubits
        ),
        calibration.source,
    )


def choose_method(num_qubits: int, method: str = "auto") -> str:
    """The solver path for ``num_qubits`` (see the module's *Limits*)."""
    if num_qubits <= 0:
        raise ReadoutMitigationError("nothing to mitigate: no measured qubits")
    if num_qubits > HARD_MAX_QUBITS:
        raise ReadoutMitigationError(
            f"readout mitigation is limited to {HARD_MAX_QUBITS} measured qubits (got {num_qubits}); "
            "marginalise to the qubits you need"
        )
    if method == "auto":
        return "full" if num_qubits <= FULL_SPACE_MAX_QUBITS else "subspace"
    if method == "full" and num_qubits > FULL_SPACE_MAX_QUBITS:
        raise ReadoutMitigationError(
            f"the full-space path is limited to {FULL_SPACE_MAX_QUBITS} qubits (got {num_qubits}); use 'subspace'"
        )
    if method not in ("full", "subspace"):
        raise ReadoutMitigationError(f"unknown method {method!r} (auto, full, subspace)")
    return method


def _resample_calibration(cal: ReadoutCalibration, rng: np.random.Generator) -> ReadoutCalibration:
    out = []
    for q in cal.qubits:
        p01 = rng.binomial(q.shots0, q.p01) / q.shots0 if q.shots0 else q.p01
        p10 = rng.binomial(q.shots1, q.p10) / q.shots1 if q.shots1 else q.p10
        out.append(QubitConfusion(p01, p10, q.shots0, q.shots1))
    return _clip_calibration(ReadoutCalibration(tuple(out), cal.source))


def mitigate_counts(
    counts: Mapping[str, int],
    calibration: ReadoutCalibration,
    *,
    method: str = "auto",
    tol: float = DEFAULT_TOL,
    max_iter: int = DEFAULT_MAX_ITER,
    bootstrap: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
    hamming_cutoff: int | None = DEFAULT_HAMMING_CUTOFF,
) -> MitigationResult:
    """Mitigate a counts distribution (non-negative, normalised constrained least squares).

    ``hamming_cutoff`` applies to the subspace path only."""
    if not counts:
        raise ReadoutMitigationError("nothing to mitigate: no counts")
    if all(k.replace(" ", "") == "" for k in counts):
        choose_method(0)  # raises "nothing to mitigate: no measured qubits"
    norm = _normalise_counts(counts)
    n = len(next(iter(norm)))
    path = choose_method(n, method)
    if calibration.num_qubits != n:
        raise ReadoutMitigationError(
            f"calibration covers {calibration.num_qubits} qubits but the counts have {n} bits"
        )
    _check_calibration(calibration)
    cal = _clip_calibration(calibration)
    shots = int(round(sum(norm.values())))
    keys_obs = sorted(norm)
    warnings: list[str] = []
    if path == "subspace" and len(keys_obs) > SUBSPACE_MAX_STATES:
        raise ReadoutMitigationError(
            f"{len(keys_obs)} distinct bitstrings exceed the subspace limit of {SUBSPACE_MAX_STATES}; "
            "marginalise to fewer qubits"
        )

    def build(c: ReadoutCalibration) -> _FullOperator | _SubspaceOperator:
        if path == "full":
            return _FullOperator(c.matrices())
        return _SubspaceOperator(keys_obs, c.matrices(), hamming_cutoff)

    def qvec(freq: Mapping[str, float]) -> np.ndarray:
        if path == "full":
            v = np.zeros(2**n)
            for k, x in freq.items():
                v[int(k, 2)] = x
        else:
            v = np.array([freq.get(k, 0.0) for k in keys_obs])
        return v / v.sum()

    op = build(cal)
    q = qvec(norm)
    p, iters, ok = _solve(op, q, tol, max_iter)
    residual = float(np.linalg.norm(op.matvec(p) - q))
    if not ok:
        warnings.append(f"solver did not converge in {max_iter} iterations (tol {tol:g}); result is approximate")

    if path == "full":
        support = [i for i in range(p.size) if p[i] > 1e-12]
        keys = [format(i, f"0{n}b") for i in support]
        idx = np.array(support, dtype=int)
    else:
        keys = keys_obs
        idx = np.arange(len(keys_obs))
    vals = p[idx]
    vals = vals / vals.sum()
    probs = dict(zip(keys, (float(v) for v in vals), strict=True))

    stddev: dict[str, float] | None = None
    reps: np.ndarray | None = None
    if bootstrap > 0:
        rng = np.random.default_rng(seed)
        freq = np.array([norm[k] for k in keys_obs]) / sum(norm.values())
        reps = np.empty((bootstrap, len(keys)))
        for b in range(bootstrap):
            draw = rng.multinomial(shots, freq)
            rc = dict(zip(keys_obs, draw.astype(float), strict=True))
            c_b = _resample_calibration(cal, rng)
            try:
                _check_calibration(c_b)
            except ReadoutMitigationError:
                c_b = cal
            pb, _, _ = _solve(build(c_b), qvec(rc), tol, max_iter)
            reps[b] = pb[idx]
        stddev = dict(zip(keys, (float(s) for s in reps.std(axis=0, ddof=1)), strict=True)) if bootstrap > 1 else None

    raw = {k: v / shots for k, v in norm.items()}
    return MitigationResult(
        probabilities=probs,
        stddev=stddev,
        raw_probabilities=raw,
        method=path,
        num_qubits=n,
        shots=shots,
        iterations=iters,
        converged=ok,
        tol=tol,
        max_iter=max_iter,
        residual_norm=residual,
        bootstrap=bootstrap,
        seed=seed,
        hamming_cutoff=hamming_cutoff if path == "subspace" else None,
        warnings=tuple(warnings),
        _replicates=reps,
    )


# ---------------------------------------------------------------- expectation values


def parity_expectation(probs: Mapping[str, float], z_on: Sequence[int] | None = None) -> float:
    """⟨Z…Z⟩ on bits ``z_on`` (all bits if ``None``) from a distribution."""
    total = 0.0
    for k, p in probs.items():
        kk = _clean_key(k)
        bits = range(len(kk)) if z_on is None else z_on
        ones = sum(1 for i in bits if kk[-1 - i] == "1")
        total += -p if ones % 2 else p
    return total


@dataclass(frozen=True)
class ExpectationResult:
    value: float
    stddev: float | None
    raw_value: float
    raw_stddev: float
    z_on: tuple[int, ...] | None
    mitigation: MitigationResult
    uncertainty_method: str = "parametric bootstrap (multinomial counts, binomial calibration), fixed seed"


def mitigated_expectation(
    counts: Mapping[str, int],
    calibration: ReadoutCalibration,
    z_on: Sequence[int] | None = None,
    **kwargs: object,
) -> ExpectationResult:
    """Mitigated ⟨Z…Z⟩ with its bootstrap standard deviation, next to the raw value and its shot-noise
    standard deviation sqrt((1 − ⟨Z⟩²)/shots)."""
    res = mitigate_counts(counts, calibration, **kwargs)  # type: ignore[arg-type]
    value = parity_expectation(res.probabilities, z_on)
    raw = parity_expectation(res.raw_probabilities, z_on)
    raw_sd = math.sqrt(max(0.0, 1.0 - raw * raw) / res.shots)
    sd: float | None = None
    if res._replicates is not None and res._replicates.shape[0] > 1:
        keys = list(res.probabilities)
        signs = np.array([parity_expectation({k: 1.0}, z_on) for k in keys])
        rep = res._replicates / res._replicates.sum(axis=1, keepdims=True)
        sd = float((rep @ signs).std(ddof=1))
    return ExpectationResult(value, sd, raw, raw_sd, tuple(z_on) if z_on is not None else None, res)


# ---------------------------------------------------------------- correlated readout


@dataclass(frozen=True)
class CorrelationCheck:
    prepared: str
    shots: int
    observed_success: float
    predicted_success: float
    deviation: float
    sigma: float
    flagged: bool


@dataclass(frozen=True)
class CorrelationReport:
    checks: tuple[CorrelationCheck, ...]
    threshold: float
    z: float
    flagged: bool
    warning: str | None


def joint_preparations(num_qubits: int, pairs: Sequence[tuple[int, int]] | None = None) -> list[str]:
    """Suggested joint calibration states: all zeros, all ones, and ``11`` on each pair
    (adjacent bits by default) with the rest at 0."""
    if num_qubits <= 0:
        raise ReadoutMitigationError("no qubits")
    states = ["0" * num_qubits, "1" * num_qubits]
    if pairs is None:
        pairs = [(i, i + 1) for i in range(num_qubits - 1)]
    for a, b in pairs:
        s = ["0"] * num_qubits
        s[-1 - a] = "1"
        s[-1 - b] = "1"
        states.append("".join(s))
    return list(dict.fromkeys(states))


def detect_correlated_readout(
    joint_counts: Mapping[str, Mapping[str, int]],
    calibration: ReadoutCalibration,
    *,
    threshold: float = CORRELATION_THRESHOLD,
    z: float = CORRELATION_Z,
) -> CorrelationReport:
    """Compare joint readout success with the product of single-qubit successes.

    For each prepared state ``s`` (key of ``joint_counts``), observed success = P(read s | prepared s)
    and predicted = Π_i (1 − e_i(s_i)) from ``calibration`` (best taken from isolated per-qubit
    preparations). A state is flagged when |observed − predicted| > ``threshold`` (absolute, default
    0.02) **and** > ``z`` (default 3) combined standard deviations (binomial for the observation,
    delta method for the product from the calibration shots). Either condition alone does not flag:
    the first avoids flagging tiny but resolvable effects, the second avoids flagging shot noise.
    """
    checks = []
    n = calibration.num_qubits
    for prepared, counts in joint_counts.items():
        s = _clean_key(prepared)
        if len(s) != n:
            raise ReadoutMitigationError(f"prepared state {prepared!r} has {len(s)} bits, calibration has {n}")
        norm = _normalise_counts(counts)
        shots = sum(norm.values())
        obs = norm.get(s, 0.0) / shots
        pred = 1.0
        rel_var = 0.0
        for i, qc in enumerate(calibration.qubits):
            e, m = (qc.p10, qc.shots1) if _bit(s, i) == "1" else (qc.p01, qc.shots0)
            succ = 1.0 - e
            pred *= succ
            if m:
                rel_var += (e * succ / m) / max(succ, 1e-12) ** 2
        sigma = math.sqrt(obs * (1 - obs) / shots + pred * pred * rel_var)
        dev = obs - pred
        flagged = abs(dev) > threshold and abs(dev) > z * sigma
        checks.append(CorrelationCheck(s, int(shots), obs, pred, dev, sigma, flagged))
    flagged = any(c.flagged for c in checks)
    warning = None
    if flagged:
        bad = ", ".join(f"|{c.prepared}⟩ ({c.deviation:+.3f})" for c in checks if c.flagged)
        warning = (
            "Correlated readout errors detected: joint success differs from the product of single-qubit "
            f"successes by more than {threshold} and {z}σ for {bad}. The tensored model assumes independent "
            "errors, so its correction is biased here."
        )
    return CorrelationReport(tuple(checks), threshold, z, flagged, warning)
