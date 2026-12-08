"""Grid-convergence studies of the flow solver (Phase 2.0 M1, ``-m slow``).

The numbers these produce are recorded in docs/multiphysics/VERIFICATION.md ("M1 flow"),
with the commands and hardware. Acceptance (PROBLEMS.md, tolerance policy 4): the observed
order matches the nominal order 2 of the D2Q9 scheme with half-way bounce-back and Zou–He
boundaries [L1]; "matches" is frozen in VERIFICATION.md as 1.9 ≤ p ≤ 2.1 on every pair of
the finest three grids.
"""

from __future__ import annotations

import math

import pytest

from physicskit import advected_sine, body_force_poiseuille, conduction, diffusion_decay, order, plug_flow_conversion, poiseuille, reaction_diffusion, taylor_green

pytestmark = pytest.mark.slow

P_RANGE = (1.9, 2.1)


@pytest.mark.parametrize("collision", ["bgk", "regularized", "mrt"])
def test_taylor_green_four_grids(collision: str) -> None:
    """A2: N = 16, 32, 64, 128 under diffusive scaling, τ = 0.8."""
    errors = [taylor_green(n, collision) for n in (16, 32, 64, 128)]
    p = order(errors)
    assert all(P_RANGE[0] <= x <= P_RANGE[1] for x in p[-2:]), (errors, p)


@pytest.mark.parametrize(("collision", "incompressible"), [("bgk", True), ("bgk", False), ("regularized", False), ("mrt", False)])
def test_poiseuille_three_grids(collision: str, incompressible: bool) -> None:
    """A1: pressure-driven channel, H = 8, 16, 32 fluid rows, τ = 0.8, diffusive scaling."""
    runs = [poiseuille(h, collision, incompressible=incompressible) for h in (8, 16, 32)]
    assert all(converged for _, _, converged in runs)
    p = order([e for e, _, _ in runs])
    assert all(P_RANGE[0] <= x <= P_RANGE[1] for x in p), (runs, p)


def test_taylor_green_error_against_mach() -> None:
    """A2-Ma at N = 32 (regularized): up to the Ma = 0.1 "ok" limit the error stays at the low-Ma,
    discretization-dominated level. Measured (VERIFICATION.md): 6.46e-3 at Ma = 0.01, 6.17e-3 at 0.05,
    5.26e-3 at 0.1; above that the error is not monotone in Ma (1.62e-3 at 0.2, 4.45e-3 at 0.3)."""
    low = taylor_green(32, "regularized", u0=0.01 / 3**0.5 * 32)
    for ma in (0.05, 0.1):
        assert taylor_green(32, "regularized", u0=ma / 3**0.5 * 32) <= 1.1 * low


def test_bounce_back_wall_error_grows_beyond_tau_two() -> None:
    """A1-τ at H = 16 (BGK, d2q9i): the error is dominated by where half-way bounce-back puts the wall, and it
    grows steeply above τ = 2 (the chosen warn limit). Measured: 8.6e-3 at τ = 0.8, 2.1e-2 at 2.0, 9.1e-2 at 3.0."""
    e = {tau: poiseuille(16, "bgk", incompressible=True, tau=tau)[0] for tau in (0.8, 2.0, 3.0)}
    assert e[0.8] < e[2.0] < e[3.0]
    assert e[3.0] > 5 * e[0.8]


# -- M2: scalar transport, body force, reaction (VERIFICATION.md "M2 thermal and species") -------------


@pytest.mark.parametrize("collision", ["bgk", "regularized", "mrt"])
def test_body_force_poiseuille_three_grids(collision: str) -> None:
    """A1 with the Guo body force [F1; F2 for regularized]: periodic, H = 8, 16, 32, τ = 0.8, diffusive scaling.
    MRT passes here (no Zou–He boundary), which localises its A1 failure to the pressure boundaries."""
    errors = [body_force_poiseuille(h, collision)[0] for h in (8, 16, 32)]
    p = order(errors)
    assert all(P_RANGE[0] <= x <= P_RANGE[1] for x in p), (errors, p)


def test_diffusion_decay_three_grids() -> None:
    """A3: n = 16, 32, 64, 128 between anti-bounce-back walls [L9], τ_g = 0.8."""
    errors = [diffusion_decay(n) for n in (16, 32, 64, 128)]
    p = order(errors)
    assert all(P_RANGE[0] <= x <= P_RANGE[1] for x in p[-2:]), (errors, p)


@pytest.mark.parametrize("diagonal", [False, True])
def test_advected_sine_three_grids(diagonal: bool) -> None:
    """A4 (sine mode): n = 16, 32, 64, 128, periodic, uniform velocity 0.04 at n = 16 scaled by 1/n."""
    errors = [advected_sine(n, diagonal=diagonal) for n in (16, 32, 64, 128)]
    p = order(errors)
    assert all(P_RANGE[0] <= x <= P_RANGE[1] for x in p[-2:]), (errors, p)


def test_reaction_diffusion_three_grids() -> None:
    """Steady reaction–diffusion with the [S1] source treatment, n = 16, 32, 64, 128 (k ∝ 1/n²)."""
    errors = [reaction_diffusion(n) for n in (16, 32, 64, 128)]
    p = order(errors)
    assert all(P_RANGE[0] <= x <= P_RANGE[1] for x in p[-2:]), (errors, p)


def test_conduction_is_exact_on_every_grid() -> None:
    """A8 (1D): the linear conduction profile is reproduced to round-off at n = 16, 32, 64."""
    assert all(conduction(n)[0] < 1e-11 for n in (16, 32, 64))


def test_plug_flow_limit_is_approached_as_peclet_grows() -> None:
    """A6: a uniform flow (U_lat = 0.05) along a periodic-in-y channel of length l = 64, inlet c = 1 (ABB), outflow,
    first-order sink with Da = k l / U = 1. The conversion X = 1 − ṅ_out/ṅ_in (from the exact boundary fluxes)
    approaches the plug-flow value 1 − e^(−Da) [T2] as the Péclet number U l / D grows (axial dispersion
    vanishes); measured values are in VERIFICATION.md."""
    gaps = [abs(plug_flow_conversion(pe) - (1.0 - math.exp(-1.0))) for pe in (10.0, 40.0, 160.0)]
    assert gaps[0] > gaps[1] > gaps[2], gaps
    assert gaps[2] < 0.01, gaps
