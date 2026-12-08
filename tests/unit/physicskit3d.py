"""Analytic and manufactured cases for the 3D solvers (Phase 2.1; VERIFICATION.md, "3D: solver and analytic tests").

* ``taylor_green_3d`` (A2-3D): the decaying Taylor–Green vortex [L10 eqs. (35)–(40)] in the plane of two axes
  (``plane`` = "xy", "yz" or "zx"), uniform along the third, on an N × N × ``depth`` periodic lattice. Every
  pair of axes is exercised, so a wrong velocity, weight or streaming direction in any axis shows.
* ``duct_poiseuille`` (A1-3D): fully developed flow through a square duct driven by a body force along x,
  periodic in x, half-way bounce-back on the four side walls; exact solution the series of Yahia, Schupbach &
  Premnath [T6 eq. (76)] (with the sign exponent read as (n − 1)/2; SOURCES.md T6).
* ``diffusion_3d`` (A3-3D): ``φ = 1 + A sin(kx) sin(ky) sin(kz) e^(−3Dk²t)`` on a periodic cube (derived: the
  product of the separable solutions of [T3 eq. (20)] in each axis satisfies ``φ_t = DΔφ``);
* ``advected_sine_3d`` (A4-3D): ``φ = 1 + ½ sin(k·(x − Ut)) e^(−D|k|²t)`` with U along the body diagonal and k
  along (1, 1, 1) (derived by substitution, as the 2D A4).

All under diffusive scaling (τ fixed, velocities ∝ 1/N, steps ∝ N²); relative L2 errors.
"""

from __future__ import annotations

import math

import numpy as np

from qstudio_physics.lattice3d import diffusivity_from_tau
from qstudio_physics.solver import Grid
from qstudio_physics.solver3d import Collision3D, FlowSolver3D, ScalarSolver3D

_AXES = {"xy": (0, 1), "yz": (1, 2), "zx": (2, 0)}


def _rel(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(((a - b) ** 2).sum() / (b**2).sum()))


def taylor_green_3d(n: int, collision: str, *, plane: str = "xy", depth: int = 4, tau: float = 0.8, steps_at_16: int = 200, u0: float = 0.04 * 16) -> float:
    """Relative L2 error of the in-plane velocity after ``steps_at_16 (N/16)²`` steps (2.5 decay times at τ = 0.8)."""
    a, b = _AXES[plane]
    shape_xyz = [depth, depth, depth]
    shape_xyz[a] = shape_xyz[b] = n
    grid = Grid(*shape_xyz)
    k = 2.0 * math.pi / n
    amp = u0 / n
    nu = (tau - 0.5) / 3.0
    z, y, x = np.meshgrid(np.arange(grid.nz), np.arange(grid.ny), np.arange(grid.nx), indexing="ij")
    coords = (x.astype(float), y.astype(float), z.astype(float))
    p, q = coords[a], coords[b]

    def exact(t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        decay = math.exp(-2.0 * k * k * nu * t)
        up = -amp * np.cos(k * p) * np.sin(k * q) * decay  # [L10 eq. (35)]
        uq = amp * np.sin(k * p) * np.cos(k * q) * decay  # [L10 eq. (36)]
        # p = p0 − (ρ0 u0²/4)(cos 2kx + cos 2ky) e^(−4k²νt) [L10 eq. (37)], ρ = p / c_s²
        rho = 1.0 - 3.0 * amp * amp / 4.0 * (np.cos(2 * k * p) + np.cos(2 * k * q)) * decay * decay
        return up, uq, rho

    up, uq, rho = exact(0.0)
    u = np.zeros((3, *grid.shape))
    u[a], u[b] = up, uq
    s = FlowSolver3D(grid, Collision3D(collision, tau), rho0=rho, u0=u)
    steps = steps_at_16 * (n // 16) ** 2 if n >= 16 else int(steps_at_16 * (n / 16) ** 2)
    s.step(steps)
    f = s.fields()
    comp = ("ux", "uy", "uz")
    ep, eq_, _ = exact(float(steps))
    num = np.concatenate([f[comp[a]].ravel(), f[comp[b]].ravel()])
    ref = np.concatenate([ep.ravel(), eq_.ravel()])
    return _rel(num, ref)


def duct_exact(y: np.ndarray, z: np.ndarray, side: float, force: float, nu: float, terms: int = 200) -> np.ndarray:
    """[T6 eq. (76)]: ``u = 4L²F/(π³ρν) Σ_{n odd} (−1)^((n−1)/2) [1 − cosh(nπz/L)/cosh(nπ/2)] cos(nπy/L) / n³``,
    y and z measured from the duct centre, ρ = 1."""
    out = np.zeros_like(y, dtype=float)
    for m in range(terms):
        nn = 2 * m + 1
        sign = -1.0 if m % 2 else 1.0
        a, b = nn * math.pi * np.abs(z) / side, nn * math.pi / 2.0
        ratio = np.exp(a - b) * (1.0 + np.exp(-2.0 * a)) / (1.0 + math.exp(-2.0 * b))  # cosh(a)/cosh(b), without overflow
        out += sign * (1.0 - ratio) * np.cos(nn * math.pi * y / side) / nn**3
    return 4.0 * side * side * force / (math.pi**3 * nu) * out


def duct_poiseuille(h: int, collision: str, *, tau: float = 0.8, u_at_8: float = 0.02, tol: float = 1e-11, max_steps: int = 400_000) -> tuple[float, int]:
    """(relative L2 error of u_x over the fluid nodes, steps) for an h × h duct (walls half a cell beyond the
    fluid nodes, so the side is L = h)."""
    nu = (tau - 0.5) / 3.0
    side = float(h)
    umax = u_at_8 * 8 / h
    # centre velocity of the series at F = 1: scale F so that it equals umax
    centre = float(duct_exact(np.array([0.0]), np.array([0.0]), side, 1.0, nu)[0])
    force = umax / centre
    grid = Grid(3, h + 2, h + 2)
    solid = np.zeros(grid.shape, dtype=bool)
    solid[:, 0, :] = solid[:, -1, :] = solid[0, :, :] = solid[-1, :, :] = True
    s = FlowSolver3D(grid, Collision3D(collision, tau), solid=solid)
    fvec = np.zeros((3, *grid.shape))
    fvec[0][~solid] = force
    s.force = fvec
    diag = s.run(max_steps, steady_tolerance=tol, residual_every=200, check_every=200)
    f = s.fields()
    zz, yy = np.meshgrid(np.arange(h + 2), np.arange(h + 2), indexing="ij")
    yc, zc = (yy - (h + 1) / 2.0), (zz - (h + 1) / 2.0)
    ex = duct_exact(yc, zc, side, force, nu)
    fluid = ~solid[:, :, 0]
    return _rel(f["ux"][:, :, 1][fluid], ex[fluid]), diag.steps


def diffusion_3d(n: int, *, tau: float = 0.8, steps_at_16: int = 400, amp: float = 0.5) -> float:
    grid = Grid(n, n, n)
    k = 2.0 * math.pi / n
    d = diffusivity_from_tau(tau)
    z, y, x = np.meshgrid(np.arange(n), np.arange(n), np.arange(n), indexing="ij")
    shape = np.sin(k * x) * np.sin(k * y) * np.sin(k * z)
    s = ScalarSolver3D(grid, tau, phi0=1.0 + amp * shape)
    steps = steps_at_16 * (n // 16) ** 2 if n >= 16 else int(steps_at_16 * (n / 16) ** 2)
    s.step(np.zeros((3, *grid.shape)), steps)
    exact = 1.0 + amp * shape * math.exp(-3.0 * d * k * k * steps)
    return _rel(s.phi() - 1.0, exact - 1.0)


def advected_sine_3d(n: int, *, tau: float = 0.8, u_at_16: float = 0.02, steps_at_16: int = 400) -> float:
    grid = Grid(n, n, n)
    k = 2.0 * math.pi / n
    d = diffusivity_from_tau(tau)
    c = u_at_16 * 16 / n
    z, y, x = np.meshgrid(np.arange(n), np.arange(n), np.arange(n), indexing="ij")
    vel = np.full((3, *grid.shape), c)
    s = ScalarSolver3D(grid, tau, phi0=1.0 + 0.5 * np.sin(k * (x + y + z)))
    steps = steps_at_16 * (n // 16) ** 2 if n >= 16 else int(steps_at_16 * (n / 16) ** 2)
    s.step(vel, steps)
    t = float(steps)
    exact = 1.0 + 0.5 * np.sin(k * ((x - c * t) + (y - c * t) + (z - c * t))) * math.exp(-d * 3.0 * k * k * t)
    return _rel(s.phi() - 1.0, exact - 1.0)


def order(errors: list[float]) -> list[float]:
    return [math.log2(errors[i] / errors[i + 1]) for i in range(len(errors) - 1)]


def couette_3d(normal: int, along: int, *, n: int = 8, tau: float = 0.8, u_wall: float = 0.05, steps: int = 20000) -> float:
    """Plane Couette flow between a resting solid layer and a moving one (``moving_wall`` semantics: half-way
    bounce-back with the [L12] eq. (15) increment), wall normal ``normal`` and wall velocity along ``along``
    (axes 0 = x, 1 = y, 2 = z). Exact: linear from 0 at one wall to u_wall at the other, the walls half a cell
    beyond the n fluid layers. Returns the largest relative deviation."""
    dims = [3, 3, 3]
    dims[normal] = n + 2
    grid = Grid(*dims)
    solid = np.zeros(grid.shape, dtype=bool)
    wall = np.zeros((3, *grid.shape))
    ax = 2 - normal  # array axis of x/y/z in (z, y, x)
    lo = [slice(None)] * 3
    hi = [slice(None)] * 3
    lo[ax], hi[ax] = 0, n + 1  # type: ignore[call-overload]
    solid[tuple(lo)] = True
    solid[tuple(hi)] = True
    wall[along][tuple(hi)] = u_wall
    s = FlowSolver3D(grid, Collision3D("bgk", tau), solid=solid, wall_velocity=wall)
    s.step(steps)
    u = s.fields()[("ux", "uy", "uz")[along]]
    pos = np.arange(n + 2, dtype=float)
    exact_1d = u_wall * (pos - 0.5) / n
    shape = [1, 1, 1]
    shape[ax] = n + 2
    exact = np.broadcast_to(exact_1d.reshape(shape), grid.shape)
    fluid = ~solid
    return float(np.max(np.abs(u[fluid] - exact[fluid])) / u_wall)
