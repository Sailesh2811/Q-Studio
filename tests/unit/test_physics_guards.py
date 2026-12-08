"""Guards, units and scenario validation for the flow solver (Phase 2.0 M1; PLAN.md §6–§7).

Every refusal must carry a reason and a fix; one test per guard.
"""

from __future__ import annotations

import copy
import math

import numpy as np
import pytest

from physicskit import cavity_scenario, channel_scenario
from qstudio_physics.errors import GuardRefused, ScenarioError, UnitError
from qstudio_physics.guards import check_flow, enforce, measured, re_max, tau_margin_floor
from qstudio_physics.limits import Limits, limits_from, load_limits
from qstudio_physics.scenario import parse_flow
from qstudio_physics.units import LatticeMapping, flow_mapping, to_si

BIG = Limits(max_grid_cells=10**6, max_steps=10**7, source="test")


def mapping(*, re: float, n: float, u_lat: float = 0.05) -> LatticeMapping:
    """L = 1 m, U = 1 m/s, so ν = 1/Re; N nodes along L."""
    return LatticeMapping(length=1.0, velocity=1.0, viscosity=1.0 / re, nodes=n, u_lattice=u_lat)


def levels(m: LatticeMapping, collision: str = "regularized", *, nx: int = 64, ny: int = 64, nz: int = 1, steps: int = 1000, limits: Limits = BIG) -> dict[str, str]:
    return {r.name: r.level for r in check_flow(m, collision=collision, nx=nx, ny=ny, nz=nz, steps=steps, limits=limits)}


def refused(m: LatticeMapping, name: str, **kw: object) -> str:
    results = check_flow(m, collision=str(kw.pop("collision", "regularized")), nx=int(kw.pop("nx", 64)), ny=int(kw.pop("ny", 64)), nz=int(kw.pop("nz", 1)), steps=int(kw.pop("steps", 1000)), limits=kw.pop("limits", BIG))  # type: ignore[arg-type]
    with pytest.raises(GuardRefused) as info:
        enforce(results)
    exc = info.value
    row = next(r for r in exc.results if r.name == name)
    assert row.level == "refuse" and row.reason and row.fix, row
    assert f"{name}: " in str(exc) and "Fix: " in str(exc)
    assert exc.to_json()["code"] == "guard_refused"
    return str(exc)


def test_a_sound_setup_passes_every_guard() -> None:
    lv = levels(mapping(re=100, n=64))
    assert set(lv.values()) == {"ok"}, lv


def test_tau_positive() -> None:
    m = LatticeMapping(length=1.0, velocity=1.0, viscosity=1e-30, nodes=64, u_lattice=0.05)
    assert m.tau == 0.5
    refused(m, "tau_positive")


def test_tau_margin_refuses_and_warns_from_the_measured_map() -> None:
    """The floor is the smallest τ − ½ of any stable run in the map for the collision (VERIFICATION.md)."""
    floor = tau_margin_floor("regularized")
    assert 0.005 < floor < 0.02  # measured: 0.0126 (lid cavity, every N)
    # τ − ½ = 3 U_lat (N − 1)/Re: pick U_lat to land below, between and above the floor at N = 33, Re = 20
    u = lambda margin: margin * 20 / (3 * 32)  # noqa: E731
    assert "raise the resolution" in refused(mapping(re=20, n=33, u_lat=u(0.5 * floor)), "tau_margin")
    assert levels(mapping(re=20, n=33, u_lat=u(1.5 * floor)))["tau_margin"] == "warn"
    assert levels(mapping(re=20, n=33, u_lat=u(3.0 * floor)))["tau_margin"] == "ok"
    assert tau_margin_floor("bgk") > floor and tau_margin_floor("mrt") > tau_margin_floor("bgk")


def test_tau_upper_warns() -> None:
    assert levels(mapping(re=5, n=101))["tau_upper"] == "warn"  # ν_lat = 1, τ = 3.5


def test_mach_refuses_and_warns() -> None:
    assert "lower U_lat" in refused(mapping(re=100, n=64, u_lat=0.2), "mach")  # Ma = 0.346
    assert levels(mapping(re=100, n=64, u_lat=0.1))["mach"] == "warn"  # Ma = 0.173


def test_stability_against_re_and_resolution_from_the_measured_map() -> None:
    """Re_max(N) is interpolated between the measured N = 32, 64, 96 (lid cavity, U_lat = 0.05) and
    extrapolated by a line outside them (with a warning)."""
    pts = measured("flow", "regularized")
    assert [n for n, _ in pts] == [32.0, 64.0, 96.0]
    assert re_max("regularized", 64) == pytest.approx(pts[1][1])
    assert re_max("regularized", 48) == pytest.approx((pts[0][1] + pts[1][1]) / 2)
    assert re_max("bgk", 64) < re_max("regularized", 64) and re_max("mrt", 64) < re_max("bgk", 64)
    msg = refused(mapping(re=1.1 * re_max("regularized", 64), n=64), "stability_re_n")
    assert "raise the resolution N" in msg
    assert "switch to the regularized collision" in refused(mapping(re=1.1 * re_max("bgk", 64), n=64), "stability_re_n", collision="bgk")
    assert levels(mapping(re=50, n=64), "mrt")["collision_verified"] == "ok"  # order 2 on A1 since s2 = 1/tau (M3)
    assert levels(mapping(re=50, n=20))["stability_re_n"] == "warn"  # outside the measured N: extrapolated
    assert levels(mapping(re=50, n=64, u_lat=0.08))["stability_re_n"] == "warn"  # above the map's U_lat


def test_grid_and_step_caps_from_config() -> None:
    small = Limits(max_grid_cells=1000, max_steps=500, source="config/multiphysics.yaml (multiphysics)")
    assert "smaller grid" in refused(mapping(re=100, n=64), "grid_cells", limits=small)
    assert "fewer steps" in refused(mapping(re=100, n=64), "steps", limits=small, nx=10, ny=10)


def test_3d_mrt_and_high_reynolds_are_refused() -> None:
    # 3D is supported since Phase 2.1 (D3Q19), with BGK or regularized; MRT is the D2Q9 model only.
    assert "D2Q9" in refused(mapping(re=100, n=64), "collision_3d", nz=8, collision="mrt")
    assert "not supported" in refused(mapping(re=2000, n=128), "reynolds_supported")


def test_the_supported_limits_themselves_are_supported() -> None:
    """M8 (found while writing eval cases): Re = 1000 came back from ν as 1000.0000000000001 and was refused."""
    from qstudio_physics.builder import TEMPLATES, validate_scenario

    for tid, key, value, guard in (("lid_cavity", "Re", 1000, "reynolds_supported"), ("heated_cavity", "Ra", 1e6, "rayleigh_supported")):
        s = copy.deepcopy(TEMPLATES[tid]["scenario"])
        s["parameters"][key] = value
        row = next(g for g in validate_scenario(s, limits=load_limits())["guards"] if g["name"] == guard)
        assert row["level"] == "ok", (tid, row)
        s["parameters"][key] = value * 1.001
        row = next(g for g in validate_scenario(s, limits=load_limits())["guards"] if g["name"] == guard)
        assert row["level"] == "refuse", (tid, row)


def test_the_configured_caps_are_read_from_multiphysics_yaml() -> None:
    lim = load_limits()
    assert lim.max_grid_cells == 262144 and lim.max_steps == 5_000_000
    assert "multiphysics" in lim.source
    with pytest.raises(RuntimeError, match="multiphysics"):
        limits_from({}, "config/x.yaml")


# -- units ---------------------------------------------------------------------------


def test_units_convert_to_si_and_check_dimensions() -> None:
    assert to_si({"value": 2.5, "unit": "cm"}, "length", "p") == pytest.approx(0.025)
    assert to_si({"value": 3, "unit": "mm/s"}, "velocity", "p") == pytest.approx(0.003)
    assert to_si({"value": 1, "unit": "mm**2/s"}, "viscosity", "p") == pytest.approx(1e-6)
    with pytest.raises(UnitError, match=r"viscosity: expected \[length\] \*\* 2 / \[time\], got 'm/s'"):
        to_si({"value": 1e-6, "unit": "m/s"}, "viscosity", "scenario.parameters.viscosity")
    with pytest.raises(UnitError, match="unknown unit"):
        to_si({"value": 1, "unit": "blorps"}, "velocity", "p")
    with pytest.raises(UnitError, match="quantity"):
        to_si(0.1, "length", "p")


def test_the_lattice_mapping() -> None:
    """PLAN.md §6: δx = L/(N−1), δt = U_lat δx/U, ν_lat = U_lat (N−1)/Re, τ = 3ν_lat + ½, Ma = √3 U_lat."""
    m = flow_mapping(0.1, 0.01, nodes=101, u_lattice=0.05, viscosity=1e-5)
    assert m.reynolds == pytest.approx(100)
    assert m.dx == pytest.approx(1e-3)
    assert m.dt == pytest.approx(0.05 * 1e-3 / 0.01)
    assert m.nu_lattice == pytest.approx(0.05 * 100 / 100)
    assert m.nu_lattice == pytest.approx(1e-5 * m.dt / m.dx**2)
    assert m.tau == pytest.approx(3 * 0.05 + 0.5)
    assert m.mach == pytest.approx(math.sqrt(3) * 0.05)
    assert m.velocity_to_physical(m.velocity_to_lattice(0.007)) == pytest.approx(0.007)
    table = m.to_json()
    assert {r["symbol"] for r in table["rows"]} == {"Re", "dx", "dt", "nu_lat", "tau", "Ma"}
    assert all(r["source"] for r in table["rows"])
    assert flow_mapping(0.1, 0.01, nodes=101, u_lattice=0.05, reynolds=100).viscosity == pytest.approx(1e-5)
    with pytest.raises(UnitError, match="contradicts"):
        flow_mapping(0.1, 0.01, nodes=101, u_lattice=0.05, viscosity=1e-5, reynolds=50)
    with pytest.raises(UnitError, match="viscosity or the Reynolds"):
        flow_mapping(0.1, 0.01, nodes=101, u_lattice=0.05)


# -- scenarios -----------------------------------------------------------------------


def test_a_channel_scenario_parses_with_its_mapping_and_guards() -> None:
    scn = parse_flow(channel_scenario(), limits=BIG)
    assert scn.mapping.reynolds == pytest.approx(10)
    assert scn.mapping.nodes == pytest.approx(9)  # 8 mm at δx = 1 mm
    assert [b.side for b in scn.blocks if b.side] == ["left", "right"]
    assert {g.name for g in scn.guards} >= {"tau_margin", "mach", "stability_re_n", "grid_cells", "steps"}
    assert len(scn.sha256) == 64
    bcs = scn.boundaries()
    assert bcs[0].kind == "velocity" and bcs[0].ux is not None and bcs[0].ux.max() == pytest.approx(0.05, rel=0.02)


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda s: s["blocks"].pop(0), "edge has cells in no block"),
        (lambda s: s["blocks"][3].update(type="solid"), "an inlet needs at least one outlet"),
        (lambda s: s["blocks"].append({"type": "solid", "rect": [16, 1, 16, 8]}), "not connected to any outlet"),
        (lambda s: s["blocks"].append({"type": "solid", "rect": [5, 0, 6, 0]}), "overlaps block 0"),
        (lambda s: s["blocks"][2].update(direction="-x"), "flows inward, \\+x"),
        (lambda s: s["parameters"].update(viscosity={"value": 1e-6, "unit": "m/s"}), "expected \\[length\\] \\*\\* 2 / \\[time\\]"),
        (lambda s: s["parameters"].update(equilibrium="d2q9i"), "collision 'bgk' only"),
        (lambda s: s.update(module="flow_thermal"), "not supported here"),
        (lambda s: s.update(module="thermal_flow"), "use the lbm_thermal_flow node"),
        (lambda s: s["blocks"].append({"type": "heater", "rect": [1, 1, 1, 1]}), "not available in module 'flow'"),
        (lambda s: s["blocks"].append({"type": "lava", "rect": [1, 1, 1, 1]}), "unknown block type"),
        (lambda s: s["parameters"].pop("max_steps"), "max_steps"),
        (lambda s: s["grid"].update(nx=4), "between 8 and 1024"),
        (lambda s: s.update(colour="red"), "unknown fields"),
        (lambda s: s["blocks"][3].update(rect=[32, 0, 32, 0]), "lone corner cell is ambiguous|overlaps"),
    ],
)
def test_invalid_scenarios_are_refused_with_a_reason(edit: object, match: str) -> None:
    s = copy.deepcopy(channel_scenario())
    edit(s)  # type: ignore[operator]
    with pytest.raises(ScenarioError, match=match):
        parse_flow(s, limits=BIG)


def test_a_guard_refusal_stops_the_scenario_before_allocation() -> None:
    with pytest.raises(GuardRefused, match="mach"):
        parse_flow(channel_scenario(u_lattice=0.25), limits=BIG)
    with pytest.raises(GuardRefused, match="grid_cells"):
        parse_flow(channel_scenario(), limits=Limits(100, 10**6))
    results = parse_flow(channel_scenario(u_lattice=0.25), limits=BIG, enforce_guards=False).guards
    assert next(r for r in results if r.name == "mach").level == "refuse"


def test_a_moving_wall_must_move_along_its_edge() -> None:
    s = cavity_scenario()
    s["blocks"][3]["direction"] = "-y"
    with pytest.raises(ScenarioError, match="moves along it"):
        parse_flow(s, limits=BIG)
    assert parse_flow(cavity_scenario(), limits=BIG).blocks[3].side == "top"


# -- M2: thermal and species guards, mappings and scenarios ------------------------------------

from physicskit import species_channel_scenario, thermal_cavity_scenario  # noqa: E402
from qstudio_physics.guards import CELL_PECLET_WARN, check_species, check_thermal, ra_max  # noqa: E402
from qstudio_physics.scenario import parse_species, parse_thermal  # noqa: E402
from qstudio_physics.units import species_mapping, thermal_mapping  # noqa: E402


def tmap(*, ra: float, n: float = 65, pr: float = 0.71, u_b: float = 0.05) -> object:
    return thermal_mapping(1.0, rayleigh=ra, prandtl=pr, nodes=n, u_lattice=u_b, delta_t=10.0)


def tlevels(m: object, collision: str = "regularized") -> dict[str, str]:
    return {r.name: r.level for r in check_thermal(m, collision=collision, nx=66, ny=66, nz=1, steps=1000, limits=BIG)}  # type: ignore[arg-type]


def test_the_thermal_mapping() -> None:
    """PROBLEMS.md P2 (derived): ν = U_b L sqrt(Pr/Ra), κ = ν/Pr, gβΔT = U_b²/L; τ = 3ν + ½ [L1]; τ_g = 3κ + ½ [L4]."""
    m = thermal_mapping(0.1, rayleigh=1e4, prandtl=0.71, nodes=65, u_lattice=0.05, delta_t=10.0, viscosity=1.5e-5)
    assert m.nu_lattice == pytest.approx(0.05 * 64 * math.sqrt(0.71 / 1e4))
    assert m.kappa_lattice == pytest.approx(m.nu_lattice / 0.71)
    assert m.gbeta_dt_lattice == pytest.approx(0.05**2 / 64)
    # Ra = gβΔT L³/(νκ) [T1 eq. (2)] holds in lattice units
    assert m.gbeta_dt_lattice * 64**3 / (m.nu_lattice * m.kappa_lattice) == pytest.approx(1e4)
    assert m.tau_g == pytest.approx(3 * m.kappa_lattice + 0.5)
    assert m.dt == pytest.approx(m.nu_lattice * m.dx**2 / 1.5e-5)
    assert {r["symbol"] for r in m.to_json()["rows"]} >= {"Ra", "Pr", "nu_lat", "kappa_lat", "tau_g", "Ma"}
    with pytest.raises(UnitError, match="must differ"):
        thermal_mapping(0.1, rayleigh=1e4, prandtl=0.71, nodes=65, u_lattice=0.05, delta_t=0.0)


def test_thermal_guards() -> None:
    assert set(tlevels(tmap(ra=1e4)).values()) == {"ok"}, tlevels(tmap(ra=1e4))
    assert tlevels(tmap(ra=1e7))["rayleigh_supported"] == "refuse"
    # Measured: every BGK and regularized Ra limit is above the supported 1e6 (the heated cavity stayed stable up to the
    # sweep's cap), so within the supported range only rayleigh_supported refuses for them.
    assert ra_max("regularized", 64) > 1e6 and ra_max("bgk", 16) > 1e6
    assert tlevels(tmap(ra=1e8, n=17), "bgk")["stability_ra_n"] == "refuse"
    assert tlevels(tmap(ra=1e4, pr=7.0))["stability_ra_n"] == "warn"  # the map was measured at Pr = 0.71
    assert tlevels(tmap(ra=1e4, pr=1e5))["tau_g_margin"] == "refuse"  # τ_g − ½ = 3κ, κ = ν/Pr tiny
    assert tlevels(tmap(ra=1e4, u_b=0.08))["mach"] == "warn"  # Ma = √3 · 0.08
    # M3: MRT with s2 = 1/tau collapsed in the heated cavity (Ra_max 1.5e4 at N = 64). M4: thermal runs use [L2]'s
    # s2 = 1.63 instead, and the re-measured map is stable up to the sweep's cap again at N = 16, 32 and 64.
    assert ra_max("mrt", 16) > 1e6 and ra_max("mrt", 64) > 1e6
    assert tlevels(tmap(ra=1e5), "mrt")["stability_ra_n"] == "ok"
    assert tlevels(tmap(ra=1e6), "mrt")["stability_ra_n"] == "ok"  # n = 64, inside the measured range


def test_mrt_uses_the_lallemand_luo_energy_rate_for_thermal_flow_only() -> None:
    """M4: s2 = 1.63 ([L2] §6) for natural convection; isothermal flow keeps the user's s2 = 1/tau (M3)."""
    from qstudio_physics.collision import MRT, S2_THERMAL, make_collision

    iso, hot = make_collision("mrt", 0.6), make_collision("mrt", 0.6, thermal=True)
    assert isinstance(iso, MRT) and isinstance(hot, MRT)
    assert iso.rates()[1] == pytest.approx(1 / 0.6) and hot.rates()[1] == S2_THERMAL == 1.63
    assert list(iso.rates()[2:]) == list(hot.rates()[2:])  # only s2 differs
    assert make_collision("regularized", 0.6, thermal=True) == make_collision("regularized", 0.6)


def test_resolution_against_rayleigh_warns_below_the_study_minimum() -> None:
    """PLAN.md §7 "resolution vs Ra", from the M3 P2 study: n >= 32 up to Ra = 1e4, 64 at 1e5, 128 at 1e6 (warn)."""
    assert tlevels(tmap(ra=1e4, n=33))["resolution_ra"] == "ok"  # nodes = n + 1
    assert tlevels(tmap(ra=1e4, n=17))["resolution_ra"] == "warn"
    assert tlevels(tmap(ra=5e4, n=33))["resolution_ra"] == "warn"  # takes the requirement of 1e5
    assert tlevels(tmap(ra=1e6, n=65))["resolution_ra"] == "warn" and tlevels(tmap(ra=1e6, n=129))["resolution_ra"] == "ok"


def test_the_species_mapping_and_guards() -> None:
    """D_lat = D δt/δx², Sc = ν/D, Pe = Re·Sc, Da = k L_Da/U [T2], k_lat = k δt, Pe_cell = U_lat/D_lat."""
    f = flow_mapping(0.1, 0.01, nodes=101, u_lattice=0.05, viscosity=1e-5)
    s = species_mapping(f, diffusivity=None, schmidt=2.0, rate=None, damkohler=1.0, damkohler_length=0.5)
    assert s.diffusivity == pytest.approx(5e-6) and s.peclet == pytest.approx(f.reynolds * 2.0)
    assert s.d_lattice == pytest.approx(5e-6 * f.dt / f.dx**2) and s.cell_peclet == pytest.approx(0.05 / s.d_lattice)
    assert s.rate == pytest.approx(1.0 * 0.01 / 0.5) and s.k_lattice == pytest.approx(s.rate * f.dt)
    with pytest.raises(UnitError, match="exactly one of the diffusivity or the Schmidt"):
        species_mapping(f, diffusivity=1e-9, schmidt=1.0, rate=None, damkohler=None, damkohler_length=1.0)

    def lv(**kw: float) -> dict[str, str]:
        m = species_mapping(f, diffusivity=None, schmidt=kw.get("sc", 1.0), rate=None, damkohler=kw.get("da", 0.0), damkohler_length=0.1)
        return {r.name: r.level for r in check_species(m, collision="regularized", nx=101, ny=20, nz=1, steps=1000, limits=BIG)}

    assert lv()["cell_peclet"] == "ok" and lv()["reaction_rate"] == "ok"
    assert lv(sc=2 * CELL_PECLET_WARN)["cell_peclet"] == "warn"  # Pe_cell = U_lat/D_lat = Sc · Re/(N − 1) = Sc here
    assert lv(da=1e4)["reaction_rate"] == "refuse"


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda s: s["blocks"].append({"type": "inlet", "rect": [0, 0, 0, 0]}), "not available in module 'thermal_flow'"),
        (lambda s: s.update(blocks=[{"type": "solid", "rect": b["rect"]} for b in s["blocks"]]), "needs heater and/or cooler"),
        (lambda s: s["blocks"][1].update(temperature={"value": 30, "unit": "degC"}), "must differ"),
        (lambda s: s["blocks"][0].update(temperature={"value": 30, "unit": "m"}), "expected \\[temperature\\]"),
        (lambda s: s["parameters"].pop("Ra"), "Rayleigh"),
        (lambda s: s["parameters"].update(gravity="down"), "gravity"),
        (lambda s: s["parameters"].update(Re=10), "unknown parameters"),
    ],
)
def test_invalid_thermal_scenarios_are_refused(edit: object, match: str) -> None:
    s = copy.deepcopy(thermal_cavity_scenario())
    edit(s)  # type: ignore[operator]
    with pytest.raises(ScenarioError, match=match):
        parse_thermal(s, limits=BIG)


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda s: s["blocks"][2].pop("concentration"), "concentration: required"),
        (lambda s: s["blocks"][2].update(concentration={"value": 1, "unit": "K"}), "substance"),
        (lambda s: s["blocks"][2].update(profile_span=[2, 8]), "must contain the block's cells"),
        (lambda s: s["parameters"].pop("Sc"), "exactly one of the diffusivity or the Schmidt"),
        (lambda s: s["parameters"].update(rate={"value": 1, "unit": "1/s"}), "at most one of the reaction rate"),
        (lambda s: s["blocks"].append({"type": "heater", "rect": [10, 3, 10, 3]}), "not available in module 'species'"),
    ],
)
def test_invalid_species_scenarios_are_refused(edit: object, match: str) -> None:
    s = copy.deepcopy(species_channel_scenario())
    edit(s)  # type: ignore[operator]
    with pytest.raises(ScenarioError, match=match):
        parse_species(s, limits=BIG)


def test_m2_scenarios_parse() -> None:
    t = parse_thermal(thermal_cavity_scenario(), limits=BIG)
    assert t.t_hot - t.t_cold == pytest.approx(10.0) and t.theta(t.t_hot) == 1.0 and t.mapping.l_lattice == pytest.approx(16)
    sp = parse_species(species_channel_scenario(), limits=BIG)
    assert sp.c_ref == 1.0 and sp.species is not None and sp.species.damkohler == pytest.approx(0.5)
    # the two inlet halves share one parabola over rows 1…8
    ux = np.concatenate([bc.ux for bc in sp.boundaries() if bc.kind == "velocity"])  # type: ignore[misc]
    assert ux.max() == pytest.approx(0.05 * (1 - (0.5 / 4) ** 2), rel=1e-12)
