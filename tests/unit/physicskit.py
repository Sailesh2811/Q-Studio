"""Shared set-ups for the flow solver's analytic tests (Phase 2.0 M1; docs/multiphysics/VERIFICATION.md).

Each function runs one case and returns its error against the exact solution:

* ``taylor_green``: decaying Taylor–Green vortex [L10 eqs. (35)–(40)], periodic, under
  diffusive scaling (τ fixed, u₀ ∝ 1/N, steps ∝ N²); relative L2 error of u at the end.
* ``poiseuille``: pressure-driven channel [L1 eqs. (6)–(7)]: Zou–He pressure inlet and
  outlet, half-way bounce-back walls; relative L2 error of u_x across the mid-channel
  section against ``u₀(1 − y²/L²)`` with ``u₀ = G L²/(2ρν)`` and ``G = c_s² Δρ / L_x``.
* ``couette``: a moving wall (Zou–He velocity) over a half-way bounce-back wall,
  periodic in x: ``u_x`` linear between them (derived from [L1 eq. (9)] with no pressure
  gradient).

The relative L2 error ``‖u − u_exact‖₂ / ‖u_exact‖₂`` over the sampled nodes is our
choice of norm; observed orders are ``log(e_coarse/e_fine)/log 2`` (derived from
``e = C hᵖ``).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from qstudio_physics.boundary import ZouHe
from qstudio_physics.collision import make_collision
from qstudio_physics.lattice import CS2
from qstudio_physics.solver import FlowSolver, Grid


def order(errors: list[float]) -> list[float]:
    return [math.log(errors[i] / errors[i + 1], 2) for i in range(len(errors) - 1)]


def taylor_green_solver(n: int, collision: str, *, tau: float = 0.8, u0: float = 0.04 * 16) -> tuple[FlowSolver, dict[str, Any]]:
    """The vortex on an n × n periodic lattice at t = 0 (u₀ is given at n = 1 and scaled by 1/n)."""
    amp = u0 / n
    k = 2.0 * math.pi / n
    x = np.arange(n, dtype=np.float64)
    xx, yy = np.meshgrid(x, x)  # [y, x]
    ux = -amp * np.cos(k * xx) * np.sin(k * yy)  # [L10 eq. (35)]
    uy = amp * np.sin(k * xx) * np.cos(k * yy)  # [L10 eq. (36)]
    # [L10 eq. (37)] with p = c_s² ρ [L1] and p₀ = c_s² ρ₀, ρ₀ = 1:
    rho = 1.0 - amp * amp / (4.0 * CS2) * (np.cos(2 * k * xx) + np.cos(2 * k * yy))
    s = FlowSolver(Grid(n, n), make_collision(collision, tau), rho0=rho[None], u0=(ux[None], uy[None]))
    return s, {"ux": ux, "uy": uy, "k": k, "nu": (tau - 0.5) / 3.0}


def taylor_green(n: int, collision: str, *, tau: float = 0.8, steps_at_16: int = 200, u0: float = 0.04 * 16) -> float:
    s, a = taylor_green_solver(n, collision, tau=tau, u0=u0)
    steps = steps_at_16 * (n // 16) ** 2
    s.step(steps)
    decay = math.exp(-2.0 * a["k"] ** 2 * a["nu"] * steps)  # [L10 eqs. (38)–(39)]
    f = s.fields()
    ex, ey = a["ux"] * decay, a["uy"] * decay
    num = ((f["ux"][0] - ex) ** 2 + (f["uy"][0] - ey) ** 2).sum()
    return float(math.sqrt(num / (ex**2 + ey**2).sum()))


def channel(h: int, aspect: int = 2) -> tuple[Grid, np.ndarray, np.ndarray, int]:
    ny, nx = h + 2, aspect * h + 1
    solid = np.zeros((1, ny, nx), dtype=bool)
    solid[0, 0, :] = solid[0, -1, :] = True
    return Grid(nx, ny), solid, np.arange(1, ny - 1), nx


def poiseuille(h: int, collision: str, *, incompressible: bool = False, tau: float = 0.8, u0_at_8: float = 0.02, tol: float = 1e-11, max_steps: int = 2_000_000) -> tuple[float, int, bool]:
    """(relative error, steps, converged) for a channel of h fluid rows (walls half a cell beyond them)."""
    grid, solid, j, nx = channel(h)
    nu = (tau - 0.5) / 3.0
    half, length = h / 2.0, nx - 1
    u0 = u0_at_8 * 8 / h  # diffusive scaling
    drho = u0 * 2.0 * nu * length / (CS2 * half * half)  # u₀ = G L²/(2ρν), G = c_s² Δρ/L_x [L1 eqs. (6)–(7)]
    zero = np.zeros_like(j)
    bcs = [
        ZouHe("left", (zero, j, zero), "pressure", rho=np.full(len(j), 1.0 + drho / 2), incompressible=incompressible),
        ZouHe("right", (zero, j, np.full_like(j, nx - 1)), "pressure", rho=np.full(len(j), 1.0 - drho / 2), incompressible=incompressible),
    ]
    s = FlowSolver(grid, make_collision(collision, tau, incompressible=incompressible), solid=solid, boundaries=bcs, incompressible=incompressible)
    d = s.run(max_steps, steady_tolerance=tol)
    ux = s.fields()["ux"][0, 1:-1, nx // 2]
    yc = (grid.ny - 1) / 2.0
    exact = u0 * (1.0 - ((j - yc) / half) ** 2)  # [L1 eq. (6)]
    return float(np.sqrt(((ux - exact) ** 2).sum() / (exact**2).sum())), d.steps, d.converged


def couette(ny: int, collision: str, *, tau: float = 0.8, u_wall: float = 0.05, steps: int = 20000) -> tuple[float, FlowSolver]:
    """Max error of u_x against the linear profile, and the solver."""
    nx = 4
    solid = np.zeros((1, ny, nx), dtype=bool)
    solid[0, 0, :] = True
    i = np.arange(nx)
    lid = ZouHe("top", (np.zeros_like(i), np.full_like(i, ny - 1), i), "velocity", ux=u_wall, uy=0.0)
    s = FlowSolver(Grid(nx, ny), make_collision(collision, tau), solid=solid, boundaries=[lid])
    s.step(steps)
    y = np.arange(1, ny, dtype=np.float64)
    exact = u_wall * (y - 0.5) / (ny - 1.5)  # wall at y = 0.5 (half-way), lid on node ny − 1
    ux = s.fields()["ux"][0, 1:, 0]
    return float(np.abs(ux - exact).max()), s


def channel_scenario(**params: Any) -> dict[str, Any]:
    """A small channel scenario for the lbm_flow node: parabolic inlet, pressure outlet, walls."""
    return {
        "module": "flow",
        "grid": {"nx": 33, "ny": 10, "length": {"value": 0.032, "unit": "m"}},
        "blocks": [
            {"type": "solid", "rect": [0, 0, 32, 0]},
            {"type": "solid", "rect": [0, 9, 32, 9]},
            {"type": "inlet", "rect": [0, 1, 0, 8], "velocity": {"value": 0.01, "unit": "m/s"}, "direction": "+x", "profile": "parabolic"},
            {"type": "outlet", "rect": [32, 1, 32, 8]},
        ],
        "parameters": {"Re": 10, "reference_length": {"value": 0.008, "unit": "m"}, "max_steps": 400, **params},
    }


def cavity_scenario(n: int = 16, **params: Any) -> dict[str, Any]:
    """A lid-driven cavity: solid side and bottom walls, a moving lid on the top row."""
    return {
        "module": "flow",
        "grid": {"nx": n, "ny": n, "length": {"value": 1.0, "unit": "m"}},
        "blocks": [
            {"type": "solid", "rect": [0, 0, n - 1, 0]},
            {"type": "solid", "rect": [0, 1, 0, n - 1]},
            {"type": "solid", "rect": [n - 1, 1, n - 1, n - 1]},
            {"type": "moving_wall", "rect": [1, n - 1, n - 2, n - 1], "velocity": {"value": 1.0, "unit": "m/s"}, "direction": "+x"},
        ],
        "parameters": {"Re": 10, "max_steps": 300, **params},
    }


# -- M2: scalar (D2Q5), body force, coupling ---------------------------------------------------
#
# * ``diffusion_decay`` (A3): ``φ = sin(πx/l) e^(−π²Dt/l²)`` between Dirichlet walls φ = 0 [T3 eq. (20)],
#   walls half a cell beyond the n fluid nodes (l = n);
# * ``advected_sine`` (A4, sine mode): periodic ``φ = 1 + ½ sin(k·(x − Ut)) e^(−D|k|²t)`` (derived:
#   it satisfies ∂φ/∂t + U·∇φ = DΔφ by substitution; U uniform);
# * ``conduction`` (A8, 1D): steady linear profile between walls at 1 and 0 (PROBLEMS.md A8);
# * ``reaction_diffusion``: steady ``Dφ'' = kφ``, φ = 1 at x = 0 (Dirichlet), φ' = 0 at x = l (zero
#   flux): ``φ = cosh(m(l − x))/cosh(ml)``, ``m = sqrt(k/D)`` (derived by solving the ODE);
# * ``body_force_poiseuille`` (A1 with a body force): periodic channel, ``u = F/(2ν)(y − y₀)(y₁ − y)``
#   between half-way walls (derived from [L1 eq. (6)] with G = F).
# All under diffusive scaling (τ fixed, velocities ∝ 1/n, steps ∝ n²), relative L2 errors.


def _rel(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(((a - b) ** 2).sum() / (b**2).sum()))


def _slab(n: int, left: float | None, right: float | None, ny: int = 3) -> tuple[Grid, np.ndarray, np.ndarray]:
    """n fluid columns between two solid columns (walls half a cell beyond), periodic in y."""
    nx = n + 2
    solid = np.zeros((1, ny, nx), dtype=bool)
    solid[..., 0] = solid[..., -1] = True
    wv = np.full((1, ny, nx), np.nan)
    if left is not None:
        wv[..., 0] = left
    if right is not None:
        wv[..., -1] = right
    return Grid(nx, ny), solid, wv


def diffusion_decay(n: int, *, tau: float = 0.8, steps_at_16: int = 400) -> float:
    from qstudio_physics.scalar import ScalarSolver

    grid, solid, wv = _slab(n, 0.0, 0.0)
    d = (tau - 0.5) / 3.0
    x = np.arange(n + 2) - 0.5
    phi0 = np.sin(math.pi * x / n)[None, None, :] * np.ones((1, 3, 1))
    s = ScalarSolver(grid, tau, solid=solid, wall_value=wv, periodic=(False, True), phi0=phi0)
    steps = steps_at_16 * (n // 16) ** 2
    z = np.zeros(grid.shape)
    s.step(z, z, steps)
    exact = phi0[0, 1, 1:-1] * math.exp(-math.pi**2 * d * steps / n**2)
    return _rel(s.phi()[0, 1, 1:-1], exact)


def advected_sine(n: int, *, diagonal: bool = False, tau: float = 0.8, u_at_16: float = 0.04, steps_at_16: int = 400) -> float:
    from qstudio_physics.scalar import ScalarSolver

    d = (tau - 0.5) / 3.0
    u = u_at_16 * 16 / n
    k = 2.0 * math.pi / n
    x = np.arange(n, dtype=np.float64)
    xx, yy = np.meshgrid(x, x)
    ux = np.full((1, n, n), u)
    uy = np.full((1, n, n), u if diagonal else 0.0)
    kk = 2.0 if diagonal else 1.0

    def exact(t: float) -> np.ndarray:
        arg = k * (xx - u * t) + (k * (yy - u * t) if diagonal else 0.0)
        out: np.ndarray = 1.0 + 0.5 * np.sin(arg) * math.exp(-kk * d * k * k * t)
        return out

    s = ScalarSolver(Grid(n, n), tau, phi0=exact(0.0)[None], u0=(ux, uy))
    steps = steps_at_16 * (n // 16) ** 2
    s.step(ux, uy, steps)
    return _rel(s.phi()[0] - 1.0, exact(steps) - 1.0)


def conduction(n: int, *, tau: float = 0.8) -> tuple[float, Any]:
    """Max error against ``1 − x/n`` (walls at 1 and 0) after 30 n² steps, and the solver."""
    from qstudio_physics.scalar import ScalarSolver

    grid, solid, wv = _slab(n, 1.0, 0.0)
    wb = np.full(grid.shape, -1, dtype=np.int64)
    wb[..., 0], wb[..., -1] = 0, 1
    s = ScalarSolver(grid, tau, solid=solid, wall_value=wv, wall_block=wb, periodic=(False, True), phi0=0.5)
    z = np.zeros(grid.shape)
    s.step(z, z, 30 * n * n)
    x = np.arange(1, n + 1) - 0.5
    return float(np.abs(s.phi()[0, 1, 1:-1] - (1.0 - x / n)).max()), s


def reaction_diffusion(n: int, *, tau: float = 0.8, ml: float = 2.0) -> float:
    from qstudio_physics.scalar import ScalarSolver

    grid, solid, wv = _slab(n, 1.0, None)
    d = (tau - 0.5) / 3.0
    m = ml / n
    s = ScalarSolver(grid, tau, solid=solid, wall_value=wv, periodic=(False, True), decay=m * m * d)
    z = np.zeros(grid.shape)
    s.step(z, z, 40 * n * n)
    x = np.arange(1, n + 1) - 0.5
    return _rel(s.phi()[0, 1, 1:-1], np.cosh(m * (n - x)) / np.cosh(m * n))


def body_force_poiseuille(h: int, collision: str, *, tau: float = 0.8, u_at_8: float = 0.02) -> tuple[float, int]:
    ny, nx = h + 2, 4
    solid = np.zeros((1, ny, nx), dtype=bool)
    solid[0, 0] = solid[0, -1] = True
    nu = (tau - 0.5) / 3.0
    umax = u_at_8 * 8 / h
    f = 8.0 * nu * umax / h**2
    s = FlowSolver(Grid(nx, ny), make_collision(collision, tau), solid=solid)
    s.force = (np.full((1, ny, nx), f), np.zeros((1, ny, nx)))
    d = s.run(10_000_000, steady_tolerance=1e-12)
    y = np.arange(1, ny - 1)
    exact = f / (2.0 * nu) * (y - 0.5) * (h + 0.5 - y)
    return _rel(s.fields()["ux"][0, 1:-1, 0], exact), d.steps


def heated_cavity(n: int, ra: float, *, pr: float = 0.71, u_b: float = 0.05, collision: str = "regularized", hot: str = "left", gravity: tuple[float, float] = (0.0, -1.0), gbeta: float | None = None) -> tuple[Any, float]:
    """A square cavity of n fluid nodes per side (walls half a cell beyond): hot wall θ = 1 (left, or
    bottom), cold θ = 0 opposite, the other two adiabatic; returns the coupled solver and κ_lat."""
    from qstudio_physics.coupling import Buoyancy, CoupledSolver
    from qstudio_physics.scalar import ScalarSolver

    big = n + 2
    solid = np.zeros((1, big, big), dtype=bool)
    solid[0, 0, :] = solid[0, -1, :] = solid[0, :, 0] = solid[0, :, -1] = True
    wv = np.full((1, big, big), np.nan)
    wb = np.full((1, big, big), -1, dtype=np.int64)
    if hot == "left":
        wv[0, 1:-1, 0], wv[0, 1:-1, -1] = 1.0, 0.0
        wb[0, 1:-1, 0], wb[0, 1:-1, -1] = 0, 1
    else:
        wv[0, 0, 1:-1], wv[0, -1, 1:-1] = 1.0, 0.0
        wb[0, 0, 1:-1], wb[0, -1, 1:-1] = 0, 1
    nu = u_b * n * math.sqrt(pr / ra)
    kappa = nu / pr
    flow = FlowSolver(Grid(big, big), make_collision(collision, 3 * nu + 0.5, thermal=True), solid=solid)
    sc = ScalarSolver(Grid(big, big), 3 * kappa + 0.5, solid=solid, wall_value=wv, wall_block=wb, periodic=(False, False), phi0=0.5)
    b = Buoyancy(u_b * u_b / n if gbeta is None else gbeta, 0.5, gravity)
    return CoupledSolver(flow, sc, buoyancy=b, scalar_name="T"), kappa


def thermal_cavity_scenario(n: int = 16, **params: Any) -> dict[str, Any]:
    """A heated cavity for lbm_thermal_flow: n fluid cells per side inside a solid frame."""
    big = n + 2
    return {
        "module": "thermal_flow",
        "grid": {"nx": big, "ny": big, "length": {"value": (big - 1) * 0.01, "unit": "m"}},
        "blocks": [
            {"type": "heater", "rect": [0, 1, 0, n], "temperature": {"value": 30, "unit": "degC"}},
            {"type": "cooler", "rect": [big - 1, 1, big - 1, n], "temperature": {"value": 20, "unit": "degC"}},
            {"type": "solid", "rect": [0, 0, big - 1, 0]},
            {"type": "solid", "rect": [0, big - 1, big - 1, big - 1]},
        ],
        "parameters": {"Ra": 1000, "Pr": 0.71, "reference_length": {"value": n * 0.01, "unit": "m"}, "max_steps": 300, **params},
    }


def species_channel_scenario(**params: Any) -> dict[str, Any]:
    """A small channel for lbm_species: parabolic inlet split into a reactant half and a clean half."""
    sc = channel_scenario()
    sc["module"] = "species"
    inlet = sc["blocks"][2]
    lower = {**inlet, "rect": [0, 1, 0, 4], "profile_span": [1, 8], "concentration": {"value": 1.0, "unit": "mol/m**3"}}
    upper = {**inlet, "rect": [0, 5, 0, 8], "profile_span": [1, 8], "concentration": {"value": 0.0, "unit": "mol/m**3"}}
    sc["blocks"][2:3] = [lower, upper]
    sc["parameters"].update({"Sc": 1.0, "Da": 0.5, "damkohler_length": {"value": 0.032, "unit": "m"}, **params})
    return sc


def plug_flow_conversion(peclet: float, *, n: int = 64, u: float = 0.05, da: float = 1.0) -> float:
    """A6: conversion X = 1 − (outflow)/(inflow) of a uniform flow through a sink of Da = k n / u at the given
    Péclet number u n / D; the boundary fluxes are the solver's exact link fluxes."""
    from qstudio_physics.scalar import ScalarEdge, ScalarSolver

    ny = 3
    d = u * n / peclet
    left = (np.zeros(ny, dtype=np.intp), np.arange(ny), np.zeros(ny, dtype=np.intp))
    right = (np.zeros(ny, dtype=np.intp), np.arange(ny), np.full(ny, n - 1))
    s = ScalarSolver(Grid(n, ny), 3.0 * d + 0.5, edges=[ScalarEdge(left, "dirichlet", 1.0, block=0), ScalarEdge(right, "outflow", block=1)], periodic=(False, True), decay=da * u / n)
    ux, uy = np.full((1, ny, n), u), np.zeros((1, ny, n))
    for _ in range(400):
        prev = s.phi()
        s.step(ux, uy, 100)
        if np.abs(s.phi() - prev).max() < 1e-13:
            break
    return 1.0 - (-s.last_block_inflow[1]) / s.last_block_inflow[0]
