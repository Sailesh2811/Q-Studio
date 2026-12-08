"""Phase 2.0 M6: the multiphysics scenario endpoints (validate, estimate, templates, catalog)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from physicskit import cavity_scenario

from qstudio_api.main import app

client = TestClient(app)


def test_catalog_lists_modules_units_limits_and_capabilities() -> None:
    body = client.get("/v1/multiphysics/catalog").json()
    assert body["modules"] == ["flow", "thermal_flow", "species"]
    assert body["block_types"]["thermal_flow"] == ["solid", "heater", "cooler"]
    inlet = {p["name"]: p for p in body["block_properties"]["inlet"]}
    assert inlet["velocity"]["unit"] == "m/s" and "cm/s" in inlet["velocity"]["units"]
    assert body["limits"]["max_grid_cells"] > 0 and body["limits"]["grid"] == {"min": 8, "max": 1024}
    assert {r["feature"] for r in body["capabilities"]["not_supported"]} >= {"3d_inlets_outlets", "turbulence", "compressible"}


def test_templates_are_block_maps() -> None:
    ts = client.get("/v1/multiphysics/templates").json()["templates"]
    assert {t["id"] for t in ts} == {"channel", "obstacle", "lid_cavity", "heated_cavity", "floor_heater", "mixing_channel", "lid_cube", "heated_cube"}
    for t in ts:
        assert t["scenario"]["map"]["rows"] and t["status"] == "experimental"


def test_validate_returns_guards_and_pint_unit_errors() -> None:
    ok = client.post("/v1/multiphysics/validate", json={"scenario": cavity_scenario(16)}).json()
    assert ok["valid"] and ok["mapping"]["rows"] and ok["guards"]
    s = cavity_scenario(16)
    s["blocks"][-1]["velocity"] = {"value": 1, "unit": "m**2/s"}
    bad = client.post("/v1/multiphysics/validate", json={"scenario": s}).json()
    assert not bad["valid"] and bad["errors"][0]["code"] == "unit_error" and "[length] / [time]" in bad["errors"][0]["message"]
    s = cavity_scenario(16)
    s["parameters"]["Re"] = 2e4
    refused = client.post("/v1/multiphysics/validate", json={"scenario": s}).json()
    assert {e.get("guard") for e in refused["errors"]} >= {"reynolds_supported"}


def test_estimate_is_measured_here() -> None:
    e = client.post("/v1/multiphysics/estimate", json={"scenario": cavity_scenario(16, max_steps=2000)}).json()
    assert e["kind"] == "estimate" and e["steps"] == 2000 and e["cpu_seconds"] > 0
    assert e["basis"]["timing_run"]["steps"] > 0


@pytest.mark.parametrize("path", ["/v1/multiphysics/validate", "/v1/multiphysics/estimate"])
def test_bodies_are_checked(path: str) -> None:
    assert client.post(path, json={"scenario": "nope"}).status_code == 422
    huge = {"module": "flow", "pad": "x" * (2 * 1024 * 1024 + 10)}
    assert client.post(path, json={"scenario": huge}).status_code == 413
