"""Collision operators behind one interface: BGK, regularized (the default) and MRT.

Sources (docs/multiphysics/SOURCES.md):

* BGK, [L1 eq. (1)] / [L3 eq. (3)]: ``f_i ← f_i − ω (f_i − f_i^eq)`` with ``ω = 1/τ``.
* Regularized, [L3 eqs. (6), (10)–(12)]: ``Π^neq = Σ_i (f_i − f_i^eq) v_i v_i``;
  ``f_i^(1) = t_i/(2 c_s⁴) Q_iαβ Π^neq_αβ`` with ``Q_iαβ = v_iα v_iβ − c_s² δ_αβ``;
  ``f_i ← f_i^eq + (1 − ω) f_i^(1)``.
* MRT, [L2]: moments ``m = M f`` (eq. 3.6); the non-conserved moments relax as in
  eq. (3.7) towards the equilibria of eq. (3.8); ``f = M⁻¹ m*`` (eq. 7.1).
  Eq. (3.8) is used in its first, inner-product form, e.g.
  ``p_xx^(eq) = γ₁ (⟨j_x|j_x⟩ j_x² − ⟨j_y|j_y⟩ j_y²)/⟨p_xx|p_xx⟩``. For (3.8a)–(3.8d) the
  report's simplified right-hand sides agree with it; for (3.8e)–(3.8f) they read
  ``½γ₁(j_x² − j_y²)`` and ``½γ₃ j_x j_y``, which disagree with the inner products
  (6/4 = 3/2, not 1/2). The inner-product form is the one consistent with the report's
  own §5.5 statement that the model reduces to BGK when every ``s_i = 1/τ`` with
  ``α₃ = 4``, ``γ₄ = −18``; a unit test checks that reduction to round-off
  (SOURCES.md L2 records the discrepancy). The
  equilibrium coefficients are those of §5.5 (``c₁ = −2``, ``α₂ = −8``,
  ``γ₁ = γ₃ = 2/3``, ``γ₂ = 18``) and eq. (5.25) (``α₃ = 4``, ``γ₄ = −18``), and
  ``s₉ = s₈`` by eq. (5.12) with ``c₁ = −2``. The shear viscosity is then
  ``ν = (2 − c₁)/12 · (1/s₈ − 1/2) = (1/3)(1/s₈ − 1/2)`` (eq. 5.13). The default
  ``s₃ = 1.14``, ``s₅ = s₇ = 1.92`` are the values [L2] uses in §6 (p. 17) for its stability
  comparison with BGK. **Deviation (user decision, Phase 2.0 M3):** the default energy rate is
  ``s₂ = 1/τ``, not [L2]'s 1.63: with 1.63 the pressure-driven Poiseuille case loses order 2
  (VERIFICATION.md, "MRT and A1"); [L2 eq. (5.16)] allows any ``0 < s₂ < 2``.
  **Thermal flow (M4):** natural convection uses [L2] §6's ``s₂ = 1.63`` (``S2_THERMAL``), because with
  ``s₂ = 1/τ`` the heated-cavity stability limit fell from ≥ 3.16e7 to 1e3–1.5e4 (VERIFICATION.md, "MRT
  for thermal flow"): near τ = ½ the energy rate tends to 2 and the bulk viscosity vanishes. Isothermal
  flows keep ``s₂ = 1/τ``. ``make_collision(..., thermal=True)`` selects it.

Each operator conserves ρ and ρu to round-off (unit-tested). None of them uses
randomness, and each evaluates its terms in one fixed order.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol

import numpy as np

from .lattice import CS2, EX, EY, M_INV, Array, M, Q, W, equilibrium, equilibrium_incompressible, transform

#: The collision models a scenario may name; ``regularized`` is the default (PLAN.md §3).
COLLISIONS: Final = ("regularized", "bgk", "mrt")


class Collision(Protocol):
    """One collision step: post-collision populations from the pre-collision ones."""

    @property
    def name(self) -> str:
        """``"bgk"``, ``"regularized"`` or ``"mrt"``."""
        ...

    @property
    def tau(self) -> float:
        """Relaxation time of the shear mode (``ν = (2τ − 1)/6`` for all three models)."""
        ...

    def collide(self, f: Array, rho: Array, ux: Array, uy: Array) -> Array:
        """``f`` has shape (9, nz, ny, nx); ``rho``, ``ux``, ``uy`` are its moments."""
        ...


@dataclass(frozen=True)
class BGK:
    """Single-relaxation-time collision [L1 eq. (1)]; ``incompressible`` selects the d2q9i equilibrium [L1 eq. (10)]."""

    tau: float
    incompressible: bool = False
    name: str = "bgk"

    def collide(self, f: Array, rho: Array, ux: Array, uy: Array) -> Array:
        # With the d2q9i model the solver passes the momentum v = Σ f e as (ux, uy) [L1 eq. (11)].
        feq = equilibrium_incompressible(rho, ux, uy) if self.incompressible else equilibrium(rho, ux, uy)
        omega = 1.0 / self.tau
        out: Array = f - omega * (f - feq)
        return out


@dataclass(frozen=True)
class Regularized:
    """Regularized BGK [L3 eqs. (10)–(12)], the default collision (PLAN.md §3)."""

    tau: float
    name: str = "regularized"

    def collide(self, f: Array, rho: Array, ux: Array, uy: Array, *, shift: Array | None = None) -> Array:
        """``shift`` (``S_i/2`` with a body force, ``forcing.py``) is subtracted from ``f^eq`` before
        the non-equilibrium part is projected, as [F2 §II A] prescribes for the Guo source."""
        feq = equilibrium(rho, ux, uy)
        if shift is not None:
            feq = feq - shift
        fneq = f - feq  # [L3 eq. (6)]
        # Π^neq_αβ = Σ_i f_i^neq v_iα v_iβ [L3 eqs. (2), (6)], written out with the velocities of E
        pxx = fneq[1] + fneq[3] + fneq[5] + fneq[6] + fneq[7] + fneq[8]
        pyy = fneq[2] + fneq[4] + fneq[5] + fneq[6] + fneq[7] + fneq[8]
        pxy = fneq[5] - fneq[6] + fneq[7] - fneq[8]
        f1 = np.empty_like(f)
        for i in range(Q):
            # Q_iαβ Π^neq_αβ with Q_iαβ = v_iα v_iβ − c_s² δ_αβ [L3 eq. (5)]
            qpi = (EX[i] * EX[i] - CS2) * pxx + 2.0 * EX[i] * EY[i] * pxy + (EY[i] * EY[i] - CS2) * pyy
            f1[i] = W[i] / (2.0 * CS2 * CS2) * qpi  # [L3 eq. (10)]
        omega = 1.0 / self.tau
        out: Array = feq + (1.0 - omega) * f1  # [L3 eq. (12)]
        return out


# [L2] §5.5 and eq. (5.25): the equilibrium coefficients of eq. (3.8).
_C1: Final = -2.0
_ALPHA2: Final = -8.0
_ALPHA3: Final = 4.0
_GAMMA1: Final = 2.0 / 3.0
_GAMMA2: Final = 18.0
_GAMMA3: Final = 2.0 / 3.0
_GAMMA4: Final = -18.0
#: The energy rate for thermal (Boussinesq) runs: [L2] §6 (p. 17), s₂ = 1.63 (M4; VERIFICATION.md).
S2_THERMAL: Final = 1.63
#: ⟨a|a⟩ for each row a of M (36 for e, 4 for p_xx and p_xy, 6 for j_x, ...).
_N: Final = (M * M).sum(axis=1)


@dataclass(frozen=True)
class MRT:
    """Multiple-relaxation-time collision of [L2]: ``s₈ = s₉ = 1/τ`` set the shear viscosity."""

    tau: float
    #: The energy rate, which sets the bulk viscosity [L2 eq. (5.14)]. Default None = ``1/τ`` (the user's M3
    #: decision, from the measured A1 study; [L2] §6 used 1.63). Any 0 < s₂ < 2 is allowed [L2 eq. (5.16)].
    s2: float | None = None
    s3: float = 1.14
    s5: float = 1.92
    s7: float = 1.92
    name: str = "mrt"

    def rates(self) -> Array:
        """The diagonal of S in eq. (7.2), ordered as the rows of M: zero for ρ, j_x, j_y."""
        s8 = 1.0 / self.tau
        s2 = s8 if self.s2 is None else self.s2
        return np.array([0.0, s2, self.s3, 0.0, self.s5, 0.0, self.s7, s8, s8])

    def collide(self, f: Array, rho: Array, ux: Array, uy: Array, *, momentum: tuple[Array, Array] | None = None) -> Array:
        """``momentum`` replaces ``(j_x, j_y)`` in the equilibrium moments: with a body force it is the
        shifted ``ρu = Σ f e + F/2`` of [F1 eq. (7b)] (``forcing.py``); otherwise the moments of ``f``."""
        m = transform(M, f)
        r, jx, jy = m[0], m[3], m[5]
        if momentum is not None:
            jx, jy = momentum
        jx2, jy2 = jx * jx, jy * jy
        meq = np.empty_like(m)
        # Eq. (3.8) in its first (inner-product) form, ⟨a|a⟩ being the squared norm of row a of M.
        meq[0] = r
        meq[1] = (_ALPHA2 * _N[0] * r + _GAMMA2 * (_N[3] * jx2 + _N[5] * jy2)) / _N[1]  # e^(eq), (3.8a)
        meq[2] = (_ALPHA3 * _N[0] * r + _GAMMA4 * (_N[3] * jx2 + _N[5] * jy2)) / _N[2]  # ε^(eq), (3.8b)
        meq[3] = jx
        meq[4] = _N[3] / _N[4] * _C1 * jx  # q_x^(eq), (3.8c)
        meq[5] = jy
        meq[6] = _N[5] / _N[6] * _C1 * jy  # q_y^(eq), (3.8d)
        meq[7] = _GAMMA1 / _N[7] * (_N[3] * jx2 - _N[5] * jy2)  # p_xx^(eq), (3.8e)
        meq[8] = _GAMMA3 * np.sqrt(_N[3] * _N[5]) / _N[7] * jx * jy  # p_xy^(eq), (3.8f)
        mstar = m - self.rates()[:, None, None, None] * (m - meq)  # eq. (3.7)
        out: Array = transform(M_INV, mstar)
        return out


def make_collision(name: str, tau: float, *, incompressible: bool = False, thermal: bool = False) -> Collision:
    """The collision model ``name`` at relaxation time ``tau``.

    ``thermal`` (natural convection): MRT relaxes its energy moment at [L2] §6's ``s₂ = 1.63``
    (``S2_THERMAL``) instead of the isothermal default ``1/τ``; BGK and regularized are unchanged.

    The incompressible d2q9i equilibrium [L1 eq. (10)] is offered with BGK only:
    [L3]'s regularization is written for the eq. (5) equilibrium, and [L2]'s MRT
    has its own equilibrium moments.
    """
    if name == "bgk":
        return BGK(tau, incompressible=incompressible)
    if incompressible:
        raise ValueError(f"the incompressible (d2q9i) equilibrium is available with collision 'bgk' only, not {name!r}")
    if name == "regularized":
        return Regularized(tau)
    if name == "mrt":
        return MRT(tau, s2=S2_THERMAL) if thermal else MRT(tau)
    raise ValueError(f"unknown collision {name!r}; use one of {', '.join(COLLISIONS)}")
