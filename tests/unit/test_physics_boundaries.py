"""Flow boundary conditions (Phase 2.0 M1): Zou–He against its source's equations, bounce-back, moving wall, periodic."""

from __future__ import annotations

import numpy as np
import pytest
from physicskit import couette, poiseuille
from qstudio_physics.boundary import HalfwayBounceBack, ZouHe, stream
from qstudio_physics.collision import make_collision
from qstudio_physics.lattice import W, moments
from qstudio_physics.solver import FlowSolver, Grid

ONE = (np.array([0]), np.array([0]), np.array([0]))


def _f(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return W[:, None, None, None] * (1.0 + 0.3 * rng.random((9, 1, 1, 1)))


def test_velocity_condition_is_zou_he_eq_17_18_on_a_bottom_node() -> None:
    f = _f(0)
    ux, uy = 0.03, 0.01
    g = f.copy()
    ZouHe("bottom", ONE, "velocity", ux=ux, uy=uy).apply(g)
    f0, f1, f3, f4, f7, f8 = (f[i, 0, 0, 0] for i in (0, 1, 3, 4, 7, 8))
    rho = (f0 + f1 + f3 + 2 * (f4 + f7 + f8)) / (1 - uy)  # [L1 eq. (17)]
    assert g[2, 0, 0, 0] == pytest.approx(f4 + 2 / 3 * rho * uy, abs=1e-15)  # [L1 eq. (18)]
    assert g[5, 0, 0, 0] == pytest.approx(f7 - 0.5 * (f1 - f3) + 0.5 * rho * ux + rho * uy / 6, abs=1e-15)
    assert g[6, 0, 0, 0] == pytest.approx(f8 + 0.5 * (f1 - f3) - 0.5 * rho * ux + rho * uy / 6, abs=1e-15)


def test_pressure_condition_is_zou_he_eq_22_23_on_a_left_node() -> None:
    f = _f(1)
    rho_in = 1.02
    g = f.copy()
    ZouHe("left", ONE, "pressure", rho=np.array([rho_in])).apply(g)
    f0, f2, f3, f4, f6, f7 = (f[i, 0, 0, 0] for i in (0, 2, 3, 4, 6, 7))
    ux = 1 - (f0 + f2 + f4 + 2 * (f3 + f6 + f7)) / rho_in  # [L1 eq. (22)]
    assert g[1, 0, 0, 0] == pytest.approx(f3 + 2 / 3 * rho_in * ux, abs=1e-15)  # [L1 eq. (23)]
    assert g[5, 0, 0, 0] == pytest.approx(f7 - 0.5 * (f2 - f4) + rho_in * ux / 6, abs=1e-15)
    assert g[8, 0, 0, 0] == pytest.approx(f6 + 0.5 * (f2 - f4) + rho_in * ux / 6, abs=1e-15)


@pytest.mark.parametrize("side", ["left", "right", "bottom", "top"])
@pytest.mark.parametrize("incompressible", [False, True])
def test_zou_he_reproduces_the_imposed_values_on_every_side(side: str, incompressible: bool) -> None:
    f = _f(2)
    g = f.copy()
    ZouHe(side, ONE, "velocity", ux=0.02, uy=-0.015, incompressible=incompressible).apply(g)
    rho, jx, jy = moments(g)
    u = (jx, jy) if incompressible else (jx / rho, jy / rho)
    assert u[0].item() == pytest.approx(0.02, abs=1e-15) and u[1].item() == pytest.approx(-0.015, abs=1e-15)
    g = f.copy()
    ZouHe(side, ONE, "pressure", rho=np.array([0.97]), incompressible=incompressible).apply(g)
    rho, jx, jy = moments(g)
    assert rho.item() == pytest.approx(0.97, abs=1e-15)
    tangential = jy if side in ("left", "right") else jx
    assert tangential.item() == pytest.approx(0.0, abs=1e-15)


def test_halfway_bounce_back_reverses_populations_into_walls() -> None:
    solid = np.zeros((1, 3, 3), dtype=bool)
    solid[0, 0, :] = True
    bb = HalfwayBounceBack(solid)
    rng = np.random.default_rng(3)
    post = rng.random((9, 1, 3, 3))
    f = stream(post)
    bb.apply(f, post)
    # Fluid node (1, 1): populations 4, 7, 8 leave into the wall row and return as 2, 5, 6.
    for out, back in ((4, 2), (7, 5), (8, 6)):
        assert f[back, 0, 1, 1] == post[out, 0, 1, 1]


def test_a_fluid_at_rest_in_a_closed_box_stays_at_rest() -> None:
    solid = np.zeros((1, 6, 6), dtype=bool)
    solid[0, 0, :] = solid[0, -1, :] = solid[0, :, 0] = solid[0, :, -1] = True
    s = FlowSolver(Grid(6, 6), make_collision("regularized", 0.8), solid=solid)
    s.step(50)
    f = s.fields()
    assert np.abs(f["ux"]).max() < 1e-16 and np.abs(f["uy"]).max() < 1e-16
    np.testing.assert_allclose(f["rho"], 1.0, atol=1e-15)


@pytest.mark.parametrize(("collision", "tol"), [("bgk", 1e-12), ("regularized", 1e-12), ("mrt", 1e-5)])
def test_moving_wall_over_a_bounce_back_wall_gives_couette_flow(collision: str, tol: float) -> None:
    """Linear profile; half-way bounce-back puts the wall exactly half a cell out (L1 §1). Measured: 6e-16 (BGK),
    4e-16 (regularized), 1.2e-6 (MRT, whose wall position depends on its free rates)."""
    err, _ = couette(10, collision, steps=8000)
    assert err < tol


def test_periodic_axes_carry_a_uniform_flow_unchanged() -> None:
    s = FlowSolver(Grid(8, 6), make_collision("regularized", 0.7), u0=(np.full((1, 6, 8), 0.03), np.full((1, 6, 8), -0.01)))
    s.step(37)
    f = s.fields()
    np.testing.assert_allclose(f["ux"], 0.03, atol=1e-15)
    np.testing.assert_allclose(f["uy"], -0.01, atol=1e-15)


def test_pressure_driven_poiseuille_is_second_order_with_d2q9i() -> None:
    """A1 (fast part): pressure inlet and outlet [L1 eqs. (22)–(23)], half-way bounce-back; full study in the slow suite."""
    e8, _, c8 = poiseuille(8, "bgk", incompressible=True)
    e16, _, c16 = poiseuille(16, "bgk", incompressible=True)
    assert c8 and c16
    assert e16 < 0.01
    assert 1.9 < np.log2(e8 / e16) < 2.1
