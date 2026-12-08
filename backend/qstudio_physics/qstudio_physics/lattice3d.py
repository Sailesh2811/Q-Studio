"""The 3D lattices: D3Q19 for the flow and D3Q7 for a passive scalar (Phase 2.1, "3D flow + heat").

Every number here is transcribed from a retrieved source listed in ``docs/multiphysics/SOURCES.md``:

* [L11] Hecht & Harting, arXiv:0811.4593v8, eqs. (3), (6)–(8), pp. 2–3 (checked as page images):
  the D3Q19 velocities (the columns of their matrix M, eq. 3), the equilibrium
  ``f_i^eq = w_i ρ [1 + c_i·v/c_s² + (c_i·v)²/(2c_s⁴) − v²/(2c_s²)]`` (eq. 6), ``c_s = 1/√3`` and the
  weights 2/36 (|c| = 1), 1/36 (|c| = √2), 12/36 (rest) (eq. 7); ``η = c_s² ρ (τ − ½)`` (eq. 8).
* [L4] Latt's thesis, §1.3.2 (p. 12): the same D3Q19 set and weights ``t₀ = 1/3``, ``t_s = 1/18``,
  ``t_l = 1/36`` (a second, independent transcription), and §2.2 (p. 23): for advection–diffusion the
  D3Q7 lattice with ``t₀ = 1 − 3c_s²``, ``t_i = c_s²/2`` (i > 0), ``c_s²`` a free parameter; the
  equilibrium ``g_i^eq = φ t_i (1 + c_i·u / c_s²)`` (eq. 2.42) and ``D = c_s² (τ_g − ½)`` (eq. 2.51) hold
  for any such lattice.
* **Chosen:** D3Q7 with ``c_s² = 1/4`` (``t₀ = 1/4``, ``t_i = 1/8``). L4 leaves c_s² free; ``t₀ > 0``
  needs ``c_s² < 1/3`` (at 1/3 the rest weight vanishes and D3Q7 becomes L4's D3Q6). 1/4 keeps a rest
  population; the analytic tests (A3-3D, A4-3D) check the resulting order.

Arrays use the layout of ``lattice.py``: ``f[i, z, y, x]`` with x fastest. The rest population is
index 0 (Hecht & Harting number it 19); directions 1…18 are their columns 1…18 in order.
"""

from __future__ import annotations

from typing import Final

import numpy as np
from numpy.typing import NDArray

Array = NDArray[np.float64]

#: Number of D3Q19 populations.
Q19: Final = 19

#: D3Q19 velocities: rest, then [L11 eq. (3)] columns 1–18 (x, y, z).
E19: Final[NDArray[np.int64]] = np.array(
    [
        [0, 0, 0],
        [1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1],
        [1, 1, 0], [1, -1, 0], [1, 0, 1], [1, 0, -1],
        [-1, 1, 0], [-1, -1, 0], [-1, 0, 1], [-1, 0, -1],
        [0, 1, 1], [0, 1, -1], [0, -1, 1], [0, -1, -1],
    ],
    dtype=np.int64,
)  # fmt: skip
E19F: Final[Array] = E19.astype(np.float64)

#: Weights [L11 eq. (7)]: 12/36 rest, 2/36 for |c| = 1, 1/36 for |c| = √2 (= [L4 §1.3.2] 1/3, 1/18, 1/36).
W19: Final[Array] = np.array([12 / 36] + [2 / 36] * 6 + [1 / 36] * 12)

#: Opposite of each velocity.
OPP19: Final[NDArray[np.int64]] = np.array([int(np.flatnonzero((E19 == -c).all(axis=1))[0]) for c in E19], dtype=np.int64)

#: ``c_s² = 1/3`` [L11, below eq. (6)].
CS2: Final = 1.0 / 3.0

#: The six independent second-order products c_a c_b, ordered xx, yy, zz, xy, xz, yz.
PAIRS: Final = ((0, 0), (1, 1), (2, 2), (0, 1), (0, 2), (1, 2))
#: ``C2[i, k] = c_ia c_ib`` for pair k.
C2: Final[Array] = np.stack([E19F[:, a] * E19F[:, b] for a, b in PAIRS], axis=1)
#: ``H[i, k] = t_i/(2c_s⁴) (c_ia c_ib − c_s² δ_ab) m_k`` with m = 1 on the diagonal and 2 off it, so that
#: ``f_i^(1) = Σ_k H[i, k] Π_k`` is [L3 eq. (10)] ``t_i/(2c_s⁴) Q_iαβ Π^neq_αβ`` summed over the symmetric tensor.
H19: Final[Array] = np.stack(
    [W19 / (2.0 * CS2 * CS2) * (C2[:, k] - (CS2 if a == b else 0.0)) * (1.0 if a == b else 2.0) for k, (a, b) in enumerate(PAIRS)],
    axis=1,
)


def tau_from_viscosity(nu: float) -> float:
    """``ν = c_s² (τ − ½)`` [L11 eq. (8) with ρ = 1; L3 eq. (9)], so ``τ = 3ν + ½`` (as for D2Q9)."""
    return 3.0 * nu + 0.5


def dot(e: Array, u: Array) -> Array:
    """``e_i · u`` for every direction: ``e`` (Q, 3), ``u`` (3, ...) → (Q, ...). Elementwise ``einsum`` without
    ``optimize`` (no BLAS: single-threaded, one fixed order)."""
    out: Array = np.einsum("qd,d...->q...", e, u, optimize=False)
    return out


def _cu(i: int, u: Array) -> Array | None:
    """``c_i · u`` for direction i using that each component of c_i is −1, 0 or 1 (None for the rest velocity)."""
    out: Array | None = None
    for d in range(3):
        c = int(E19[i, d])
        if c == 0:
            continue
        term = u[d] if c > 0 else -u[d]
        out = term if out is None else out + term
    return out


def equilibrium(rho: Array, u: Array) -> Array:
    """The D3Q19 equilibrium [L11 eq. (6)] with ``c_s² = 1/3``:
    ``f_i^eq = w_i ρ [1 + 3 c_i·u + (9/2)(c_i·u)² − (3/2) u·u]``; ``u`` has shape (3, *rho.shape).
    Evaluated direction by direction, elementwise (one fixed order, no BLAS)."""
    out: Array = np.empty((Q19, *rho.shape))
    base = 1.0 - 1.5 * (u[0] * u[0] + u[1] * u[1] + u[2] * u[2])
    for i in range(Q19):
        rw = W19[i] * rho
        cu = _cu(i, u)
        out[i] = rw * base if cu is None else rw * (base + cu * (3.0 + 4.5 * cu))
    return out


#: Directions with a positive / negative component along each axis (for the moment sums).
_PLUS: Final = tuple(tuple(int(i) for i in np.flatnonzero(E19[:, d] > 0)) for d in range(3))
_MINUS: Final = tuple(tuple(int(i) for i in np.flatnonzero(E19[:, d] < 0)) for d in range(3))


def _sum(f: Array, idx: tuple[int, ...]) -> Array:
    out: Array = f[idx[0]].copy()
    for i in idx[1:]:
        out += f[i]
    return out


def moments(f: Array) -> tuple[Array, Array]:
    """``ρ = Σ f_i`` and ``ρu = Σ f_i c_i`` [L11 eqs. (4)–(5)]: returns (ρ, j) with j of shape (3, ...)."""
    rho = _sum(f, tuple(range(Q19)))
    j: Array = np.stack([_sum(f, _PLUS[d]) - _sum(f, _MINUS[d]) for d in range(3)])
    return rho, j


#: For Π_ab (a ≠ b): directions with c_a c_b = +1 and = −1.
_OFF: Final = {
    (a, b): (tuple(int(i) for i in np.flatnonzero(E19[:, a] * E19[:, b] > 0)), tuple(int(i) for i in np.flatnonzero(E19[:, a] * E19[:, b] < 0)))
    for a, b in ((0, 1), (0, 2), (1, 2))
}
_MOVING: Final = tuple(tuple(int(i) for i in np.flatnonzero(E19[:, d] != 0)) for d in range(3))


def second_moments(g: Array) -> tuple[Array, Array, Array, Array, Array, Array]:
    """``Σ_i g_i c_iα c_iβ`` as (xx, yy, zz, xy, xz, yz), written out with the velocities of ``E19``."""
    diag = [_sum(g, _MOVING[d]) for d in range(3)]
    off = [_sum(g, p) - _sum(g, m) for p, m in (_OFF[(0, 1)], _OFF[(0, 2)], _OFF[(1, 2)])]
    return diag[0], diag[1], diag[2], off[0], off[1], off[2]


def regularized_part(i: int, pi: tuple[Array, Array, Array, Array, Array, Array], trace_third: Array) -> Array:
    """``f_i^(1) = t_i/(2c_s⁴) Q_iαβ Π_αβ`` [L3 eq. (10)] with ``Q_iαβ = c_iα c_iβ − c_s² δ_αβ`` [L3 eq. (5)]:
    ``t_i (9/2) (Σ_a c_ia² Π_aa − tr Π /3 + 2 Σ_{a<b} c_ia c_ib Π_ab)``; ``trace_third`` = tr Π / 3."""
    c = E19[i]
    acc: Array = -trace_third
    for d in range(3):
        if c[d] != 0:
            acc = acc + pi[d]
    for k, (a, b) in enumerate(((0, 1), (0, 2), (1, 2))):
        s = int(c[a] * c[b])
        if s > 0:
            acc = acc + 2.0 * pi[3 + k]
        elif s < 0:
            acc = acc - 2.0 * pi[3 + k]
    out: Array = (W19[i] / (2.0 * CS2 * CS2)) * acc
    return out


# -- D3Q7, for passive scalars --------------------------------------------------------------

#: Number of D3Q7 populations.
Q7: Final = 7
#: D3Q7 velocities: the first seven of ``E19`` (rest, ±x, ±y, ±z) [L4 §2.2].
E7: Final[NDArray[np.int64]] = E19[:7].copy()
E7F: Final[Array] = E7.astype(np.float64)
#: The chosen ``c_s² = 1/4`` (module docstring).
CS2_D3Q7: Final = 0.25
#: ``t₀ = 1 − 3c_s² = 1/4``, ``t_i = c_s²/2 = 1/8`` [L4 §2.2].
W7: Final[Array] = np.array([1.0 - 3.0 * CS2_D3Q7] + [CS2_D3Q7 / 2.0] * 6)
#: Opposite of each D3Q7 velocity.
OPP7: Final[NDArray[np.int64]] = OPP19[:7].copy()


def scalar_equilibrium(phi: Array, u: Array) -> Array:
    """``g_i^eq = φ t_i (1 + c_i·u / c_s²)`` [L4 eq. (2.42)] on D3Q7, shape (7, *phi.shape)."""
    out: Array = np.empty((Q7, *phi.shape))
    inv = 1.0 / CS2_D3Q7
    for i in range(Q7):
        cu = _cu(i, u)
        out[i] = W7[i] * phi if cu is None else W7[i] * phi * (1.0 + inv * cu)
    return out


def diffusivity_from_tau(tau_g: float) -> float:
    """``D = c_s² (τ_g − ½)`` [L4 eq. (2.51)] with the D3Q7 ``c_s² = 1/4``."""
    return CS2_D3Q7 * (tau_g - 0.5)


def tau_from_diffusivity(d: float) -> float:
    """The inverse: ``τ_g = D / c_s² + ½`` (D3Q7)."""
    return d / CS2_D3Q7 + 0.5
