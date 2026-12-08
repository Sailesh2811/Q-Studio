"""Flow solver: Taylor–Green order, conservation, determinism, NaN detection, diagnostics (Phase 2.0 M1).

The longer grid studies are in ``test_physics_convergence.py`` (``-m slow``); the observed
orders and errors are recorded in docs/multiphysics/VERIFICATION.md ("M1 flow").
"""

from __future__ import annotations

import numpy as np
import pytest
from physicskit import order, taylor_green, taylor_green_solver
from qstudio_physics.collision import make_collision
from qstudio_physics.errors import Diverged
from qstudio_physics.run import fields_sha256
from qstudio_physics.solver import FlowSolver, Grid


def test_taylor_green_is_second_order_with_the_default_collision() -> None:
    """A2: three resolutions under diffusive scaling [L10 eqs. (35)–(40)]."""
    errors = [taylor_green(n, "regularized") for n in (16, 32, 64)]
    p = order(errors)
    assert all(1.9 < x < 2.1 for x in p), (errors, p)
    assert errors[-1] < 2e-3


@pytest.mark.parametrize("collision", ["bgk", "mrt"])
def test_taylor_green_order_for_the_other_collisions(collision: str) -> None:
    errors = [taylor_green(n, collision) for n in (16, 32)]
    assert 1.9 < order(errors)[0] < 2.1, errors


def test_the_vortex_decays_at_the_viscosity_the_solver_was_given() -> None:
    """ν = c_s²(τ − ½) [L3 eq. (9)]: the kinetic energy decays as e^(−4k²νt) [L10 eqs. (38)–(39)]."""
    s, a = taylor_green_solver(32, "regularized", tau=0.65)
    e0 = (s.fields()["ux"] ** 2 + s.fields()["uy"] ** 2).sum()
    s.step(800)
    f = s.fields()
    ratio = (f["ux"] ** 2 + f["uy"] ** 2).sum() / e0
    # measured 0.9 % off at N = 32 (the discrete decay rate converges with N; see the slow study)
    assert ratio == pytest.approx(np.exp(-4 * a["k"] ** 2 * a["nu"] * 800), rel=1.5e-2)


def test_mass_and_momentum_are_conserved_in_a_periodic_domain() -> None:
    s, _ = taylor_green_solver(16, "regularized")
    d = s.run(500)
    assert d.mass_residual < 1e-12  # round-off: measured 2.8e-14
    assert d.momentum_residual is not None and d.momentum_residual < 1e-15
    assert d.mass_flux_in is None


def test_mass_is_conserved_in_a_closed_box_with_bounce_back_walls() -> None:
    rng = np.random.default_rng(7)
    solid = np.zeros((1, 12, 12), dtype=bool)
    solid[0, 0, :] = solid[0, -1, :] = solid[0, :, 0] = solid[0, :, -1] = True
    u = 0.02 * rng.standard_normal((2, 1, 12, 12))
    s = FlowSolver(Grid(12, 12), make_collision("mrt", 0.7), solid=solid, u0=(u[0], u[1]))
    d = s.run(600)
    assert d.mass_residual < 1e-12  # round-off: measured 3.3e-14
    assert d.momentum_residual is None and d.momentum_note


@pytest.mark.parametrize("collision", ["bgk", "regularized", "mrt"])
def test_a_rerun_gives_bit_identical_fields(collision: str) -> None:
    def once() -> str:
        s, _ = taylor_green_solver(16, collision)
        s.step(120)
        return fields_sha256(s.fields())

    assert once() == once()


def test_nan_stops_the_run_with_its_step_and_cell() -> None:
    s, _ = taylor_green_solver(16, "regularized")
    s.step(10)
    s.f[:, 0, 3, 5] = np.nan
    with pytest.raises(Diverged) as info:
        s.run(1000, check_every=1)
    exc = info.value
    # One step spreads the NaN to the 8 neighbours; the report names the first bad cell in (k, j, i) order.
    assert exc.step == 11 and exc.cell == (0, 2, 4) and exc.field == "rho"
    assert "diverged: NaN/Inf in rho at step 11, cell (i=4, j=2, k=0)" in str(exc)
    assert exc.report["nan_detected"] is True and "Fix:" in str(exc)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_an_unstable_run_is_caught_as_diverged() -> None:
    """BGK at τ = 0.5005 with u₀ = 0.3 is far outside its stability range [L3 Fig. 3]; the run stops, it does not report garbage."""
    s, _ = taylor_green_solver(32, "bgk", tau=0.5005, u0=0.3 * 32)
    with pytest.raises(Diverged):
        s.run(20000, check_every=100)


def test_steady_state_residual_and_convergence_flag() -> None:
    s, _ = taylor_green_solver(16, "regularized")
    d = s.run(300, residual_every=100, steady_tolerance=1e-8)
    assert [step for step, _ in d.residual_history] == [100, 200, 300]
    assert not d.converged and d.residual_history[-1][1] > 1e-8
    assert d.max_speed > 0 and d.max_mach == pytest.approx(d.max_speed * np.sqrt(3))
