"""Scenarios: the ``record`` a physics node receives, validated and turned into a solver.

Three modules (a subset of PLAN.md §16's ``Scenario`` schema):

* ``flow`` (``lbm_flow``, M1) — 2D laminar flow;
* ``thermal_flow`` (``lbm_thermal_flow``, M2) — natural convection: flow + temperature,
  Boussinesq two-way coupling (``coupling.py``). Closed or periodic domains only in M2
  (heated cavities, PROBLEMS.md P2/P4): inlets, outlets and moving walls are refused;
* ``species`` (``lbm_species``, M2) — flow + one species, advection–diffusion with a first-order
  sink, one-way coupled (PROBLEMS.md P3).

.. code-block:: json

    {"module": "flow",
     "grid": {"nx": 64, "ny": 18, "nz": 1, "length": {"value": 0.1, "unit": "m"}},
     "periodic": {"x": false, "y": false},
     "blocks": [
       {"type": "solid", "rect": [0, 0, 63, 0]},
       {"type": "solid", "rect": [0, 17, 63, 17]},
       {"type": "inlet", "rect": [0, 1, 0, 16], "velocity": {"value": 0.01, "unit": "m/s"},
        "direction": "+x", "profile": "parabolic"},
       {"type": "outlet", "rect": [63, 1, 63, 16]}],
     "parameters": {"Re": 20, "reference_length": {"value": 0.025, "unit": "m"},
                    "collision": "regularized", "max_steps": 20000, "steady_tolerance": 1e-8}}

* ``grid.length`` is the physical length of the x extent, node 0 to node nx − 1, so
  ``δx = length / (nx − 1)`` [L4 eq. (2.76)]. Cell ``[i, j]`` is node (x = i δx, y = j δx).
* Blocks: ``solid`` (no-slip by half-way bounce-back [L1]; adiabatic / zero species flux by
  scalar bounce-back); ``inlet`` (Zou–He velocity [L1 eqs. (17)–(18)], ``direction`` = the
  inward normal, ``profile`` uniform or parabolic ``u₀(1 − y²/L²)`` [L1 eq. (6)] with
  ``velocity`` the centreline value and the walls half a cell beyond the cells of
  ``profile_span: [s0, s1]`` along the edge (default: the block's own end cells), so several
  inlet blocks can share one parabola; in ``species`` an inlet also needs ``concentration``,
  imposed by anti-bounce-back [L9]); ``outlet`` (Zou–He pressure at ρ = 1 [L1 eqs. (22)–(23)];
  zero-gradient for the species); ``moving_wall`` (Zou–He velocity with a tangential
  ``velocity``; adiabatic for the species); ``heater`` and ``cooler`` (``thermal_flow``: solid
  with a ``temperature``, anti-bounce-back [L9]); ``emitter`` (``species``: solid with a
  ``concentration``). Cells come as ``cells: [[i, j], …]`` or ``rect: [i0, j0, i1, j1]`` (inclusive).
* Blocks may also come as a **block map** (``map: {legend, rows}``, M6; ``scenario_map.py``): rows of
  characters, top row first, one legend entry per block. The scenario builder writes this form.
* Every cell on an edge that is not periodic must belong to a block, so nothing is
  implicit. Inlets, outlets and moving walls lie on one domain edge.
* ``parameters`` (flow and species): ``Re`` and/or ``viscosity``; ``reference_length`` (default
  ``grid.length``) and ``reference_velocity`` (default: the fastest inlet or wall) define
  Re; ``u_lattice`` (default 0.05, chosen in PROBLEMS.md P1); ``collision``
  (``regularized`` default, ``bgk``, ``mrt``); ``equilibrium`` (``d2q9`` default, or
  ``d2q9i`` with BGK [L1 eq. (10)]); ``max_steps``; ``steady_tolerance`` (default 1e−8);
  ``check_every`` (default 100); ``frames`` (how many frames to store, default
  ``multiphysics.frames.default``, 0 = the final fields only; refused above ``multiphysics.frames.max``) and
  ``frame_every`` (the starting interval in steps, default ``multiphysics.frames.every``; it doubles whenever
  ``frames`` are kept, so they stay evenly spaced over a run of unknown length). Species adds ``Sc`` or ``diffusivity``; ``Da`` or ``rate``
  (default 0); ``damkohler_length`` (default ``grid.length``; Da = k L_Da/U [T2]);
  ``initial_concentration`` (default 0).
* ``parameters`` (thermal_flow): ``Ra`` and ``Pr`` (required); ``reference_length`` (default
  ``grid.length``: for a cavity give the distance between its walls); ``u_lattice`` (the lattice
  buoyancy velocity ``U_b = sqrt(gβΔT L)``, default 0.05, chosen); ``viscosity`` (optional:
  physical times and velocities in m/s are reported only with it; without it velocities are
  ``u L/κ`` and times the Fourier number); ``gravity`` (``-y`` default); ``initial_temperature``
  or ``initial_theta`` (default the mean of the hottest and coldest block, which is also T₀,
  PROBLEMS.md P2); ``collision``, ``max_steps``, ``steady_tolerance``, ``check_every``,
  ``frames``, ``frame_every`` as above.
* **Temperatures, physical or dimensionless.** Heaters and coolers carry either a physical
  ``temperature`` (all of them) or a dimensionless ``theta`` (all of them), with
  ``θ = (T − T_ref)/ΔT``. Physical block temperatures define ``T_ref`` (the coldest block) and
  ``ΔT`` (hottest − coldest), and the stored temperature field is ``T`` in K. With ``theta``
  blocks the field is ``theta`` (dimensionless) unless the parameters give both
  ``reference_temperature`` (T_ref, the temperature at θ = 0) and ``temperature_difference``
  (ΔT, in K or delta_degC; an offset unit such as degC is refused for a difference); then
  ``T = T_ref + θ ΔT`` in K. Nothing is labelled kelvin that was not given in kelvin.
* The fluid starts at rest with ρ = 1 (chosen).
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from .boundary import NORMALS, Side, ZouHe
from .collision import COLLISIONS, make_collision
from .coupling import Buoyancy, CoupledSolver
from .errors import ScenarioError
from .guards import GuardResult, check_flow, check_species, check_thermal, enforce
from .limits import Limits
from .scalar import ScalarEdge, ScalarSolver
from .scenario_map import expand as expand_map
from .lattice3d import CS2_D3Q7
from .solver import FlowSolver, Grid
from .solver3d import Buoyancy3D, Collision3D, CoupledSolver3D, FlowSolver3D, ScalarSolver3D
from .units import LatticeMapping, SpeciesMapping, ThermalMapping, flow_mapping, species_mapping, thermal_mapping, to_si
from .version import SOLVER_VERSION, SOLVER_VERSION_3D

MODULES: Final = ("flow", "thermal_flow", "species")
BLOCK_TYPES: Final[dict[str, tuple[str, ...]]] = {
    "flow": ("solid", "inlet", "outlet", "moving_wall"),
    "thermal_flow": ("solid", "heater", "cooler"),
    "species": ("solid", "inlet", "outlet", "moving_wall", "emitter"),
}
ALL_BLOCK_TYPES: Final = ("solid", "inlet", "outlet", "moving_wall", "heater", "cooler", "emitter")
#: Block types per module in 3D (nz > 1; Phase 2.1): closed or periodic boxes only. Inlets and outlets need a 3D
#: velocity/pressure boundary that is not built (register X25); the species module is 2D only.
BLOCK_TYPES_3D: Final[dict[str, tuple[str, ...]]] = {"flow": ("solid", "moving_wall"), "thermal_flow": ("solid", "heater", "cooler")}
#: Depth range: nz = 1 is 2D; 3D needs at least 3 layers (a wall, fluid, a wall).
NZ_RANGE: Final = (3, 1024)
_DIRECTIONS_3D: Final = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0), "+z": (0, 0, 1), "-z": (0, 0, -1)}
#: The six domain faces in 3D: name -> (axis, which end), axis 0 = x, 1 = y, 2 = z.
_FACES: Final = {"left": (0, 0), "right": (0, 1), "bottom": (1, 0), "top": (1, 1), "front": (2, 0), "back": (2, 1)}
MAX_BLOCKS: Final = 256
MAX_BLOCK_CELLS: Final = 65536
GRID_RANGE: Final = (8, 1024)
U_LATTICE_DEFAULT: Final = 0.05
U_BUOYANCY_DEFAULT: Final = 0.05
STEADY_TOL_RANGE: Final = (1e-12, 1e-4)
#: Start-up ramp length per node along x when the scenario has a pressure outlet (chosen: 60, the ratio measured
#: to suppress the outlet's period-2 mode 3000-fold on the M1 channel; VERIFICATION.md, M3, P3).
RAMP_PER_NODE: Final = 60
_DIRECTIONS: Final = {"+x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "-y": (0, -1)}
_SOLID_TYPES: Final = ("solid", "heater", "cooler", "emitter")


@dataclass
class FlowBlock:
    type: str
    cells: NDArray[np.intp]  # (n, 2): i, j
    side: Side | None = None
    speed: float = 0.0  # SI, m/s
    direction: tuple[int, int] = (0, 0)
    profile: str = "uniform"
    span: tuple[int, int] | None = None
    value: float | None = None  # SI temperature (K), θ (``dimensionless``) or concentration (mol/m³) of the block
    dimensionless: bool = False  # a heater/cooler given as ``theta``
    #: 3D: the inclusive layer range k0…k1 the block's footprint is extruded over ((0, 0) in 2D).
    zr: tuple[int, int] = (0, 0)
    #: 3D moving wall: its velocity direction (x, y, z) and the domain face it lies on.
    direction3: tuple[int, int, int] = (0, 0, 0)
    face: str | None = None


@dataclass
class _Geometry:
    nx: int
    ny: int
    nz: int
    length: float
    periodic: tuple[bool, bool]
    blocks: list[FlowBlock]
    periodic_z: bool = False


@dataclass
class FlowScenario:
    """A validated flow or species scenario; ``solver()`` builds what it describes."""

    record: dict[str, Any]
    nx: int
    ny: int
    nz: int
    length: float
    periodic: tuple[bool, bool]
    blocks: list[FlowBlock]
    mapping: LatticeMapping
    collision: str
    incompressible: bool
    max_steps: int
    steady_tolerance: float
    check_every: int
    guards: list[GuardResult] = field(default_factory=list)
    module: str = "flow"
    species: SpeciesMapping | None = None
    c_ref: float = 1.0  # mol/m³: the species is solved as c / c_ref
    c_initial: float = 0.0
    frames: int | None = None  # frames to keep (None = the configured default; 0 = final fields only)
    frame_every: int | None = None  # starting frame interval in steps (None = the configured default)
    periodic_z: bool = False

    @property
    def sha256(self) -> str:
        """Content hash of the scenario and the solver version (the cache identity)."""
        return _sha(self.record, self.nz)

    @property
    def is3d(self) -> bool:
        return self.nz > 1

    @property
    def grid(self) -> Grid:
        return Grid(self.nx, self.ny, self.nz)

    def solid(self) -> NDArray[np.bool_]:
        if self.nz > 1:
            return _solid(self.blocks, (self.nz, self.ny, self.nx), types=(*_SOLID_TYPES, "moving_wall"))
        return _solid(self.blocks, (self.nz, self.ny, self.nx))

    def wall_velocity(self) -> NDArray[np.float64]:
        """3D: the lattice velocity (3, nz, ny, nx) of every moving-wall cell, zero elsewhere."""
        out = np.zeros((3, self.nz, self.ny, self.nx))
        for b in self.blocks:
            if b.type == "moving_wall":
                u = self.mapping.velocity_to_lattice(b.speed)
                for d in range(3):
                    if b.direction3[d]:
                        out[d, b.zr[0] : b.zr[1] + 1, b.cells[:, 1], b.cells[:, 0]] = u * b.direction3[d]
        return out

    def boundaries(self) -> list[ZouHe]:
        out: list[ZouHe] = []
        for b in self.blocks:
            if b.type in _SOLID_TYPES:
                continue
            assert b.side is not None
            i, j = b.cells[:, 0], b.cells[:, 1]
            index = (np.zeros_like(i), j, i)
            if b.type == "outlet":
                out.append(ZouHe(b.side, index, "pressure", rho=np.ones(len(i)), incompressible=self.incompressible))
                continue
            u = self.mapping.velocity_to_lattice(b.speed)
            amp = np.full(len(i), u)
            if b.profile == "parabolic":
                # Poiseuille profile u₀(1 − y²/L²) [L1 eq. (6)]: the walls are half a cell beyond the span's end cells.
                s = j if b.side in ("left", "right") else i
                lo, hi = b.span if b.span is not None else (int(s.min()), int(s.max()))
                centre, half = (lo + hi) / 2.0, (hi - lo + 1) / 2.0
                amp = u * (1.0 - ((s - centre) / half) ** 2)
            dx, dy = b.direction
            out.append(ZouHe(b.side, index, "velocity", ux=amp * dx, uy=amp * dy, incompressible=self.incompressible))
        return out

    def solver(self) -> FlowSolver:
        if self.nz > 1:
            # D3Q19 (solver3d.py): moving walls are solid cells with the moving-wall bounce-back [L12 eq. (15)].
            return FlowSolver3D(self.grid, Collision3D(self.collision, self.mapping.tau), solid=self.solid(), wall_velocity=self.wall_velocity())  # type: ignore[return-value]
        s = FlowSolver(
            self.grid,
            make_collision(self.collision, self.mapping.tau, incompressible=self.incompressible),
            solid=self.solid(),
            boundaries=self.boundaries(),
            incompressible=self.incompressible,
        )
        if any(b.type == "outlet" for b in self.blocks):
            # A pressure outlet: ramp the imposed velocities up over RAMP_PER_NODE·nx steps (chosen; VERIFICATION.md M3, P3).
            s.ramp_steps = RAMP_PER_NODE * self.nx
        return s

    def coupled(self) -> CoupledSolver:
        """The flow and the species, one-way coupled (``species`` module only)."""
        sp = self.species
        if sp is None:
            raise ValueError("coupled() needs a species scenario")
        shape = (self.nz, self.ny, self.nx)
        wall_value, wall_block = _walls(self.blocks, shape, scale=1.0 / self.c_ref)
        edges: list[ScalarEdge] = []
        for n, b in enumerate(self.blocks):
            if b.type in _SOLID_TYPES:
                continue
            idx = (np.zeros_like(b.cells[:, 0]), b.cells[:, 1], b.cells[:, 0])
            if b.type == "inlet":
                edges.append(ScalarEdge(idx, "dirichlet", value=(b.value or 0.0) / self.c_ref, block=n))
            elif b.type == "outlet":
                edges.append(ScalarEdge(idx, "outflow", block=n))
            else:
                edges.append(ScalarEdge(idx, "adiabatic", block=n))
        scalar = ScalarSolver(
            self.grid,
            sp.tau_g,
            solid=self.solid(),
            wall_value=wall_value,
            wall_block=wall_block,
            edges=edges,
            periodic=self.periodic,
            decay=sp.k_lattice,
            phi0=self.c_initial / self.c_ref,
        )
        return CoupledSolver(self.solver(), scalar, buoyancy=None, scalar_name="c")


@dataclass
class ThermalScenario:
    """A validated natural-convection scenario; ``coupled()`` builds the flow + temperature solver."""

    record: dict[str, Any]
    nx: int
    ny: int
    nz: int
    length: float
    periodic: tuple[bool, bool]
    blocks: list[FlowBlock]
    mapping: ThermalMapping
    collision: str
    gravity: tuple[int, int]
    t_cold: float  # the coldest block: K (temperature blocks) or θ (theta blocks)
    t_hot: float  # the hottest block, in the same unit
    theta_initial: float
    max_steps: int
    steady_tolerance: float
    check_every: int
    guards: list[GuardResult] = field(default_factory=list)
    module: str = "thermal_flow"
    frames: int | None = None
    frame_every: int | None = None
    #: True when the blocks carry dimensionless ``theta`` values instead of temperatures.
    theta_blocks: bool = False
    #: T_ref (K, the temperature at θ = 0) and ΔT (K); None when no physical temperature was given.
    t_ref: float | None = None
    delta_t: float | None = None
    periodic_z: bool = False
    gravity3: tuple[int, int, int] = (0, -1, 0)

    @property
    def sha256(self) -> str:
        return _sha(self.record, self.nz)

    @property
    def is3d(self) -> bool:
        return self.nz > 1

    @property
    def grid(self) -> Grid:
        return Grid(self.nx, self.ny, self.nz)

    @property
    def physical(self) -> bool:
        """Were physical temperatures given (so θ converts to kelvin)?"""
        return self.t_ref is not None and self.delta_t is not None

    def theta(self, value: float) -> float:
        """A block value as θ: ``θ = (T − T_c)/(T_h − T_c)`` for temperatures (PROBLEMS.md P2); θ itself for theta blocks."""
        if self.theta_blocks:
            return value
        return (value - self.t_cold) / (self.t_hot - self.t_cold)

    @property
    def theta_reference(self) -> float:
        """θ₀ of the Boussinesq force: the mean of the hottest and coldest block (PROBLEMS.md P2, chosen)."""
        return 0.5 * (self.theta(self.t_cold) + self.theta(self.t_hot))

    def temperature(self, theta: Any) -> Any:
        """``T = T_ref + θ ΔT`` in K; only for a scenario with physical temperatures."""
        if self.t_ref is None or self.delta_t is None:
            raise ValueError("this scenario has no physical temperatures (no T_ref and ΔT): its temperature field is θ")
        return self.t_ref + theta * self.delta_t

    def solid(self) -> NDArray[np.bool_]:
        return _solid(self.blocks, (self.nz, self.ny, self.nx))

    def coupled(self) -> CoupledSolver:
        m = self.mapping
        shape = (self.nz, self.ny, self.nx)
        solid = self.solid()
        wall_value, wall_block = _walls(self.blocks, shape, scale=1.0, convert=self.theta)
        if self.nz > 1:
            # D3Q19 flow + D3Q7 temperature (solver3d.py); τ_g with the D3Q7 c_s² = 1/4 (m.scalar_cs2).
            flow3 = FlowSolver3D(self.grid, Collision3D(self.collision, m.tau), solid=solid)
            scalar3 = ScalarSolver3D(self.grid, m.tau_g, solid=solid, wall_value=wall_value, wall_block=wall_block, phi0=self.theta_initial)
            g3 = (float(self.gravity3[0]), float(self.gravity3[1]), float(self.gravity3[2]))
            return CoupledSolver3D(flow3, scalar3, buoyancy=Buoyancy3D(m.gbeta_dt_lattice, self.theta_reference, g3), scalar_name="T")  # type: ignore[return-value]
        flow = FlowSolver(self.grid, make_collision(self.collision, m.tau, thermal=True), solid=solid)
        scalar = ScalarSolver(self.grid, m.tau_g, solid=solid, wall_value=wall_value, wall_block=wall_block, periodic=self.periodic, phi0=self.theta_initial)
        g = (float(self.gravity[0]), float(self.gravity[1]))
        # T₀ is the mean of T_h and T_c (PROBLEMS.md P2, chosen): θ₀ = 1/2 for temperature blocks.
        return CoupledSolver(flow, scalar, buoyancy=Buoyancy(m.gbeta_dt_lattice, self.theta_reference, g), scalar_name="T")


def _sha(record: dict[str, Any], nz: int = 1) -> str:
    text = json.dumps({"scenario": record, "solver": SOLVER_VERSION if nz == 1 else SOLVER_VERSION_3D}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _solid(blocks: list[FlowBlock], shape: tuple[int, int, int], types: tuple[str, ...] = _SOLID_TYPES) -> NDArray[np.bool_]:
    mask = np.zeros(shape, dtype=bool)
    for b in blocks:
        if b.type in types:
            mask[b.zr[0] : b.zr[1] + 1, b.cells[:, 1], b.cells[:, 0]] = True
    return mask


def _walls(blocks: list[FlowBlock], shape: tuple[int, int, int], *, scale: float, convert: Any = None) -> tuple[NDArray[np.float64], NDArray[np.int64]]:
    """Wall values (NaN = adiabatic) and block ids on the solid cells of Dirichlet blocks."""
    value = np.full(shape, np.nan)
    block = np.full(shape, -1, dtype=np.int64)
    for n, b in enumerate(blocks):
        if b.type in ("heater", "cooler", "emitter"):
            assert b.value is not None
            v = convert(b.value) if convert is not None else b.value * scale
            value[b.zr[0] : b.zr[1] + 1, b.cells[:, 1], b.cells[:, 0]] = v
            block[b.zr[0] : b.zr[1] + 1, b.cells[:, 1], b.cells[:, 0]] = n
    return value, block


_COUNT_UNITS = (None, "", "1", "dimensionless")


def _int(value: Any, path: str, lo: int, hi: int | None = None) -> int:
    # A count written like a quantity ({"value": 2000, "unit": ""}) or as an integral float (2000.0) is the same
    # integer; anything with a real unit or a fractional part is still refused.
    if isinstance(value, dict) and set(value) <= {"value", "unit"} and value.get("unit") in _COUNT_UNITS:
        value = value.get("value")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScenarioError(path, f"expected an integer, got {value!r}")
    if value < lo or (hi is not None and value > hi):
        raise ScenarioError(path, f"must be between {lo} and {hi}" if hi is not None else f"must be at least {lo}", None)
    return value


def _number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not np.isfinite(value):
        raise ScenarioError(path, f"expected a finite number, got {value!r}")
    return float(value)


def _cells(block: dict[str, Any], path: str, nx: int, ny: int) -> NDArray[np.intp]:
    if ("cells" in block) == ("rect" in block):
        raise ScenarioError(path, "give exactly one of 'cells' or 'rect'")
    if "rect" in block:
        rect = block["rect"]
        if not isinstance(rect, list) or len(rect) != 4:
            raise ScenarioError(f"{path}.rect", "expected [i0, j0, i1, j1]")
        i0, j0, i1, j1 = (_int(v, f"{path}.rect", 0) for v in rect)
        if i1 < i0 or j1 < j0:
            raise ScenarioError(f"{path}.rect", "needs i0 <= i1 and j0 <= j1")
        if (i1 - i0 + 1) * (j1 - j0 + 1) > MAX_BLOCK_CELLS:
            raise ScenarioError(f"{path}.rect", f"covers more than {MAX_BLOCK_CELLS} cells")
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
        cells = np.stack([ii.ravel(), jj.ravel()], axis=1).astype(np.intp)
    elif isinstance(block["cells"], np.ndarray):  # a map's block (scenario_map.expand(as_arrays=True)): integers already
        cells = block["cells"]
        if cells.ndim != 2 or cells.shape[1] != 2 or not len(cells) or len(cells) > MAX_BLOCK_CELLS:
            raise ScenarioError(f"{path}.cells", f"expected 1 to {MAX_BLOCK_CELLS} cells, got {len(cells)}")
        cells = cells.astype(np.intp, copy=False)
    else:
        raw = block["cells"]
        if not isinstance(raw, list) or not raw or len(raw) > MAX_BLOCK_CELLS:
            raise ScenarioError(f"{path}.cells", f"expected 1 to {MAX_BLOCK_CELLS} [i, j] pairs")
        for c in raw:
            if not (isinstance(c, list) and len(c) == 2 and all(isinstance(v, int) and not isinstance(v, bool) for v in c)):
                raise ScenarioError(f"{path}.cells", f"each cell is [i, j] with integers, got {c!r}")
        cells = np.array(raw, dtype=np.intp)
    if (cells[:, 0] < 0).any() or (cells[:, 0] >= nx).any() or (cells[:, 1] < 0).any() or (cells[:, 1] >= ny).any():
        raise ScenarioError(path, f"a cell lies outside the {nx} x {ny} grid", "keep 0 <= i < nx and 0 <= j < ny")
    return cells


def _cell_list(cells: NDArray[np.intp]) -> list[tuple[int, int]]:
    return [(int(i), int(j)) for i, j in cells[:512]]


def _side(cells: NDArray[np.intp], nx: int, ny: int, path: str) -> Side:
    sides: list[Side] = []
    if (cells[:, 0] == 0).all():
        sides.append("left")
    if (cells[:, 0] == nx - 1).all():
        sides.append("right")
    if (cells[:, 1] == 0).all():
        sides.append("bottom")
    if (cells[:, 1] == ny - 1).all():
        sides.append("top")
    if len(sides) != 1:
        raise ScenarioError(path, "an inlet, outlet or moving wall must lie on exactly one edge of the domain" + (" (a lone corner cell is ambiguous)" if sides else ""), "place it along one edge, e.g. rect [0, 1, 0, ny - 2] for the left edge", cells=_cell_list(cells))
    return sides[0]


def _connected(fluid: NDArray[np.bool_], starts: NDArray[np.intp], targets: NDArray[np.bool_], periodic: tuple[bool, bool]) -> bool:
    """Is any target cell reachable from ``starts`` through fluid cells (4-neighbour)?"""
    ny, nx = fluid.shape
    seen = np.zeros_like(fluid)
    queue: deque[tuple[int, int]] = deque()
    for i, j in starts:
        seen[j, i] = True
        queue.append((int(i), int(j)))
    while queue:
        i, j = queue.popleft()
        if targets[j, i]:
            return True
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            a, b = i + di, j + dj
            if periodic[0]:
                a %= nx
            if periodic[1]:
                b %= ny
            if 0 <= a < nx and 0 <= b < ny and fluid[b, a] and not seen[b, a]:
                seen[b, a] = True
                queue.append((a, b))
    return False


def _module(record: Any, expected: tuple[str, ...]) -> str:
    if not isinstance(record, dict):
        raise ScenarioError("scenario", f"expected a record (object), got {type(record).__name__}")
    unknown = set(record) - {"module", "grid", "periodic", "blocks", "map", "parameters"}
    if unknown:
        raise ScenarioError("scenario", f"unknown fields {sorted(unknown)}", "allowed: module, grid, periodic, blocks, map, parameters")
    module = record.get("module", expected[0])
    if module not in expected:
        hint = {"flow": "lbm_flow", "thermal_flow": "lbm_thermal_flow", "species": "lbm_species"}
        where = f" (use the {hint[module]} node)" if module in hint else ""
        raise ScenarioError("scenario.module", f"module {module!r} is not supported here{where}", f"use module {expected[0]!r}")
    return str(module)


def _geometry(record: dict[str, Any], module: str) -> _Geometry:
    grid = record.get("grid")
    if not isinstance(grid, dict):
        raise ScenarioError("scenario.grid", "required: {nx, ny, length}")
    nx = _int(grid.get("nx"), "scenario.grid.nx", *GRID_RANGE)
    ny = _int(grid.get("ny"), "scenario.grid.ny", *GRID_RANGE)
    nz = _int(grid.get("nz", 1), "scenario.grid.nz", 1, NZ_RANGE[1])
    length = to_si(grid.get("length"), "length", "scenario.grid.length")
    if length <= 0:
        raise ScenarioError("scenario.grid.length", "must be positive")
    if nz > 1:
        return _geometry3d(record, module, nx, ny, nz, length)
    per = record.get("periodic", {}) or {}
    if not isinstance(per, dict) or set(per) - {"x", "y"} or not all(isinstance(v, bool) for v in per.values()):
        raise ScenarioError("scenario.periodic", 'expected {"x": bool, "y": bool}')
    periodic = (bool(per.get("x", False)), bool(per.get("y", False)))

    allowed_types = BLOCK_TYPES[module]
    if not isinstance(record.get("blocks", []), list):
        raise ScenarioError("scenario.blocks", f"expected a list of at most {MAX_BLOCKS} blocks")
    entries = expand_map(record, as_arrays=True)  # the map's blocks (scenario_map.py), then "blocks"
    if len(entries) > MAX_BLOCKS:
        raise ScenarioError("scenario.blocks", f"expected at most {MAX_BLOCKS} blocks (map legend entries included)")
    owner = np.full((ny, nx), -1, dtype=np.int64)
    blocks: list[FlowBlock] = []
    for n, (path, raw) in enumerate(entries):
        if not isinstance(raw, dict):
            raise ScenarioError(path, "expected an object")
        btype = raw.get("type")
        if btype not in ALL_BLOCK_TYPES:
            raise ScenarioError(f"{path}.type", f"unknown block type {btype!r}", f"use one of {', '.join(allowed_types)}")
        if btype not in allowed_types:
            why = " (natural convection in closed or periodic domains only in this version)" if module == "thermal_flow" and btype in ("inlet", "outlet", "moving_wall") else ""
            raise ScenarioError(f"{path}.type", f"block type {btype!r} is not available in module {module!r}{why}", f"use one of {', '.join(allowed_types)}")
        allowed = {"type", "cells", "rect"}
        if btype in ("inlet", "moving_wall"):
            allowed |= {"velocity", "direction", "profile"}
        if btype == "inlet":
            allowed |= {"profile_span"} | ({"concentration"} if module == "species" else set())
        if btype in ("heater", "cooler"):
            allowed |= {"temperature", "theta"}
        if btype == "emitter":
            allowed |= {"concentration"}
        extra = set(raw) - allowed
        if extra:
            raise ScenarioError(path, f"unknown fields {sorted(extra)} for a {btype} block", f"allowed: {', '.join(sorted(allowed))}")
        cells = _cells(raw, path, nx, ny)
        taken = owner[cells[:, 1], cells[:, 0]]
        if (taken >= 0).any():
            raise ScenarioError(path, f"overlaps block {int(taken[taken >= 0][0])}", "every cell belongs to one block", cells=_cell_list(cells[taken >= 0]))
        owner[cells[:, 1], cells[:, 0]] = n
        block = FlowBlock(type=btype, cells=cells)
        if btype not in _SOLID_TYPES:
            block.side = _side(cells, nx, ny, path)
            if periodic[0] and block.side in ("left", "right") or periodic[1] and block.side in ("bottom", "top"):
                raise ScenarioError(path, f"lies on the {block.side} edge, which is periodic", "make that axis non-periodic or move the block", cells=_cell_list(cells))
        if btype in ("inlet", "moving_wall"):
            block.speed = to_si(raw.get("velocity"), "velocity", f"{path}.velocity")
            if block.speed < 0:
                raise ScenarioError(f"{path}.velocity", "give the speed (>= 0) and set the direction with 'direction'")
            d = raw.get("direction")
            if d not in _DIRECTIONS:
                raise ScenarioError(f"{path}.direction", f"expected one of {', '.join(_DIRECTIONS)}, got {d!r}")
            block.direction = _DIRECTIONS[d]
            normal = NORMALS[block.side or ""]
            if btype == "inlet" and block.direction != normal:
                raise ScenarioError(f"{path}.direction", f"an inlet on the {block.side} edge flows inward, {_name(normal)}")
            if btype == "moving_wall" and block.direction[0] * normal[0] + block.direction[1] * normal[1] != 0:
                raise ScenarioError(f"{path}.direction", f"a moving wall on the {block.side} edge moves along it, not {d}")
            block.profile = raw.get("profile", "uniform")
            if block.profile not in ("uniform", "parabolic"):
                raise ScenarioError(f"{path}.profile", "expected 'uniform' or 'parabolic'")
        if "profile_span" in raw:
            span = raw["profile_span"]
            if not (isinstance(span, list) and len(span) == 2):
                raise ScenarioError(f"{path}.profile_span", "expected [s0, s1], the first and last cell of the parabola along the edge")
            s0, s1 = (_int(v, f"{path}.profile_span", 0) for v in span)
            along = cells[:, 1] if block.side in ("left", "right") else cells[:, 0]
            if not s0 <= int(along.min()) <= int(along.max()) <= s1:
                raise ScenarioError(f"{path}.profile_span", f"[{s0}, {s1}] must contain the block's cells ({int(along.min())}…{int(along.max())})")
            block.span = (s0, s1)
        if btype in ("heater", "cooler"):
            if ("temperature" in raw) == ("theta" in raw):
                raise ScenarioError(path, f"a {btype} needs exactly one of 'temperature' (physical) or 'theta' (dimensionless)", 'e.g. "temperature": {"value": 310, "unit": "K"} or "theta": 1')
            if "theta" in raw:
                block.value = _number(raw["theta"], f"{path}.theta")
                block.dimensionless = True
            else:
                block.value = to_si(raw.get("temperature"), "temperature", f"{path}.temperature")
                if block.value < 0:
                    raise ScenarioError(f"{path}.temperature", "is below absolute zero")
        if btype == "emitter" or (btype == "inlet" and module == "species"):
            if "concentration" not in raw:
                raise ScenarioError(f"{path}.concentration", f"required for a{'n' if btype[0] in 'aeiou' else ''} {btype} in module 'species'", 'e.g. {"value": 1, "unit": "mol/m**3"} (0 for clean liquid)')
            block.value = to_si(raw["concentration"], "concentration", f"{path}.concentration")
            if block.value < 0:
                raise ScenarioError(f"{path}.concentration", "must be >= 0")
        blocks.append(block)

    edges = []
    if not periodic[0]:
        edges += [("left", owner[:, 0], [(0, j) for j in range(ny)]), ("right", owner[:, nx - 1], [(nx - 1, j) for j in range(ny)])]
    if not periodic[1]:
        edges += [("bottom", owner[0, :], [(i, 0) for i in range(nx)]), ("top", owner[ny - 1, :], [(i, ny - 1) for i in range(nx)])]
    for name, column, where in edges:
        if (column < 0).any():
            open_cells = [c for c, o in zip(where, column, strict=True) if o < 0]
            raise ScenarioError("scenario.blocks", f"the {name} edge has cells in no block; a non-periodic edge needs a wall, inlet, outlet or moving wall", f"add a solid block along the {name} edge, or make that axis periodic", cells=open_cells)
    inlets = [b for b in blocks if b.type == "inlet"]
    outlets = [b for b in blocks if b.type == "outlet"]
    if inlets and not outlets:
        raise ScenarioError("scenario.blocks", "an inlet needs at least one outlet", "add an outlet block on another edge")
    solid = _solid(blocks, (1, ny, nx))[0]
    if inlets:
        targets = np.zeros((ny, nx), dtype=bool)
        for b in outlets:
            targets[b.cells[:, 1], b.cells[:, 0]] = True
        for b in inlets:
            if not _connected(~solid, b.cells, targets, periodic):
                raise ScenarioError("scenario.blocks", "an inlet is not connected to any outlet through fluid cells", "open a path of fluid cells from the inlet to an outlet", cells=_cell_list(b.cells))
    return _Geometry(nx=nx, ny=ny, nz=nz, length=length, periodic=periodic, blocks=blocks)


def _zrange(raw: dict[str, Any], path: str, nz: int) -> tuple[int, int]:
    """A 3D block's layer range ``z: [k0, k1]`` (inclusive); every layer when absent (the footprint is extruded)."""
    if "z" not in raw:
        return 0, nz - 1
    z = raw["z"]
    if not (isinstance(z, list) and len(z) == 2):
        raise ScenarioError(f"{path}.z", "expected [k0, k1], the first and last layer of the block (inclusive)")
    k0, k1 = (_int(v, f"{path}.z", 0) for v in z)
    if k1 < k0 or k1 >= nz:
        raise ScenarioError(f"{path}.z", f"needs 0 <= k0 <= k1 < nz = {nz}, got [{k0}, {k1}]")
    return k0, k1


def _geometry3d(record: dict[str, Any], module: str, nx: int, ny: int, nz: int, length: float) -> _Geometry:
    """The 3D geometry (nz > 1, Phase 2.1): every block is a 2D footprint (``cells``/``rect``, or a map legend entry)
    extruded over its layer range ``z: [k0, k1]`` (default: all layers). Same rules as 2D, in three dimensions:
    no overlaps, every cell on a non-periodic face belongs to a block. Moving walls are solid cells on one domain
    face, moving along it (half-way bounce-back with the wall-momentum increment [L12 eq. (15)])."""
    if nz < NZ_RANGE[0]:
        raise ScenarioError("scenario.grid.nz", f"3D needs nz >= {NZ_RANGE[0]} (nz = 1 is 2D)", "set nz to 1 for 2D, or to at least 3")
    if module not in BLOCK_TYPES_3D:
        raise ScenarioError("scenario.grid.nz", f"module {module!r} is two-dimensional: 3D (nz > 1) is available for flow and thermal_flow only", "set nz to 1")
    per = record.get("periodic", {}) or {}
    if not isinstance(per, dict) or set(per) - {"x", "y", "z"} or not all(isinstance(v, bool) for v in per.values()):
        raise ScenarioError("scenario.periodic", 'expected {"x": bool, "y": bool, "z": bool}')
    periodic = (bool(per.get("x", False)), bool(per.get("y", False)))
    periodic_z = bool(per.get("z", False))
    per3 = (periodic[0], periodic[1], periodic_z)
    allowed_types = BLOCK_TYPES_3D[module]
    if not isinstance(record.get("blocks", []), list):
        raise ScenarioError("scenario.blocks", f"expected a list of at most {MAX_BLOCKS} blocks")
    entries = expand_map(record, as_arrays=True)
    if len(entries) > MAX_BLOCKS:
        raise ScenarioError("scenario.blocks", f"expected at most {MAX_BLOCKS} blocks (map legend entries included)")
    owner = np.full((nz, ny, nx), -1, dtype=np.int64)
    blocks: list[FlowBlock] = []
    for n, (path, raw) in enumerate(entries):
        if not isinstance(raw, dict):
            raise ScenarioError(path, "expected an object")
        btype = raw.get("type")
        if btype not in ALL_BLOCK_TYPES:
            raise ScenarioError(f"{path}.type", f"unknown block type {btype!r}", f"use one of {', '.join(allowed_types)}")
        if btype not in allowed_types:
            why = " (inlets and outlets are 2D only in this version: 3D runs closed or periodic boxes)" if btype in ("inlet", "outlet") else ""
            raise ScenarioError(f"{path}.type", f"block type {btype!r} is not available in 3D module {module!r}{why}", f"use one of {', '.join(allowed_types)}")
        allowed = {"type", "cells", "rect", "z"}
        if btype == "moving_wall":
            allowed |= {"velocity", "direction"}
        if btype in ("heater", "cooler"):
            allowed |= {"temperature", "theta"}
        extra = set(raw) - allowed
        if extra:
            raise ScenarioError(path, f"unknown fields {sorted(extra)} for a 3D {btype} block", f"allowed: {', '.join(sorted(allowed))}")
        cells = _cells(raw, path, nx, ny)
        k0, k1 = _zrange(raw, path, nz)
        if len(cells) * (k1 - k0 + 1) > 64 * MAX_BLOCK_CELLS:
            raise ScenarioError(path, f"covers more than {64 * MAX_BLOCK_CELLS} cells")
        taken = owner[k0 : k1 + 1, cells[:, 1], cells[:, 0]]
        if (taken >= 0).any():
            raise ScenarioError(path, f"overlaps block {int(taken[taken >= 0][0])}", "every cell belongs to one block: give the blocks disjoint z ranges or footprints", cells=_cell_list(cells))
        owner[k0 : k1 + 1, cells[:, 1], cells[:, 0]] = n
        block = FlowBlock(type=btype, cells=cells, zr=(k0, k1))
        if btype == "moving_wall":
            block.speed = to_si(raw.get("velocity"), "velocity", f"{path}.velocity")
            if block.speed < 0:
                raise ScenarioError(f"{path}.velocity", "give the speed (>= 0) and set the direction with 'direction'")
            d = raw.get("direction")
            if d not in _DIRECTIONS_3D:
                raise ScenarioError(f"{path}.direction", f"expected one of {', '.join(_DIRECTIONS_3D)}, got {d!r}")
            block.direction3 = _DIRECTIONS_3D[d]
            ext = {0: (int(cells[:, 0].min()), int(cells[:, 0].max()), nx), 1: (int(cells[:, 1].min()), int(cells[:, 1].max()), ny), 2: (k0, k1, nz)}
            faces = [f for f, (ax, end) in _FACES.items() if (ext[ax][0] == ext[ax][1] == (0 if end == 0 else ext[ax][2] - 1))]
            if len(faces) != 1:
                raise ScenarioError(path, "a 3D moving wall must lie on exactly one face of the domain (one layer thick)", "e.g. the top face: rect [0, ny - 1, nx - 1, ny - 1]", cells=_cell_list(cells))
            block.face = faces[0]
            axis = _FACES[faces[0]][0]
            if per3[axis]:
                raise ScenarioError(path, f"lies on the {faces[0]} face, whose axis is periodic", "make that axis non-periodic or move the block")
            if block.direction3[axis] != 0:
                raise ScenarioError(f"{path}.direction", f"a moving wall on the {faces[0]} face moves along it, not {d}")
        if btype in ("heater", "cooler"):
            if ("temperature" in raw) == ("theta" in raw):
                raise ScenarioError(path, f"a {btype} needs exactly one of 'temperature' (physical) or 'theta' (dimensionless)", 'e.g. "temperature": {"value": 310, "unit": "K"} or "theta": 1')
            if "theta" in raw:
                block.value = _number(raw["theta"], f"{path}.theta")
                block.dimensionless = True
            else:
                block.value = to_si(raw.get("temperature"), "temperature", f"{path}.temperature")
                if block.value < 0:
                    raise ScenarioError(f"{path}.temperature", "is below absolute zero")
        blocks.append(block)
    faces3 = []
    if not per3[0]:
        faces3 += [("left", owner[:, :, 0]), ("right", owner[:, :, nx - 1])]
    if not per3[1]:
        faces3 += [("bottom", owner[:, 0, :]), ("top", owner[:, ny - 1, :])]
    if not per3[2]:
        faces3 += [("front (z = 0)", owner[0]), ("back (z = nz - 1)", owner[nz - 1])]
    for name, face in faces3:
        if (face < 0).any():
            raise ScenarioError("scenario.blocks", f"the {name} face has cells in no block; a non-periodic face needs walls", f"add a solid block covering the {name} face (in 3D a block's layers are set with z: [k0, k1]), or make that axis periodic")
    return _Geometry(nx=nx, ny=ny, nz=nz, length=length, periodic=periodic, blocks=blocks, periodic_z=periodic_z)


_COMMON = {"collision", "max_steps", "steady_tolerance", "check_every", "u_lattice", "reference_length", "frames", "frame_every"}
_FLOW_PARAMS = _COMMON | {"Re", "viscosity", "reference_velocity", "equilibrium"}
_SPECIES_PARAMS = _FLOW_PARAMS | {"Sc", "diffusivity", "Da", "rate", "damkohler_length", "initial_concentration"}
_THERMAL_PARAMS = _COMMON | {"Ra", "Pr", "viscosity", "gravity", "initial_temperature", "initial_theta", "reference_temperature", "temperature_difference"}


def _params(record: dict[str, Any], known: set[str]) -> dict[str, Any]:
    params = record.get("parameters", {}) or {}
    if not isinstance(params, dict):
        raise ScenarioError("scenario.parameters", "expected an object")
    extra = set(params) - known
    if extra:
        raise ScenarioError("scenario.parameters", f"unknown parameters {sorted(extra)}", f"allowed: {', '.join(sorted(known))}")
    return params


def _run_controls(params: dict[str, Any]) -> tuple[str, int, float, int]:
    collision = params.get("collision", "regularized")
    if collision not in COLLISIONS:
        raise ScenarioError("scenario.parameters.collision", f"unknown collision {collision!r}", f"use one of {', '.join(COLLISIONS)}")
    if "max_steps" not in params:
        raise ScenarioError("scenario.parameters.max_steps", "required: the most steps to run (the run stops early at steady state)")
    max_steps = _int(params["max_steps"], "scenario.parameters.max_steps", 1)
    tol = _number(params.get("steady_tolerance", 1e-8), "scenario.parameters.steady_tolerance")
    if not STEADY_TOL_RANGE[0] <= tol <= STEADY_TOL_RANGE[1]:
        raise ScenarioError("scenario.parameters.steady_tolerance", f"must be between {STEADY_TOL_RANGE[0]:g} and {STEADY_TOL_RANGE[1]:g}")
    check_every = _int(params.get("check_every", 100), "scenario.parameters.check_every", 1)
    return str(collision), max_steps, tol, check_every


def _frame_controls(params: dict[str, Any]) -> tuple[int | None, int | None]:
    """``frames`` (how many to keep, 0 = final fields only) and ``frame_every`` (the starting interval)."""
    frames = _int(params["frames"], "scenario.parameters.frames", 0) if "frames" in params else None
    every = _int(params["frame_every"], "scenario.parameters.frame_every", 1) if "frame_every" in params else None
    return frames, every


def _flow_like(record: Any, module: str, *, limits: Limits, enforce_guards: bool) -> FlowScenario:
    geo = _geometry(record, module)
    params = _params(record, _SPECIES_PARAMS if module == "species" else _FLOW_PARAMS)
    dx = geo.length / (geo.nx - 1)  # [L4 eq. (2.76)]
    ref_len = to_si(params["reference_length"], "length", "scenario.parameters.reference_length") if "reference_length" in params else geo.length
    speeds = [b.speed for b in geo.blocks if b.type in ("inlet", "moving_wall")]
    if "reference_velocity" in params:
        ref_u = to_si(params["reference_velocity"], "velocity", "scenario.parameters.reference_velocity")
    elif speeds and max(speeds) > 0:
        ref_u = max(speeds)
    else:
        raise ScenarioError("scenario.parameters.reference_velocity", "nothing in the scenario moves, so no velocity scale is defined", "add an inlet or moving wall with a speed, or give reference_velocity")
    viscosity = to_si(params["viscosity"], "viscosity", "scenario.parameters.viscosity") if "viscosity" in params else None
    reynolds = _number(params["Re"], "scenario.parameters.Re") if "Re" in params else None
    u_lat = _number(params.get("u_lattice", U_LATTICE_DEFAULT), "scenario.parameters.u_lattice")
    collision, max_steps, tol, check_every = _run_controls(params)
    frames, frame_every = _frame_controls(params)
    eq = params.get("equilibrium", "d2q9")
    if eq not in ("d2q9", "d2q9i"):
        raise ScenarioError("scenario.parameters.equilibrium", f"expected 'd2q9' or 'd2q9i', got {eq!r}")
    if eq == "d2q9i" and geo.nz > 1:
        raise ScenarioError("scenario.parameters.equilibrium", "the incompressible d2q9i equilibrium is two-dimensional", "remove 'equilibrium' (3D uses the D3Q19 equilibrium)")
    if eq == "d2q9i" and collision != "bgk":
        raise ScenarioError("scenario.parameters.equilibrium", "the incompressible d2q9i equilibrium is available with collision 'bgk' only", "set collision to 'bgk' or equilibrium to 'd2q9'")
    mapping = flow_mapping(ref_len, ref_u, nodes=ref_len / dx + 1.0, u_lattice=u_lat, viscosity=viscosity, reynolds=reynolds, path="scenario.parameters")
    species: SpeciesMapping | None = None
    c_ref, c0 = 1.0, 0.0
    if module == "species":
        p = "scenario.parameters"
        species = species_mapping(
            mapping,
            diffusivity=to_si(params["diffusivity"], "diffusivity", f"{p}.diffusivity") if "diffusivity" in params else None,
            schmidt=_number(params["Sc"], f"{p}.Sc") if "Sc" in params else None,
            rate=to_si(params["rate"], "rate", f"{p}.rate") if "rate" in params else None,
            damkohler=_number(params["Da"], f"{p}.Da") if "Da" in params else None,
            damkohler_length=to_si(params["damkohler_length"], "length", f"{p}.damkohler_length") if "damkohler_length" in params else geo.length,
            path=p,
        )
        c0 = to_si(params["initial_concentration"], "concentration", f"{p}.initial_concentration") if "initial_concentration" in params else 0.0
        if c0 < 0:
            raise ScenarioError(f"{p}.initial_concentration", "must be >= 0")
        values = [b.value for b in geo.blocks if b.value is not None] + [c0]
        c_ref = max(values) if max(values) > 0 else 1.0
        results = check_species(species, collision=collision, nx=geo.nx, ny=geo.ny, nz=geo.nz, steps=max_steps, limits=limits, frames=frames)
    else:
        results = check_flow(mapping, collision=collision, nx=geo.nx, ny=geo.ny, nz=geo.nz, steps=max_steps, limits=limits, frames=frames)
        if geo.nz > 1:
            results.append(_moving_wall_mass(geo, mapping))
    if enforce_guards:
        enforce(results)
    return FlowScenario(
        record=record,
        nx=geo.nx,
        ny=geo.ny,
        nz=geo.nz,
        length=geo.length,
        periodic=geo.periodic,
        blocks=geo.blocks,
        mapping=mapping,
        collision=collision,
        incompressible=eq == "d2q9i",
        max_steps=max_steps,
        steady_tolerance=tol,
        check_every=check_every,
        guards=results,
        module=module,
        species=species,
        c_ref=c_ref,
        c_initial=c0,
        frames=frames,
        frame_every=frame_every,
        periodic_z=geo.periodic_z,
    )


def _moving_wall_mass(geo: _Geometry, mapping: LatticeMapping) -> GuardResult:
    """3D: warn when a moving wall's bounce-back increments [L12 eq. (15)] do not cancel at some fluid node (mass is then
    not conserved there; e.g. a lid that ends beside a resting wall). Built from the masks alone (no populations)."""
    from .solver3d import BounceBack3D

    shape = (geo.nz, geo.ny, geo.nx)
    tmp = FlowScenario(record={}, nx=geo.nx, ny=geo.ny, nz=geo.nz, length=geo.length, periodic=geo.periodic, blocks=geo.blocks, mapping=mapping, collision="bgk", incompressible=False, max_steps=1, steady_tolerance=1e-8, check_every=1)
    walls = tmp.wall_velocity()
    src = "solver3d.py (L12 eq. (15): the increments of a wall moving along itself cancel in pairs)"
    if not walls.any():
        return GuardResult("moving_wall_mass", "ok", 0.0, "moving-wall increments cancel at every fluid node", src)
    nodes = BounceBack3D(_solid(geo.blocks, shape, types=(*_SOLID_TYPES, "moving_wall")), walls).unbalanced()
    if nodes:
        return GuardResult("moving_wall_mass", "warn", float(nodes), "moving-wall increments cancel at every fluid node", src, f"at {nodes} fluid nodes the moving wall's increments do not cancel, so mass is not conserved there (the run reports the mass residual).", "extend the moving wall over the whole face along its motion (e.g. the lid over every column of the top face)")
    return GuardResult("moving_wall_mass", "ok", 0.0, "moving-wall increments cancel at every fluid node", src)


def parse_flow(record: Any, *, limits: Limits, enforce_guards: bool = True) -> FlowScenario:
    """Validate a flow scenario record; raise ``ScenarioError``/``UnitError`` or ``GuardRefused`` with a fix.

    Guards run before anything is allocated (PLAN.md §7).
    """
    return _flow_like(record, _module(record, ("flow",)), limits=limits, enforce_guards=enforce_guards)


def parse_species(record: Any, *, limits: Limits, enforce_guards: bool = True) -> FlowScenario:
    """Validate a ``species`` scenario (flow + one species with a first-order sink)."""
    return _flow_like(record, _module(record, ("species",)), limits=limits, enforce_guards=enforce_guards)


def parse_thermal(record: Any, *, limits: Limits, enforce_guards: bool = True) -> ThermalScenario:
    """Validate a ``thermal_flow`` scenario (natural convection, Boussinesq two-way coupling)."""
    _module(record, ("thermal_flow",))
    geo = _geometry(record, "thermal_flow")
    params = _params(record, _THERMAL_PARAMS)
    p = "scenario.parameters"
    temps = [b.value for b in geo.blocks if b.value is not None]
    if not temps:
        raise ScenarioError("scenario.blocks", "a thermal scenario needs heater and/or cooler blocks with temperatures", "add a heater and a cooler")
    kinds = {b.dimensionless for b in geo.blocks if b.value is not None}
    if len(kinds) > 1:
        raise ScenarioError("scenario.blocks", "some heaters/coolers give a physical 'temperature' and others a dimensionless 'theta'", "give every heater and cooler a temperature, or every one a theta")
    theta_blocks = kinds == {True}
    t_cold, t_hot = min(temps), max(temps)
    t_ref, delta_t = _thermal_reference(params, p, theta_blocks, t_cold, t_hot)
    if "Ra" not in params or "Pr" not in params:
        raise ScenarioError(p, "required: the Rayleigh number Ra and the Prandtl number Pr", 'e.g. "Ra": 1e4, "Pr": 0.71')
    ra, pr = _number(params["Ra"], f"{p}.Ra"), _number(params["Pr"], f"{p}.Pr")
    ref_len = to_si(params["reference_length"], "length", f"{p}.reference_length") if "reference_length" in params else geo.length
    dx = geo.length / (geo.nx - 1)
    viscosity = to_si(params["viscosity"], "viscosity", f"{p}.viscosity") if "viscosity" in params else None
    u_b = _number(params.get("u_lattice", U_BUOYANCY_DEFAULT), f"{p}.u_lattice")
    collision, max_steps, tol, check_every = _run_controls(params)
    frames, frame_every = _frame_controls(params)
    g = params.get("gravity", "-y")
    dirs = _DIRECTIONS_3D if geo.nz > 1 else _DIRECTIONS
    if g not in dirs:
        raise ScenarioError(f"{p}.gravity", f"expected one of {', '.join(dirs)}, got {g!r}")
    if not t_hot > t_cold:
        raise ScenarioError("scenario.blocks", "the hot and cold blocks must differ (no temperature difference, no buoyancy)", "give the heater and cooler blocks different temperatures")
    if geo.nz > 1:
        mapping = thermal_mapping(ref_len, rayleigh=ra, prandtl=pr, nodes=ref_len / dx + 1.0, u_lattice=u_b, delta_t=delta_t, viscosity=viscosity, path=p, scalar_cs2=CS2_D3Q7)
    else:
        mapping = thermal_mapping(ref_len, rayleigh=ra, prandtl=pr, nodes=ref_len / dx + 1.0, u_lattice=u_b, delta_t=delta_t, viscosity=viscosity, path=p)

    def to_theta(v: float) -> float:
        return v if theta_blocks else (v - t_cold) / (t_hot - t_cold)

    if "initial_temperature" in params and "initial_theta" in params:
        raise ScenarioError(p, "give initial_temperature or initial_theta, not both")
    if "initial_temperature" in params:
        if t_ref is None or delta_t is None:
            raise ScenarioError(f"{p}.initial_temperature", "this scenario has no physical temperatures (theta blocks without reference_temperature and temperature_difference)", "give initial_theta instead, or add reference_temperature and temperature_difference")
        t_init = to_si(params["initial_temperature"], "temperature", f"{p}.initial_temperature")
        theta0 = (t_init - t_ref) / delta_t
    elif "initial_theta" in params:
        theta0 = _number(params["initial_theta"], f"{p}.initial_theta")
    else:
        theta0 = 0.5 * (to_theta(t_cold) + to_theta(t_hot))
    results = check_thermal(mapping, collision=collision, nx=geo.nx, ny=geo.ny, nz=geo.nz, steps=max_steps, limits=limits, frames=frames)
    if enforce_guards:
        enforce(results)
    return ThermalScenario(
        record=record,
        nx=geo.nx,
        ny=geo.ny,
        nz=geo.nz,
        length=geo.length,
        periodic=geo.periodic,
        blocks=geo.blocks,
        mapping=mapping,
        collision=collision,
        gravity=_DIRECTIONS[g] if g in _DIRECTIONS else (0, 0),
        gravity3=_DIRECTIONS_3D[g],
        periodic_z=geo.periodic_z,
        t_cold=t_cold,
        t_hot=t_hot,
        theta_initial=theta0,
        max_steps=max_steps,
        steady_tolerance=tol,
        check_every=check_every,
        guards=results,
        frames=frames,
        frame_every=frame_every,
        theta_blocks=theta_blocks,
        t_ref=t_ref,
        delta_t=delta_t,
    )


def _thermal_reference(params: dict[str, Any], p: str, theta_blocks: bool, t_cold: float, t_hot: float) -> tuple[float | None, float | None]:
    """(T_ref, ΔT) in K, or (None, None) when no physical temperature was given (see the module docstring)."""
    has_ref, has_dt = "reference_temperature" in params, "temperature_difference" in params
    if not theta_blocks:
        if has_ref or has_dt:
            raise ScenarioError(p, "reference_temperature and temperature_difference are for theta blocks; here the block temperatures define them (T_ref = the coldest block, ΔT = hottest − coldest)", "remove them, or give the blocks theta values")
        return t_cold, t_hot - t_cold
    if has_ref != has_dt:
        raise ScenarioError(p, "give both reference_temperature (T at θ = 0) and temperature_difference (ΔT), or neither (the temperature is then reported as θ)", 'e.g. "reference_temperature": {"value": 293.15, "unit": "K"}, "temperature_difference": {"value": 10, "unit": "K"}')
    if not has_ref:
        return None, None
    t_ref = to_si(params["reference_temperature"], "temperature", f"{p}.reference_temperature")
    delta = to_si(params["temperature_difference"], "temperature_difference", f"{p}.temperature_difference")
    if not delta > 0:
        raise ScenarioError(f"{p}.temperature_difference", "must be positive")
    if t_ref < 0:
        raise ScenarioError(f"{p}.reference_temperature", "is below absolute zero")
    return t_ref, delta


def _name(d: tuple[int, int]) -> str:
    return next(k for k, v in _DIRECTIONS.items() if v == d)
