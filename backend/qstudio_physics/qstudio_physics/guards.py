"""Guards (PLAN.md §7): refuse or warn, always with a reason and a fix.

The stability thresholds come from **our measured stability map**,
``stability_map.json`` (raw runs; made by ``bench/multiphysics/stability_map.py``; summarised in
VERIFICATION.md, "Stability map"), which replaced M1's published fits [L3 Fig. 3] and chosen
τ margins in M2:

=====================  =======================================================  ==============================================
guard                  rule                                                     threshold source
=====================  =======================================================  ==============================================
tau_positive           ``τ > 1/2`` (refuse)                                     [L1] ``ν = (2τ − 1)/6``; [L2 eq. (5.16)]
tau_margin             ``τ − ½ ≥`` the smallest margin of any stable run in      stability map: the lid-cavity map for flow and
                       the map for the collision (refuse), ``≥ 2×`` that (warn) species, the heated-cavity map for thermal
tau_upper              ``τ ≤ 2`` (warn above)                                   **chosen**; test A1 (VERIFICATION.md, M1)
mach                   ``Ma ≤ 0.1`` ok, ``≤ 0.3`` warn, else refuse              **chosen**; error ``O(Ma²)`` [L4 eq. (2.81)]; A2-Ma
stability_re_n         ``Re ≤ Re_max(N)`` measured (lid cavity, U_lat = 0.05)    stability map: linear interpolation between the
                                                                                measured N, a linear fit outside (warn)
stability_ra_n         ``Ra ≤ Ra_max(N)`` measured (heated cavity, Pr = 0.71,    stability map, interpolated in log Ra; BGK and
                       U_b = 0.05)                                              regularized limits are above the supported 1e6;
                                                                                so are MRT's with the thermal s₂ = 1.63 (M4)
resolution_ra          ``n ≥ N_min(Ra)`` (warn): 32 up to 1e4, 64 at 1e5,       VERIFICATION.md (M3, P2): smallest of 32/64/128
                       128 at 1e6                                               with Nū within B2's stated accuracy
collision_verified     ok for every collision (MRT: s₂ = 1/τ since M3)          VERIFICATION.md (A1, A2; "MRT and A1"); thermal
                                                                                MRT runs at s₂ = 1.63 (M4, "MRT for thermal flow")
tau_g_positive         ``τ_g > 1/2`` (refuse)                                   [L4 eq. (2.51)]
tau_g_margin           ``τ_g − ½ ≥ 5e−4`` (refuse)                               stability map (scalar): stable at every tested
                                                                                margin ≥ 5e−4 for velocity components ≤ 0.3
cell_peclet            ``Pe_Δ = U_lat/D_lat ≤ 50`` (warn)                        VERIFICATION.md (A4 against Pe_Δ: no growth up
                                                                                to 50, the measured range; unmeasured above)
reaction_rate          ``k_lat ≤ 0.1`` (refuse)                                 **chosen** (PLAN.md §7); VERIFICATION.md reports
                                                                                the reaction–diffusion error against k_lat
rayleigh_supported     ``Ra ≤ 10⁶`` (refuse: "not supported")                    PLAN.md §7 (benchmark range)
grid_cells, steps      caps (refuse)                                            config (``limits.py``)
frames                 frames asked for ``<= multiphysics.frames.max`` (refuse)  config (``limits.py``; M4)
dimensions             ``nz = 1`` 2D; ``nz > 1`` 3D (Phase 2.1): flow and        capability matrix (PLAN.md §7; "3D as built")
                       thermal_flow, BGK or regularized (MRT refused)
reynolds_supported     ``Re ≤ 1000`` (refuse: "not supported")                  PLAN.md §7
=====================  =======================================================  ==============================================

**3D (nz > 1, Phase 2.1)** adds or replaces: ``tau_margin`` from the measured 3D map (``stability_map_3d.json``,
``bench/multiphysics/stability_map_3d.py``: lid-driven cube for flow, heated cube for thermal); ``cell_steps``
(``cells × max_steps ≤ multiphysics.max_cell_steps_3d``, refuse); ``verified_range_3d`` (warn outside the verified
3D benchmarks: Re = 100, Ra = 1e3…1e4); ``moving_wall_mass`` (warn: a moving wall whose bounce-back increments do
not cancel at some fluid node, so mass is not conserved there; ``scenario.py``). The 2D stability rows
(``stability_re_n``, ``stability_ra_n``, ``resolution_ra``) are 2D measurements and are not reported for 3D.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any, Final, Literal

from .errors import GuardRefused
from .limits import Limits
from .units import LatticeMapping, SpeciesMapping, ThermalMapping

Level = Literal["ok", "warn", "refuse"]

MAP_PATH: Final = Path(__file__).with_name("stability_map.json")
MAP_SOURCE: Final = "stability map (stability_map.json; VERIFICATION.md)"
TAU_UPPER_WARN: Final = 2.0
MACH_WARN: Final = 0.1
MACH_REFUSE: Final = 0.3
RE_SUPPORTED_MAX: Final = 1000.0
RA_SUPPORTED_MAX: Final = 1e6
#: Re and Ra are recomputed from ν (or κ) and come back off by round-off (Re = 1000 → 1000.0000000000001, M8):
#: the supported limits are compared with this relative tolerance.
LIMIT_RTOL: Final = 1e-9
#: Smallest cells-per-side n (of 32, 64, 128 tested) whose Nū lies within [B2]'s stated accuracy at each tabulated Ra
#: (VERIFICATION.md, M3, P2; the study's diffusive-scaling runs).
N_MIN_RA: Final[dict[float, int]] = {1e3: 32, 1e4: 32, 1e5: 64, 1e6: 128}
TAU_G_MARGIN_REFUSE: Final = 5e-4
#: The edge of the measured range: A4 (sine mode, one domain length) shows no error growth with the cell Péclet
#: number from 0.5 to 50 at N = 32 and 64 (VERIFICATION.md "M2"); above 50 the accuracy is unmeasured.
CELL_PECLET_WARN: Final = 50.0
K_LATTICE_REFUSE: Final = 0.1


@dataclass(frozen=True)
class GuardResult:
    name: str
    level: Level
    value: float | None
    limit: str
    source: str
    reason: str = ""
    fix: str = ""

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "level": self.level, "value": self.value, "limit": self.limit, "source": self.source, "reason": self.reason, "fix": self.fix}


# -- the measured stability map ------------------------------------------------------------


@cache
def stability_map() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(MAP_PATH.read_text(encoding="utf-8"))
    return data


def measured(kind: Literal["flow", "thermal"], collision: str) -> list[tuple[float, float]]:
    """``(N, largest stable Re or Ra)`` for each measured resolution, sorted by N."""
    rows = [r for r in stability_map()[kind] if r["collision"] == collision and r["max_stable"] is not None]
    return sorted((float(r["N"]), float(r["max_stable"])) for r in rows)


def tau_margin_floor(collision: str, kind: Literal["flow", "thermal"] = "flow") -> float:
    """The smallest ``τ − ½`` of any stable run in the ``kind`` map (lid cavity or heated cavity) for this collision.

    The two maps are kept apart: forced (lid) flows lose stability at a nearly N-independent τ − ½ (0.0127
    regularized, 0.060 BGK, 0.156 MRT at U_lat = 0.05), while the heated cavity stayed stable down to the
    smallest τ − ½ the sweep reached (4e−4)."""
    taus = [run["tau"] for r in stability_map()[kind] if r["collision"] == collision for run in r["runs"] if run["stable"]]
    return float(min(taus)) - 0.5


def limit_at(points: list[tuple[float, float]], n: float, *, log: bool = False) -> tuple[float, bool]:
    """The limit at resolution ``n``: linear interpolation between measured points (in log of the
    limit when ``log``), a least-squares line through all of them outside; ``(limit, extrapolated)``."""
    xs = [p[0] for p in points]
    ys = [math.log(p[1]) if log else p[1] for p in points]
    if xs[0] <= n <= xs[-1]:
        for (x0, y0), (x1, y1) in zip(zip(xs, ys, strict=True), zip(xs[1:], ys[1:], strict=True), strict=True):
            if x0 <= n <= x1:
                y = y0 + (y1 - y0) * (n - x0) / (x1 - x0) if x1 > x0 else y0
                break
        extrapolated = False
    else:
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        b = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx if sxx > 0 else 0.0
        y = my + b * (n - mx)
        extrapolated = True
    val = math.exp(y) if log else max(y, 0.0)
    return val, extrapolated


def re_max(collision: str, nodes: float) -> float:
    """The measured stability limit for this collision and resolution (stability map)."""
    return limit_at(measured("flow", collision), nodes)[0]


MAP3D_PATH: Final = Path(__file__).with_name("stability_map_3d.json")
MAP3D_SOURCE: Final = "3D stability map (stability_map_3d.json; VERIFICATION.md, 3D stability)"
#: The 3D benchmarks verified (VERIFICATION.md, "3D benchmarks"): outside them a 3D run is allowed but warned.
RE_VERIFIED_3D: Final = (100.0, 100.0)
RA_VERIFIED_3D: Final = (1e3, 1e4)


@cache
def stability_map_3d() -> dict[str, Any]:
    out: dict[str, Any] = json.loads(MAP3D_PATH.read_text(encoding="utf-8"))
    return out


def tau_margin_floor_3d(collision: str, kind: Literal["flow", "thermal"]) -> float:
    """The smallest ``τ − ½`` of any stable run of ``collision`` in the 3D map (lid cube for flow, heated cube for thermal)."""
    rows = stability_map_3d()[f"{kind}3d"]
    stable = [r["tau_margin"] for r in rows if r["collision"] == collision and r["stable"]]
    if not stable:
        raise RuntimeError(f"the 3D stability map has no stable {kind} run for {collision!r}")
    return float(min(stable))


def ra_max(collision: str, cells: float) -> float:
    """The measured Rayleigh limit with ``cells`` lattice spacings across the cavity (stability map)."""
    return limit_at(measured("thermal", collision), cells, log=True)[0]


# -- building blocks ---------------------------------------------------------------------


def _dimensions(nz: int) -> GuardResult:
    if nz != 1:
        return GuardResult("dimensions", "refuse", float(nz), "nz = 1", "PLAN.md §7 (capability matrix)", f"3D (nz = {nz}) is not supported: the solver is two-dimensional.", "set nz to 1")
    return GuardResult("dimensions", "ok", 1.0, "nz = 1", "PLAN.md §7 (capability matrix)")


def _tau_rows(tau: float, collision: str, fix: str, kind: Literal["flow", "thermal"] = "flow", three_d: bool = False) -> list[GuardResult]:
    out: list[GuardResult] = []
    if tau <= 0.5:
        out.append(GuardResult("tau_positive", "refuse", tau, "tau > 0.5", "L1 (nu = (2 tau - 1)/6); L2 eq. (5.16)", f"tau = {tau:.6g} gives a viscosity <= 0.", fix))
    else:
        out.append(GuardResult("tau_positive", "ok", tau, "tau > 0.5", "L1 (nu = (2 tau - 1)/6); L2 eq. (5.16)"))
    margin = tau - 0.5
    if three_d:
        floor = tau_margin_floor_3d(collision, kind)
        src = f"{MAP3D_SOURCE}: smallest stable tau - 0.5 for {collision} in the {'lid-cube' if kind == 'flow' else 'heated-cube'} map = {floor:.4g}"
    else:
        floor = tau_margin_floor(collision, kind)
        src = f"{MAP_SOURCE}: smallest stable tau - 0.5 for {collision} in the {'lid-cavity' if kind == 'flow' else 'heated-cavity'} map = {floor:.4g}"
    if margin < floor:
        out.append(GuardResult("tau_margin", "refuse", margin, f"tau - 0.5 >= {floor:.4g}", src, f"tau - 0.5 = {margin:.3g} is below every stable run measured for {collision}.", fix))
    elif margin < 2.0 * floor:
        out.append(GuardResult("tau_margin", "warn", margin, f"tau - 0.5 >= {2 * floor:.4g} recommended", src, f"tau - 0.5 = {margin:.3g} is within 2x of the smallest stable margin measured.", fix))
    else:
        out.append(GuardResult("tau_margin", "ok", margin, f"tau - 0.5 >= {2 * floor:.4g}", src))
    if tau > TAU_UPPER_WARN:
        out.append(GuardResult("tau_upper", "warn", tau, f"tau <= {TAU_UPPER_WARN}", "chosen (PLAN.md §7; test A1)", f"tau = {tau:.3g}: the bounce-back wall position error grows with tau.", "raise U_lat or lower the resolution N"))
    else:
        out.append(GuardResult("tau_upper", "ok", tau, f"tau <= {TAU_UPPER_WARN}", "chosen (PLAN.md §7; test A1)"))
    return out


def _mach(ma: float) -> GuardResult:
    src = "chosen (PLAN.md §7); error O(Ma^2), L4 eq. (2.81); test A2-Ma"
    if ma > MACH_REFUSE:
        return GuardResult("mach", "refuse", ma, f"Ma <= {MACH_REFUSE}", src, f"Ma = {ma:.3g}: compressibility errors dominate.", "lower U_lat (more steps)")
    if ma > MACH_WARN:
        return GuardResult("mach", "warn", ma, f"Ma <= {MACH_WARN} recommended", src, f"Ma = {ma:.3g}: expect compressibility error.", "lower U_lat (more steps)")
    return GuardResult("mach", "ok", ma, f"Ma <= {MACH_WARN}", src)


def _collision_verified(collision: str) -> GuardResult:
    """Every collision passes A1 and A2 at order 2 (MRT since its energy rate became s₂ = 1/τ, Phase 2.0 M3).

    Stability differs by collision; the stability guards use each collision's own measured map."""
    del collision
    return GuardResult("collision_verified", "ok", None, "order 2 on A1 and A2", "VERIFICATION.md (A1, A2; MRT and A1)")


def _stability(kind: Literal["flow", "thermal"], collision: str, value: float, n: float, u_lattice: float, extra_note: str = "") -> GuardResult:
    sym = "Re" if kind == "flow" else "Ra"
    name = "stability_re_n" if kind == "flow" else "stability_ra_n"
    points = measured(kind, collision)
    limit, extrapolated = limit_at(points, n, log=kind == "thermal")
    u_map = 0.05
    src = f"{MAP_SOURCE}: {'lid-driven cavity' if kind == 'flow' else 'heated cavity, Pr = 0.71'}, U_lat = {u_map}, {collision}, N = {', '.join(f'{p[0]:g}' for p in points)}"
    rule = f"{sym} <= {limit:.4g} at N = {n:g}"
    if value > limit:
        better = " or switch to the regularized collision" if collision != "regularized" else ""
        return GuardResult(name, "refuse", value, rule, src, f"{sym} = {value:g} exceeds the measured stability limit {limit:.4g} for {collision} at N = {n:g}.", f"raise the resolution N{better}, or lower {sym}")
    notes = []
    if extrapolated:
        notes.append(f"N = {n:g} is outside the measured N = {points[0][0]:g}…{points[-1][0]:g}; the limit is extrapolated")
    if u_lattice > u_map * (1 + 1e-9):
        notes.append(f"the map was measured at U_lat = {u_map}; at U_lat = {u_lattice:g} the limit is unmeasured")
    if extra_note:
        notes.append(extra_note)
    if notes:
        return GuardResult(name, "warn", value, rule, src, "; ".join(notes) + ".", f"use N within {points[0][0]:g}…{points[-1][0]:g} and U_lat <= {u_map}")
    return GuardResult(name, "ok", value, rule, src)


def fitting_grid(nx: int, ny: int, nz: int, max_cells: int) -> tuple[int, int]:
    """The largest ``nx' x ny'`` with the same aspect ratio whose cells fit ``max_cells`` (a fix's concrete grid)."""
    scale = math.sqrt(max_cells / max(1, nx * ny * nz))
    a, b = max(1, math.floor(nx * scale)), max(1, math.floor(ny * scale))
    while a * b * nz > max_cells and (a > 1 or b > 1):
        if a >= b:
            a -= 1
        else:
            b -= 1
    return a, b


def _caps(nx: int, ny: int, nz: int, steps: int, limits: Limits, frames: int | None = None) -> list[GuardResult]:
    """The size caps: the server's, narrowed by the plan's perks (``limits.for_plan``). A refusal by a cap the
    plan set names the plan and offers the upgrade as well as the smaller request."""
    out: list[GuardResult] = []
    cells = nx * ny * nz
    by_plan = {cap: cap in limits.plan_caps for cap in ("max_grid_cells", "max_steps", "max_frames")}
    whose = {cap: (f"the {limits.plan} plan's limit" if by_plan[cap] else "the limit") for cap in by_plan}
    upgrade = {cap: ("upgrade the plan, or " if by_plan[cap] else "") for cap in by_plan}
    src = limits.source_of
    rule = f"cells <= {limits.max_grid_cells}"
    if cells > limits.max_grid_cells:
        a, b = fitting_grid(nx, ny, nz, limits.max_grid_cells)
        out.append(GuardResult("grid_cells", "refuse", float(cells), rule, src("max_grid_cells"), f"{nx} x {ny} x {nz} = {cells} cells exceeds {whose['max_grid_cells']} of {limits.max_grid_cells}.", f"{upgrade['max_grid_cells']}use a smaller grid: at most {limits.max_grid_cells} cells (nx = {a}, ny = {b} keeps the aspect ratio)"))
    else:
        out.append(GuardResult("grid_cells", "ok", float(cells), rule, src("max_grid_cells")))
    rule = f"steps <= {limits.max_steps}"
    if steps > limits.max_steps:
        out.append(GuardResult("steps", "refuse", float(steps), rule, src("max_steps"), f"{steps} steps exceeds {whose['max_steps']} of {limits.max_steps}.", f"{upgrade['max_steps']}use fewer steps: max_steps at most {limits.max_steps}; the run stops early at steady state"))
    else:
        out.append(GuardResult("steps", "ok", float(steps), rule, src("max_steps")))
    n = limits.default_frames if frames is None else frames
    rule = f"frames <= {limits.max_frames}"
    if n > limits.max_frames:
        out.append(GuardResult("frames", "refuse", float(n), rule, src("max_frames"), f"{n} frames exceeds {whose['max_frames']} of {limits.max_frames} stored frames per run.", f"{upgrade['max_frames']}ask for at most {limits.max_frames} frames; they are spread evenly over the run"))
    else:
        out.append(GuardResult("frames", "ok", float(n), rule, src("max_frames")))
    return out


def _scalar_rows(tau_g: float, fix: str) -> list[GuardResult]:
    out: list[GuardResult] = []
    if tau_g <= 0.5:
        out.append(GuardResult("tau_g_positive", "refuse", tau_g, "tau_g > 0.5", "L4 eq. (2.51)", f"tau_g = {tau_g:.6g} gives a diffusivity <= 0.", fix))
    else:
        out.append(GuardResult("tau_g_positive", "ok", tau_g, "tau_g > 0.5", "L4 eq. (2.51)"))
    margin = tau_g - 0.5
    src = f"{MAP_SOURCE} (scalar: stable at every margin >= {TAU_G_MARGIN_REFUSE:g} tested)"
    if margin < TAU_G_MARGIN_REFUSE:
        out.append(GuardResult("tau_g_margin", "refuse", margin, f"tau_g - 0.5 >= {TAU_G_MARGIN_REFUSE:g}", src, f"tau_g - 0.5 = {margin:.3g} is below the smallest margin measured.", fix))
    else:
        out.append(GuardResult("tau_g_margin", "ok", margin, f"tau_g - 0.5 >= {TAU_G_MARGIN_REFUSE:g}", src))
    return out


# -- per module --------------------------------------------------------------------------


def _dimensions_3d(nz: int, collision: str, module: str) -> list[GuardResult]:
    src = "PLAN.md §7 (capability matrix); 3D as built (Phase 2.1)"
    out = [GuardResult("dimensions", "ok", float(nz), "nz = 1 (2D) or nz > 1 (3D: D3Q19 flow, D3Q7 scalar)", src)]
    if collision == "mrt":
        out.append(GuardResult("collision_3d", "refuse", None, "BGK or regularized in 3D", src, "the MRT collision is the D2Q9 model of [L2]; it is not built for D3Q19.", "set collision to 'regularized' (the default) or 'bgk'"))
    else:
        out.append(GuardResult("collision_3d", "ok", None, "BGK or regularized in 3D", src))
    del module
    return out


def _cell_steps(nx: int, ny: int, nz: int, steps: int, limits: Limits) -> GuardResult:
    work = float(nx * ny * nz) * float(steps)
    cap = limits.max_cell_steps_3d
    rule = f"cells x max_steps <= {cap:.4g}"
    src = f"{limits.source} (max_cell_steps_3d)"
    if work > cap:
        fit = max(1, cap // (nx * ny * nz))
        return GuardResult("cell_steps", "refuse", work, rule, src, f"{nx} x {ny} x {nz} cells x {steps} steps = {work:.3g} node updates exceeds the 3D limit of {cap:.3g}.", f"lower max_steps to at most {fit} (the run stops early at steady state), or use a smaller grid")
    return GuardResult("cell_steps", "ok", work, rule, src)


def _verified_3d(name: str, value: float, rng: tuple[float, float]) -> GuardResult:
    src = "VERIFICATION.md (3D benchmarks)"
    rule = f"{name} within {rng[0]:g}…{rng[1]:g} (the verified 3D benchmarks)"
    if not rng[0] * (1 - LIMIT_RTOL) <= value <= rng[1] * (1 + LIMIT_RTOL):
        return GuardResult("verified_range_3d", "warn", value, rule, src, f"{name} = {value:g} is outside the range the 3D solver was checked against a benchmark ({rng[0]:g}…{rng[1]:g}); the run is allowed, its accuracy is unverified.", "compare with a finer grid, or stay in the verified range")
    return GuardResult("verified_range_3d", "ok", value, rule, src)


def check_flow(mapping: LatticeMapping, *, collision: str, nx: int, ny: int, nz: int, steps: int, limits: Limits, frames: int | None = None) -> list[GuardResult]:
    """Every flow guard's result, in a fixed order. Use ``enforce`` to raise on a refusal."""
    if nz > 1:
        return _check_flow_3d(mapping, collision=collision, nx=nx, ny=ny, nz=nz, steps=steps, limits=limits, frames=frames)
    out = [_dimensions(nz)]
    re = mapping.reynolds
    if re > RE_SUPPORTED_MAX * (1 + LIMIT_RTOL):
        out.append(GuardResult("reynolds_supported", "refuse", re, f"Re <= {RE_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported)", f"Re = {re:g} is not supported: only laminar flow up to Re = {RE_SUPPORTED_MAX:g} is.", "lower Re to 1000 or below"))
    else:
        out.append(GuardResult("reynolds_supported", "ok", re, f"Re <= {RE_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported)"))
    out += _tau_rows(mapping.tau, collision, "raise the resolution N, lower the lattice velocity U_lat, or lower Re")
    out.append(_mach(mapping.mach))
    out.append(_stability("flow", collision, re, mapping.nodes, mapping.u_lattice))
    out.append(_collision_verified(collision))
    out += _caps(nx, ny, nz, steps, limits, frames)
    return _concrete_flow_fix(out, mapping, collision, nx, ny, nz, limits)


#: The finest resolution a fix searches for the smallest one that passes (chosen: four times the 1024 grid cap).
_N_SEARCH_MAX: Final = 4096


def _scaled_grid(dims: tuple[int, ...], k: float) -> tuple[int, ...]:
    """The grid whose spacing is ``1/k`` of this one's, same physical size (dx = length / (nx - 1))."""
    return tuple(math.ceil((d - 1) * k) + 1 if d > 1 else d for d in dims)


def _concrete_flow_fix(out: list[GuardResult], mapping: LatticeMapping, collision: str, nx: int, ny: int, nz: int, limits: Limits, three_d: bool = False) -> list[GuardResult]:
    """Give a ``tau_margin`` or ``stability_re_n`` refusal a fix with computed values (live gpt-oss quoted a grid of
    its own, "nx = 64, ny = 63", that no tool gave; AGENT_EVALS.md): the smallest N that passes both guards at this
    Re and U_lat, the grid that gives it at this geometry, and the largest Re that passes at this N.

    Both guards loosen as N grows (τ − ½ = 3 U_lat (N − 1) / Re; the measured limit rises with N), so the search
    is a scan upwards. Lowering U_lat (the generic fix) lowers τ − ½ further, so the computed fix leaves it out.
    In 3D only ``tau_margin`` applies (its floor from the 3D map; there is no 3D Re-by-N map), and nz scales too."""
    names = ("tau_margin",) if three_d else ("tau_margin", "stability_re_n")
    if not any(g.name in names and g.level == "refuse" for g in out):
        return out
    re, n = mapping.reynolds, mapping.nodes
    floor = tau_margin_floor_3d(collision, "flow") if three_d else tau_margin_floor(collision)

    def passes(nodes: float) -> bool:
        return replace(mapping, nodes=nodes).tau - 0.5 >= floor and (three_d or not re > re_max(collision, nodes))

    re_ok = floor_re(mapping, floor) if three_d else min(re_max(collision, n), floor_re(mapping, floor))
    n_min = next((m for m in range(math.floor(n) + 1, _N_SEARCH_MAX + 1) if passes(float(m))), None)
    parts = []
    if n_min is not None:
        dims = _scaled_grid((nx, ny, nz) if three_d else (nx, ny), (n_min - 1) / (n - 1))
        grid = ", ".join(f"{a} = {d}" for a, d in zip(("nx", "ny", "nz"), dims, strict=False)) + " at this geometry"
        if math.prod(dims) * (1 if three_d else nz) > limits.max_grid_cells:
            grid += f", above the {limits.max_grid_cells} cells allowed, so lower Re instead"
        parts.append(f"raise the resolution N to {n_min} or more ({grid})")
    parts.append(f"lower Re to {re_ok:.4g} or below at N = {n:g}")
    if collision != "regularized":
        parts.append("switch to the regularized collision (its measured limits are higher)")
    fix = ", or ".join(parts)
    return [replace(g, fix=fix) if g.name in names and g.level == "refuse" else g for g in out]


def floor_re(mapping: LatticeMapping, floor: float) -> float:
    """The largest Re whose τ − ½ at this N and U_lat is still ``floor``: τ − ½ = 3 ν_lat and ν_lat ∝ 1/Re."""
    return mapping.reynolds * (mapping.tau - 0.5) / floor


def frames_3d(frames: int | None, cells: int, limits: Limits) -> int:
    """The frames a 3D run keeps: the asked number, or the default reduced to fit ``max_cell_frames_3d``."""
    if frames is not None:
        return frames
    return max(1, min(limits.default_frames, limits.max_cell_frames_3d // max(1, cells)))


def _cell_frames(nx: int, ny: int, nz: int, frames: int | None, limits: Limits) -> GuardResult:
    cells = nx * ny * nz
    n = frames_3d(frames, cells, limits)
    cap = limits.max_cell_frames_3d
    rule = f"frames x cells <= {cap}"
    src = f"{limits.source} (frames.max_cell_frames_3d)"
    if n * cells > cap:
        return GuardResult("cell_frames", "refuse", float(n * cells), rule, src, f"{n} frames of {cells} cells = {n * cells} stored values per field exceeds the 3D limit of {cap}.", f"ask for at most {max(1, cap // cells)} frames (frames), or use a smaller grid")
    return GuardResult("cell_frames", "ok", float(n * cells), rule, src)


def _check_flow_3d(mapping: LatticeMapping, *, collision: str, nx: int, ny: int, nz: int, steps: int, limits: Limits, frames: int | None) -> list[GuardResult]:
    out = _dimensions_3d(nz, collision, "flow")
    re = mapping.reynolds
    if re > RE_SUPPORTED_MAX * (1 + LIMIT_RTOL):
        out.append(GuardResult("reynolds_supported", "refuse", re, f"Re <= {RE_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported)", f"Re = {re:g} is not supported: only laminar flow up to Re = {RE_SUPPORTED_MAX:g} is.", "lower Re to 1000 or below"))
    else:
        out.append(GuardResult("reynolds_supported", "ok", re, f"Re <= {RE_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported)"))
    col = collision if collision != "mrt" else "regularized"
    out += _tau_rows(mapping.tau, col, "raise the resolution N, lower the lattice velocity U_lat, or lower Re", "flow", three_d=True)
    out.append(_mach(mapping.mach))
    out.append(_verified_3d("Re", re, RE_VERIFIED_3D))
    out += _caps(nx, ny, nz, steps, limits, frames_3d(frames, nx * ny * nz, limits))
    out.append(_cell_steps(nx, ny, nz, steps, limits))
    out.append(_cell_frames(nx, ny, nz, frames, limits))
    return _concrete_flow_fix(out, mapping, col, nx, ny, nz, limits, three_d=True)


def _check_thermal_3d(mapping: ThermalMapping, *, collision: str, nx: int, ny: int, nz: int, steps: int, limits: Limits, frames: int | None) -> list[GuardResult]:
    out = _dimensions_3d(nz, collision, "thermal_flow")
    ra = mapping.rayleigh
    if ra > RA_SUPPORTED_MAX * (1 + LIMIT_RTOL):
        out.append(GuardResult("rayleigh_supported", "refuse", ra, f"Ra <= {RA_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported: steady laminar range of B2)", f"Ra = {ra:g} is not supported: steady laminar natural convection is claimed up to Ra = 1e6 only.", "lower Ra to 1e6 or below"))
    else:
        out.append(GuardResult("rayleigh_supported", "ok", ra, f"Ra <= {RA_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported: steady laminar range of B2)"))
    fix = "raise the resolution N or lower Ra"
    col = collision if collision != "mrt" else "regularized"
    out += _tau_rows(mapping.tau, col, fix, "thermal", three_d=True)
    out += _scalar_rows(mapping.tau_g, fix)
    out.append(_mach(mapping.mach))
    out.append(_verified_3d("Ra", ra, RA_VERIFIED_3D))
    out += _caps(nx, ny, nz, steps, limits, frames_3d(frames, nx * ny * nz, limits))
    out.append(_cell_steps(nx, ny, nz, steps, limits))
    out.append(_cell_frames(nx, ny, nz, frames, limits))
    return out


def check_thermal(mapping: ThermalMapping, *, collision: str, nx: int, ny: int, nz: int, steps: int, limits: Limits, frames: int | None = None) -> list[GuardResult]:
    """The natural-convection guards: flow τ and Mach (with U_b), Ra support and stability, τ_g."""
    if nz > 1:
        return _check_thermal_3d(mapping, collision=collision, nx=nx, ny=ny, nz=nz, steps=steps, limits=limits, frames=frames)
    out = [_dimensions(nz)]
    ra = mapping.rayleigh
    if ra > RA_SUPPORTED_MAX * (1 + LIMIT_RTOL):
        out.append(GuardResult("rayleigh_supported", "refuse", ra, f"Ra <= {RA_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported: steady laminar range of B2)", f"Ra = {ra:g} is not supported: steady laminar natural convection is claimed up to Ra = 1e6 only.", "lower Ra to 1e6 or below"))
    else:
        out.append(GuardResult("rayleigh_supported", "ok", ra, f"Ra <= {RA_SUPPORTED_MAX:g}", "PLAN.md §7 (unsupported: steady laminar range of B2)"))
    fix = "raise the resolution N or lower Ra"
    out += _tau_rows(mapping.tau, collision, fix, "thermal")
    out += _scalar_rows(mapping.tau_g, fix)
    out.append(_mach(mapping.mach))
    note = f"the map was measured at Pr = 0.71; Pr = {mapping.prandtl:g} is unmeasured" if not math.isclose(mapping.prandtl, 0.71, rel_tol=1e-6) else ""
    out.append(_stability("thermal", collision, ra, mapping.l_lattice, mapping.u_lattice, note))
    out.append(_resolution_ra(ra, mapping.l_lattice))
    out.append(_collision_verified(collision))
    out += _caps(nx, ny, nz, steps, limits, frames)
    return out


def _resolution_ra(ra: float, n: float) -> GuardResult:
    """PLAN.md §7 "resolution vs Ra" (warn): n below the smallest grid whose Nū met [B2]'s accuracy in the M3 study,
    taking the requirement of the next tabulated Ra at or above this one."""
    src = "VERIFICATION.md (M3, P2: smallest n with |Nu - B2| within B2's stated accuracy)"
    above = [r for r in sorted(N_MIN_RA) if r >= ra * (1 - 1e-9)]
    if not above:
        return GuardResult("resolution_ra", "ok", n, "Ra above the tabulated range (refused elsewhere)", src)
    need = N_MIN_RA[above[0]]
    if n < need:
        return GuardResult("resolution_ra", "warn", n, f"n >= {need} at Ra <= {above[0]:g}", src, f"n = {n:g} cells across the cavity is below the {need} needed at Ra <= {above[0]:g} for Nu within B2's stated accuracy.", f"raise the resolution to n >= {need}")
    return GuardResult("resolution_ra", "ok", n, f"n >= {need} at Ra <= {above[0]:g}", src)


def check_species(mapping: SpeciesMapping, *, collision: str, nx: int, ny: int, nz: int, steps: int, limits: Limits, frames: int | None = None) -> list[GuardResult]:
    """The flow guards plus the species ones: τ_g, the cell Péclet number and the reaction rate per step."""
    out = check_flow(mapping.flow, collision=collision, nx=nx, ny=ny, nz=nz, steps=steps, limits=limits, frames=frames)
    out += _scalar_rows(mapping.tau_g, "raise the diffusivity (lower Sc) or the resolution N, or lower U_lat")
    pe = mapping.cell_peclet
    src = "VERIFICATION.md (M2, A4 error against the cell Peclet number)"
    if pe > CELL_PECLET_WARN:
        out.append(GuardResult("cell_peclet", "warn", pe, f"Pe_cell <= {CELL_PECLET_WARN:g}", src, f"Pe_cell = {pe:.3g} is above the measured range (A4 was checked up to {CELL_PECLET_WARN:g}); sharp fronts may be under-resolved.", "raise the resolution N or the diffusivity"))
    else:
        out.append(GuardResult("cell_peclet", "ok", pe, f"Pe_cell <= {CELL_PECLET_WARN:g}", src))
    k = mapping.k_lattice
    src_k = "chosen (PLAN.md §7); VERIFICATION.md (M2, reaction-diffusion error against k_lat)"
    if k > K_LATTICE_REFUSE:
        out.append(GuardResult("reaction_rate", "refuse", k, f"k_lat <= {K_LATTICE_REFUSE:g}", src_k, f"k_lat = {k:.3g}: more than a tenth of the species reacts in one step.", "lower U_lat (smaller steps) or raise the resolution N, or lower Da"))
    else:
        out.append(GuardResult("reaction_rate", "ok", k, f"k_lat <= {K_LATTICE_REFUSE:g}", src_k))
    return out


def enforce(results: list[GuardResult]) -> list[GuardResult]:
    """Raise ``GuardRefused`` if any result refuses; otherwise return the results."""
    if any(r.level == "refuse" for r in results):
        raise GuardRefused(results)
    return results
