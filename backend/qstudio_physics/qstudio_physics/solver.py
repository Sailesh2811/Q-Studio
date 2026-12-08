"""The NumPy D2Q9 lattice Boltzmann flow solver (PLAN.md §2–§3, §9).

One time step, in a fixed order (PLAN.md §9, "Determinism"):

1. moments ρ and ρu of the current populations [L1 eq. (2)];
2. collision on every node, boundary nodes included [L1 §3] (BGK, regularized or MRT,
   ``collision.py``);
3. streaming, periodic on every axis [L1 eq. (1)];
4. half-way bounce-back from the solid nodes [L1 §1];
5. Zou–He velocity and pressure boundaries, in the order given [L1 eqs. (17)–(18), (22)–(23)];
6. solid nodes reset to the rest equilibrium ``t_i`` (ρ = 1, u = 0), so they never carry
   values into the diagnostics.

Everything is float64 NumPy, single-threaded inside a step, with no randomness: the same
inputs give bit-identical fields on the same platform (``tests/unit/physics``).

The data model is 3D-ready: populations are ``f[i, z, y, x]`` and fields ``(nz, ny, nx)``.
D2Q9 needs ``nz == 1``; a 3D lattice or a compiled/GPU solver can implement the same
``Solver`` protocol.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from .boundary import HalfwayBounceBack, ZouHe, stream
from .collision import Collision
from .diagnostics import Diagnostics, first_nonfinite, mach, speed, steady_residual
from .errors import Diverged
from .forcing import collide_forced, shifted_velocity
from .lattice import Array, W, equilibrium, equilibrium_incompressible, moments
from .version import SOLVER_VERSION


@dataclass(frozen=True)
class Grid:
    """Lattice size; ``nz`` is carried for 3D and must be 1 for D2Q9."""

    nx: int
    ny: int
    nz: int = 1

    @property
    def shape(self) -> tuple[int, int, int]:
        return (self.nz, self.ny, self.nx)

    @property
    def cells(self) -> int:
        return self.nx * self.ny * self.nz


class Solver(Protocol):
    """What a flow solver offers: stepping, its state and its fields."""

    grid: Grid
    t: int

    def step(self, n: int = 1) -> None: ...

    def fields(self) -> dict[str, Array]: ...


class FlowSolver:
    """D2Q9 flow on a ``Grid`` with solid nodes, Zou–He boundaries and periodic wrap-around."""

    name = "numpy-d2q9"
    version = SOLVER_VERSION

    def __init__(
        self,
        grid: Grid,
        collision: Collision,
        *,
        solid: NDArray[np.bool_] | None = None,
        boundaries: Sequence[ZouHe] = (),
        rho0: Array | float = 1.0,
        u0: tuple[Array, Array] | None = None,
        incompressible: bool = False,
    ) -> None:
        if grid.nz != 1:
            raise ValueError(f"D2Q9 is two-dimensional: nz must be 1, got {grid.nz}")
        if grid.nx < 2 or grid.ny < 2:
            raise ValueError(f"the grid needs at least 2 x 2 nodes, got {grid.nx} x {grid.ny}")
        self.grid = grid
        self.collision = collision
        self.incompressible = incompressible
        self.solid = np.zeros(grid.shape, dtype=bool) if solid is None else np.asarray(solid, dtype=bool).reshape(grid.shape)
        self.fluid = ~self.solid
        self.bounce = HalfwayBounceBack(self.solid)
        self.boundaries = list(boundaries)
        for bc in self.boundaries:
            if bc.incompressible != incompressible:
                raise ValueError("every Zou-He boundary must use the same equilibrium model as the solver")
        rho = np.broadcast_to(np.asarray(rho0, dtype=np.float64), grid.shape).copy()
        if u0 is None:
            ux = np.zeros(grid.shape)
            uy = np.zeros(grid.shape)
        else:
            ux = np.broadcast_to(np.asarray(u0[0], dtype=np.float64), grid.shape).copy()
            uy = np.broadcast_to(np.asarray(u0[1], dtype=np.float64), grid.shape).copy()
        ux[self.solid] = 0.0
        uy[self.solid] = 0.0
        rho[self.solid] = 1.0
        # Initial populations: the equilibrium of the initial fields (chosen; PLAN.md §9).
        self.f = equilibrium_incompressible(rho, ux, uy) if incompressible else equilibrium(rho, ux, uy)
        self._rest = W[:, None]
        self.t = 0
        #: Start-up ramp (chosen, VERIFICATION.md "M3 benchmarks", P3): velocity boundaries impose
        #: ``min(1, (t + 1)/ramp_steps)`` of their velocity, so an impulsive start does not excite the
        #: nearly undamped period-2 mode of Zou–He pressure nodes. 0 = no ramp. The steady state is the same.
        self.ramp_steps = 0
        #: Body force density (F_x, F_y) in lattice units, or None. Set it before each step
        #: (``coupling.py`` does, from the temperature); applied with the Guo scheme (``forcing.py``).
        self.force: tuple[Array, Array] | None = None

    # -- state ---------------------------------------------------------------------------
    def macroscopic(self) -> tuple[Array, Array, Array]:
        """ρ and the flow velocity: ``u = ρu/ρ`` (d2q9), or ``v = Σ f e`` (d2q9i, [L1 eq. (11)])."""
        rho, jx, jy = moments(self.f)
        if self.incompressible:
            return rho, jx, jy
        with np.errstate(divide="ignore", invalid="ignore"):
            if self.force is not None:
                ux, uy = shifted_velocity(rho, jx, jy, *self.force)  # [F1 eq. (7b)]
                return rho, ux, uy
            return rho, jx / rho, jy / rho

    def fields(self) -> dict[str, Array]:
        """ρ, u_x and u_y in lattice units, shape (nz, ny, nx); solid nodes hold ρ = 1, u = 0."""
        rho, ux, uy = self.macroscopic()
        return {"rho": rho, "ux": ux, "uy": uy}

    # -- stepping ------------------------------------------------------------------------
    def step(self, n: int = 1) -> None:
        for _ in range(n):
            rho, ux, uy = self.macroscopic()
            self.finish_step(self.collide(rho, ux, uy))

    def collide(self, rho: Array, ux: Array, uy: Array) -> Array:
        """Post-collision populations (with the Guo source when ``force`` is set)."""
        if self.force is None:
            return self.collision.collide(self.f, rho, ux, uy)
        return collide_forced(self.collision, self.f, rho, ux, uy, *self.force)

    def finish_step(self, f_post: Array) -> None:
        """Streaming, bounce-back, Zou–He and the solid reset; advances ``t``."""
        f = stream(f_post)
        if self.bounce.active:
            self.bounce.apply(f, f_post)
        scale = min(1.0, (self.t + 1) / self.ramp_steps) if self.ramp_steps else 1.0
        for bc in self.boundaries:
            bc.apply(f, scale)
        if self.bounce.active:
            f[:, self.solid] = self._rest
        self.f = f
        self.t += 1

    # -- a whole run, with diagnostics ---------------------------------------------------
    def mass(self) -> float:
        rho, _, _ = moments(self.f)
        return float(rho[self.fluid].sum())

    def net_inflow(self) -> tuple[float, float]:
        """(inflow, net inflow) of mass per step through the Zou–He boundaries: ``Σ j·n`` with n inward."""
        rho, ux, uy = self.macroscopic()
        jx, jy = (ux, uy) if self.incompressible else (rho * ux, rho * uy)
        inflow = net = 0.0
        for bc in self.boundaries:
            k, j, i = bc.index
            nx_, ny_ = bc.stencil.normal
            flux = jx[k, j, i] * nx_ + jy[k, j, i] * ny_
            net += float(flux.sum())
            inflow += float(flux[flux > 0].sum())
        return inflow, net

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
        """Step up to ``max_steps``, measuring as PLAN.md §9 says; raises ``Diverged`` on NaN/Inf.

        Stops early once converged when ``stop_when_converged`` is set. ``on_step(t)`` is called after
        every step (the frame recorder reads the fields there; it must not change the state).
        """
        if max_steps < 0 or check_every < 1 or residual_every < 1:
            raise ValueError("max_steps >= 0, check_every >= 1 and residual_every >= 1")
        diag = Diagnostics()
        rho, jx0, jy0 = moments(self.f)
        diag.mass_initial = float(rho[self.fluid].sum())
        periodic_closed = not self.boundaries and not self.bounce.active
        p0 = (float(jx0.sum()), float(jy0.sum()))
        _, ux_prev, uy_prev = self.macroscopic()
        below = 0
        start = time.perf_counter()
        t0 = self.t
        done = 0
        while done < max_steps:
            with np.errstate(over="ignore", invalid="ignore"):  # a blow-up is reported as Diverged below
                self.step()
            done += 1
            if on_step is not None:
                on_step(self.t)
            check = done % check_every == 0 or done == max_steps
            resid = done % residual_every == 0
            if not (check or resid):
                continue
            rho, ux, uy = self.macroscopic()
            bad = first_nonfinite({"rho": rho, "ux": ux, "uy": uy})
            if bad is not None:
                diag.nan_detected = True
                diag.steps = self.t - t0
                raise Diverged(self.t, bad[1], bad[0], diag.to_json(timing=False))
            sp = speed(ux, uy)
            diag.max_speed = max(diag.max_speed, float(sp[self.fluid].max(initial=0.0)))
            if resid:
                r = steady_residual(ux, uy, ux_prev, uy_prev)
                diag.residual_history.append((self.t, r))
                ux_prev, uy_prev = ux, uy
                below = below + 1 if r < steady_tolerance else 0
                if below >= consecutive and not diag.converged:
                    diag.converged, diag.converged_at = True, self.t
                    if stop_when_converged:
                        break
        diag.wall_seconds = time.perf_counter() - start
        diag.steps = self.t - t0
        diag.mlups = self.grid.cells * diag.steps / diag.wall_seconds / 1e6 if diag.wall_seconds > 0 else 0.0
        diag.max_mach = mach(diag.max_speed)
        rho, jx, jy = moments(self.f)
        mass = float(rho[self.fluid].sum())
        diag.mass_residual = abs(mass - diag.mass_initial) / diag.mass_initial if diag.mass_initial else 0.0
        if periodic_closed:
            diag.momentum_residual = float(np.hypot(jx.sum() - p0[0], jy.sum() - p0[1])) / diag.mass_initial
        else:
            diag.momentum_note = "not conserved here: the domain has walls or inflow/outflow (momentum balance arrives with the wall-force measurement, M3)"
        if self.boundaries:
            inflow, net = self.net_inflow()
            diag.mass_flux_in = inflow
            diag.mass_flux_imbalance = abs(net) / inflow if inflow > 0 else None
        return diag
