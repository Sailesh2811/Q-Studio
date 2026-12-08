"""D2Q9 lattice and collision operators (Phase 2.0 M1): transcriptions checked against their sources' own identities."""

from __future__ import annotations

import numpy as np
import pytest
from qstudio_physics.collision import BGK, MRT, Regularized, make_collision
from qstudio_physics.lattice import CS2, EX, EY, M_INV, OPP, M, W, equilibrium, equilibrium_incompressible, moments, tau_from_viscosity, viscosity_from_tau


def _random_f(seed: int = 0, shape: tuple[int, int, int] = (1, 5, 7)) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return W[:, None, None, None] * (1.0 + 0.2 * rng.standard_normal((9, *shape)))


def test_weights_and_velocities() -> None:
    assert W.sum() == pytest.approx(1.0, abs=1e-15)
    # Isotropy up to second order with c_s² = 1/3 [L1 eq. (3), §2]
    assert (W * EX).sum() == pytest.approx(0) and (W * EY).sum() == pytest.approx(0)
    assert (W * EX * EX).sum() == pytest.approx(CS2) and (W * EY * EY).sum() == pytest.approx(CS2)
    assert (W * EX * EY).sum() == pytest.approx(0)
    for i in range(9):
        assert EX[OPP[i]] == -EX[i] and EY[OPP[i]] == -EY[i]


def test_viscosity_relation() -> None:
    # ν = (2τ − 1)/6 [L1] = c_s² (1/ω − 1/2) [L3 eq. (9)]
    for tau in (0.51, 0.8, 1.7):
        assert viscosity_from_tau(tau) == pytest.approx(CS2 * (tau - 0.5))
        assert tau_from_viscosity(viscosity_from_tau(tau)) == pytest.approx(tau)


def test_equilibrium_moments() -> None:
    rng = np.random.default_rng(1)
    rho = 1.0 + 0.1 * rng.standard_normal((1, 4, 6))
    ux, uy = 0.05 * rng.standard_normal((2, 1, 4, 6))
    feq = equilibrium(rho, ux, uy)
    r, jx, jy = moments(feq)
    np.testing.assert_allclose(r, rho, rtol=1e-14)
    np.testing.assert_allclose(jx, rho * ux, atol=1e-15)
    np.testing.assert_allclose(jy, rho * uy, atol=1e-15)
    # Π^eq = ρ c_s² δ + ρ u u [L3 eq. (4)]
    pxx = np.tensordot(EX * EX, feq, axes=1)
    pxy = np.tensordot(EX * EY, feq, axes=1)
    np.testing.assert_allclose(pxx, rho * CS2 + rho * ux * ux, rtol=1e-13)
    np.testing.assert_allclose(pxy, rho * ux * uy, atol=1e-15)
    # d2q9i: Σ f^eq = ρ and Σ f^eq e = v [L1 eq. (11)]
    fi = equilibrium_incompressible(rho, ux, uy)
    r, vx, vy = moments(fi)
    np.testing.assert_allclose(r, rho, rtol=1e-14)
    np.testing.assert_allclose(vx, ux, atol=1e-15)
    np.testing.assert_allclose(vy, uy, atol=1e-15)


def test_mrt_matrix() -> None:
    np.testing.assert_allclose(M @ M_INV, np.eye(9), atol=1e-15)
    # Rows ρ, j_x, j_y of eq. (3.6) are 1, e_x and e_y in our numbering [L1 = L2 numbering].
    np.testing.assert_array_equal(M[0], np.ones(9))
    np.testing.assert_array_equal(M[3], EX)
    np.testing.assert_array_equal(M[5], EY)
    # The rows are orthogonal (M M^T diagonal).
    gram = M @ M.T
    np.testing.assert_array_equal(gram, np.diag(np.diag(gram)))


@pytest.mark.parametrize("name", ["bgk", "regularized", "mrt"])
def test_every_collision_conserves_mass_and_momentum(name: str) -> None:
    f = _random_f()
    rho, jx, jy = moments(f)
    out = make_collision(name, 0.62).collide(f, rho, jx / rho, jy / rho)
    r2, jx2, jy2 = moments(out)
    np.testing.assert_allclose(r2, rho, rtol=1e-14)
    np.testing.assert_allclose(jx2, jx, atol=1e-15)
    np.testing.assert_allclose(jy2, jy, atol=1e-15)


def test_mrt_reduces_to_bgk_when_every_rate_is_one_over_tau() -> None:
    """[L2] §5.5: with s_i = 1/τ, α₃ = 4 and γ₄ = −18 the MRT model is the BGK model (its equilibrium is d2q9i's)."""
    f = _random_f(3)
    rho, jx, jy = moments(f)
    tau = 0.7
    s = 1.0 / tau
    mrt = MRT(tau, s2=s, s3=s, s5=s, s7=s).collide(f, rho, jx, jy)
    bgk = BGK(tau, incompressible=True).collide(f, rho, jx, jy)
    np.testing.assert_allclose(mrt, bgk, atol=1e-15)


def test_regularized_equals_bgk_on_a_regular_distribution() -> None:
    """[L3 eqs. (10)–(12)]: if f^neq already has the form f^(1)(Π^neq), regularizing changes nothing."""
    rng = np.random.default_rng(4)
    shape = (1, 3, 4)
    rho = 1.0 + 0.05 * rng.standard_normal(shape)
    ux, uy = 0.03 * rng.standard_normal((2, *shape))
    pxx, pyy, pxy = 1e-3 * rng.standard_normal((3, *shape))
    qpi = ((EX * EX - CS2)[:, None, None, None] * pxx + 2 * (EX * EY)[:, None, None, None] * pxy + (EY * EY - CS2)[:, None, None, None] * pyy)
    f = equilibrium(rho, ux, uy) + W[:, None, None, None] / (2 * CS2 * CS2) * qpi
    rho2, jx, jy = moments(f)
    tau = 0.9
    a = Regularized(tau).collide(f, rho2, jx / rho2, jy / rho2)
    b = BGK(tau).collide(f, rho2, jx / rho2, jy / rho2)
    np.testing.assert_allclose(a, b, atol=1e-15)


def test_bgk_with_unit_relaxation_returns_the_equilibrium() -> None:
    f = _random_f(5)
    rho, jx, jy = moments(f)
    np.testing.assert_allclose(BGK(1.0).collide(f, rho, jx / rho, jy / rho), equilibrium(rho, jx / rho, jy / rho), atol=1e-16)


def test_incompressible_equilibrium_is_bgk_only() -> None:
    with pytest.raises(ValueError, match="bgk"):
        make_collision("regularized", 0.8, incompressible=True)
    with pytest.raises(ValueError, match="unknown collision"):
        make_collision("cumulant", 0.8)
