"""Run diagnostics (PLAN.md §9): conservation, steady-state residual, peaks, NaN/Inf, convergence.

Definitions (PLAN.md §9; the thresholds are **chosen** there):

* mass residual ``|Σρ(t) − Σρ(0)| / Σρ(0)`` over the fluid nodes; zero to round-off in a
  closed or periodic domain. For an open domain the run also reports the net mass flux
  through its Zou–He boundaries, ``Σ j·n`` (continuity, [L1 eq. (4)]), relative to the
  inflow;
* momentum residual ``|Σρu(t) − Σρu(0)| / Σρ(0)`` for a fully periodic domain (no walls
  and no inflow/outflow, where momentum is conserved); ``None`` otherwise, with the reason;
* steady-state residual ``max|u^n − u^(n−k)| / max|u^n|`` every ``k`` steps (k = 100);
* converged when that residual stays below ``steady_tolerance`` (default 1e−8) for three
  consecutive checks;
* peak speed and peak lattice Mach number ``|u|/c_s`` ([L4 §2.4.3] via PLAN.md §6);
* NaN/Inf, checked every ``check_every`` steps (default 100) on ρ and u (and the scalar).

Scalars (M2, ``ScalarDiagnostics``): the balance residual
``|Σφ̃(t) − Σφ̃(0) − Σ boundary inflow − Σ Q| / scale`` (``scalar.py`` counts every boundary link
and the reaction source, so this is round-off when the bookkeeping is right; the scale is the
largest of the four magnitudes); the scalar's steady residual ``max|φ^n − φ^(n−k)| / max|φ^n|``
over the fluid nodes; the net inflow through each Dirichlet block (heat or species flux).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .lattice import CS2, Array

#: Points kept from the residual history in a report (evenly strided, last point kept).
HISTORY_POINTS = 512


@dataclass
class ScalarDiagnostics:
    """Balance, residual history and boundary fluxes of a scalar (θ or c), in lattice units."""

    name: str
    total_initial: float = 0.0
    total_final: float = 0.0
    boundary_inflow: float = 0.0
    source: float = 0.0
    block_inflow: dict[int, float] = field(default_factory=dict)
    residual_history: list[tuple[int, float]] = field(default_factory=list)
    max_value: float = 0.0
    min_value: float = 0.0

    @property
    def balance_residual(self) -> float:
        err = self.total_final - self.total_initial - self.boundary_inflow - self.source
        scale = max(abs(self.total_initial), abs(self.total_final), abs(self.boundary_inflow), abs(self.source))
        return abs(err) / scale if scale > 0 else abs(err)

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "balance_residual": self.balance_residual,
            "total_initial": self.total_initial,
            "total_final": self.total_final,
            "boundary_inflow": self.boundary_inflow,
            "source": self.source,
            "steady_residual": self.residual_history[-1][1] if self.residual_history else None,
            "residual_history": [[s, r] for s, r in _thin(self.residual_history)],
            "min": self.min_value,
            "max": self.max_value,
        }


def _thin(hist: list[tuple[int, float]]) -> list[tuple[int, float]]:
    if len(hist) > HISTORY_POINTS:
        stride = -(-len(hist) // HISTORY_POINTS)
        hist = hist[::stride] if hist[::stride][-1] == hist[-1] else [*hist[::stride], hist[-1]]
    return hist


@dataclass
class Diagnostics:
    """What a run measured. Every field is serialisable with ``to_json``."""

    steps: int = 0
    mass_initial: float = 0.0
    mass_residual: float = 0.0
    momentum_residual: float | None = None
    momentum_note: str | None = None
    mass_flux_in: float | None = None
    mass_flux_imbalance: float | None = None
    residual_history: list[tuple[int, float]] = field(default_factory=list)
    converged: bool = False
    converged_at: int | None = None
    max_speed: float = 0.0
    max_mach: float = 0.0
    nan_detected: bool = False
    wall_seconds: float = 0.0
    mlups: float = 0.0
    scalar: ScalarDiagnostics | None = None

    @property
    def last_residual(self) -> float | None:
        return self.residual_history[-1][1] if self.residual_history else None

    def to_json(self, *, timing: bool = True) -> dict[str, Any]:
        hist = _thin(self.residual_history)
        out: dict[str, Any] = {
            "steps": self.steps,
            "mass_residual": self.mass_residual,
            "momentum_residual": self.momentum_residual,
            "momentum_note": self.momentum_note,
            "mass_flux_in": self.mass_flux_in,
            "mass_flux_imbalance": self.mass_flux_imbalance,
            "steady_residual": self.last_residual,
            "residual_history": [[s, r] for s, r in hist],
            "converged": self.converged,
            "converged_at": self.converged_at,
            "max_speed_lattice": self.max_speed,
            "max_mach": self.max_mach,
            "nan_detected": self.nan_detected,
        }
        if self.scalar is not None:
            out["scalar"] = self.scalar.to_json()
        if timing:
            out["wall_seconds"] = self.wall_seconds
            out["mlups"] = self.mlups
        return out


def speed(ux: Array, uy: Array) -> Array:
    out: Array = np.sqrt(ux * ux + uy * uy)
    return out


def mach(max_speed: float) -> float:
    """Lattice Mach number ``Ma = U_lat / c_s`` (PLAN.md §6, from [L4 §2.4.3])."""
    return float(max_speed / np.sqrt(CS2))


def steady_residual(ux: Array, uy: Array, ux_prev: Array, uy_prev: Array) -> float:
    """``max|u^n − u^(n−k)| / max|u^n|`` (PLAN.md §9); 0 for a fluid at rest."""
    num = float(np.max(np.sqrt((ux - ux_prev) ** 2 + (uy - uy_prev) ** 2), initial=0.0))
    den = float(np.max(speed(ux, uy), initial=0.0))
    return num / den if den > 0 else num


def first_nonfinite(fields: dict[str, Array]) -> tuple[str, tuple[int, int, int]] | None:
    """The first field (in the given order) and cell (k, j, i) holding NaN or Inf, or None."""
    for name, arr in fields.items():
        bad = ~np.isfinite(arr)
        if bad.any():
            k, j, i = (int(v) for v in np.argwhere(bad)[0])
            return name, (k, j, i)
    return None


def scalar_residual(phi: Array, phi_prev: Array, fluid: Array) -> float:
    """``max|φ^n − φ^(n−k)| / max|φ^n|`` over the fluid nodes (PLAN.md §9); the change itself when φ = 0."""
    num = float(np.max(np.abs(phi - phi_prev)[fluid], initial=0.0))
    den = float(np.max(np.abs(phi)[fluid], initial=0.0))
    return num / den if den > 0 else num
