"""Flow + scalar: Boussinesq two-way (thermal) and one-way (species) coupling (PLAN.md §4).

One time step, in the order PLAN.md §4 chose:

1. thermal only: the Boussinesq force from the current temperature, ``F = −gβΔT(θ − θ₀) ĝ``
   on fluid nodes [T1 eq. (1)] (``forcing.py``);
2. the flow's moments, with the Guo-shifted velocity when forced [F1 eq. (7b)];
3. collide the flow (with the Guo source) and the scalar (advected by that velocity);
4. stream both; flow boundaries (bounce-back, Zou–He); scalar boundaries (``scalar.py``).

The species case is the same without step 1: the flow is unaffected by c.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .diagnostics import Diagnostics, ScalarDiagnostics, first_nonfinite, mach, scalar_residual, speed, steady_residual
from .errors import Diverged
from .forcing import boussinesq_force
from .lattice import Array, moments
from .scalar import ScalarSolver
from .solver import FlowSolver


@dataclass(frozen=True)
class Buoyancy:
    """``gβΔT`` in lattice units, the reference ``θ₀`` and the unit gravity vector ĝ."""

    gbeta_dt: float
    theta0: float
    gravity: tuple[float, float] = (0.0, -1.0)


class CoupledSolver:
    """A ``FlowSolver`` and a ``ScalarSolver`` on the same grid, stepped together."""

    def __init__(self, flow: FlowSolver, scalar: ScalarSolver, *, buoyancy: Buoyancy | None, scalar_name: Literal["T", "c"]) -> None:
        if flow.grid != scalar.grid:
            raise ValueError("the flow and the scalar must share one grid")
        if not np.array_equal(flow.solid, scalar.solid):
            raise ValueError("the flow and the scalar must share one solid mask")
        self.flow = flow
        self.scalar = scalar
        self.buoyancy = buoyancy
        self.scalar_name = scalar_name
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
        fx, fy = boussinesq_force(self.scalar.phi(), b.gbeta_dt, b.theta0, b.gravity)
        self.flow.force = (fx * self._fluid, fy * self._fluid)

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            if self.buoyancy is not None:
                self._set_force()
            rho, ux, uy = self.flow.macroscopic()
            f_post = self.flow.collide(rho, ux, uy)
            g_post = self.scalar.collide(ux * self._fluid, uy * self._fluid)
            self.flow.finish_step(f_post)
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
        """Like ``FlowSolver.run``, for both fields: converged when the velocity *and* the scalar
        residuals stay below ``steady_tolerance``; NaN/Inf in ρ, u or the scalar stops the run. ``on_step(t)``
        is called after every step, as in ``FlowSolver.run``."""
        if max_steps < 0 or check_every < 1 or residual_every < 1:
            raise ValueError("max_steps >= 0, check_every >= 1 and residual_every >= 1")
        flow, sc = self.flow, self.scalar
        diag = Diagnostics()
        sd = ScalarDiagnostics(name=self.scalar_name)
        diag.scalar = sd
        rho0, _, _ = moments(flow.f)
        diag.mass_initial = float(rho0[flow.fluid].sum())
        sd.total_initial = sc.total()
        inflow0, source0 = sc.inflow_total, sc.source_total
        _, ux_prev, uy_prev = flow.macroscopic()
        phi_prev = sc.phi()
        below = 0
        start = time.perf_counter()
        t0 = flow.t
        done = 0
        while done < max_steps:
            with np.errstate(over="ignore", invalid="ignore"):
                self.step()
            done += 1
            if on_step is not None:
                on_step(flow.t)
            check = done % check_every == 0 or done == max_steps
            resid = done % residual_every == 0
            if not (check or resid):
                continue
            rho, ux, uy = flow.macroscopic()
            phi = sc.phi()
            bad = first_nonfinite({"rho": rho, "ux": ux, "uy": uy, self.scalar_name: phi})
            if bad is not None:
                diag.nan_detected = True
                diag.steps = flow.t - t0
                raise Diverged(flow.t, bad[1], bad[0], diag.to_json(timing=False))
            diag.max_speed = max(diag.max_speed, float(speed(ux, uy)[flow.fluid].max(initial=0.0)))
            if resid:
                r = steady_residual(ux, uy, ux_prev, uy_prev)
                rs = scalar_residual(phi, phi_prev, flow.fluid)
                diag.residual_history.append((flow.t, r))
                sd.residual_history.append((flow.t, rs))
                ux_prev, uy_prev, phi_prev = ux, uy, phi
                below = below + 1 if max(r, rs) < steady_tolerance else 0
                if below >= consecutive and not diag.converged:
                    diag.converged, diag.converged_at = True, flow.t
                    if stop_when_converged:
                        break
        diag.wall_seconds = time.perf_counter() - start
        diag.steps = flow.t - t0
        diag.mlups = self.grid.cells * diag.steps / diag.wall_seconds / 1e6 if diag.wall_seconds > 0 else 0.0
        diag.max_mach = mach(diag.max_speed)
        rho, _, _ = moments(flow.f)
        mass = float(rho[flow.fluid].sum())
        diag.mass_residual = abs(mass - diag.mass_initial) / diag.mass_initial if diag.mass_initial else 0.0
        diag.momentum_note = "not conserved here: walls, inflow/outflow or a body force act on the fluid"
        if flow.boundaries:
            inflow, net = flow.net_inflow()
            diag.mass_flux_in = inflow
            diag.mass_flux_imbalance = abs(net) / inflow if inflow > 0 else None
        sd.total_final = sc.total()
        sd.boundary_inflow = sc.inflow_total - inflow0
        sd.source = sc.source_total - source0
        sd.block_inflow = dict(sc.last_block_inflow)
        sd.max_value = float(sc.phi()[flow.fluid].max(initial=0.0))
        sd.min_value = float(sc.phi()[flow.fluid].min(initial=0.0))
        return diag
