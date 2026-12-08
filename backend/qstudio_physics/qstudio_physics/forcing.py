"""Body forces on the D2Q9 flow: the Guo, Zheng & Shi forcing scheme, and the Boussinesq force.

**Source.** Guo, Zheng & Shi, Phys. Rev. E 65:046308 (2002) [L5] is paywalled. As the user
decided (PLAN.md, "Approval and answers"), the scheme is taken from an open source that states
it explicitly: Czelusniak, Mapelli, Guzella, Cabezas-Gómez & Wagner, "Force approach for the
pseudopotential lattice Boltzmann method", arXiv:2003.07968v1 (2020) [F1], §II A, p. 3
(checked as a page image), where it is written for D2Q9 with the [L1] velocities and weights:

* the lattice Boltzmann equation with a source, ``f_i(t+1, x+c_i) − f_i(t, x) = Ω_i + S_i`` (eq. 1);
* ``S_i = C_ij w_j [c_jα F_α / c_s² + (c_jα c_jβ − c_s² δ_αβ) F_α u_β / c_s⁴]`` (eq. 5);
* ``C_ij = (1 − 1/(2τ)) δ_ij`` for BGK (eq. 6a) and ``C = M⁻¹ (I − Λ/2) M`` for MRT (eq. 6b),
  Λ being the diagonal relaxation matrix;
* ``ρ = Σ f_i`` (7a) and ``ρu = Σ f_i c_i + F/2`` (7b): the velocity in the equilibrium, in
  the force term and in the output is the shifted one.

**Regularized collision.** F1 gives no form for [L3]'s regularized collision. Adding F1's BGK
term after the regularized step is wrong: the projection drops the first moment ``−F/2`` of
``f − f^eq``, and the body-force Poiseuille test then misses by 12.5 % at every grid (measured,
VERIFICATION.md "M2"). Instead we follow Bello et al., "Accurate wetting dynamics via a
conservative Allen–Cahn based lattice Boltzmann approach for multiphase flows",
arXiv:2607.25444v1 (2026) [F2], §II A, p. 7 (checked as a page image): a regularized
(projected non-equilibrium) collision with the Guo term ``S_i = w_i [(c_i − u)/c_s² +
(c_i·u) c_i/c_s⁴]·F`` (eq. 17, algebraically F1's bracket), "implemented consistently with
trapezoidal time integration by shifting the equilibrium populations, equivalently using
``f^eq ← f^eq − ½S_i`` in the collision step". F2 regularizes recursively to third order on
D3Q27; here the same shift is applied to [L3]'s second-order projection: ``f_out = (f^eq − S/2)
+ (1 − ω) P[f − f^eq + S/2] + S``. Its first and second moments equal BGK + Guo (derived).

**Boussinesq force.** [T1 eq. (1)] with ρ = 1: ``(1 − β(T − T₀)) g``; the constant part ``g`` is
absorbed into the pressure (derived, PLAN.md §4), leaving ``F = −β (T − T₀) g``. With
``θ = (T − T_c)/ΔT`` this is ``F = −gβΔT (θ − θ₀) ĝ``, ĝ the unit vector of gravity.
"""

from __future__ import annotations

import numpy as np

from .collision import MRT, Collision, Regularized
from .lattice import CS2, EX, EY, M_INV, Array, M, Q, W, transform


def guo_shape(ux: Array, uy: Array, fx: Array, fy: Array) -> Array:
    """``S⁰_i = w_i [c_iα F_α / c_s² + (c_iα c_iβ − c_s² δ_αβ) F_α u_β / c_s⁴]`` [F1 eq. (5)] without C."""
    out: Array = np.empty((Q, *ux.shape))
    inv2, inv4 = 1.0 / CS2, 1.0 / (CS2 * CS2)
    for i in range(Q):
        cx, cy = EX[i], EY[i]
        lin = cx * fx + cy * fy
        # (c_α c_β − c_s² δ_αβ) F_α u_β, written out
        quad = (cx * cx - CS2) * fx * ux + cx * cy * (fx * uy + fy * ux) + (cy * cy - CS2) * fy * uy
        out[i] = W[i] * (inv2 * lin + inv4 * quad)
    return out


def shifted_velocity(rho: Array, jx: Array, jy: Array, fx: Array, fy: Array) -> tuple[Array, Array]:
    """``u = (Σ f_i c_i + F/2) / ρ`` [F1 eq. (7b)]."""
    return (jx + 0.5 * fx) / rho, (jy + 0.5 * fy) / rho


def collide_forced(collision: Collision, f: Array, rho: Array, ux: Array, uy: Array, fx: Array, fy: Array) -> Array:
    """Collision plus the Guo source; ``ux``, ``uy`` must already be the shifted velocity."""
    s0 = guo_shape(ux, uy, fx, fy)
    if isinstance(collision, MRT):
        post = collision.collide(f, rho, ux, uy, momentum=(rho * ux, rho * uy))
        lam = collision.rates()
        ms = transform(M, s0)
        ms = ms - 0.5 * lam[:, None, None, None] * ms  # (I − Λ/2) M S⁰ [F1 eq. (6b)]
        out: Array = post + transform(M_INV, ms)
        return out
    if isinstance(collision, Regularized):
        # [F2 §II A, below eq. (17)]: f^eq ← f^eq − S/2 in the collision step, S of eq. (17) = S⁰ here;
        # the projected non-equilibrium part is then taken about the shifted equilibrium [L3 eqs. (10)–(12)].
        out = collision.collide(f, rho, ux, uy, shift=0.5 * s0) + s0
        return out
    if getattr(collision, "incompressible", False):
        raise ValueError("a body force is not available with the incompressible d2q9i equilibrium")
    post = collision.collide(f, rho, ux, uy)
    out = post + (1.0 - 0.5 / collision.tau) * s0  # [F1 eqs. (5), (6a)]
    return out


def boussinesq_force(theta: Array, gbeta_dt: float, theta0: float, gravity: tuple[float, float]) -> tuple[Array, Array]:
    """``F = −gβΔT (θ − θ₀) ĝ`` in lattice units [T1 eq. (1)], ``gravity`` the unit vector ĝ."""
    b = -gbeta_dt * (theta - theta0)
    return b * gravity[0], b * gravity[1]
