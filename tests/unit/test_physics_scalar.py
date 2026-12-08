"""D2Q5 scalar transport, the Guo body force and the Boussinesq coupling (Phase 2.0 M2), fast suite.

Coarse grids only; the full grid studies are in ``test_physics_convergence.py`` (``-m slow``) and
their numbers in docs/multiphysics/VERIFICATION.md ("M2 thermal and species").
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from physicskit import advected_sine, body_force_poiseuille, conduction, diffusion_decay, heated_cavity, order, reaction_diffusion
from qstudio_physics.collision import make_collision
from qstudio_physics.coupling import Buoyancy, CoupledSolver
from qstudio_physics.errors import Diverged
from qstudio_physics.forcing import collide_forced, guo_shape
from qstudio_physics.lattice import E5, EX, EY, OPP5, Q5, W5, scalar_equilibrium
from qstudio_physics.scalar import ScalarEdge, ScalarSolver
from qstudio_physics.solver import FlowSolver, Grid

rng = np.random.default_rng(7)


def test_d2q5_lattice_and_equilibrium_moments() -> None:
    """[L4 §2.2, eq. (2.42)]: weights 1/3, 1/6; Σg^eq = φ and Σg^eq c = φu."""
    assert W5.sum() == pytest.approx(1.0) and W5[0] == pytest.approx(1 / 3) and W5[1] == pytest.approx(1 / 6)
    assert (E5[OPP5] == -E5).all()
    phi, ux, uy = rng.uniform(0.5, 1.5, (1, 4, 4)), rng.uniform(-0.1, 0.1, (1, 4, 4)), rng.uniform(-0.1, 0.1, (1, 4, 4))
    g = scalar_equilibrium(phi, ux, uy)
    assert np.allclose(g.sum(axis=0), phi, atol=1e-15)
    assert np.allclose((g * E5[:, 0, None, None, None]).sum(axis=0), phi * ux, atol=1e-15)
    assert np.allclose((g * E5[:, 1, None, None, None]).sum(axis=0), phi * uy, atol=1e-15)


def test_guo_source_moments() -> None:
    """[F1 eq. (5)]: ΣS⁰ = 0, ΣS⁰c = F, ΣS⁰cc = uF + Fu (moments of the bracket, derived)."""
    ux, uy, fx, fy = (rng.uniform(-0.05, 0.05, (1, 3, 3)) for _ in range(4))
    s = guo_shape(ux, uy, fx, fy)
    ex, ey = EX[:, None, None, None], EY[:, None, None, None]
    assert np.abs(s.sum(axis=0)).max() < 1e-16
    assert np.allclose((s * ex).sum(axis=0), fx, atol=1e-16) and np.allclose((s * ey).sum(axis=0), fy, atol=1e-16)
    assert np.allclose((s * ex * ex).sum(axis=0), 2 * ux * fx, atol=1e-16)
    assert np.allclose((s * ex * ey).sum(axis=0), ux * fy + uy * fx, atol=1e-16)


@pytest.mark.parametrize("collision", ["bgk", "regularized", "mrt"])
def test_a_forced_collision_adds_the_force_to_the_momentum(collision: str) -> None:
    """Post-collision momentum = Σfc + F for every collision with the Guo term [F1 eq. (7b)], mass unchanged."""
    from qstudio_physics.lattice import equilibrium, moments

    rho, ux, uy = rng.uniform(0.9, 1.1, (1, 4, 4)), rng.uniform(-0.05, 0.05, (1, 4, 4)), rng.uniform(-0.05, 0.05, (1, 4, 4))
    pops = equilibrium(rho, ux, uy) + rng.normal(0, 1e-4, (9, 1, 4, 4))
    fx, fy = rng.uniform(-1e-4, 1e-4, (1, 4, 4)), rng.uniform(-1e-4, 1e-4, (1, 4, 4))
    r, jx, jy = moments(pops)
    usx, usy = (jx + fx / 2) / r, (jy + fy / 2) / r
    post = collide_forced(make_collision(collision, 0.7), pops, r, usx, usy, fx, fy)
    r2, jx2, jy2 = moments(post)
    assert np.abs(r2 - r).max() < 1e-14
    assert np.abs(jx2 - (jx + fx)).max() < 1e-14 and np.abs(jy2 - (jy + fy)).max() < 1e-14


@pytest.mark.parametrize("collision", ["bgk", "regularized", "mrt"])
def test_body_force_poiseuille_coarse(collision: str) -> None:
    """A1 with a body force (periodic, half-way walls): order 2 between H = 8 and 16 (the full study is slow)."""
    e = [body_force_poiseuille(h, collision)[0] for h in (8, 16)]
    assert 1.9 <= order(e)[0] <= 2.1, e


def test_diffusion_decay_coarse() -> None:
    """A3: sine mode between Dirichlet walls [T3 eq. (20)], anti-bounce-back [L9]."""
    e = [diffusion_decay(n) for n in (16, 32)]
    assert 1.9 <= order(e)[0] <= 2.1, e


@pytest.mark.parametrize("diagonal", [False, True])
def test_advected_sine_coarse(diagonal: bool) -> None:
    """A4 (sine mode): advection–diffusion with a uniform velocity, periodic."""
    e = [advected_sine(n, diagonal=diagonal) for n in (16, 32)]
    assert 1.9 <= order(e)[0] <= 2.1, e


def test_conduction_profile_is_exact_and_fluxes_balance() -> None:
    """A8 in 1D: the steady linear profile between walls at 1 and 0 to round-off; the heat entering at the
    hot wall leaves at the cold one, and q = D ΔT / l (Nu = 1)."""
    err, s = conduction(16)
    assert err < 1e-12
    d = (s.tau - 0.5) / 3.0
    q_in, q_out = s.last_block_inflow[0], -s.last_block_inflow[1]
    assert q_in == pytest.approx(q_out, rel=1e-10)
    assert q_in / 3 == pytest.approx(d * 1.0 / 16, rel=1e-10)  # 3 rows, ΔT = 1, l = 16


def test_reaction_diffusion_coarse() -> None:
    """Steady Dφ'' = kφ with the [S1] source treatment: order 2 between n = 16 and 32."""
    e = [reaction_diffusion(n) for n in (16, 32)]
    assert 1.9 <= order(e)[0] <= 2.1, e


def test_closed_adiabatic_box_conserves_the_scalar() -> None:
    """A7: bounce-back walls, a swirling prescribed velocity, random initial field: Σφ constant to round-off."""
    n = 12
    solid = np.zeros((1, n, n), dtype=bool)
    solid[0, 0, :] = solid[0, -1, :] = solid[0, :, 0] = solid[0, :, -1] = True
    x = np.arange(n, dtype=np.float64)
    xx, yy = np.meshgrid(x, x)
    ux = (0.05 * np.sin(math.pi * yy / n))[None] * ~solid
    uy = (-0.05 * np.sin(math.pi * xx / n))[None] * ~solid
    s = ScalarSolver(Grid(n, n), 0.6, solid=solid, periodic=(False, False), phi0=rng.uniform(0, 1, (1, n, n)))
    before = s.total()
    s.step(ux, uy, 500)
    assert abs(s.total() - before) / before < 1e-13
    assert s.inflow_total == 0.0


def test_inlet_outflow_and_reaction_balance_exactly() -> None:
    """Dirichlet inlet (ABB, u_w = 0), zero-gradient outflow, first-order sink: Σφ̃ changes by exactly the
    boundary inflow plus the source; with k = 0 and uniform flow the steady field equals the inlet value."""
    nx, ny = 24, 4
    left = (np.zeros(ny, dtype=np.intp), np.arange(ny), np.zeros(ny, dtype=np.intp))
    right = (np.zeros(ny, dtype=np.intp), np.arange(ny), np.full(ny, nx - 1))
    u = np.full((1, ny, nx), 0.05)
    v = np.zeros((1, ny, nx))
    for k in (0.0, 0.002):
        s = ScalarSolver(Grid(nx, ny), 0.6, edges=[ScalarEdge(left, "dirichlet", 1.0, block=0), ScalarEdge(right, "outflow", block=1)], periodic=(False, True), decay=k)
        t0 = s.total()
        s.step(u, v, 4000)
        assert abs(s.total() - t0 - s.inflow_total - s.source_total) < 1e-12 * s.inflow_total  # round-off relative to the inflow
        if k == 0.0:
            assert np.abs(s.phi()[0] - 1.0).max() < 1e-6
        else:
            assert s.source_total < 0 and 0 < s.phi()[0, 0, -1] < s.phi()[0, 0, 0]


def test_a_fluid_without_gravity_stays_at_rest() -> None:
    """Boussinesq sanity: with gβΔT = 0 the heated cavity is pure conduction; u stays exactly 0 and Nu → 1."""
    cs, kappa = heated_cavity(12, 1e3, gbeta=0.0)
    d = cs.run(20000, steady_tolerance=1e-10)
    assert d.max_speed == 0.0 and d.converged
    assert d.scalar is not None
    nu_hot = d.scalar.block_inflow[0] / kappa  # Nu = flux / (κ ΔT) × L / faces, with L = faces = 12 and ΔT = 1
    assert nu_hot == pytest.approx(1.0, rel=1e-6)
    assert d.scalar.balance_residual < 1e-12


def test_a_stably_stratified_fluid_stays_at_rest() -> None:
    """Heated from above (the conduction state is stable): no circulation develops. What remains is a
    stationary checkerboard in u_y of 5.9e-6 U_b at n = 12, the same for BGK, regularized and MRT, halving
    with each doubling of n (2.9e-6 at 24, 1.5e-6 at 48): a first-order wall artefact of the forced
    hydrostatic state, recorded in VERIFICATION.md (M2), not motion."""
    cs, _ = heated_cavity(12, 1e3, hot="bottom", gravity=(0.0, 1.0))  # hot at y = 0 with gravity +y ≡ heated from above
    cs.run(20000, stop_when_converged=False)  # ≈ 3 diffusion times l²/κ
    _, ux, uy = cs.flow.macroscopic()
    fluid = cs.flow.fluid
    assert float(np.abs(ux[fluid]).max()) < 1e-9
    assert float(np.abs(uy[fluid]).max()) < 1e-5 * 0.05


def test_the_heated_cavity_circulates_and_balances_heat() -> None:
    """Ra = 1e3 on 16²: Nu at the hot and cold walls agree at steady state, exceed 1, energy balance to round-off."""
    cs, kappa = heated_cavity(16, 1e3)
    d = cs.run(60000, steady_tolerance=1e-7)
    assert d.converged and d.scalar is not None
    nu_hot, nu_cold = d.scalar.block_inflow[0] / kappa, -d.scalar.block_inflow[1] / kappa
    assert nu_hot == pytest.approx(nu_cold, rel=1e-4)
    assert 1.05 < nu_hot < 1.2  # de Vahl Davis Nu = 1.118 at Ra = 1e3 is checked in M3 (P2), not here
    assert d.scalar.balance_residual < 1e-12 and d.mass_residual < 1e-12


def test_a_nan_in_the_scalar_stops_the_run() -> None:
    cs, _ = heated_cavity(8, 1e3)
    cs.scalar.g[0, 0, 4, 4] = np.nan
    with pytest.raises(Diverged) as info:
        cs.run(200, check_every=10)
    assert info.value.field in {"T", "rho", "ux", "uy"}


def test_coupled_solvers_must_share_grid_and_walls() -> None:
    flow = FlowSolver(Grid(8, 8), make_collision("bgk", 0.8))
    with pytest.raises(ValueError, match="share one grid"):
        CoupledSolver(flow, ScalarSolver(Grid(9, 8), 0.8), buoyancy=None, scalar_name="c")
    solid = np.zeros((1, 8, 8), dtype=bool)
    solid[0, 0] = True
    with pytest.raises(ValueError, match="solid mask"):
        CoupledSolver(flow, ScalarSolver(Grid(8, 8), 0.8, solid=solid), buoyancy=Buoyancy(0.0, 0.5), scalar_name="T")
    assert Q5 == 5
