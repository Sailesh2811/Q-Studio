"""Field units are honest (M6 fix of the M5 "0.0021601 – 0.99784 K" legend).

Root cause: the heated-cavity case (``cases.py``) wrote the dimensionless benchmark walls θ = 1 and
θ = 0 as ``1 K`` and ``0 K``, and the frame writer labelled ``T = T_c + θ (T_h − T_c)`` kelvin, so a
dimensionless run showed a kelvin legend. Now a heater/cooler carries either a physical
``temperature`` or a dimensionless ``theta``; θ is only converted to K when T_ref and ΔT are known.
"""

from __future__ import annotations

import copy
from typing import Any

import numpy as np
import pytest
from physicskit import species_channel_scenario, thermal_cavity_scenario
from qstudio_physics import load_limits, parse_thermal, run_species, run_thermal_flow
from qstudio_physics.cases import parse_case
from qstudio_physics.cases import scenario as case_scenario
from qstudio_physics.errors import ScenarioError, UnitError
from qstudio_physics.frames import MemoryFieldStore, read_final, read_manifest
from qstudio_physics.units import to_si

BIG = load_limits()


def _theta_cavity(**params: Any) -> dict[str, Any]:
    s = copy.deepcopy(thermal_cavity_scenario(max_steps=200, frames=3, frame_every=50))
    s["blocks"][0] = {"type": "heater", "rect": s["blocks"][0]["rect"], "theta": 1}
    s["blocks"][1] = {"type": "cooler", "rect": s["blocks"][1]["rect"], "theta": 0}
    s["parameters"].update(params)
    return s


def _units(out: dict[str, Any], store: MemoryFieldStore) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest = read_manifest(store, out["field_ref"])
    return {f["name"]: f["unit"] for f in manifest["fields"]}, manifest


def test_theta_blocks_without_reference_temperatures_store_dimensionless_theta() -> None:
    store = MemoryFieldStore()
    out = run_thermal_flow(_theta_cavity(), limits=BIG, store=store)
    units, manifest = _units(out, store)
    assert units == {"ux": "kappa/L", "uy": "kappa/L", "rho": "lattice", "theta": None}
    assert "T" not in units and manifest["time"]["dt_physical"] is None
    final = read_final(store, manifest)
    fluid = ~final["solid"]
    assert 0.0 <= final["theta"][fluid].min() and final["theta"][fluid].max() <= 1.0
    assert set(out["fields"]["fields"]) == {"theta", "speed", "rho"} and out["fields"]["fields"]["theta"]["unit"] is None
    assert out["diagnostics"]["mapping"]["inputs"]["delta_T"] is None
    assert all("theta" in n and "temperature" not in n for n in out["metrics"]["nusselt"])


def test_theta_blocks_with_reference_temperatures_convert_to_kelvin() -> None:
    store = MemoryFieldStore()
    base = MemoryFieldStore()
    ref = {"reference_temperature": {"value": 20, "unit": "degC"}, "temperature_difference": {"value": 10, "unit": "delta_degC"}}
    out = run_thermal_flow(_theta_cavity(**ref), limits=BIG, store=store)
    plain = run_thermal_flow(_theta_cavity(), limits=BIG, store=base)
    units, manifest = _units(out, store)
    assert units["T"] == "K" and "theta" not in units
    t = read_final(store, manifest)["T"]
    theta = read_final(base, read_manifest(base, plain["field_ref"]))["theta"]
    # T = T_ref + θ ΔT, with T_ref = 293.15 K and ΔT = 10 K: the same run, converted.
    np.testing.assert_allclose(t, 293.15 + 10.0 * theta, rtol=0, atol=1e-9)
    assert out["diagnostics"]["mapping"]["inputs"]["delta_T"] == {"value": pytest.approx(10.0), "unit": "K"}


def test_physical_block_temperatures_give_kelvin_and_match_the_theta_run() -> None:
    store, base = MemoryFieldStore(), MemoryFieldStore()
    out = run_thermal_flow(thermal_cavity_scenario(max_steps=200, frames=3, frame_every=50), limits=BIG, store=store)
    plain = run_thermal_flow(_theta_cavity(), limits=BIG, store=base)
    units, manifest = _units(out, store)
    assert units["T"] == "K"
    t = read_final(store, manifest)["T"]
    theta = read_final(base, read_manifest(base, plain["field_ref"]))["theta"]
    # 20 °C and 30 °C walls: T_ref = 293.15 K, ΔT = 10 K
    np.testing.assert_allclose(t, 293.15 + 10.0 * theta, rtol=0, atol=1e-9)
    disp = next(f for f in manifest["fields"] if f["name"] == "T")["display"]
    assert 293.15 <= disp["min"] < disp["max"] <= 303.15


def test_thermal_velocities_are_m_per_s_only_with_a_viscosity() -> None:
    store = MemoryFieldStore()
    out = run_thermal_flow(_theta_cavity(viscosity={"value": 1.5e-5, "unit": "m**2/s"}), limits=BIG, store=store)
    units, manifest = _units(out, store)
    assert units["ux"] == units["uy"] == "m/s" and units["theta"] is None
    assert manifest["time"]["dt_physical"]["unit"] == "s"
    # m/s and κ/L differ by the factor κ/L = ν/(Pr L): the same run, two units.
    nu, pr, length = 1.5e-5, 0.71, 0.16
    plain_store = MemoryFieldStore()
    plain = run_thermal_flow(_theta_cavity(), limits=BIG, store=plain_store)
    a = read_final(store, manifest)["ux"]
    b = read_final(plain_store, read_manifest(plain_store, plain["field_ref"]))["ux"]
    np.testing.assert_allclose(a, b * nu / pr / length, rtol=1e-9, atol=1e-15)


def test_species_concentration_and_velocity_units() -> None:
    store = MemoryFieldStore()
    out = run_species(species_channel_scenario(max_steps=100, frames=2, frame_every=50), limits=BIG, store=store)
    units, _ = _units(out, store)
    assert units == {"ux": "m/s", "uy": "m/s", "rho": "lattice", "c": "mol/m**3"}


def test_the_heated_cavity_case_is_dimensionless() -> None:
    record = case_scenario(parse_case({"case": "heated_cavity", "n": 16, "Ra": 1000, "Pr": 0.71}))
    heat = [b for b in record["blocks"] if b["type"] in ("heater", "cooler")]
    assert all("theta" in b and "temperature" not in b for b in heat)
    scn = parse_thermal(record, limits=BIG)
    assert not scn.physical and scn.theta_reference == 0.5


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda s: s["blocks"][0].update(temperature={"value": 300, "unit": "K"}), "exactly one of 'temperature'"),
        (lambda s: s["blocks"].__setitem__(1, {"type": "cooler", "rect": s["blocks"][1]["rect"], "temperature": {"value": 300, "unit": "K"}}), "some heaters/coolers"),
        (lambda s: s["parameters"].update(reference_temperature={"value": 300, "unit": "K"}), "give both"),
        (lambda s: s["parameters"].update(reference_temperature={"value": 300, "unit": "K"}, temperature_difference={"value": 10, "unit": "degC"}), "offset"),
        (lambda s: s["parameters"].update(reference_temperature={"value": 300, "unit": "K"}, temperature_difference={"value": -1, "unit": "K"}), "must be positive"),
        (lambda s: s["parameters"].update(initial_temperature={"value": 300, "unit": "K"}), "no physical temperatures"),
        (lambda s: s["blocks"][1].update(theta=1), "must differ"),
    ],
)
def test_inconsistent_temperatures_are_refused(edit: Any, match: str) -> None:
    s = _theta_cavity()
    edit(s)
    with pytest.raises(ScenarioError, match=match):
        parse_thermal(s, limits=BIG)


def test_reference_parameters_are_refused_with_physical_blocks() -> None:
    s = thermal_cavity_scenario()
    s["parameters"]["reference_temperature"] = {"value": 300, "unit": "K"}
    with pytest.raises(ScenarioError, match="the block temperatures define them"):
        parse_thermal(s, limits=BIG)
    s = thermal_cavity_scenario()
    s["blocks"][0]["temperature"] = {"value": -300, "unit": "degC"}
    with pytest.raises(ScenarioError, match="below absolute zero"):
        parse_thermal(s, limits=BIG)


def test_temperature_difference_units() -> None:
    assert to_si({"value": 10, "unit": "delta_degC"}, "temperature_difference", "p") == pytest.approx(10.0)
    assert to_si({"value": 10, "unit": "K"}, "temperature_difference", "p") == pytest.approx(10.0)
    assert to_si({"value": 18, "unit": "delta_degF"}, "temperature_difference", "p") == pytest.approx(10.0)
    with pytest.raises(UnitError, match="offset"):
        to_si({"value": 10, "unit": "degF"}, "temperature_difference", "p")
