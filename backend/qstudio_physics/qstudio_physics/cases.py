"""The benchmark cases P1–P3 (PROBLEMS.md) as parametric scenarios, and their metrics.

A **case record** names a problem, its dimensionless parameters and one resolution ``n``::

    {"case": "lid_driven_cavity", "n": 64, "Re": 100}
    {"case": "heated_cavity", "n": 64, "Ra": 1e4, "Pr": 0.71}
    {"case": "channel_reaction", "n": 16, "Re": 10, "Sc": 10, "Da": 1}
    {"case": "heater_placement", "n": 32, "Ra": 1e4, "Pr": 0.71, "active_sites": [0, 5, 9]}

``scenario(case)`` turns it into an ordinary scenario record (the same schema as the solver nodes,
so every guard applies), at any resolution, which is what lets ``field_metrics`` run the same case
on three grids (PLAN.md §8). ``n`` must be a multiple of 4 (8 for the channel) so that the grids
n, n/2 and n/4 keep every feature on cell faces.

Geometry (chosen; PROBLEMS.md P1–P3; every wall position is exact at every n):

* **lid_driven_cavity**: unit square, ``n`` cells per side. Left and right walls: solid columns
  0 and n + 1 with half-way bounce-back [L1] (walls at x = 0 and 1, fluid nodes at
  ``x = (i − ½)/n``). Bottom wall and lid: Zou–He velocity rows [L1 eqs. (17)–(18)] at j = 0
  (u = 0) and j = n (u = U), i.e. ``y = j/n``. Width and height are both n cells. The lid's
  corner discontinuity sits between the lid row's end nodes and the side walls (no node carries
  both velocities; PROBLEMS.md P1's corner choice).
* **heated_cavity**: unit square, ``n`` fluid cells per side inside a solid frame: hot wall
  (θ = 1) on the left column, cold (θ = 0) on the right, anti-bounce-back [L9]; adiabatic
  bounce-back rows top and bottom; half-way bounce-back for the flow [L1]. Nodes at
  ``((i − ½)/n, (j − ½)/n)``.
* **channel_reaction**: height H = n fluid rows between half-way walls, length 10H (Zou–He
  parabolic velocity inlet at node column 0, Zou–He pressure outlet at column 10n); two baffles of
  height H/2 and thickness H/8, on the bottom wall at x = 3H and on the top wall at x = 6H (their
  solid cells start at columns 3n and 6n, so their upstream faces lie at x = 3H − δx/2 and
  6H − δx/2: a half-cell offset that vanishes with refinement, noted in VERIFICATION.md);
  reactant c = 1 through the lower half of the inlet, 0 through the upper half (anti-bounce-back),
  zero-gradient outflow, zero-flux walls. Re and Da use the mean inlet velocity U = 2/3 of the
  centreline value; Da uses the channel length 10H (PROBLEMS.md P3).

* **heater_placement** (P4, M7): the heated cavity's frame with a cooled right column (θ = 0) and twelve
  candidate heater segments of length L/8 (n/8 cells each; ``n`` a multiple of 8): sites 0–5 on the bottom
  row at x ∈ [m/8, (m+1)/8], sites 6–11 on the left column at y ∈ [(m+1)/8, (m+2)/8] (PROBLEMS.md P4). The
  sites in ``active_sites`` are heaters (θ = 1, anti-bounce-back [L9]); every other frame cell is adiabatic
  bounce-back. Metrics: ``J`` (the mean of (θ − ½)² over the cells whose centres lie in [¼, ¾]²) and the
  ``hotspot`` (the largest θ there).

Metric definitions are in each ``*_metrics`` function; every location is in units of the cavity
side or channel height.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from .coupling import CoupledSolver
from .diagnostics import Diagnostics
from .errors import Diverged, ScenarioError
from .frames import FieldStore
from .gci import GridEstimate, three_grid
from .lattice import CS2
from .limits import Limits
from .run import OnFrame, run_with_frames
from .scenario import parse_flow, parse_species, parse_thermal
from .solver import FlowSolver

CASES: Final = ("lid_driven_cavity", "heated_cavity", "channel_reaction", "heater_placement", "lid_driven_cavity_3d", "heated_cavity_3d")
#: The 3D cases (Phase 2.1): their three grids are n, 2n/3 and 4n/9 (refinement ratio 1.5, chosen from the measured
#: 3D throughput; VERIFICATION.md, "3D benchmarks"), so n is a multiple of 18 for a three-grid study.
CASES_3D: Final = ("lid_driven_cavity_3d", "heated_cavity_3d")
RATIO_3D: Final = 1.5
#: Candidate heater sites of P4 and the target region / value of its objective (PROBLEMS.md P4).
HEATER_SITES: Final = 12
TARGET_THETA: Final = 0.5
ESTIMATES: Final = ("none", "gci-3grid")
#: Centreline sample points of the cavity: y (or x) = k/16, k = 1…15 (the points of [B3] Table 6).
CAVITY_POINTS: Final = tuple(k / 16 for k in range(1, 16))
_DEFAULT_STEPS: Final = 2_000_000
#: Finest-grid lattice velocity of a three-grid study (chosen): the coarsest grid then runs at 0.1 in the cavities,
#: and at 0.05 (mean) in the channel, where 0.1 diverged on n = 8 because the baffle gaps double the speed
#: (VERIFICATION.md, M3).
U_FINE_3GRID: Final = {"lid_driven_cavity": 0.025, "heated_cavity": 0.025, "channel_reaction": 0.0125, "heater_placement": 0.025, "lid_driven_cavity_3d": 0.1 * 4 / 9, "heated_cavity_3d": 0.1 * 4 / 9}


# -- case records ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    kind: str
    n: int
    params: dict[str, float]
    collision: str
    u_lattice: float | None
    max_steps: int
    steady_tolerance: float
    estimate: str
    #: heater_placement only: the switched-on sites, sorted.
    active_sites: tuple[int, ...] = ()

    def at(self, n: int) -> Case:
        """The same case on ``n`` cells, under **diffusive scaling** (PROBLEMS.md, tolerance policy item 1):
        the lattice velocity grows as the grid coarsens, ``U_lat(n) = U_lat(N) N/n``, so τ is the same on
        every grid and the compressibility error ``O(Ma²)`` falls with ``δx²`` [L4 eq. (2.81)]."""
        u = None if self.u_lattice is None else self.u_lattice * self.n / n
        return Case(self.kind, n, self.params, self.collision, u, self.max_steps, self.steady_tolerance, self.estimate, self.active_sites)

    def grids(self) -> list[int]:
        if self.estimate != "gci-3grid":
            return [self.n]
        if self.kind in CASES_3D:
            return [self.n, self.n * 2 // 3, self.n * 4 // 9]
        return [self.n, self.n // 2, self.n // 4]


_PARAMS: Final[dict[str, dict[str, tuple[float, float] | None]]] = {
    # name -> (lo, hi) accepted range; the guards check the lattice side.
    "lid_driven_cavity": {"Re": (1.0, 1000.0)},
    "heated_cavity": {"Ra": (1e3, 1e6), "Pr": (0.1, 10.0)},
    "channel_reaction": {"Re": (1.0, 100.0), "Sc": (0.1, 10.0), "Da": (0.0, 5.0)},
    "heater_placement": {"Ra": (1e3, 1e6), "Pr": (0.1, 10.0)},
    "lid_driven_cavity_3d": {"Re": (1.0, 1000.0)},
    "heated_cavity_3d": {"Ra": (1e3, 1e6), "Pr": (0.1, 10.0)},
}
_DEFAULTS: Final[dict[str, dict[str, float]]] = {"heated_cavity": {"Pr": 0.71}, "channel_reaction": {"Da": 0.0}, "heater_placement": {"Ra": 1e4, "Pr": 0.71}, "heated_cavity_3d": {"Pr": 0.71}}
_STEP: Final[dict[str, int]] = {"channel_reaction": 8, "heater_placement": 8, "lid_driven_cavity_3d": 2, "heated_cavity_3d": 2}


def parse_sites(value: Any, path: str = "case.active_sites") -> tuple[int, ...]:
    """A set of P4 heater sites: distinct integers 0…11, returned sorted."""
    if not isinstance(value, list | tuple):
        raise ScenarioError(path, f"expected a list of site numbers 0…{HEATER_SITES - 1}, got {value!r}")
    sites: list[int] = []
    for v in value:
        if isinstance(v, bool) or not isinstance(v, int | float) or v != int(v) or not 0 <= int(v) < HEATER_SITES:
            raise ScenarioError(path, f"site {v!r} is not one of 0…{HEATER_SITES - 1}")
        sites.append(int(v))
    if len(set(sites)) != len(sites):
        raise ScenarioError(path, f"site numbers repeat in {sites}", "list each site once")
    return tuple(sorted(sites))


def parse_case(record: Any) -> Case:
    """Validate a case record; raise ``ScenarioError`` naming the field and a fix."""
    if not isinstance(record, dict):
        raise ScenarioError("case", f"expected a record (object), got {type(record).__name__}")
    kind = record.get("case")
    if kind not in CASES:
        raise ScenarioError("case.case", f"unknown case {kind!r}", f"use one of {', '.join(CASES)}")
    allowed = {"case", "n", "collision", "u_lattice", "max_steps", "steady_tolerance", "estimate"} | set(_PARAMS[kind])
    if kind == "heater_placement":
        allowed.add("active_sites")
    extra = set(record) - allowed
    if extra:
        raise ScenarioError("case", f"unknown fields {sorted(extra)}", f"allowed for {kind}: {', '.join(sorted(allowed))}")
    n = record.get("n")
    step = _STEP.get(kind, 4)
    estimate = record.get("estimate", "none")
    if estimate not in ESTIMATES:
        raise ScenarioError("case.estimate", f"unknown estimate {estimate!r}", f"use one of {', '.join(ESTIMATES)}")
    # Three grids n, n/2, n/4 (3D: n, 2n/3, 4n/9) must all keep every feature on cell faces.
    multiple = (9 if kind in CASES_3D else 4) * step if estimate == "gci-3grid" else step
    if isinstance(n, bool) or not isinstance(n, int) or n < multiple or n % multiple:
        coarse = "4n/9" if kind in CASES_3D else "n/4"
        raise ScenarioError("case.n", f"expected a positive multiple of {multiple}{' (three grids: ' + coarse + ' must be a multiple of ' + str(step) + ')' if estimate == 'gci-3grid' else ''}, got {n!r}", f"e.g. n = {2 * multiple}")
    params: dict[str, float] = dict(_DEFAULTS.get(kind, {}))
    for name, rng in _PARAMS[kind].items():
        if name in record:
            v = record[name]
            if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
                raise ScenarioError(f"case.{name}", f"expected a finite number, got {v!r}")
            assert rng is not None
            if not rng[0] <= v <= rng[1]:
                raise ScenarioError(f"case.{name}", f"{name} = {v:g} is outside the supported {rng[0]:g}…{rng[1]:g}")
            params[name] = float(v)
        elif name not in params:
            raise ScenarioError(f"case.{name}", f"required for {kind}")
    collision = record.get("collision", "regularized")
    # Default lattice velocity on the finest grid: the solver's default (0.05) for one grid; 0.025 with three
    # grids, so that the coarsest (4 × faster under diffusive scaling) stays at 0.1, inside the Mach "ok" range.
    u_lat = record.get("u_lattice", U_FINE_3GRID[kind] if estimate == "gci-3grid" else None)
    if u_lat is not None and (isinstance(u_lat, bool) or not isinstance(u_lat, int | float) or not 0 < u_lat < 1):
        raise ScenarioError("case.u_lattice", f"expected a number between 0 and 1, got {u_lat!r}")
    max_steps = record.get("max_steps", _DEFAULT_STEPS)
    tol = record.get("steady_tolerance", 1e-9 if kind in ("heated_cavity", "heater_placement") else 1e-8)  # 3D: 1e-8 (chosen; VERIFICATION.md)
    sites = parse_sites(record.get("active_sites", [])) if kind == "heater_placement" else ()
    return Case(kind, n, params, str(collision), None if u_lat is None else float(u_lat), int(max_steps), float(tol), str(estimate), sites)


def parse_case_within(record: Any, limits: Limits) -> Case:
    """``parse_case``, with a case that leaves ``max_steps`` unset bounded by the step cap in force (a plan's
    ``sim_max_steps``, PLAN.md §18; for a 3D case also ``max_cell_steps_3d``) instead of refused by it: the default is
    only a stop-at-steady-state bound.
    A ``max_steps`` the case sets is kept, and refused above the cap by the guards."""
    case = parse_case(record)
    if isinstance(record, dict) and "max_steps" not in record and case.max_steps > limits.max_steps:
        case = replace(case, max_steps=limits.max_steps)
    if isinstance(record, dict) and "max_steps" not in record and case.kind in CASES_3D:
        # 3D: the default bound also fits the 3D node-update cap (``multiphysics.max_cell_steps_3d``) on the finest grid.
        case = replace(case, max_steps=min(case.max_steps, limits.max_cell_steps_3d // (case.n + 2) ** 3))
    return case


def scenario(case: Case) -> dict[str, Any]:
    """The scenario record of a case at its resolution."""
    controls: dict[str, Any] = {"collision": case.collision, "max_steps": case.max_steps, "steady_tolerance": case.steady_tolerance}
    if case.u_lattice is not None:
        controls["u_lattice"] = case.u_lattice
    n = case.n
    if case.kind == "lid_driven_cavity":
        return {
            "module": "flow",
            "grid": {"nx": n + 2, "ny": n + 1, "length": {"value": (n + 1) / n, "unit": "m"}},
            "blocks": [
                {"type": "solid", "rect": [0, 0, 0, n]},
                {"type": "solid", "rect": [n + 1, 0, n + 1, n]},
                {"type": "moving_wall", "rect": [1, 0, n, 0], "velocity": {"value": 0.0, "unit": "m/s"}, "direction": "+x"},
                {"type": "moving_wall", "rect": [1, n, n, n], "velocity": {"value": 1.0, "unit": "m/s"}, "direction": "+x"},
            ],
            "parameters": {"Re": case.params["Re"], "reference_length": {"value": 1.0, "unit": "m"}, "reference_velocity": {"value": 1.0, "unit": "m/s"}, **controls},
        }
    if case.kind == "heated_cavity":
        big = n + 2
        return {
            "module": "thermal_flow",
            "grid": {"nx": big, "ny": big, "length": {"value": (big - 1) / n, "unit": "m"}},
            "blocks": [
                # The benchmark is dimensionless [B2]: θ = 1 on the hot wall and 0 on the cold one, no kelvin.
                {"type": "heater", "rect": [0, 1, 0, n], "theta": 1.0},
                {"type": "cooler", "rect": [big - 1, 1, big - 1, n], "theta": 0.0},
                {"type": "solid", "rect": [0, 0, big - 1, 0]},
                {"type": "solid", "rect": [0, big - 1, big - 1, big - 1]},
            ],
            "parameters": {"Ra": case.params["Ra"], "Pr": case.params["Pr"], "reference_length": {"value": 1.0, "unit": "m"}, **controls},
        }
    if case.kind == "heater_placement":
        return heater_scenario(n, case.active_sites, case.params, controls)
    if case.kind in CASES_3D:
        return cube_scenario(case.kind, n, case.params, controls)
    # channel_reaction: H = 1 m, mean inlet velocity U = 1 m/s (centreline 1.5 m/s).
    length = 10 * n
    ny = n + 2
    t = n // 8
    half = n // 2
    return {
        "module": "species",
        "grid": {"nx": length + 1, "ny": ny, "length": {"value": 10.0, "unit": "m"}},
        "blocks": [
            {"type": "solid", "rect": [0, 0, length, 0]},
            {"type": "solid", "rect": [0, ny - 1, length, ny - 1]},
            {"type": "solid", "rect": [3 * n, 1, 3 * n + t - 1, half]},
            {"type": "solid", "rect": [6 * n, ny - 1 - half, 6 * n + t - 1, ny - 2]},
            {"type": "inlet", "rect": [0, 1, 0, half], "velocity": {"value": 1.5, "unit": "m/s"}, "direction": "+x", "profile": "parabolic", "profile_span": [1, n], "concentration": {"value": 1.0, "unit": "mol/m**3"}},
            {"type": "inlet", "rect": [0, half + 1, 0, n], "velocity": {"value": 1.5, "unit": "m/s"}, "direction": "+x", "profile": "parabolic", "profile_span": [1, n], "concentration": {"value": 0.0, "unit": "mol/m**3"}},
            {"type": "outlet", "rect": [length, 1, length, n]},
        ],
        "parameters": {
            "Re": case.params["Re"],
            "Sc": case.params["Sc"],
            "Da": case.params["Da"],
            "reference_length": {"value": 1.0, "unit": "m"},
            "reference_velocity": {"value": 1.0, "unit": "m/s"},
            "damkohler_length": {"value": 10.0, "unit": "m"},
            **controls,
        },
    }


def cube_scenario(kind: str, n: int, params: dict[str, float], controls: dict[str, Any]) -> dict[str, Any]:
    """The 3D cavities (Phase 2.1): a unit cube of n fluid cells per side inside a one-cell solid frame, every wall
    half a cell beyond the outer fluid nodes (half-way bounce-back), nodes at ``((i − ½)/n, (j − ½)/n, (k − ½)/n)``.
    y is up, z is the span.

    * ``lid_driven_cavity_3d``: the lid is the top face (y = 1), moving at U along +x. It covers the whole top face
      along x (columns 0…n + 1), so the moving-wall increments cancel at every fluid node and mass is conserved
      exactly (solver3d.py); the side, bottom, front and back walls are at rest.
    * ``heated_cavity_3d``: hot wall θ = 1 at x = 0, cold θ = 0 at x = 1 (anti-bounce-back [L9]), the other four
      walls adiabatic (bounce-back); gravity −y; the 3D differentially heated cube of [B5] and [B6].
    """
    big = n + 2
    span = [1, n]
    faces = [
        {"type": "solid", "rect": [0, 0, big - 1, big - 1], "z": [0, 0]},
        {"type": "solid", "rect": [0, 0, big - 1, big - 1], "z": [big - 1, big - 1]},
    ]
    grid = {"nx": big, "ny": big, "nz": big, "length": {"value": (big - 1) / n, "unit": "m"}}
    if kind == "lid_driven_cavity_3d":
        blocks = [
            {"type": "solid", "rect": [0, 0, 0, n], "z": span},
            {"type": "solid", "rect": [big - 1, 0, big - 1, n], "z": span},
            {"type": "solid", "rect": [1, 0, n, 0], "z": span},
            {"type": "moving_wall", "rect": [0, big - 1, big - 1, big - 1], "z": span, "velocity": {"value": 1.0, "unit": "m/s"}, "direction": "+x"},
            *faces,
        ]
        return {
            "module": "flow",
            "grid": grid,
            "blocks": blocks,
            "parameters": {"Re": params["Re"], "reference_length": {"value": 1.0, "unit": "m"}, "reference_velocity": {"value": 1.0, "unit": "m/s"}, **controls},
        }
    blocks = [
        {"type": "heater", "rect": [0, 1, 0, n], "z": span, "theta": 1.0},
        {"type": "cooler", "rect": [big - 1, 1, big - 1, n], "z": span, "theta": 0.0},
        {"type": "solid", "rect": [0, 0, big - 1, 0], "z": span},
        {"type": "solid", "rect": [0, big - 1, big - 1, big - 1], "z": span},
        *faces,
    ]
    return {
        "module": "thermal_flow",
        "grid": grid,
        "blocks": blocks,
        "parameters": {"Ra": params["Ra"], "Pr": params["Pr"], "reference_length": {"value": 1.0, "unit": "m"}, **controls},
    }


def site_cells(n: int, site: int) -> list[int]:
    """The frame cells of P4 site ``site`` on an n-cell cavity: [i0, j0, i1, j1] (inclusive)."""
    w = n // 8
    if site < 6:  # bottom row, x ∈ [m/8, (m+1)/8]: cell columns m w + 1 … (m+1) w
        return [site * w + 1, 0, (site + 1) * w, 0]
    m = site - 6  # left column, y ∈ [(m+1)/8, (m+2)/8]
    return [0, (m + 1) * w + 1, 0, (m + 2) * w]


def heater_scenario(n: int, sites: tuple[int, ...], params: dict[str, float], controls: dict[str, Any]) -> dict[str, Any]:
    """P4's cavity with ``sites`` switched on (PROBLEMS.md P4; geometry chosen there)."""
    big = n + 2
    w = n // 8
    blocks: list[dict[str, Any]] = [
        {"type": "cooler", "rect": [big - 1, 1, big - 1, n], "theta": 0.0},
        {"type": "solid", "rect": [0, big - 1, big - 1, big - 1]},  # top row (adiabatic)
        {"type": "solid", "rect": [0, 0, 0, 0]},  # bottom-left corner
        {"type": "solid", "rect": [big - 1, 0, big - 1, 0]},  # bottom-right corner
        {"type": "solid", "rect": [6 * w + 1, 0, n, 0]},  # bottom row beyond site 5
        {"type": "solid", "rect": [0, 1, 0, w]},  # left column below site 6
        {"type": "solid", "rect": [0, 7 * w + 1, 0, n]},  # left column above site 11
    ]
    on = set(sites)
    for s in range(HEATER_SITES):
        blocks.append({"type": "heater", "rect": site_cells(n, s), "theta": 1.0} if s in on else {"type": "solid", "rect": site_cells(n, s)})
    return {
        "module": "thermal_flow",
        "grid": {"nx": big, "ny": big, "length": {"value": (big - 1) / n, "unit": "m"}},
        "blocks": blocks,
        # θ₀ of the force is the mean of the hottest and coldest block (½ with any heater on; 0 with none, when θ = 0
        # everywhere and nothing moves). The fluid starts at θ = 0, the cooled wall's value (chosen).
        "parameters": {"Ra": params["Ra"], "Pr": params["Pr"], "reference_length": {"value": 1.0, "unit": "m"}, "initial_theta": 0.0, **controls},
    }


def heater_metrics(cs: CoupledSolver, n: int) -> dict[str, Any]:
    """P4's objective J = mean over R of (θ − ½)² and the hotspot max θ over R, R = [¼, ¾]² (PROBLEMS.md P4).

    Cell (i, j) has its centre at ((i − ½)/n, (j − ½)/n), so R holds cells n/4 + 1 … 3n/4 in each direction
    (n/2 × n/2 cells; no centre lies on R's edge when n is a multiple of 4)."""
    theta = cs.scalar.phi()[0]
    r = slice(n // 4 + 1, 3 * n // 4 + 1)
    region = theta[r, r]
    return {
        "scalars": {
            "J": (float(np.mean((region - TARGET_THETA) ** 2)), None),
            "hotspot": (float(region.max()), None),
            "theta_mean": (float(region.mean()), None),
        }
    }


# -- small numerical helpers (chosen; second order on uniform nodes) ---------------------------


def _peak(values: NDArray[np.floating[Any]], coords: NDArray[np.floating[Any]], *, largest: bool) -> tuple[float, float]:
    """Extremum of sampled values and its location, refined by the parabola through the extreme
    node and its two neighbours (the node itself at an end of the range)."""
    k = int(np.argmax(values) if largest else np.argmin(values))
    if 0 < k < len(values) - 1:
        y0, y1, y2 = float(values[k - 1]), float(values[k]), float(values[k + 1])
        den = y0 - 2.0 * y1 + y2
        if den != 0.0:
            s = 0.5 * (y0 - y2) / den  # vertex offset in node spacings
            if abs(s) <= 1.0:
                h = float(coords[k + 1] - coords[k])
                return y1 - 0.25 * (y0 - y2) * s, float(coords[k]) + s * h
    return float(values[k]), float(coords[k])


def _interp(coords: NDArray[np.floating[Any]], values: NDArray[np.floating[Any]], points: tuple[float, ...]) -> list[float]:
    return [float(v) for v in np.interp(np.asarray(points), coords, values)]


# -- metrics per case --------------------------------------------------------------------------


def cavity_metrics(solver: FlowSolver, n: int, u_lid: float) -> dict[str, Any]:
    """P1 metrics in units of the lid speed U and side L, at the points of [B3] Table 6.

    * ``u(0.5, y)``: x = 0.5 lies midway between fluid columns n/2 and n/2 + 1, so the profile is
      their average (second order); y_j = j/n are node rows, the points k/16 are interpolated linearly.
    * ``v(x, 0.5)``: row j = n/2 (exactly y = 0.5), nodes at x = (i − ½)/n plus the walls (v = 0).
    * ``u_min`` (on x = 0.5), ``v_min``, ``v_max`` (on y = 0.5): extreme node refined by a parabola.
    * ``psi_min``: ``ψ(x, y) = ∫₀^y u dy`` (trapezoid along each node column from the bottom wall,
      PROBLEMS.md P1), minimum over the nodes refined by parabolas in x and y separately.
    """
    _, ux, uy = solver.macroscopic()
    u = ux[0] / u_lid
    v = uy[0] / u_lid
    h = 1.0 / n
    y = np.arange(n + 1) * h
    mid = 0.5 * (u[:, n // 2] + u[:, n // 2 + 1])
    x = np.concatenate([[0.0], (np.arange(1, n + 1) - 0.5) * h, [1.0]])
    vrow = np.concatenate([[0.0], v[n // 2, 1 : n + 1], [0.0]])
    umin, y_umin = _peak(mid, y, largest=False)
    vmin, x_vmin = _peak(vrow, x, largest=False)
    vmax, x_vmax = _peak(vrow, x, largest=True)
    cols = u[:, 1 : n + 1]
    psi = np.concatenate([np.zeros((1, n)), np.cumsum(0.5 * (cols[1:] + cols[:-1]) * h, axis=0)], axis=0)
    j, i = np.unravel_index(int(np.argmin(psi)), psi.shape)
    xc = (np.arange(1, n + 1) - 0.5) * h
    psi_y, y_c = _peak(psi[:, i], y, largest=False)
    psi_x, x_c = _peak(psi[j, :], xc, largest=False)
    psi_min = min(psi_x, psi_y)
    return {
        "u_centreline": {"points": list(CAVITY_POINTS), "values": _interp(y, mid, CAVITY_POINTS), "unit": "U"},
        "v_centreline": {"points": list(CAVITY_POINTS), "values": _interp(x, vrow, CAVITY_POINTS), "unit": "U"},
        "scalars": {
            "psi_min": (psi_min, "U L"),
            "x_psi_min": (x_c, "L"),
            "y_psi_min": (y_c, "L"),
            "u_min": (umin, "U"),
            "y_u_min": (y_umin, "L"),
            "v_min": (vmin, "U"),
            "x_v_min": (x_vmin, "L"),
            "v_max": (vmax, "U"),
            "x_v_max": (x_vmax, "L"),
        },
    }


def heated_cavity_metrics(cs: CoupledSolver, n: int, kappa: float) -> dict[str, Any]:
    """P2 metrics in [B2]'s units (length L, velocity κ/L, θ = (T − T_c)/(T_h − T_c)).

    * ``Nu_0``: the hot wall's exact anti-bounce-back flux (the solver's link bookkeeping), as
      ``q L/(κ ΔT)`` averaged over the wall.
    * ``Nu_x`` on the column interface x = i/n: ``∫ (uθ − ∂θ/∂x) dy`` [B2], with ∂θ/∂x the central
      difference across the interface and uθ the average of the two nodes (second order), integrated
      by the midpoint rule over the node rows. ``Nu_half`` is Nu_x at x = 1/2; ``Nu_bar`` the
      trapezoid average of Nu_x over x ∈ [0, 1], walls included (the cold wall's flux at x = 1).
    * ``u_max`` on x = 1/2 (average of columns n/2 and n/2 + 1) with its y; ``w_max`` (vertical
      velocity) on y = 1/2 (average of rows n/2 and n/2 + 1) with its x; parabola refinement.
    """
    _, ux, uy = cs.flow.macroscopic()
    theta = cs.scalar.phi()[0]
    to_k = n / kappa  # lattice velocity -> kappa/L (L = n lattice units)
    u = ux[0] * to_k
    w = uy[0] * to_k
    inner = slice(1, n + 1)
    th, uu = theta[inner, :], u[inner, :]
    flux = cs.scalar.last_block_inflow
    # Nu = q L/(κ ΔT) with the mean flux per unit wall length q = flux/n, L = n and ΔT = 1: flux/κ.
    nu_hot = flux.get(0, 0.0) / kappa
    nu_cold = -flux.get(1, 0.0) / kappa
    nux = [nu_hot]
    for i in range(1, n):
        a, b = i, i + 1  # columns either side of the interface x = i/n
        conv = 0.5 * (uu[:, a] * th[:, a] + uu[:, b] * th[:, b])
        cond = (th[:, b] - th[:, a]) * n
        nux.append(float((conv - cond).mean()))
    nux.append(nu_cold)
    nux_arr = np.asarray(nux)
    nu_bar = float((nux_arr[1:-1].sum() + 0.5 * (nux_arr[0] + nux_arr[-1])) / n)
    yn = (np.arange(1, n + 1) - 0.5) / n
    mid_u = 0.5 * (uu[:, n // 2] + uu[:, n // 2 + 1])
    w_row = 0.5 * (w[n // 2, inner] + w[n // 2 + 1, inner])
    umax, y_umax = _peak(mid_u, yn, largest=True)
    wmax, x_wmax = _peak(w_row, yn, largest=True)
    return {
        "scalars": {
            "Nu_bar": (nu_bar, None),
            "Nu_half": (float(nux_arr[n // 2]), None),
            "Nu_0": (nu_hot, None),
            "u_max": (umax, "kappa/L"),
            "y_u_max": (y_umax, "L"),
            "w_max": (wmax, "kappa/L"),
            "x_w_max": (x_wmax, "L"),
        }
    }


def _zero_point(a: NDArray[np.floating[Any]], b: NDArray[np.floating[Any]], coords: NDArray[np.floating[Any]], guess: tuple[float, float]) -> tuple[float, float]:
    """Where two sampled fields vanish together (a vortex centre of the in-plane velocity), nearest to ``guess``.

    ``a`` and ``b`` are sampled on the nodes ``coords`` along both axes (first index = second coordinate). Each cell
    whose four corners change sign in both fields is searched with Newton's method on the bilinear interpolants
    (second order; chosen). Returns (first coordinate, second coordinate), or NaN when no such point exists."""
    best: tuple[float, float, float] | None = None
    h = float(coords[1] - coords[0])
    for q in range(len(coords) - 1):
        for p in range(len(coords) - 1):
            ca = a[q : q + 2, p : p + 2]
            cb = b[q : q + 2, p : p + 2]
            if ca.min() > 0 or ca.max() < 0 or cb.min() > 0 or cb.max() < 0:
                continue
            s_, t_ = 0.5, 0.5
            for _ in range(30):
                def bil(c: NDArray[np.floating[Any]], s: float, t: float) -> tuple[float, float, float]:
                    v = c[0, 0] * (1 - s) * (1 - t) + c[0, 1] * s * (1 - t) + c[1, 0] * (1 - s) * t + c[1, 1] * s * t
                    ds = (c[0, 1] - c[0, 0]) * (1 - t) + (c[1, 1] - c[1, 0]) * t
                    dt = (c[1, 0] - c[0, 0]) * (1 - s) + (c[1, 1] - c[0, 1]) * s
                    return float(v), float(ds), float(dt)
                fa, as_, at = bil(ca, s_, t_)
                fb, bs, bt = bil(cb, s_, t_)
                det = as_ * bt - at * bs
                if det == 0.0:
                    break
                s_ -= (fa * bt - at * fb) / det
                t_ -= (as_ * fb - fa * bs) / det
            if not (-1e-9 <= s_ <= 1 + 1e-9 and -1e-9 <= t_ <= 1 + 1e-9):
                continue
            x, y = float(coords[p]) + s_ * h, float(coords[q]) + t_ * h
            d = (x - guess[0]) ** 2 + (y - guess[1]) ** 2
            if best is None or d < best[0]:
                best = (d, x, y)
    return (best[1], best[2]) if best is not None else (math.nan, math.nan)


def _mid(a: NDArray[np.floating[Any]], axis: int, n: int) -> NDArray[np.floating[Any]]:
    """The average of fluid layers n/2 and n/2 + 1 along ``axis``: the mid-plane (exactly ½) in the frame geometry."""
    out: NDArray[np.floating[Any]] = 0.5 * (np.take(a, n // 2, axis=axis) + np.take(a, n // 2 + 1, axis=axis))
    return out


#: Centreline sample points of the 3D cavity: k/10, k = 1…9 (the stations of the published 3D tables).
CUBE_POINTS: Final = tuple(k / 10 for k in range(1, 10))


def cavity3d_metrics(flow: Any, n: int, u_lid: float) -> dict[str, Any]:
    """3D lid-driven cavity metrics (units U and L), every location in the frame geometry of ``cube_scenario``.

    * main vortex centre ``(x_vortex, y_vortex)`` in the mid-plane z = ½: where (u, v) vanish (``_zero_point``),
      compared with Ku, Hirsh & Taylor [B4] as tabulated by [B7] Table 4 (their mid-plane Y = 0.5, vertical z);
    * transversal vortex centre ``(z_tvortex, y_tvortex)`` in the plane x = ½, where (w, v) vanish, in z < ½;
    * ``u_min`` on the vertical centreline x = z = ½ and ``v_min``, ``v_max`` on the horizontal centreline
      y = z = ½, with their locations (parabola refinement), and both profiles at k/10 (reported, not compared).
    Each plane value at ½ is the average of the two fluid layers either side (second order)."""
    _, u3 = flow.macroscopic3()
    u, v, w = (u3[d] / u_lid for d in range(3))  # (nz, ny, nx)
    inner = slice(1, n + 1)
    xs = (np.arange(1, n + 1) - 0.5) / n
    um, vm = _mid(u, 0, n)[inner, inner], _mid(v, 0, n)[inner, inner]  # (y, x) in z = ½
    xv, yv = _zero_point(um, vm, xs, (0.6, 0.75))
    vx, wx = _mid(v, 2, n)[inner, inner], _mid(w, 2, n)[inner, inner]  # (z, y) in x = ½
    zt, yt = _zero_point(vx.T, wx.T, xs, (0.38, 0.33))  # arrays indexed (y, z): returns (z, y)
    ucol = 0.5 * (um[:, n // 2 - 1] + um[:, n // 2])  # x = ½ between fluid columns n/2 and n/2 + 1 (1-based)
    vrow = 0.5 * (vm[n // 2 - 1, :] + vm[n // 2, :])
    ycoords = np.concatenate([[0.0], xs, [1.0]])
    ucol_w = np.concatenate([[0.0], ucol, [1.0]])
    vrow_w = np.concatenate([[0.0], vrow, [0.0]])
    umin, y_umin = _peak(ucol, xs, largest=False)
    vmin, x_vmin = _peak(vrow, xs, largest=False)
    vmax, x_vmax = _peak(vrow, xs, largest=True)
    return {
        "u_centreline": {"points": list(CUBE_POINTS), "values": _interp(ycoords, ucol_w, CUBE_POINTS), "unit": "U"},
        "v_centreline": {"points": list(CUBE_POINTS), "values": _interp(ycoords, vrow_w, CUBE_POINTS), "unit": "U"},
        "scalars": {
            "x_vortex": (xv, "L"),
            "y_vortex": (yv, "L"),
            "z_tvortex": (zt, "L"),
            "y_tvortex": (yt, "L"),
            "u_min": (umin, "U"),
            "y_u_min": (y_umin, "L"),
            "v_min": (vmin, "U"),
            "x_v_min": (x_vmin, "L"),
            "v_max": (vmax, "U"),
            "x_v_max": (x_vmax, "L"),
        },
    }


def heated3d_metrics(cs: Any, n: int, kappa: float, u_b: float) -> dict[str, Any]:
    """3D heated cube metrics.

    * ``Nu_0`` and ``Nu_1``: the hot and cold walls' exact anti-bounce-back fluxes (the solver's link bookkeeping), as
      the mean ``q L/(κ ΔT)`` over the wall: ``flux/(κ n)`` (n² faces, L = n, ΔT = 1); compared with the hot-wall mean
      Nusselt number of Tric, Labrosse & Betrouni [B5] as tabulated by [B7] Table 7 and [B8] Table 1;
    * ``u_max`` on the vertical centreline of the mid-plane z = ½ (x = ½) with its y, and ``v_max`` on the
      horizontal centreline (y = ½) with its x, in units of ``u₀ = sqrt(gβΔT L)`` (Fusegi et al.'s scale [B6] as
      reported by [B9] Table 1; reported, not compared: [B9] calls that solution less accurate)."""
    _, u3 = cs.flow.macroscopic3()
    to_u0 = 1.0 / u_b
    u, v = u3[0] * to_u0, u3[1] * to_u0
    flux = cs.scalar.last_block_inflow
    nu_hot = flux.get(0, 0.0) / (kappa * n)  # block 0: the heater (cube_scenario's order)
    nu_cold = -flux.get(1, 0.0) / (kappa * n)
    inner = slice(1, n + 1)
    xs = (np.arange(1, n + 1) - 0.5) / n
    um, vm = _mid(u, 0, n)[inner, inner], _mid(v, 0, n)[inner, inner]
    ucol = 0.5 * (um[:, n // 2 - 1] + um[:, n // 2])
    vrow = 0.5 * (vm[n // 2 - 1, :] + vm[n // 2, :])
    umax, y_umax = _peak(ucol, xs, largest=True)
    vmax, x_vmax = _peak(vrow, xs, largest=True)
    return {
        "scalars": {
            "Nu_0": (nu_hot, None),
            "Nu_1": (nu_cold, None),
            "u_max": (umax, "u0"),
            "y_u_max": (y_umax, "L"),
            "v_max": (vmax, "u0"),
            "x_v_max": (x_vmax, "L"),
        }
    }


def channel_metrics(cs: CoupledSolver, n: int, u_mean: float, diag: Diagnostics) -> dict[str, Any]:
    """P3 metrics.

    * ``mixing_index`` ``M = 1 − σ_out/σ_in`` [T4 eq. (3)] on the outlet column, c first divided by
      its cross-section mean (PROBLEMS.md P3), σ over the cells; σ_in is that of the inlet's imposed
      step (c₀ below, 0 above), which is 1 after the same normalisation.
    * ``conversion`` ``X = 1 − ṅ_out/ṅ_in`` from the solver's exact boundary-link fluxes (PROBLEMS.md P3).
    * ``pressure_drop`` ``Δp/(ρU²)`` between the inlet and outlet columns (cross-section means,
      ``p = c_s² ρ`` [L1]).
    """
    length = 10 * n
    rows = slice(1, n + 1)
    c = cs.scalar.phi()[0, rows, length]
    mean = float(c.mean())
    sigma = float((c / mean).std()) if mean > 0 else float("nan")
    sd = diag.scalar
    assert sd is not None
    flux = cs.scalar.last_block_inflow
    inflow = flux.get(4, 0.0) + flux.get(5, 0.0)
    outflow = -flux.get(6, 0.0)
    rho = cs.flow.fields()["rho"][0]
    dp = CS2 * (float(rho[rows, 0].mean()) - float(rho[rows, length].mean())) / (u_mean * u_mean)
    return {
        "scalars": {
            "mixing_index": (1.0 - sigma, None),
            "conversion": (1.0 - outflow / inflow if inflow > 0 else float("nan"), None),
            "pressure_drop": (dp, "rho U^2"),
            "outlet_mean_concentration": (mean, "c0"),
        }
    }


# -- running a case --------------------------------------------------------------------------


@dataclass
class CaseRun:
    case: Case
    metrics: dict[str, Any]
    diagnostics: dict[str, Any]
    #: The stored frames and final fields (``run_level`` with a field store), else None.
    field_ref: dict[str, Any] | None = None


def _no_heater(case: Case) -> CaseRun:
    """P4 with no heater: the only fixed temperature is the cooled wall's θ = 0 and the fluid starts at θ = 0, so
    θ = 0 everywhere at every step and nothing moves: J = θ*² = 0.25 and the hotspot is 0 (derived, PROBLEMS.md P4).
    The solver refuses a thermal scenario with no temperature difference, so this point is not simulated."""
    zero = {"J": (TARGET_THETA**2, None), "hotspot": (0.0, None), "theta_mean": (0.0, None)}
    diag = {"n": case.n, "steps": 0, "converged": True, "simulated": False, "reason": "no heater: θ = 0 everywhere (derived); the solver refuses a scenario without a temperature difference"}
    return CaseRun(case, {"scalars": zero}, diag)


def run_level(case: Case, *, limits: Limits, on_progress: Callable[[str], None] | None = None, store: FieldStore | None = None, on_frame: OnFrame | None = None) -> CaseRun:
    """Run one resolution of a case to steady state and extract its metrics.

    With ``store`` the run also stores its frames and final fields as a solver node does (``run.run_with_frames``;
    the frames are read between steps and never change the state, so the metrics are the same) and the
    ``CaseRun`` carries the ``field_ref``."""
    if case.kind == "heater_placement" and not case.active_sites:
        return _no_heater(case)
    record = scenario(case)
    diag: Diagnostics
    extract: Callable[[], dict[str, Any]]
    stepper: Callable[[int], None]
    ref: dict[str, Any] | None = None

    def _go(solver: Any, scn: Any, report: Any = None) -> Diagnostics:
        nonlocal ref
        if store is None:
            return _run(solver, scn.max_steps, scn.check_every, scn.steady_tolerance)
        d, ref = run_with_frames(solver, scn, limits=limits, store=store, on_frame=on_frame, report=report)
        return d

    if case.kind == "lid_driven_cavity":
        scn = parse_flow(record, limits=limits)
        solver = scn.solver()
        diag = _go(solver, scn)
        u_lid = scn.mapping.u_lattice
        extract, stepper = (lambda: cavity_metrics(solver, case.n, u_lid)), solver.step
        guards, mapping = scn.guards, scn.mapping.to_json()
    elif case.kind == "lid_driven_cavity_3d":
        scn3 = parse_flow(record, limits=limits)
        solver3 = scn3.solver()
        diag = _go(solver3, scn3)
        u_lid3 = scn3.mapping.u_lattice
        extract, stepper = (lambda: cavity3d_metrics(solver3, case.n, u_lid3)), solver3.step
        guards, mapping = scn3.guards, scn3.mapping.to_json()
    elif case.kind == "heated_cavity_3d":
        tscn3 = parse_thermal(record, limits=limits)
        cs3 = tscn3.coupled()
        diag = _go(cs3, tscn3)
        kappa3, ub3 = tscn3.mapping.kappa_lattice, tscn3.mapping.u_lattice
        extract, stepper = (lambda: heated3d_metrics(cs3, case.n, kappa3, ub3)), cs3.step
        guards, mapping = tscn3.guards, tscn3.mapping.to_json()
    elif case.kind == "heated_cavity":
        tscn = parse_thermal(record, limits=limits)
        cs = tscn.coupled()
        diag = _go(cs, tscn)
        kappa = tscn.mapping.kappa_lattice
        extract, stepper = (lambda: heated_cavity_metrics(cs, case.n, kappa)), cs.step
        guards, mapping = tscn.guards, tscn.mapping.to_json()
    elif case.kind == "heater_placement":
        hscn = parse_thermal(record, limits=limits)
        hcs = hscn.coupled()
        diag = _go(hcs, hscn)
        extract, stepper = (lambda: heater_metrics(hcs, case.n)), hcs.step
        guards, mapping = hscn.guards, hscn.mapping.to_json()
    else:
        sscn = parse_species(record, limits=limits)
        cs = sscn.coupled()
        diag = _go(cs, sscn, sscn.species)
        u_mean, d_ = sscn.mapping.u_lattice, diag
        extract, stepper = (lambda: channel_metrics(cs, case.n, u_mean, d_)), cs.step
        assert sscn.species is not None
        guards, mapping = sscn.guards, sscn.species.to_json()
    # The metrics are the mean over two consecutive steps (chosen): a Zou–He pressure outlet keeps a small
    # period-2 oscillation (VERIFICATION.md, M3, P3), which the mean of two steps cancels.
    first = extract()
    stepper(1)
    metrics = _mean(first, extract())
    if on_progress:
        on_progress(f"{case.kind} n={case.n}: {diag.steps} steps, converged={diag.converged}")
    d = diag.to_json(timing=False)
    d.pop("residual_history", None)
    if d.get("scalar"):
        d["scalar"].pop("residual_history", None)
    return CaseRun(case, metrics, {"n": case.n, **d, "guards": [g.to_json() for g in guards], "mapping": mapping}, ref)


def _mean(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"scalars": {k: (0.5 * (v[0] + b["scalars"][k][0]), v[1]) for k, v in a["scalars"].items()}}
    for prof in ("u_centreline", "v_centreline"):
        if prof in a:
            out[prof] = {**a[prof], "values": [0.5 * (x + y) for x, y in zip(a[prof]["values"], b[prof]["values"], strict=True)]}
    return out


def _run(solver: Any, max_steps: int, check_every: int, tol: float) -> Diagnostics:
    try:
        diag: Diagnostics = solver.run(max_steps, check_every=check_every, steady_tolerance=tol)
    except Diverged:
        raise
    return diag


def estimate(runs: list[CaseRun]) -> dict[str, GridEstimate]:
    """Three-grid estimates for every scalar and every profile point (``runs`` fine → coarse)."""
    fine, mid, coarse = runs
    grids = (fine.case.n, mid.case.n, coarse.case.n)
    r = fine.case.n / mid.case.n  # 2 in 2D, 1.5 for the 3D cases
    out: dict[str, GridEstimate] = {}
    for name in fine.metrics["scalars"]:
        out[name] = three_grid(fine.metrics["scalars"][name][0], mid.metrics["scalars"][name][0], coarse.metrics["scalars"][name][0], grids=grids, r=r)
    for prof in ("u_centreline", "v_centreline"):
        if prof in fine.metrics:
            for k, pt in enumerate(fine.metrics[prof]["points"]):
                out[f"{prof}[{pt:g}]"] = three_grid(fine.metrics[prof]["values"][k], mid.metrics[prof]["values"][k], coarse.metrics[prof]["values"][k], grids=grids, r=r)
    return out


def run_case(record: Any, *, limits: Limits, on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Run a case (on three grids when ``estimate`` is ``gci-3grid``) and return the metrics record.

    Each scalar metric is ``{"value", "unit"}`` plus, with an estimate whose observed order is defined,
    ``"uncertainty": {"u", "method": "gci-3grid", "grids", "p", "Fs"}`` (CLASSICAL_CONTRACT.md); where
    the order is undefined the value carries no uncertainty and ``study`` says why.
    """
    return run_case_stored(record, limits=limits, on_progress=on_progress)[0]


def run_case_stored(
    record: Any, *, limits: Limits, on_progress: Callable[[str], None] | None = None, store: FieldStore | None = None, on_frame: OnFrame | None = None
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """``run_case``, plus the ``field_ref`` of the finest grid's frames and final fields when ``store`` is given
    (the grid at the case's ``n``; the coarser grids of a three-grid study are not stored). The metrics record is
    the same as ``run_case``'s; the ref is None without a store or when nothing was simulated (no heater)."""
    case = parse_case_within(record, limits)
    runs = [run_level(case.at(n), limits=limits, on_progress=on_progress, store=store if k == 0 else None, on_frame=on_frame if k == 0 else None) for k, n in enumerate(case.grids())]
    fine = runs[0]
    est = estimate(runs) if len(runs) == 3 else {}
    metrics: dict[str, Any] = {}
    for name, (value, unit) in fine.metrics["scalars"].items():
        entry: dict[str, Any] = {"value": value, "unit": unit}
        e = est.get(name)
        unc = e.uncertainty() if e is not None else None
        if unc is not None:
            entry["uncertainty"] = unc
        metrics[name] = entry
    profiles: dict[str, Any] = {}
    for prof in ("u_centreline", "v_centreline"):
        if prof in fine.metrics:
            pts = fine.metrics[prof]["points"]
            vals = []
            for k, pt in enumerate(pts):
                entry = {"value": fine.metrics[prof]["values"][k], "unit": fine.metrics[prof]["unit"]}
                e = est.get(f"{prof}[{pt:g}]")
                unc = e.uncertainty() if e is not None else None
                if unc is not None:
                    entry["uncertainty"] = unc
                vals.append(entry)
            profiles[prof] = {"points": pts, "values": vals}
    out: dict[str, Any] = {
        "kind": "qstudio.case-metrics/v1",
        "case": {"case": case.kind, "n": case.n, **case.params, "collision": case.collision, "estimate": case.estimate, **({"active_sites": list(case.active_sites)} if case.kind == "heater_placement" else {})},
        "metrics": metrics,
        "profiles": profiles,
        "study": {name: e.to_json() for name, e in est.items()} if est else None,
        # Each grid's own values (fine → coarse) beside its diagnostics, so the study can be read from the record.
        "grids": [
            {
                **r.diagnostics,
                "values": {k: v[0] for k, v in r.metrics["scalars"].items()},
                "profile_values": {p: r.metrics[p]["values"] for p in ("u_centreline", "v_centreline") if p in r.metrics},
            }
            for r in runs
        ],
        "converged": all(r.diagnostics["converged"] for r in runs),
    }
    return out, fine.field_ref
