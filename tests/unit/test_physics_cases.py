"""Benchmark cases, grid-convergence estimates and reference tables (Phase 2.0 M3; docs/multiphysics/VERIFICATION.md)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from qstudio_physics import load_limits, parse_flow, parse_species, parse_thermal
from qstudio_physics.cases import CAVITY_POINTS, parse_case, run_case, run_level, scenario
from qstudio_physics.errors import ScenarioError
from qstudio_physics.gci import FS_THREE_GRID, observed_orders, three_grid
from qstudio_physics.references import DATA, compare, de_vahl_davis1983, marchi2009
from qstudio_physics.verification import COARSE_CHECKS, ORDER_BAND

ROOT = Path(__file__).resolve().parents[2]


# -- gci.py ---------------------------------------------------------------------------------


def test_three_grid_recovers_a_second_order_sequence() -> None:
    """f(h) = 1 + 0.3 h² on h = 1/32, 1/64, 1/128: p = 2, f_ext = 1, U = F_s |f2 − f1|/3, ratio 1 [V2]."""
    f = [1 + 0.3 * h * h for h in (1 / 128, 1 / 64, 1 / 32)]
    e = three_grid(*f, grids=(128, 64, 32))
    assert e.p == pytest.approx(2.0, abs=1e-9) and e.extrapolated == pytest.approx(1.0, abs=1e-12)
    assert e.u == pytest.approx(FS_THREE_GRID * abs(f[1] - f[0]) / 3.0)
    assert e.asymptotic_ratio == pytest.approx(1.0, abs=1e-3)
    unc = e.uncertainty()
    assert unc == {"u": e.u, "method": "gci-3grid", "grids": [128, 64, 32], "p": e.p, "Fs": 1.25}


def test_three_grid_refuses_an_order_it_cannot_define() -> None:
    e = three_grid(1.0, 1.1, 1.05, grids=(4, 2, 1))  # oscillating
    assert e.p is None and e.u is None and e.uncertainty() is None and "not monotone" in (e.reason or "")
    same = three_grid(2.0, 2.0, 2.0, grids=(4, 2, 1))
    assert same.u == 0.0 and same.uncertainty() is None
    assert observed_orders([4e-2, 1e-2, 2.5e-3]) == [pytest.approx(2.0), pytest.approx(2.0)]


# -- references.py --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["marchi_2009_tables6_7.csv", "de_vahl_davis_1983_table5.csv", "ku_1987_via_rahmati_2009_table4.csv", "tric_2000_nusselt.csv"])
def test_the_packaged_tables_are_the_documented_ones(name: str) -> None:
    assert (DATA / name).read_bytes() == (ROOT / "docs/multiphysics/data" / name).read_bytes()


def test_reference_values_read_from_the_tables() -> None:
    m = marchi2009(100.0)
    assert m["psi_min"].value == -1.035212e-1 and m["psi_min"].e_ref == 1.1e-6  # [B3] Tables 6-7, Re = 100
    assert m["u_centreline@0.5"].value == -2.091491418e-1
    assert {f"u_centreline@{p:g}" for p in CAVITY_POINTS} <= set(m) and {f"v_centreline@{p:g}" for p in CAVITY_POINTS} <= set(m)
    assert marchi2009(1000.0)["v_max"].value == 3.769471e-1
    d = de_vahl_davis1983(1e4)
    assert d["Nu_bar"].value == 2.243 and d["Nu_bar"].e_ref == pytest.approx(0.002 * 2.243)  # [B2] Tables V, VII
    assert d["y_u_max"].value == 0.823 and de_vahl_davis1983(1e6)["w_max"].e_ref == pytest.approx(2.1936)


def _metrics(value: float, u: float | None, p: float = 2.0) -> dict[str, object]:
    entry: dict[str, object] = {"value": value, "unit": None}
    if u is not None:
        entry["uncertainty"] = {"u": u, "method": "gci-3grid", "grids": [64, 32, 16], "p": p, "Fs": 1.25}
    return {"case": {"case": "heated_cavity", "Ra": 1e4}, "metrics": {"Nu_bar": entry}, "profiles": {}}


def test_compare_applies_the_tolerance_policy() -> None:
    """|f − f_ref| ≤ U + e_ref (PROBLEMS.md): 2.243 ± 0.2 % is the reference, e_ref = 0.004486."""
    ok = compare(_metrics(2.250, 0.003), "de_vahl_davis1983")
    assert ok["verification_status"] == "verified" and ok["rows"][0]["tolerance"] == pytest.approx(0.003 + 0.004486)
    bad = compare(_metrics(2.260, 0.003), "de_vahl_davis1983")
    assert bad["verification_status"] == "experimental" and "exceeds" in bad["reasons"][0]
    none = compare(_metrics(2.243, None), "de_vahl_davis1983")
    assert none["verification_status"] == "experimental" and "no grid-convergence estimate" in none["reasons"][0]
    band = compare(_metrics(2.243, 0.003, p=1.2), "de_vahl_davis1983", order_band=(1.5, 2.5))
    assert band["verification_status"] == "experimental" and "asymptotic" in band["reasons"][0]
    with pytest.raises(ValueError, match="tabulates Ra"):
        compare({**_metrics(2.0, 0.1), "case": {"case": "heated_cavity", "Ra": 2e4}}, "de_vahl_davis1983")
    with pytest.raises(ValueError, match="lid_driven_cavity case"):
        compare(_metrics(2.0, 0.1), "marchi2009")


# -- cases.py -------------------------------------------------------------------------------


def test_case_records_are_validated_with_a_fix() -> None:
    with pytest.raises(ScenarioError, match="unknown case"):
        parse_case({"case": "cylinder", "n": 32})
    with pytest.raises(ScenarioError, match="multiple of 16"):
        parse_case({"case": "lid_driven_cavity", "n": 40, "Re": 100, "estimate": "gci-3grid"})
    with pytest.raises(ScenarioError, match="outside the supported"):
        parse_case({"case": "heated_cavity", "n": 32, "Ra": 1e7})
    with pytest.raises(ScenarioError, match="required"):
        parse_case({"case": "channel_reaction", "n": 16, "Re": 10})
    c = parse_case({"case": "lid_driven_cavity", "n": 64, "Re": 100, "estimate": "gci-3grid"})
    assert c.grids() == [64, 32, 16]
    # Diffusive scaling: U_lat doubles as the grid halves (default 0.025 on the finest of three grids).
    assert [c.at(n).u_lattice for n in c.grids()] == [0.025, 0.05, 0.1]


@pytest.mark.parametrize(
    ("record", "parse"),
    [
        ({"case": "lid_driven_cavity", "n": 32, "Re": 100}, parse_flow),
        ({"case": "heated_cavity", "n": 32, "Ra": 1e4}, parse_thermal),
        ({"case": "channel_reaction", "n": 16, "Re": 10, "Sc": 10, "Da": 1}, parse_species),
    ],
)
def test_each_case_is_an_ordinary_scenario_that_passes_the_guards(record: dict[str, object], parse: object) -> None:
    scn = parse(scenario(parse_case(record)), limits=load_limits())  # type: ignore[operator]
    assert not [g for g in scn.guards if g.level == "refuse"]


def test_the_cavity_is_square_at_every_resolution() -> None:
    """Half-way side walls n cells apart; Zou–He bottom and lid rows n cells apart; δx = L/n."""
    for n in (16, 32, 64):
        scn = parse_flow(scenario(parse_case({"case": "lid_driven_cavity", "n": n, "Re": 100})), limits=load_limits())
        solid = scn.solid()[0]
        fluid_cols = (~solid[n // 2]).sum()
        assert fluid_cols == n and scn.ny - 1 == n  # width n (walls half a cell beyond), height n (wall nodes)
        assert scn.mapping.dx == pytest.approx(1.0 / n) and scn.mapping.nu_lattice == pytest.approx(0.05 * n / 100)


def test_the_channel_mapping_uses_the_mean_velocity_and_channel_length() -> None:
    scn = parse_species(scenario(parse_case({"case": "channel_reaction", "n": 16, "Re": 10, "Sc": 10, "Da": 1})), limits=load_limits())
    sp = scn.species
    assert sp is not None
    assert sp.peclet == pytest.approx(100.0) and sp.damkohler == pytest.approx(1.0)
    # Da = k L/U with L = 10 H: k_lat = Da U_lat / (10 n).
    assert sp.k_lattice == pytest.approx(0.05 / 160)
    assert math.isclose(scn.mapping.dx, 1 / 16)


# -- fast CI regression on the coarsest grid of each template study (VERIFICATION.md, M3) ------------


def _flat(m: dict[str, object]) -> dict[str, float]:
    out = {k: v[0] for k, v in m["scalars"].items()}  # type: ignore[attr-defined]
    for prof in ("u_centreline", "v_centreline"):
        if prof in m:
            for pt, v in zip(m[prof]["points"], m[prof]["values"], strict=True):  # type: ignore[index]
                out[f"{prof}@{pt:g}"] = v
    return out


@pytest.mark.parametrize("study", sorted(COARSE_CHECKS))
def test_the_coarse_grid_reproduces_its_study_value_within_the_study_tolerance(study: str) -> None:
    """Each value: equal to the study's own to 1e-6 (runs stop at a steady residual of 1e-8 per 100 steps, so
    iteration differences are far smaller; a change in the numerics shows here and must come with a new study and
    SOLVER_VERSION), and within the study's coarse-grid GCI (+ e_ref) of the reference or of the Richardson value."""
    spec = COARSE_CHECKS[study]
    got = _flat(run_level(parse_case(spec["case"]), limits=load_limits()).metrics)
    for name, (value, target, tol) in spec["values"].items():
        assert got[name] == pytest.approx(value, rel=1e-6, abs=1e-9), name
        assert abs(got[name] - target) <= tol, (name, got[name], target, tol)


def test_the_channel_without_reaction_converts_nothing_and_with_it_stays_below_plug_flow() -> None:
    """Analytic limits (PROBLEMS.md P3): Da = 0 gives X = 0 (species balance); for a first-order reaction no
    residence-time distribution beats plug flow at the same mean residence time V/Q (Jensen's inequality on
    e^(−kt), derived), so X < 1 − e^(−k V/Q). Here V/Q = (10 − 2·(1/8)(1/2)) H/U."""
    base = {"case": "channel_reaction", "n": 8, "Re": 10, "Sc": 10, "u_lattice": 0.05}
    no_reaction = run_level(parse_case({**base, "Da": 0}), limits=load_limits())
    assert abs(no_reaction.metrics["scalars"]["conversion"][0]) < 1e-6
    x = COARSE_CHECKS["p3-template"]["values"]["conversion"][0]
    assert 0 < x < 1 - math.exp(-1.0 * (10 - 2 * 0.125 * 0.5) / 10)


# -- slow: the grid studies themselves (VERIFICATION.md, M3; minutes each) -----------------------------


@pytest.mark.slow
def test_p1_centreline_errors_fall_at_second_order_under_diffusive_scaling() -> None:
    """P1, Re = 100, n = 32, 64, 128 (U_lat 0.1, 0.05, 0.025): RMS error of each centreline profile against [B3]
    falls at an order in the frozen band on both grid pairs (measured 2.22, 2.23 and 1.94, 2.06)."""
    out = run_case({"case": "lid_driven_cavity", "n": 128, "Re": 100, "estimate": "gci-3grid"}, limits=load_limits())
    assert out["converged"]
    ref = marchi2009(100.0)
    fine = out["profiles"]
    for prof in ("u_centreline", "v_centreline"):
        errs = []
        for g in reversed(out["grids"]):  # coarse -> fine
            vals = g["profile_values"][prof]
            errs.append(math.sqrt(sum((v - ref[f"{prof}@{p:g}"].value) ** 2 for p, v in zip(CAVITY_POINTS, vals, strict=True)) / 15))
        p = observed_orders(errs)
        assert all(ORDER_BAND[0] <= x <= ORDER_BAND[1] for x in p if x is not None), (prof, errs, p)
    assert len(fine["u_centreline"]["values"]) == 15


@pytest.mark.slow
def test_p2_at_ra_1e4_lies_within_the_policy_tolerance_of_de_vahl_davis() -> None:
    """The heated-cavity template's study (n = 64, 32, 16): every Table V quantity within U + e_ref [B2]."""
    out = run_case({"case": "heated_cavity", "n": 64, "Ra": 1e4, "estimate": "gci-3grid"}, limits=load_limits())
    c = compare(out, "de_vahl_davis1983")
    assert out["converged"] and c["compared"] == 7 and c["passed"] == 7, c["reasons"]


@pytest.mark.slow
def test_p3_metrics_converge_with_a_defined_order() -> None:
    """The channel template's study (n = 32, 16, 8): mixing index, conversion and pressure drop all have a defined
    observed order between 1.5 and 3 (measured 2.57, 2.15, 1.99) and the conversion stays below plug flow."""
    out = run_case({"case": "channel_reaction", "n": 32, "Re": 10, "Sc": 10, "Da": 1, "estimate": "gci-3grid"}, limits=load_limits())
    assert out["converged"]
    for name in ("mixing_index", "conversion", "pressure_drop"):
        unc = out["metrics"][name].get("uncertainty")
        assert unc is not None and 1.5 <= unc["p"] <= 3.0, (name, out["study"][name])
    assert out["metrics"]["conversion"]["value"] < 1 - math.exp(-(10 - 0.125) / 10)
