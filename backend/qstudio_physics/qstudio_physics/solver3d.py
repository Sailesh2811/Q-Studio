"""The NumPy D3Q19 flow solver and the D3Q7 scalar solver (Phase 2.1, "3D flow + heat").

The 2D solvers (``solver.py``, ``scalar.py``, ``coupling.py``) are not touched: a scenario with ``nz = 1``
runs exactly as before (same fields, same hashes; ``tests/unit/test_physics_3d.py``). A scenario with
``nz > 1`` runs here. Both implement the ``Solver`` protocol of ``solver.py`` and the same ``run``
contract (diagnostics, NaN stop, steady-state test), so the scenario, run, frames and node layers serve
both.

One time step, in the order of the 2D solver (PLAN.md §9):

1. moments ρ and ρu [L11 eqs. (4)–(5)]; with a body force the velocity is the shifted
   ``u = (Σ f c + F/2)/ρ`` [F1 eq. (7b)];
2. collision on every node: BGK [L1 eq. (1)] or regularized [L3 eqs. (10)–(12)] (``collide``); the
   regularization's ``Q_iαβ Π^neq_αβ`` projection is written for any lattice with the second-order
   isotropy of D3Q19 ([L3] eqs. (5), (10); [L4] §5, p. 56: "it can be implemented on just any lattice",
   with D3Q19's Π^(1) written out in eq. (5.5)). MRT is two-dimensional only (refused for nz > 1);
3. streaming, periodic on every axis;
4. half-way bounce-back from solid nodes [L1 §1]; on a **moving** solid (a ``moving_wall`` block) the
   bounced population gets the wall-momentum increment of Li, Chan, Feng & Wang [L12] eq. (15) at d = ½:
   ``f_ī(x, t+1) = f_i*(x, t) + f_ī^eq(ρ, u_w) − f_i^eq(ρ, u_w) = f_i* − 2 t_i ρ (c_i·u_w)/c_s²``,
   with ρ the density of the fluid node itself (chosen: [L12] eq. (13) extrapolates ρ to the wall; for a wall
   moving along itself the increments sum to zero, so ρ only scales an O(U Ma²) term);
5. solid nodes reset to the rest equilibrium.

The scalar (D3Q7, [L4]): BGK, anti-bounce-back ``g_ī = −g_i* + 2 t_i φ_w`` on heater/cooler links [L9 eq. (27),
q = ½, u_w = 0] and bounce-back ``g_ī = g_i*`` on adiabatic links (zero flux; checked to round-off).
The Boussinesq force is that of ``forcing.py`` [T1 eq. (1)] with a 3D gravity vector, applied with the Guo
source written for any lattice: [F1 eqs. (5)–(6a)] for BGK and [F2 eq. (17)] (the equilibrium shifted by S/2)
for the regularized collision.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from .diagnostics import Diagnostics, ScalarDiagnostics, first_nonfinite
from .errors import Diverged
from .lattice3d import (
    CS2,
    E7,
    E19,
    OPP7,
    OPP19,
    Q7,
    Q19,
    W7,
    W19,
    Array,
    equilibrium,
    moments,
    regularized_part,
    second_moments,
    scalar_equilibrium,
)
from .solver import Grid
from .version import SOLVER_VERSION_3D

#: Collisions available in 3D (MRT is the D2Q9 model of [L2] only).
COLLISIONS_3D = ("regularized", "bgk")


def speed3(u: Array) -> Array:
    out: Array = np.sqrt(u[0] * u[0] + u[1] * u[1] + u[2] * u[2])
    return out


def steady_residual3(u: Array, u_prev: Array) -> float:
    """``max|u^n − u^(n−k)| / max|u^n|`` (PLAN.md §9), for three components."""
    num = float(np.max(speed3(u - u_prev), initial=0.0))
    den = float(np.max(speed3(u), initial=0.0))
    return num / den if den > 0 else num


def _roll(a: Array, c: NDArray[np.int64]) -> Array:
    out: Array = np.roll(a, shift=(int(c[2]), int(c[1]), int(c[0])), axis=(-3, -2, -1))
    return out


@dataclass(frozen=True)
class Collision3D:
    """BGK or regularized at relaxation time τ (``ν = (τ − ½)/3``)."""

    name: str
    tau: float

    def __post_init__(self) -> None:
        if self.name not in COLLISIONS_3D:
            raise ValueError(f"collision {self.name!r} is not available in 3D; use one of {', '.join(COLLISIONS_3D)}")
        if self.tau <= 0.5:
            raise ValueError(f"tau must exceed 1/2, got {self.tau}")


def guo_source(rho_shape: tuple[int, ...], u: Array, force: Array) -> Array:
    """The Guo source without its prefactor [F1 eq. (5)], written for any lattice:
    ``S⁰_i = t_i [c_i·F/c_s² + (c_iα c_iβ − c_s² δ_αβ) F_α u_β / c_s⁴] = t_i [3 c·F + 9 (c·F)(c·u) − 3 F·u]``
    (c_s² = 1/3; expanded)."""
    from .lattice3d import _cu

    out: Array = np.empty((Q19, *rho_shape))
    fu = force[0] * u[0] + force[1] * u[1] + force[2] * u[2]
    for i in range(Q19):
        cf = _cu(i, force)
        if cf is None:
            out[i] = W19[i] * (-3.0 * fu)
        else:
            cu = _cu(i, u)
            assert cu is not None
            out[i] = W19[i] * (3.0 * cf + 9.0 * cf * cu - 3.0 * fu)
    return out


def collide(col: Collision3D, f: Array, rho: Array, u: Array, force: Array | None = None) -> Array:
    """Post-collision populations; ``u`` is the (shifted, when forced) velocity, shape (3, ...)."""
    feq = equilibrium(rho, u)
    omega = 1.0 / col.tau
    s0 = guo_source(rho.shape, u, force) if force is not None else None
    if col.name == "bgk":
        out: Array = f - omega * (f - feq)
        if s0 is not None:
            out += (1.0 - 0.5 * omega) * s0  # [F1 eqs. (5), (6a)]
        return out
    if s0 is not None:
        feq -= 0.5 * s0  # [F2 §II A]: f^eq ← f^eq − S/2 in the collision step
    fneq = f - feq  # [L3 eq. (6)]
    pi = second_moments(fneq)  # Π^neq_αβ = Σ_i f_i^neq c_iα c_iβ [L3 eqs. (2), (6)]
    third = (pi[0] + pi[1] + pi[2]) * CS2
    keep = 1.0 - omega
    out = feq  # reuse the buffer: f_i ← f_i^eq + (1 − ω) f_i^(1) [L3 eq. (12)]
    for i in range(Q19):
        out[i] += keep * regularized_part(i, pi, third)
    if s0 is not None:
        out += s0
    return out


class BounceBack3D:
    """Half-way bounce-back from solid nodes, with the moving-wall increment of [L12] eq. (15)."""

    def __init__(self, solid: NDArray[np.bool_], wall_velocity: Array | None = None) -> None:
        self.solid = solid
        fluid = ~solid
        self.active = bool(solid.any())
        #: (direction i, flat indices of fluid nodes whose neighbour x + c_i is solid, −6 t_i (c_i·u_w) there or None)
        self.links: list[tuple[int, NDArray[np.intp], Array | None]] = []
        for i in range(1, Q19):
            c = E19[i]
            nb_solid = np.roll(solid, shift=(-int(c[2]), -int(c[1]), -int(c[0])), axis=(-3, -2, -1))
            idx = np.flatnonzero((fluid & nb_solid).ravel())
            if not len(idx):
                continue
            corr = None
            if wall_velocity is not None:
                uw = np.stack([np.roll(wall_velocity[d], shift=(-int(c[2]), -int(c[1]), -int(c[0])), axis=(-3, -2, -1)).ravel()[idx] for d in range(3)])
                cu = c[0] * uw[0] + c[1] * uw[1] + c[2] * uw[2]
                if np.any(cu != 0.0):
                    corr = -2.0 * W19[i] / CS2 * cu
            self.links.append((i, idx, corr))

    def unbalanced(self) -> int:
        """Fluid nodes whose moving-wall increments do not sum to zero: there each step adds or removes mass
        ``ρ Σ_i −2 t_i (c_i·u_w)/c_s²`` (a moving wall that ends next to a resting one, or one moving into the fluid)."""
        net = np.zeros(self.solid.size)
        for _, idx, corr in self.links:
            if corr is not None:
                np.add.at(net, idx, corr)
        return int((np.abs(net) > 1e-15).sum())

    def apply(self, f: Array, f_post: Array, rho: Array) -> None:
        ff, fp, rr = f.reshape(Q19, -1), f_post.reshape(Q19, -1), rho.reshape(-1)
        for i, idx, corr in self.links:
            o = int(OPP19[i])
            if corr is None:
                ff[o, idx] = fp[i, idx]
            else:
                ff[o, idx] = fp[i, idx] + corr * rr[idx]


def stream19(f_post: Array) -> Array:
    out = np.empty_like(f_post)
    for i in range(Q19):
        out[i] = _roll(f_post[i], E19[i])
    return out


class FlowSolver3D:
    """D3Q19 flow on a ``Grid`` with solid (and moving solid) nodes and periodic wrap-around."""

    name = "numpy-d3q19"
    version = SOLVER_VERSION_3D

    def __init__(
        self,
        grid: Grid,
        collision: Collision3D,
        *,
        solid: NDArray[np.bool_] | None = None,
        wall_velocity: Array | None = None,
        rho0: Array | float = 1.0,
        u0: Array | None = None,
    ) -> None:
        if grid.nx < 2 or grid.ny < 2 or grid.nz < 2:
            raise ValueError(f"the 3D grid needs at least 2 nodes per axis, got {grid.nx} x {grid.ny} x {grid.nz}")
        self.grid = grid
        self.collision = collision
        shape = grid.shape
        self.solid = np.zeros(shape, dtype=bool) if solid is None else np.asarray(solid, dtype=bool).reshape(shape)
        self.fluid = ~self.solid
        if wall_velocity is not None:
            wall_velocity = np.asarray(wall_velocity, dtype=np.float64).reshape((3, *shape))
        self.bounce = BounceBack3D(self.solid, wall_velocity)
        rho = np.broadcast_to(np.asarray(rho0, dtype=np.float64), shape).copy()
        u = np.zeros((3, *shape)) if u0 is None else np.broadcast_to(np.asarray(u0, dtype=np.float64), (3, *shape)).copy()
        u[:, self.solid] = 0.0
        rho[self.solid] = 1.0
        self.f = equilibrium(rho, u)
        self._rest = W19[:, None]
        self.t = 0
        #: Body force density (3, nz, ny, nx) in lattice units, or None (set before each step; Guo scheme).
        self.force: Array | None = None
        #: Kept for interface parity with the 2D solver (no velocity boundaries in 3D, so no ramp).
        self.boundaries: list[object] = []

    def macroscopic3(self) -> tuple[Array, Array]:
        """ρ and the velocity (3, ...); shifted by F/2 when a force is set [F1 eq. (7b)]."""
        rho, j = moments(self.f)
        with np.errstate(divide="ignore", invalid="ignore"):
            if self.force is not None:
                return rho, (j + 0.5 * self.force) / rho
            return rho, j / rho

    def macroscopic(self) -> tuple[Array, Array, Array]:
        """(ρ, u_x, u_y), as the 2D solver; ``fields()`` adds u_z."""
        rho, u = self.macroscopic3()
        return rho, u[0], u[1]

    def fields(self) -> dict[str, Array]:
        rho, u = self.macroscopic3()
        return {"rho": rho, "ux": u[0], "uy": u[1], "uz": u[2]}

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            rho, u = self.macroscopic3()
            self.finish_step(collide(self.collision, self.f, rho, u, self.force), rho)

    def finish_step(self, f_post: Array, rho: Array) -> None:
        f = stream19(f_post)
        if self.bounce.active:
            self.bounce.apply(f, f_post, rho)
            f[:, self.solid] = self._rest
        self.f = f
        self.t += 1

    def mass(self) -> float:
        rho, _ = moments(self.f)
        return float(rho[self.fluid].sum())

    def run(
        self,
        max_steps: int,
        *,
        check_every: int = 100,
        residual_every: int = 100,
        steady_tolerance: float = 1e-8,
        consecutive: int = 3,
        stop_when_converged: bool = True,
        on_step: Callable[[int], None] | None = None,
    ) -> Diagnostics:
        """As ``FlowSolver.run`` (PLAN.md §9): NaN/Inf stops the run (``Diverged``); converged when the velocity
        residual stays below ``steady_tolerance`` for ``consecutive`` checks."""
        return _run(self, None, max_steps, check_every, residual_every, steady_tolerance, consecutive, stop_when_converged, on_step)


class ScalarSolver3D:
    """D3Q7 BGK for one scalar, with Dirichlet (anti-bounce-back) and adiabatic (bounce-back) solid links."""

    name = "numpy-d3q7"

    def __init__(
        self,
        grid: Grid,
        tau: float,
        *,
        solid: NDArray[np.bool_] | None = None,
        wall_value: Array | None = None,
        wall_block: NDArray[np.int64] | None = None,
        phi0: Array | float = 0.0,
    ) -> None:
        if tau <= 0.5:
            raise ValueError(f"tau_g must exceed 1/2, got {tau}")
        self.grid = grid
        self.tau = tau
        self.omega = 1.0 / tau
        shape = grid.shape
        self.solid = np.zeros(shape, dtype=bool) if solid is None else np.asarray(solid, dtype=bool).reshape(shape)
        self.fluid = ~self.solid
        wv = np.full(shape, np.nan) if wall_value is None else np.asarray(wall_value, dtype=np.float64).reshape(shape)
        wb = np.full(shape, -1, dtype=np.int64) if wall_block is None else np.asarray(wall_block, dtype=np.int64).reshape(shape)
        #: (direction, flat fluid indices, wall value there (NaN = adiabatic), Dirichlet mask, block id)
        self.links: list[tuple[int, NDArray[np.intp], Array, NDArray[np.bool_], NDArray[np.int64]]] = []
        self._groups: dict[int, list[tuple[int, NDArray[np.bool_]]]] = {}
        for i in range(1, Q7):
            c = E7[i]
            sh = (-int(c[2]), -int(c[1]), -int(c[0]))
            nb_solid = np.roll(self.solid, shift=sh, axis=(-3, -2, -1))
            idx = np.flatnonzero((self.fluid & nb_solid).ravel())
            if not len(idx):
                continue
            val = np.roll(wv, shift=sh, axis=(-3, -2, -1)).ravel()[idx]
            blk = np.roll(wb, shift=sh, axis=(-3, -2, -1)).ravel()[idx]
            self.links.append((i, idx, val, np.isfinite(val), blk))
            self._groups[i] = [(int(b), blk == b) for b in sorted({int(v) for v in blk if v >= 0})]
        phi = np.broadcast_to(np.asarray(phi0, dtype=np.float64), shape).copy()
        phi[self.solid] = 0.0
        self.g = scalar_equilibrium(phi, np.zeros((3, *shape)))
        self.g[:, self.solid] = 0.0
        self.t = 0
        self.inflow_total = 0.0
        self.source_total = 0.0
        self.last_block_inflow: dict[int, float] = {}
        # Interface parity with the 2D ScalarSolver (no open edges in 3D).
        self.edges: list[object] = []

    def phi(self) -> Array:
        out: Array = self.g.sum(axis=0)
        return out

    def total(self) -> float:
        return float(self.phi()[self.fluid].sum())

    def collide(self, u: Array) -> Array:
        """BGK [L4]: ``g* = g − ω (g − g^eq(φ, u))``."""
        post: Array = self.g - self.omega * (self.g - scalar_equilibrium(self.phi(), u))
        return post

    def finish_step(self, g_post: Array) -> None:
        g = np.empty_like(g_post)
        for i in range(Q7):
            g[i] = _roll(g_post[i], E7[i])
        gg, gp = g.reshape(Q7, -1), g_post.reshape(Q7, -1)
        per_block: dict[int, float] = {}
        inflow = 0.0
        for i, idx, val, dirichlet, blk in self.links:
            o = int(OPP7[i])
            out_ = gp[i, idx]
            new = out_.copy()  # bounce-back (adiabatic)
            if dirichlet.any():
                new[dirichlet] = -out_[dirichlet] + 2.0 * W7[i] * val[dirichlet]  # [L9 eq. (27)], u_w = 0
            gg[o, idx] = new
            net = new - out_
            inflow += float(net.sum())
            for b, sel in self._groups[i]:
                per_block[b] = per_block.get(b, 0.0) + float(net[sel].sum())
        g[:, self.solid] = 0.0
        self.g = g
        self.inflow_total += inflow
        self.last_block_inflow = per_block
        self.t += 1

    def step(self, u: Array, n: int = 1) -> None:
        for _ in range(n):
            self.finish_step(self.collide(u))


@dataclass(frozen=True)
class Buoyancy3D:
    """``gβΔT`` in lattice units, the reference θ₀ and the unit gravity vector ĝ (x, y, z)."""

    gbeta_dt: float
    theta0: float
    gravity: tuple[float, float, float] = (0.0, -1.0, 0.0)


class CoupledSolver3D:
    """A ``FlowSolver3D`` and a ``ScalarSolver3D`` stepped together (Boussinesq two-way coupling, ``coupling.py``'s order)."""

    def __init__(self, flow: FlowSolver3D, scalar: ScalarSolver3D, *, buoyancy: Buoyancy3D | None, scalar_name: Literal["T", "c"] = "T") -> None:
        if flow.grid != scalar.grid or not np.array_equal(flow.solid, scalar.solid):
            raise ValueError("the flow and the scalar must share one grid and one solid mask")
        self.flow, self.scalar, self.buoyancy, self.scalar_name = flow, scalar, buoyancy, scalar_name
        self.grid = flow.grid
        self._fluid = flow.fluid.astype(np.float64)
        if buoyancy is not None:
            self._set_force()

    @property
    def t(self) -> int:
        return self.flow.t

    def _set_force(self) -> None:
        b = self.buoyancy
        assert b is not None
        mag = -b.gbeta_dt * (self.scalar.phi() - b.theta0) * self._fluid  # [T1 eq. (1)], F = −gβΔT(θ − θ₀) ĝ
        self.flow.force = np.stack([mag * b.gravity[0], mag * b.gravity[1], mag * b.gravity[2]])

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            if self.buoyancy is not None:
                self._set_force()
            rho, u = self.flow.macroscopic3()
            f_post = collide(self.flow.collision, self.flow.f, rho, u, self.flow.force)
            g_post = self.scalar.collide(u * self._fluid)
            self.flow.finish_step(f_post, rho)
            self.scalar.finish_step(g_post)

    def fields(self) -> dict[str, Array]:
        out = self.flow.fields()
        out[self.scalar_name] = self.scalar.phi()
        return out

    def run(
        self,
        max_steps: int,
        *,
        check_every: int = 100,
        residual_every: int = 100,
        steady_tolerance: float = 1e-8,
        consecutive: int = 3,
        stop_when_converged: bool = True,
        on_step: Callable[[int], None] | None = None,
    ) -> Diagnostics:
        return _run(self.flow, self, max_steps, check_every, residual_every, steady_tolerance, consecutive, stop_when_converged, on_step)


def _run(
    flow: FlowSolver3D,
    coupled: CoupledSolver3D | None,
    max_steps: int,
    check_every: int,
    residual_every: int,
    steady_tolerance: float,
    consecutive: int,
    stop_when_converged: bool,
    on_step: Callable[[int], None] | None,
) -> Diagnostics:
    """The run loop shared by the flow and the coupled 3D solvers (the 2D loops' contract)."""
    from .diagnostics import mach, scalar_residual

    if max_steps < 0 or check_every < 1 or residual_every < 1:
        raise ValueError("max_steps >= 0, check_every >= 1 and residual_every >= 1")
    stepper = coupled if coupled is not None else flow
    sc = coupled.scalar if coupled is not None else None
    diag = Diagnostics()
    sd = None
    if sc is not None and coupled is not None:
        sd = ScalarDiagnostics(name=coupled.scalar_name)
        diag.scalar = sd
        sd.total_initial = sc.total()
        inflow0, source0 = sc.inflow_total, sc.source_total
    rho, j0 = moments(flow.f)
    diag.mass_initial = float(rho[flow.fluid].sum())
    periodic_closed = not flow.bounce.active and flow.force is None and coupled is None
    p0 = j0.reshape(3, -1).sum(axis=1)
    _, u_prev = flow.macroscopic3()
    phi_prev = sc.phi() if sc is not None else None
    below = 0
    start = time.perf_counter()
    t0 = flow.t
    done = 0
    while done < max_steps:
        with np.errstate(over="ignore", invalid="ignore"):
            stepper.step()
        done += 1
        if on_step is not None:
            on_step(flow.t)
        check = done % check_every == 0 or done == max_steps
        resid = done % residual_every == 0
        if not (check or resid):
            continue
        rho, u = flow.macroscopic3()
        named = {"rho": rho, "ux": u[0], "uy": u[1], "uz": u[2]}
        phi = sc.phi() if sc is not None else None
        if phi is not None and coupled is not None:
            named[coupled.scalar_name] = phi
        bad = first_nonfinite(named)
        if bad is not None:
            diag.nan_detected = True
            diag.steps = flow.t - t0
            raise Diverged(flow.t, bad[1], bad[0], diag.to_json(timing=False))
        diag.max_speed = max(diag.max_speed, float(speed3(u)[flow.fluid].max(initial=0.0)))
        if resid:
            r = steady_residual3(u, u_prev)
            diag.residual_history.append((flow.t, r))
            u_prev = u
            worst = r
            if sd is not None and phi is not None and phi_prev is not None:
                rs = scalar_residual(phi, phi_prev, flow.fluid)
                sd.residual_history.append((flow.t, rs))
                phi_prev = phi
                worst = max(r, rs)
            below = below + 1 if worst < steady_tolerance else 0
            if below >= consecutive and not diag.converged:
                diag.converged, diag.converged_at = True, flow.t
                if stop_when_converged:
                    break
    diag.wall_seconds = time.perf_counter() - start
    diag.steps = flow.t - t0
    diag.mlups = flow.grid.cells * diag.steps / diag.wall_seconds / 1e6 if diag.wall_seconds > 0 else 0.0
    diag.max_mach = mach(diag.max_speed)
    rho, j = moments(flow.f)
    mass = float(rho[flow.fluid].sum())
    diag.mass_residual = abs(mass - diag.mass_initial) / diag.mass_initial if diag.mass_initial else 0.0
    if periodic_closed:
        p = j.reshape(3, -1).sum(axis=1)
        diag.momentum_residual = float(np.sqrt(((p - p0) ** 2).sum())) / diag.mass_initial
    else:
        diag.momentum_note = "not conserved here: walls or a body force act on the fluid"
    if sd is not None and sc is not None:
        sd.total_final = sc.total()
        sd.boundary_inflow = sc.inflow_total - inflow0
        sd.source = sc.source_total - source0
        sd.block_inflow = dict(sc.last_block_inflow)
        ph = sc.phi()[flow.fluid]
        sd.max_value = float(ph.max(initial=0.0))
        sd.min_value = float(ph.min(initial=0.0))
    return diag
