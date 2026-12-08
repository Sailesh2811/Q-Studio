"""The D2Q9 lattice: velocities, weights, equilibria and the MRT moment matrix.

Every number here is transcribed from a retrieved source listed in
``docs/multiphysics/SOURCES.md``:

* [L1] Zou & He, arXiv:comp-gas/9611001 (Phys. Fluids 9:1591, 1997), §2:
  velocity numbering, eq. (3) weights and equilibrium, ``c_s² = 1/3``,
  ``ν = (2τ − 1)/6``, and the incompressible d2q9i equilibrium, eqs. (10)–(11).
* [L2] Lallemand & Luo, ICASE 2000-17 / NASA CR-2000-210103 (Phys. Rev. E
  61:6546, 2000): the moment matrix M, eq. (3.6), p. 6 (checked as a page image).
* [L3] Latt & Chopard, arXiv:physics/0506157: the same equilibrium written with
  ``Q_iαβ = v_iα v_iβ − c_s² δ_αβ``, eq. (5); ``ν = c_s² (1/ω − 1/2)``, eq. (9).

Arrays use the layout ``f[i, z, y, x]``: population ``i``, then the grid with
``x`` fastest (as VTK orders it), so a 3D grid needs no new layout. D2Q9 runs
with ``nz = 1``.
"""

from __future__ import annotations

from typing import Final

import numpy as np
from numpy.typing import NDArray

Array = NDArray[np.float64]

#: Number of D2Q9 populations.
Q: Final = 9

#: Discrete velocities ``e_i = (e_ix, e_iy)``, i = 0..8, numbered as in [L1] §2:
#: ``e_i = (cos(π(i−1)/2), sin(π(i−1)/2))`` for i = 1..4 and
#: ``e_i = √2 (cos(π(i−4−½)/2), sin(π(i−4−½)/2))`` for i = 5..8, with e_0 = 0.
#: That is 1 = +x, 2 = +y, 3 = −x, 4 = −y, 5 = (+,+), 6 = (−,+), 7 = (−,−), 8 = (+,−).
#: [L2] eq. (3.6) uses the same numbering (its j_x and j_y rows are these columns).
E: Final[NDArray[np.int64]] = np.array(
    [[0, 0], [1, 0], [0, 1], [-1, 0], [0, -1], [1, 1], [-1, 1], [-1, -1], [1, -1]],
    dtype=np.int64,
)
EX: Final[Array] = E[:, 0].astype(np.float64)
EY: Final[Array] = E[:, 1].astype(np.float64)

#: Weights ``t_0 = 4/9``, ``t_1..4 = 1/9``, ``t_5..8 = 1/36`` [L1 eq. (3)].
W: Final[Array] = np.array([4 / 9, 1 / 9, 1 / 9, 1 / 9, 1 / 9, 1 / 36, 1 / 36, 1 / 36, 1 / 36])

#: Opposite direction of each velocity: ``e_OPP[i] = −e_i``.
OPP: Final[NDArray[np.int64]] = np.array([0, 3, 4, 1, 2, 7, 8, 5, 6], dtype=np.int64)

#: Squared lattice speed of sound, ``c_s² = 1/3`` [L1 §2, below eq. (5)].
CS2: Final = 1.0 / 3.0


def tau_from_viscosity(nu: float) -> float:
    """Relaxation time for a lattice kinematic viscosity: ``ν = (2τ − 1)/6`` [L1 §2], so ``τ = 3ν + 1/2``."""
    return 3.0 * nu + 0.5


def viscosity_from_tau(tau: float) -> float:
    """``ν = (2τ − 1)/6`` in lattice units (δ = 1) [L1 §2]; equal to ``c_s²(1/ω − 1/2)`` with ω = 1/τ [L3 eq. (9)]."""
    return (2.0 * tau - 1.0) / 6.0


def equilibrium(rho: Array, ux: Array, uy: Array) -> Array:
    """The d2q9 equilibrium [L1 eq. (3)]:
    ``f_i^eq = t_i ρ [1 + 3 e_i·u + (9/2)(e_i·u)² − (3/2) u·u]``.

    ``rho``, ``ux``, ``uy`` share one grid shape; the result has a leading axis of 9.
    Evaluated direction by direction, elementwise (no BLAS, so no threads and one fixed order).
    """
    out: Array = np.empty((Q, *rho.shape))
    usq = 1.5 * (ux * ux + uy * uy)
    for i in range(Q):
        eu = _dot(i, ux, uy)
        out[i] = W[i] * rho * (1.0 + 3.0 * eu + 4.5 * eu * eu - usq)
    return out


def equilibrium_incompressible(rho: Array, jx: Array, jy: Array) -> Array:
    """The incompressible d2q9i equilibrium [L1 eq. (10)]:
    ``f_i^eq = t_i [ρ + 3 e_i·v + (9/2)(e_i·v)² − (3/2) v·v]``,
    where ``v = Σ f_i e_i`` is the flow velocity [L1 eq. (11)] (ρ₀ = 1).
    """
    out: Array = np.empty((Q, *rho.shape))
    vsq = 1.5 * (jx * jx + jy * jy)
    for i in range(Q):
        ev = _dot(i, jx, jy)
        out[i] = W[i] * (rho + 3.0 * ev + 4.5 * ev * ev - vsq)
    return out


def _dot(i: int, ux: Array, uy: Array) -> Array:
    """``e_i · u`` for direction i, using that every component of e_i is −1, 0 or 1."""
    ex, ey = int(E[i, 0]), int(E[i, 1])
    out: Array
    if ex == 0 and ey == 0:
        out = np.zeros_like(ux)
    elif ey == 0:
        out = ux if ex > 0 else -ux
    elif ex == 0:
        out = uy if ey > 0 else -uy
    else:
        out = ex * ux + ey * uy
    return out


def moments(f: Array) -> tuple[Array, Array, Array]:
    """Density and momentum, ``ρ = Σ f_i`` and ``ρu = Σ f_i e_i`` [L1 eq. (2)]: returns (ρ, j_x, j_y).

    Written out with the velocities of ``E`` (elementwise, one fixed order).
    """
    rho: Array = f[0] + f[1] + f[2] + f[3] + f[4] + f[5] + f[6] + f[7] + f[8]
    jx: Array = (f[1] + f[5] + f[8]) - (f[3] + f[6] + f[7])
    jy: Array = (f[2] + f[5] + f[6]) - (f[4] + f[7] + f[8])
    return rho, jx, jy


#: The MRT transformation matrix M, rows (ρ, e, ε, j_x, q_x, j_y, q_y, p_xx, p_xy),
#: transcribed from [L2 eq. (3.6), p. 6].
M: Final[Array] = np.array(
    [
        [1, 1, 1, 1, 1, 1, 1, 1, 1],
        [-4, -1, -1, -1, -1, 2, 2, 2, 2],
        [4, -2, -2, -2, -2, 1, 1, 1, 1],
        [0, 1, 0, -1, 0, 1, -1, -1, 1],
        [0, -2, 0, 2, 0, 1, -1, -1, 1],
        [0, 0, 1, 0, -1, 1, 1, -1, -1],
        [0, 0, -2, 0, 2, 1, 1, -1, -1],
        [0, 1, -1, 1, -1, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 1, -1, 1, -1],
    ],
    dtype=np.float64,
)

#: ``M⁻¹``. The rows of M are mutually orthogonal ([L2] §3 builds them as orthogonal
#: polynomials of the velocities), so ``M⁻¹ = Mᵀ diag(1/‖row‖²)``; a unit test checks
#: ``M M⁻¹ = I`` to round-off.
M_INV: Final[Array] = M.T / (M * M).sum(axis=1)[None, :]


def transform(matrix: Array, f: Array) -> Array:
    """``matrix @ f`` over the leading axis, with ``einsum`` (no BLAS: single-threaded, one fixed order)."""
    out: Array = np.einsum("ij,j...->i...", matrix, f, optimize=False)
    return out


# -- D2Q5, for passive scalars (temperature, concentration) ---------------------------------
#
# [L4] §2.2 and eqs. (2.40)–(2.42), (2.51) (Latt's thesis, pp. 21–22 checked as images in M0):
# velocities (0,0), (±1,0), (0,±1) (also [T1 eq. (3)]); weights ``t₀ = 1 − 2c_s²`` and
# ``t_i = c_s²/2`` with ``c_s² = 1/3``; equilibrium ``g_i^eq = φ t_i (1 + c_i·u / c_s²)``;
# diffusivity ``D = c_s² (τ_g − 1/2)``.

#: Number of D2Q5 populations.
Q5: Final = 5

#: D2Q5 velocities, numbered like the first five of D2Q9: 0 rest, 1 = +x, 2 = +y, 3 = −x, 4 = −y.
E5: Final[NDArray[np.int64]] = E[:5].copy()

#: D2Q5 squared sound speed, the common choice ``c_s² = 1/3`` [L4 §2.2].
CS2_D2Q5: Final = 1.0 / 3.0

#: ``t₀ = 1 − 2c_s² = 1/3``, ``t_{1..4} = c_s²/2 = 1/6`` [L4 §2.2].
W5: Final[Array] = np.array([1.0 - 2.0 * CS2_D2Q5] + [CS2_D2Q5 / 2.0] * 4)

#: Opposite direction of each D2Q5 velocity.
OPP5: Final[NDArray[np.int64]] = np.array([0, 3, 4, 1, 2], dtype=np.int64)


def scalar_equilibrium(phi: Array, ux: Array, uy: Array) -> Array:
    """``g_i^eq = φ t_i (1 + c_i·u / c_s²)`` [L4 eq. (2.42)] on D2Q5, shape (5, *phi.shape)."""
    out: Array = np.empty((Q5, *phi.shape))
    inv = 1.0 / CS2_D2Q5
    for i in range(Q5):
        out[i] = W5[i] * phi * (1.0 + inv * _dot(i, ux, uy))
    return out


def diffusivity_from_tau(tau_g: float) -> float:
    """``D = c_s² (τ_g − 1/2)`` [L4 eq. (2.51)] with the D2Q5 ``c_s² = 1/3``."""
    return CS2_D2Q5 * (tau_g - 0.5)


def tau_from_diffusivity(d: float) -> float:
    """The inverse of ``diffusivity_from_tau``: ``τ_g = D / c_s² + 1/2``."""
    return d / CS2_D2Q5 + 0.5
