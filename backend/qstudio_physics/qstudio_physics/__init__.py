"""Qaulium Studio multiphysics solvers (Phase 2.0).

M1: the D2Q9 lattice Boltzmann flow solver with BGK, regularized (default) and MRT
collisions, half-way bounce-back, Zou–He velocity/pressure boundaries and periodic
wrap-around; the pint-based physical ↔ lattice mapping; guards; diagnostics.
M2: the D2Q5 scalar solver (temperature, species with a first-order sink), the Guo body
force, Boussinesq two-way and species one-way coupling, the measured stability map.

Every formula cites a row of ``docs/multiphysics/SOURCES.md``; the plan is
``docs/multiphysics/PLAN.md`` and the verification record ``docs/multiphysics/VERIFICATION.md``.
"""

from .boundary import HalfwayBounceBack, ZouHe, stream
from .collision import BGK, COLLISIONS, MRT, Collision, Regularized, make_collision
from .coupling import Buoyancy, CoupledSolver
from .diagnostics import Diagnostics
from .errors import Diverged, GuardRefused, PhysicsError, ScenarioError, UnitError
from .guards import GuardResult, check_flow, enforce
from .limits import Limits, load_limits
from .run import run_flow, run_species, run_thermal_flow
from .scalar import ScalarEdge, ScalarSolver
from .scenario import FlowScenario, ThermalScenario, parse_flow, parse_species, parse_thermal
from .solver import FlowSolver, Grid, Solver
from .units import LatticeMapping, SpeciesMapping, ThermalMapping, flow_mapping, species_mapping, thermal_mapping, to_si
from .version import SOLVER_VERSION

__all__ = [
    "BGK",
    "Buoyancy",
    "CoupledSolver",
    "ScalarEdge",
    "ScalarSolver",
    "SpeciesMapping",
    "ThermalMapping",
    "ThermalScenario",
    "parse_species",
    "parse_thermal",
    "run_species",
    "run_thermal_flow",
    "species_mapping",
    "thermal_mapping",
    "COLLISIONS",
    "MRT",
    "SOLVER_VERSION",
    "Collision",
    "Diagnostics",
    "Diverged",
    "FlowScenario",
    "FlowSolver",
    "Grid",
    "GuardRefused",
    "GuardResult",
    "HalfwayBounceBack",
    "LatticeMapping",
    "Limits",
    "PhysicsError",
    "Regularized",
    "ScenarioError",
    "Solver",
    "UnitError",
    "ZouHe",
    "check_flow",
    "enforce",
    "flow_mapping",
    "load_limits",
    "make_collision",
    "parse_flow",
    "run_flow",
    "stream",
    "to_si",
]
