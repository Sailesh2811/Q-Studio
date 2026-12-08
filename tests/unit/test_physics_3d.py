"""3D solvers (Phase 2.1): D3Q19 and D3Q7 lattice properties, collisions, boundaries, analytic orders, and the
promise that 2D runs are unchanged. VERIFICATION.md, "3D: solver and analytic tests"."""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from qstudio_physics.lattice3d import CS2, CS2_D3Q7, E7, E19, E19F, H19, OPP7, OPP19, W7, W19, equilibrium, moments, scalar_equilibrium, second_moments
from qstudio_physics.solver import Grid
from qstudio_physics.solver3d import Collision3D, FlowSolver3D, ScalarSolver3D, collide

sys.path.insert(0, str(Path(__file__).parent))
from physicskit3d import advected_sine_3d, couette_3d, diffusion_3d, duct_exact, duct_poiseuille, order, taylor_green_3d  # noqa: E402

#: Order band for the analytic cases, frozen in M1 (VERIFICATION.md, M1) and reused unchanged for 3D.
BAND = (1.9, 2.1)


# -- lattices ------------------------------------------------------------------------------------


def test_d3q19_velocities_weights_and_isotropy() -> None:
    assert len(E19) == 19 and len({tuple(c) for c in E19}) == 19
    assert np.isclose(W19.sum(), 1.0, atol=1e-15)
    assert (E19[OPP19] == -E19).all()
    # Σ t c = 0; Σ t c_a c_b = c_s² δ; Σ t c_a c_b c_c c_d = c_s⁴ (δδ + δδ + δδ) (second- and fourth-order isotropy)
    assert np.allclose(np.einsum("q,qa->a", W19, E19F), 0.0)
    assert np.allclose(np.einsum("q,qa,qb->ab", W19, E19F, E19F), CS2 * np.eye(3))
    d = np.eye(3)
    iso4 = CS2 * CS2 * (np.einsum("ab,cd->abcd", d, d) + np.einsum("ac,bd->abcd", d, d) + np.einsum("ad,bc->abcd", d, d))
    assert np.allclose(np.einsum("q,qa,qb,qc,qd->abcd", W19, E19F, E19F, E19F, E19F), iso4)
    # weights by speed class, as [L11 eq. (7)] and [L4 §1.3.2]
    sq = (E19 * E19).sum(axis=1)
    assert np.allclose(W19[sq == 0], 1 / 3) and np.allclose(W19[sq == 1], 1 / 18) and np.allclose(W19[sq == 2], 1 / 36)


def test_d3q7_weights() -> None:
    assert np.isclose(W7.sum(), 1.0) and np.isclose(W7[0], 1 - 3 * CS2_D3Q7) and np.allclose(W7[1:], CS2_D3Q7 / 2)
    e = E7.astype(float)
    assert np.allclose(np.einsum("q,qa,qb->ab", W7, e, e), CS2_D3Q7 * np.eye(3))
    assert (E7[OPP7] == -E7).all()


def _random_state(seed: int = 1, shape: tuple[int, ...] = (3, 4, 5)) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    rho = 1.0 + 0.05 * rng.standard_normal(shape)
    u = 0.05 * rng.standard_normal((3, *shape))
    f = equilibrium(rho, u) * (1.0 + 0.01 * rng.standard_normal((19, *shape)))
    return f, rho, u


def test_equilibrium_moments() -> None:
    _, rho, u = _random_state()
    feq = equilibrium(rho, u)
    r, j = moments(feq)
    assert np.allclose(r, rho, rtol=1e-14) and np.allclose(j, rho * u, rtol=1e-12, atol=1e-15)
    pi = second_moments(feq)
    for k, (a, b) in enumerate(((0, 0), (1, 1), (2, 2), (0, 1), (0, 2), (1, 2))):
        assert np.allclose(pi[k], rho * (CS2 * (a == b) + u[a] * u[b]), atol=1e-14)
    g = scalar_equilibrium(rho, u)
    assert np.allclose(g.sum(axis=0), rho) and np.allclose(np.einsum("qd,q...->d...", E7.astype(float), g), rho * u)


@pytest.mark.parametrize("name", ["bgk", "regularized"])
def test_collision_conserves_mass_and_momentum(name: str) -> None:
    f, _, _ = _random_state(2)
    rho, j = moments(f)
    post = collide(Collision3D(name, 0.7), f, rho, j / rho)
    r2, j2 = moments(post)
    assert np.allclose(r2, rho, rtol=1e-14) and np.allclose(j2, j, atol=1e-15)


def test_regularized_matches_the_tensor_form() -> None:
    """The written-out projection equals [L3 eq. (10)] evaluated with the full tensor ``H19``."""
    f, _, _ = _random_state(3)
    rho, j = moments(f)
    u = j / rho
    tau = 0.65
    feq = equilibrium(rho, u)
    pi = np.stack(second_moments(f - feq))
    ref = feq + (1 - 1 / tau) * np.einsum("qk,k...->q...", H19, pi)
    assert np.allclose(collide(Collision3D("regularized", tau), f, rho, u), ref, atol=1e-15)


def test_mrt_is_refused_in_3d() -> None:
    with pytest.raises(ValueError, match="not available in 3D"):
        Collision3D("mrt", 0.8)


# -- boundaries and conservation ------------------------------------------------------------------


@pytest.mark.parametrize(("normal", "along"), [(n, a) for n, a in itertools.permutations(range(3), 2)])
def test_couette_with_a_moving_wall_is_exact(normal: int, along: int) -> None:
    """A linear Couette profile is reproduced to round-off for every wall orientation and direction ([L12] eq. (15))."""
    assert couette_3d(normal, along) < 1e-12


def _closed_box(n: int = 10, lid: float = 0.05, collision: str = "regularized") -> FlowSolver3D:
    g = Grid(n, n, n)
    solid = np.zeros(g.shape, dtype=bool)
    solid[0] = solid[-1] = True
    solid[:, 0] = solid[:, -1] = True
    solid[:, :, 0] = solid[:, :, -1] = True
    wall = np.zeros((3, *g.shape))
    # The lid spans the whole top face along its motion (x), so every fluid node's moving-wall increments cancel
    # in pairs and mass is conserved exactly ([L12] §4.1; a lid ending inside the face leaks mass at its edges).
    wall[0][1:-1, -1, :] = lid
    return FlowSolver3D(g, Collision3D(collision, 0.6), solid=solid, wall_velocity=wall)


def test_closed_lid_driven_box_conserves_mass_and_is_deterministic() -> None:
    a, b = _closed_box(), _closed_box()
    diag = a.run(300)
    b.run(300)
    assert diag.mass_residual < 1e-13
    assert np.array_equal(a.f, b.f)
    assert diag.max_speed > 0.0


def test_adiabatic_box_conserves_the_scalar() -> None:
    g = Grid(8, 8, 8)
    solid = np.zeros(g.shape, dtype=bool)
    solid[0] = solid[-1] = True
    rng = np.random.default_rng(4)
    s = ScalarSolver3D(g, 0.7, solid=solid, phi0=rng.random(g.shape))
    total = s.total()
    s.step(0.02 * np.ones((3, *g.shape)) * (~solid), 200)
    assert abs(s.total() - total) / total < 1e-13


def test_duct_series_satisfies_its_equation() -> None:
    """[T6 eq. (76)] (with the exponent (n − 1)/2): zero on the walls and ν Δu = −F inside (finite differences;
    the Laplacian of the truncated series converges like 1/n, hence the many terms)."""
    side, force, nu = 1.0, 1.0, 0.1
    h = 1e-3
    y = np.linspace(-0.4, 0.4, 5)
    yy, zz = np.meshgrid(y, y)

    def u(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        return duct_exact(a, b, side, force, nu, terms=20000)

    lap = (u(yy + h, zz) + u(yy - h, zz) + u(yy, zz + h) + u(yy, zz - h) - 4 * u(yy, zz)) / h**2
    assert np.allclose(nu * lap, -force, rtol=2e-3)
    edge = np.linspace(-0.5, 0.5, 11)
    assert np.allclose(duct_exact(np.full(11, 0.5), edge, side, force, nu), 0.0, atol=1e-12)
    assert np.allclose(duct_exact(edge, np.full(11, 0.5), side, force, nu), 0.0, atol=1e-12)


@pytest.mark.parametrize("collision", ["bgk", "regularized"])
def test_planar_flow_matches_the_2d_solver(collision: str) -> None:
    """A flow uniform along one axis is the same on D3Q19 as on D2Q9 with BGK: summed over that axis the D3Q19 weights
    are the D2Q9 ones (1/3 + 2/18 = 4/9, 1/18 + 2/36 = 1/9, 1/36), so the Taylor–Green errors agree to round-off. The
    regularized collision also projects the non-equilibrium Π_zz (nonzero at O(Ma²) in a weakly compressible flow), which
    the D2Q9 projection has no component for, so it agrees to 1e-4 only (measured 1.0e-5 relative at N = 16)."""
    from physicskit import taylor_green

    rel = 1e-9 if collision == "bgk" else 1e-4
    for plane in ("xy", "yz", "zx"):
        assert taylor_green_3d(16, collision, plane=plane) == pytest.approx(taylor_green(16, collision), rel=rel)


# -- analytic orders: coarse pairs in the fast suite ----------------------------------------------


@pytest.mark.parametrize("plane", ["xy", "yz", "zx"])
def test_taylor_green_3d_order_coarse(plane: str) -> None:
    e = [taylor_green_3d(n, "regularized", plane=plane) for n in (16, 32)]
    assert 1.9 <= order(e)[0] <= 2.1


def test_duct_order_coarse() -> None:
    e = [duct_poiseuille(h, "regularized")[0] for h in (8, 16)]
    assert 1.9 <= order(e)[0] <= 2.1


def test_diffusion_3d_order_coarse() -> None:
    e = [diffusion_3d(n) for n in (16, 32)]
    assert 1.9 <= order(e)[0] <= 2.1


# -- full studies (slow) -------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.parametrize("collision", ["bgk", "regularized"])
def test_taylor_green_3d_study(collision: str) -> None:
    for plane in ("xy", "yz", "zx"):
        e = [taylor_green_3d(n, collision, plane=plane) for n in (16, 32, 64)]
        assert all(BAND[0] <= p <= BAND[1] for p in order(e)), (plane, e)


@pytest.mark.slow
@pytest.mark.parametrize("collision", ["bgk", "regularized"])
def test_duct_study(collision: str) -> None:
    e = [duct_poiseuille(h, collision)[0] for h in (8, 16, 32)]
    assert all(BAND[0] <= p <= BAND[1] for p in order(e)), e


@pytest.mark.slow
def test_scalar_3d_study() -> None:
    e = [diffusion_3d(n) for n in (16, 32, 64)]
    assert all(BAND[0] <= p <= BAND[1] for p in order(e)), e
    a = [advected_sine_3d(n) for n in (16, 32, 64)]
    assert BAND[0] <= order(a)[-1] <= BAND[1], a


# -- 2D unchanged ---------------------------------------------------------------------------------

GOLDEN_2D = json.loads((Path(__file__).parent / "data" / "golden_2d_hashes.json").read_text())


@pytest.mark.parametrize("name", sorted(GOLDEN_2D))
def test_2d_runs_are_bit_identical_to_before_3d(name: str) -> None:
    """Field, scenario and frames-manifest SHA-256 of six small 2D runs, recorded at 34d84ca before any 3D code."""
    from physicskit import cavity_scenario, channel_scenario, species_channel_scenario, thermal_cavity_scenario

    from qstudio_physics.frames import MemoryFieldStore
    from qstudio_physics.limits import load_limits
    from qstudio_physics.run import run_flow, run_species, run_thermal_flow

    cases = {
        "channel": (run_flow, channel_scenario()),
        "cavity": (run_flow, cavity_scenario()),
        "cavity_mrt": (run_flow, cavity_scenario(collision="mrt")),
        "cavity_bgk": (run_flow, cavity_scenario(collision="bgk")),
        "thermal": (run_thermal_flow, thermal_cavity_scenario()),
        "species": (run_species, species_channel_scenario()),
    }
    fn, rec = cases[name]
    r = fn(rec, limits=load_limits(), store=MemoryFieldStore())
    got = {"fields": r["fields"]["sha256"], "scenario": r["fields"]["scenario_sha256"], "manifest": r["field_ref"]["manifest_sha256"]}
    assert got == GOLDEN_2D[name]
