"""Physical ↔ lattice mapping for the flow solver (PLAN.md §6), with ``pint`` units.

The relations (PLAN.md §6 table; [L4] = Latt's thesis, SOURCES.md L4):

=================  =====================================  ==============================================
quantity           relation                                source
=================  =====================================  ==============================================
lattice spacing    ``δx = L / (N − 1)``                     [L4 eq. (2.76)], vertex-centred: N nodes span L
time step          ``δt = U_lat δx / U``                    derived from [L4 eq. (2.77)], ``U_lat = U δt/δx``
lattice viscosity  ``ν_lat = ν δt / δx² = U_lat (N − 1)/Re`` derived from [L4 eq. (2.78)] and ``Re = UL/ν``
relaxation time    ``τ = 3 ν_lat + 1/2``                    [L1] (``ν = (2τ − 1)/6``)
Mach number        ``Ma = U_lat / c_s = √3 U_lat``          PLAN.md §6, from [L4 §2.4.3]
Reynolds number    ``Re = U L / ν``                          definition (PROBLEMS.md P1)
=================  =====================================  ==============================================

``N`` is the number of nodes along the reference length ``L``. The user picks the
physical inputs (or Re) and the grid; the solver picks ``U_lat`` (default 0.05,
PROBLEMS.md P1, chosen). ``LatticeMapping.to_json`` is the table the run info panel shows.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache
from typing import Any

import pint

from .errors import UnitError
from .lattice import CS2, tau_from_diffusivity, tau_from_viscosity

#: Expected dimension of each kind of input, in pint's notation.
DIMENSIONS = {
    "length": "[length]",
    "velocity": "[length] / [time]",
    "viscosity": "[length] ** 2 / [time]",
    "time": "[time]",
    "temperature": "[temperature]",
    "temperature_difference": "[temperature]",
    "diffusivity": "[length] ** 2 / [time]",
    "rate": "1 / [time]",
    "concentration": "[substance] / [length] ** 3",
}


@cache
def registry() -> pint.UnitRegistry:
    """One shared unit registry (building one is slow)."""
    return pint.UnitRegistry()


def to_si(q: Any, kind: str, path: str) -> float:
    """``{"value": x, "unit": "..."}`` → the SI magnitude, after checking its dimension.

    Raises ``UnitError`` naming the expected dimension, e.g.
    ``viscosity: expected [length] ** 2 / [time], got 'm/s'``.
    """
    if not isinstance(q, dict) or set(q) - {"value", "unit"} or "value" not in q or "unit" not in q:
        raise UnitError(path, 'expected a quantity {"value": number, "unit": "..."}', 'give the value and its unit, e.g. {"value": 0.01, "unit": "m/s"}')
    value, unit = q["value"], q["unit"]
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(float(value)):
        raise UnitError(path, f"value must be a finite number, got {value!r}")
    if not isinstance(unit, str) or not unit.strip():
        raise UnitError(path, "a unit is required (dimensionless quantities are given as plain numbers)")
    ureg = registry()
    try:
        quantity = ureg.Quantity(float(value), unit)
    except (pint.errors.UndefinedUnitError, pint.errors.DefinitionSyntaxError, AttributeError, TypeError, ValueError) as exc:
        raise UnitError(path, f"unknown unit {unit!r} ({exc})") from None
    expected = DIMENSIONS[kind]
    if quantity.dimensionality != ureg.get_dimensionality(expected):
        raise UnitError(path, f"expected {expected}, got {unit!r} ({quantity.dimensionality})", f"use a {kind} unit, e.g. {_EXAMPLE[kind]!r}")
    if kind == "temperature_difference" and ureg.Quantity(0.0, unit).to("kelvin").magnitude != 0.0:
        # An offset unit (degC, degF) names a temperature, not a difference: 10 degC is 283.15 K.
        raise UnitError(path, f"{unit!r} is a temperature scale with an offset, not a temperature difference", "use 'K' or 'delta_degC'")
    return float(quantity.to_base_units().magnitude)


_EXAMPLE = {"length": "m", "velocity": "m/s", "viscosity": "m**2/s", "time": "s", "temperature": "K", "temperature_difference": "K", "diffusivity": "m**2/s", "rate": "1/s", "concentration": "mol/m**3"}


@dataclass(frozen=True)
class LatticeMapping:
    """The flow mapping of PLAN.md §6, in SI and lattice units."""

    length: float  # L, m
    velocity: float  # U, m/s
    viscosity: float  # ν, m²/s
    nodes: float  # N along L
    u_lattice: float  # U_lat

    @property
    def reynolds(self) -> float:
        return self.velocity * self.length / self.viscosity

    @property
    def dx(self) -> float:
        return self.length / (self.nodes - 1.0)  # [L4 eq. (2.76)]

    @property
    def dt(self) -> float:
        return self.u_lattice * self.dx / self.velocity  # from [L4 eq. (2.77)]

    @property
    def nu_lattice(self) -> float:
        return self.viscosity * self.dt / (self.dx * self.dx)  # from [L4 eq. (2.78)]

    @property
    def tau(self) -> float:
        return tau_from_viscosity(self.nu_lattice)  # [L1]

    @property
    def mach(self) -> float:
        return self.u_lattice / math.sqrt(CS2)  # PLAN.md §6

    def velocity_to_lattice(self, u: float) -> float:
        return u * self.dt / self.dx

    def velocity_to_physical(self, u_lat: float) -> float:
        return u_lat * self.dx / self.dt

    def to_json(self) -> dict[str, Any]:
        """Each mapped quantity with its unit, relation and source: the run info panel's table."""

        def row(symbol: str, value: float, unit: str | None, relation: str, source: str) -> dict[str, Any]:
            return {"symbol": symbol, "value": value, "unit": unit, "relation": relation, "source": source}

        return {
            "inputs": {
                "L": {"value": self.length, "unit": "m"},
                "U": {"value": self.velocity, "unit": "m/s"},
                "nu": {"value": self.viscosity, "unit": "m**2/s"},
                "N": self.nodes,
                "U_lat": self.u_lattice,
            },
            "rows": [
                row("Re", self.reynolds, None, "Re = U L / nu", "PROBLEMS.md P1 (definition)"),
                row("dx", self.dx, "m", "dx = L / (N - 1)", "L4 eq. (2.76)"),
                row("dt", self.dt, "s", "dt = U_lat dx / U", "derived from L4 eq. (2.77)"),
                row("nu_lat", self.nu_lattice, None, "nu_lat = nu dt / dx^2 = U_lat (N - 1) / Re", "derived from L4 eq. (2.78)"),
                row("tau", self.tau, None, "tau = 3 nu_lat + 1/2", "L1 (nu = (2 tau - 1)/6)"),
                row("Ma", self.mach, None, "Ma = U_lat / c_s = sqrt(3) U_lat", "PLAN.md §6, L4 §2.4.3"),
            ],
        }


def flow_mapping(
    length: float,
    velocity: float,
    *,
    nodes: float,
    u_lattice: float,
    viscosity: float | None = None,
    reynolds: float | None = None,
    path: str = "parameters",
) -> LatticeMapping:
    """Build the mapping from SI inputs; give ``viscosity`` or ``reynolds`` (or both, if they agree)."""
    if length <= 0 or velocity <= 0:
        raise UnitError(path, f"the reference length and velocity must be positive (L = {length} m, U = {velocity} m/s)", "set a non-zero inlet or wall velocity, or give reference_velocity")
    if nodes < 2:
        raise UnitError(path, f"the reference length spans {nodes:g} nodes; at least 2 are needed", "raise the grid resolution")
    if not 0 < u_lattice < 1:
        raise UnitError(f"{path}.u_lattice", f"must be between 0 and 1, got {u_lattice}")
    if viscosity is None and reynolds is None:
        raise UnitError(path, "give the viscosity or the Reynolds number", 'add "Re": 100 or "viscosity": {"value": 1e-6, "unit": "m**2/s"}')
    if viscosity is not None and viscosity <= 0:
        raise UnitError(f"{path}.viscosity", "must be positive")
    if reynolds is not None and reynolds <= 0:
        raise UnitError(f"{path}.Re", "must be positive")
    if viscosity is None:
        assert reynolds is not None
        viscosity = velocity * length / reynolds
    elif reynolds is not None and not math.isclose(velocity * length / viscosity, reynolds, rel_tol=1e-6):
        raise UnitError(
            path,
            f"Re = {reynolds:g} contradicts U L / nu = {velocity * length / viscosity:g} (U = {velocity:g} m/s, L = {length:g} m, nu = {viscosity:g} m**2/s)",
            "give either Re or the viscosity, or make them agree",
        )
    return LatticeMapping(length=length, velocity=velocity, viscosity=viscosity, nodes=nodes, u_lattice=u_lattice)


def _row(symbol: str, value: float | None, unit: str | None, relation: str, source: str) -> dict[str, Any]:
    return {"symbol": symbol, "value": value, "unit": unit, "relation": relation, "source": source}


@dataclass(frozen=True)
class ThermalMapping:
    """The natural-convection mapping (PLAN.md §6; PROBLEMS.md P2 "Lattice mapping", derived).

    Inputs are the Rayleigh and Prandtl numbers, the reference length L (``nodes − 1`` cells) and
    the lattice buoyancy velocity ``U_b = sqrt(gβΔT L)`` (chosen reference speed, P2). Then
    ``ν = U_b L sqrt(Pr/Ra)``, ``κ = ν/Pr``, ``gβΔT = U_b²/L`` (lattice units), ``τ = 3ν + ½`` [L1] and
    ``τ_g = κ/c_s² + ½`` [L4 eq. (2.51)]. ``Ra = gβΔT L³/(νκ)`` [T1 eq. (2)], ``Pr = ν/κ``.
    With a physical ``viscosity`` the time step is ``δt = ν_lat δx²/ν`` (from [L4 eq. (2.78)]);
    without one, times are reported as the Fourier number ``t κ/L²`` (dimensionless).
    """

    length: float  # L, m
    rayleigh: float
    prandtl: float
    nodes: float
    u_lattice: float  # U_b in lattice units
    delta_t: float | None  # ΔT, K (None: no physical temperatures, θ only)
    viscosity: float | None = None  # ν, m²/s (optional)
    #: The scalar lattice's c_s²: 1/3 for D2Q5 (2D), 1/4 for D3Q7 (3D; ``lattice3d.CS2_D3Q7``).
    scalar_cs2: float = CS2

    @property
    def l_lattice(self) -> float:
        return self.nodes - 1.0

    @property
    def dx(self) -> float:
        return self.length / self.l_lattice  # [L4 eq. (2.76)]

    @property
    def nu_lattice(self) -> float:
        return self.u_lattice * self.l_lattice * math.sqrt(self.prandtl / self.rayleigh)

    @property
    def kappa_lattice(self) -> float:
        return self.nu_lattice / self.prandtl

    @property
    def gbeta_dt_lattice(self) -> float:
        return self.u_lattice * self.u_lattice / self.l_lattice

    @property
    def tau(self) -> float:
        return tau_from_viscosity(self.nu_lattice)

    @property
    def tau_g(self) -> float:
        if self.scalar_cs2 != CS2:
            return self.kappa_lattice / self.scalar_cs2 + 0.5  # [L4 eq. (2.51)] with the D3Q7 c_s²
        return tau_from_diffusivity(self.kappa_lattice)

    @property
    def mach(self) -> float:
        return self.u_lattice / math.sqrt(CS2)

    @property
    def dt(self) -> float | None:
        return None if self.viscosity is None else self.nu_lattice * self.dx * self.dx / self.viscosity

    def _tau_g_row(self) -> dict[str, Any]:
        if self.scalar_cs2 != CS2:
            return _row("tau_g", self.tau_g, None, f"tau_g = kappa_lat / {self.scalar_cs2:g} + 1/2", f"L4 eq. (2.51), D3Q7 with c_s^2 = {self.scalar_cs2:g} (L4 §2.2)")
        return _row("tau_g", self.tau_g, None, "tau_g = 3 kappa_lat + 1/2", "L4 eq. (2.51), c_s^2 = 1/3")

    def to_json(self) -> dict[str, Any]:
        dt = self.dt
        return {
            "inputs": {"L": {"value": self.length, "unit": "m"}, "Ra": self.rayleigh, "Pr": self.prandtl, "N": self.nodes, "U_b_lat": self.u_lattice, "delta_T": None if self.delta_t is None else {"value": self.delta_t, "unit": "K"}, "nu": None if self.viscosity is None else {"value": self.viscosity, "unit": "m**2/s"}},
            "rows": [
                _row("Ra", self.rayleigh, None, "Ra = g beta dT L^3 / (nu kappa)", "T1 eq. (2)"),
                _row("Pr", self.prandtl, None, "Pr = nu / kappa", "PLAN.md §6 (definition)"),
                _row("dx", self.dx, "m", "dx = L / (N - 1)", "L4 eq. (2.76)"),
                _row("dt", dt, "s" if dt is not None else None, "dt = nu_lat dx^2 / nu (only with a physical viscosity)", "derived from L4 eq. (2.78)"),
                _row("nu_lat", self.nu_lattice, None, "nu_lat = U_b (N - 1) sqrt(Pr / Ra)", "PROBLEMS.md P2 (derived)"),
                _row("kappa_lat", self.kappa_lattice, None, "kappa_lat = nu_lat / Pr", "PROBLEMS.md P2 (derived)"),
                _row("g_beta_dT_lat", self.gbeta_dt_lattice, None, "g beta dT = U_b^2 / (N - 1)", "PROBLEMS.md P2 (U_b = sqrt(g beta dT L), chosen)"),
                _row("tau", self.tau, None, "tau = 3 nu_lat + 1/2", "L1 (nu = (2 tau - 1)/6)"),
                self._tau_g_row(),
                _row("Ma", self.mach, None, "Ma = U_b / c_s = sqrt(3) U_b", "PLAN.md §6, L4 §2.4.3"),
            ],
        }


def thermal_mapping(length: float, *, rayleigh: float, prandtl: float, nodes: float, u_lattice: float, delta_t: float | None, viscosity: float | None = None, path: str = "parameters", scalar_cs2: float = CS2) -> ThermalMapping:
    if length <= 0:
        raise UnitError(path, "the reference length must be positive")
    if nodes < 3:
        raise UnitError(path, f"the reference length spans {nodes:g} nodes; at least 3 are needed", "raise the grid resolution")
    if not rayleigh > 0 or not prandtl > 0:
        raise UnitError(path, "Ra and Pr must be positive", 'add e.g. "Ra": 1e4, "Pr": 0.71')
    if not 0 < u_lattice < 1:
        raise UnitError(f"{path}.u_lattice", f"must be between 0 and 1, got {u_lattice}")
    if delta_t is not None and not delta_t > 0:
        raise UnitError(path, "the hot and cold temperatures must differ (no temperature difference, no buoyancy)", "give the heater and cooler blocks different temperatures")
    if viscosity is not None and viscosity <= 0:
        raise UnitError(f"{path}.viscosity", "must be positive")
    return ThermalMapping(length=length, rayleigh=rayleigh, prandtl=prandtl, nodes=nodes, u_lattice=u_lattice, delta_t=delta_t, viscosity=viscosity, scalar_cs2=scalar_cs2)


@dataclass(frozen=True)
class SpeciesMapping:
    """The species mapping (PLAN.md §6): the flow mapping plus the diffusivity and the reaction rate.

    ``D_lat = D δt/δx²`` and ``τ_g = D_lat/c_s² + ½`` [L4 eq. (2.51)]; ``Sc = ν/D``;
    ``Pe = UL/D = Re·Sc`` (derived); ``Da = k L_Da/U`` (= τk of a plug-flow reactor of length L_Da,
    [T2]); ``k_lat = k δt``; the cell Péclet number ``Pe_Δ = U_lat/D_lat`` (derived).
    """

    flow: LatticeMapping
    diffusivity: float  # D, m²/s
    rate: float  # k, 1/s
    damkohler_length: float  # L_Da, m

    @property
    def d_lattice(self) -> float:
        return self.diffusivity * self.flow.dt / (self.flow.dx * self.flow.dx)

    @property
    def tau_g(self) -> float:
        return tau_from_diffusivity(self.d_lattice)

    @property
    def k_lattice(self) -> float:
        return self.rate * self.flow.dt

    @property
    def schmidt(self) -> float:
        return self.flow.viscosity / self.diffusivity

    @property
    def peclet(self) -> float:
        return self.flow.velocity * self.flow.length / self.diffusivity

    @property
    def cell_peclet(self) -> float:
        return self.flow.u_lattice / self.d_lattice

    @property
    def damkohler(self) -> float:
        return self.rate * self.damkohler_length / self.flow.velocity

    def to_json(self) -> dict[str, Any]:
        base = self.flow.to_json()
        base["inputs"].update({"D": {"value": self.diffusivity, "unit": "m**2/s"}, "k": {"value": self.rate, "unit": "1/s"}, "L_Da": {"value": self.damkohler_length, "unit": "m"}})
        base["rows"] += [
            _row("Sc", self.schmidt, None, "Sc = nu / D", "PLAN.md §6 (definition)"),
            _row("Pe", self.peclet, None, "Pe = U L / D = Re Sc", "PLAN.md §6 (derived)"),
            _row("Da", self.damkohler, None, "Da = k L_Da / U", "T2 (Da = tau k, tau = L_Da / U)"),
            _row("D_lat", self.d_lattice, None, "D_lat = D dt / dx^2", "PLAN.md §6, L4 eq. (2.51)"),
            _row("tau_g", self.tau_g, None, "tau_g = 3 D_lat + 1/2", "L4 eq. (2.51), c_s^2 = 1/3"),
            _row("Pe_cell", self.cell_peclet, None, "Pe_cell = U_lat / D_lat", "PLAN.md §6 (derived)"),
            _row("k_lat", self.k_lattice, None, "k_lat = k dt", "PLAN.md §6"),
        ]
        return base


def species_mapping(flow: LatticeMapping, *, diffusivity: float | None, schmidt: float | None, rate: float | None, damkohler: float | None, damkohler_length: float, path: str = "parameters") -> SpeciesMapping:
    if (diffusivity is None) == (schmidt is None):
        raise UnitError(path, "give exactly one of the diffusivity or the Schmidt number Sc", 'add "Sc": 1 or "diffusivity": {"value": 1e-9, "unit": "m**2/s"}')
    if diffusivity is None:
        assert schmidt is not None
        if not schmidt > 0:
            raise UnitError(f"{path}.Sc", "must be positive")
        diffusivity = flow.viscosity / schmidt
    elif not diffusivity > 0:
        raise UnitError(f"{path}.diffusivity", "must be positive")
    if rate is not None and damkohler is not None:
        raise UnitError(path, "give at most one of the reaction rate and the Damköhler number Da")
    if damkohler is not None:
        if damkohler < 0:
            raise UnitError(f"{path}.Da", "must be >= 0")
        rate = damkohler * flow.velocity / damkohler_length
    rate = 0.0 if rate is None else rate
    if rate < 0:
        raise UnitError(f"{path}.rate", "must be >= 0 (a first-order sink)")
    return SpeciesMapping(flow=flow, diffusivity=diffusivity, rate=rate, damkohler_length=damkohler_length)
