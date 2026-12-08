"""Phase 2.0 (finishing M9, register X24): the simulation plan perks (PLAN.md §18, "Plan perks as wired").

``sim_grid_cells``, ``sim_max_steps`` and ``sim_frames_stored`` in ``config/plans.yaml`` narrow the server caps
in ``config/multiphysics.yaml`` (``multiphysics``): the limit in force is min(perk, cap). They are enforced by
validate and estimate, by run admission (``POST /runs``) and in the worker, and a refusal by
a plan's cap gives the reason and the fix (upgrade the plan, or the smaller request with concrete values).
"""

from __future__ import annotations

import copy
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api import batteries as bat
from qstudio_api.main import app
from qstudio_nodes import ClassicalContext, default_registry
from qstudio_physics.builder import TEMPLATES, _channel, cap_refusals, validate_scenario
from qstudio_physics.cases import parse_case_within
from qstudio_physics.errors import GuardRefused
from qstudio_physics.limits import Limits, for_plan, load_limits

client = TestClient(app)
CONFIG = ROOT / "config"
SERVER = Limits(max_grid_cells=262144, max_steps=5_000_000, max_frames=1000, source="config/multiphysics.yaml (multiphysics)")
FREE = {"plan": "Free", "sim_grid_cells": 16384, "sim_max_steps": 200_000, "sim_frames_stored": 200}


def small(**params: Any) -> dict[str, Any]:
    """The channel template (96 x 34 = 3,264 cells), with parameters changed."""
    rec = copy.deepcopy(TEMPLATES["channel"]["scenario"])
    rec["parameters"].update(params)
    return rec


BIG = _channel(nx=160, ny=120)  # 19,200 cells: over Free's 16,384, under Pro's 65,536


def errors(v: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["guard"]: e for e in v["errors"] if e.get("guard")}


# -- min(plan perk, server cap) ---------------------------------------------------------------------


def test_the_effective_limit_is_the_smaller_of_perk_and_server_cap() -> None:
    lim = for_plan(SERVER, FREE, "Free")
    assert (lim.max_grid_cells, lim.max_steps, lim.max_frames) == (16384, 200_000, 200)
    assert lim.plan == "Free" and set(lim.plan_caps) == {"max_grid_cells", "max_steps", "max_frames"}
    # A perk above the server cap does not raise it: the server's cap stays, and is not called the plan's.
    tight = Limits(max_grid_cells=1000, max_steps=500, max_frames=50, default_frames=40, source="server")
    lim = for_plan(tight, {**FREE, "plan": "Team", "sim_grid_cells": 262144, "sim_max_steps": 400}, "Team")
    assert (lim.max_grid_cells, lim.max_steps, lim.max_frames) == (1000, 400, 50)
    assert lim.plan_caps == ("max_steps",) and lim.source_of("max_grid_cells") == "server"
    assert "Team plan (sim_max_steps" in lim.source_of("max_steps")
    # Billing off (no perks): the server caps unchanged.
    assert for_plan(SERVER, None) is SERVER and for_plan(SERVER, {}) is SERVER
    # The default frame count never exceeds a plan's frame cap.
    assert for_plan(Limits(1, 1, default_frames=100, max_frames=1000), {"sim_frames_stored": 60}).default_frames == 60


def test_every_plan_defines_the_simulation_perks_within_the_server_caps() -> None:
    plans = yaml.safe_load((CONFIG / "plans.yaml").read_text())["plans"]
    cap = load_limits()
    for key, plan in plans.items():
        p = plan["perks"]
        assert all(isinstance(p[k], int) and p[k] >= 1 for k in bat.SIM_PERKS), key
        assert p["sim_grid_cells"] <= cap.max_grid_cells and p["sim_max_steps"] <= cap.max_steps and p["sim_frames_stored"] <= cap.max_frames, key
    order = [plans[k]["perks"] for k in ("free", "pro", "team")]
    for k in bat.SIM_PERKS:
        assert order[0][k] <= order[1][k] <= order[2][k], k


def test_a_plan_without_a_simulation_perk_is_a_configuration_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = yaml.safe_load((CONFIG / "plans.yaml").read_text())
    del data["plans"]["pro"]["perks"]["sim_frames_stored"]
    path = tmp_path / "plans.yaml"
    path.write_text(yaml.safe_dump(data))
    monkeypatch.setenv("QSTUDIO_PLANS_CONFIG", str(path))
    bat.config.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="sim_frames_stored"):
            bat.config()
        data["plans"]["pro"]["perks"]["sim_frames_stored"] = 0
        path.write_text(yaml.safe_dump(data))
        bat.config.cache_clear()
        with pytest.raises(RuntimeError, match="whole numbers"):
            bat.config()
    finally:
        bat.config.cache_clear()


# -- each perk, in validate (the guard's reason and fix) --------------------------------------------


def test_sim_grid_cells_refuses_with_the_plan_and_a_grid_that_fits() -> None:
    free = for_plan(SERVER, FREE, "Free")
    e = errors(validate_scenario(BIG, limits=free))["grid_cells"]
    assert "the Free plan's limit of 16384" in e["message"] and "Free plan (sim_grid_cells" in e["source"]
    assert e["fix"].startswith("upgrade the plan, or use a smaller grid: at most 16384 cells (nx = 147, ny = 110")
    assert 147 * 110 <= 16384
    assert validate_scenario(BIG, limits=for_plan(SERVER, {**FREE, "sim_grid_cells": 65536}, "Pro"))["valid"]
    # The server's own cap says so, with no upgrade to offer.
    e = errors(validate_scenario(BIG, limits=Limits(max_grid_cells=10000, max_steps=10**6, source="config/multiphysics.yaml (multiphysics)")))["grid_cells"]
    assert "exceeds the limit of 10000" in e["message"] and "upgrade" not in e["fix"] and "nx = 115, ny = 86" in e["fix"]


def test_sim_max_steps_refuses_above_the_plan() -> None:
    free = for_plan(SERVER, FREE, "Free")
    e = errors(validate_scenario(small(max_steps=300_000), limits=free))["steps"]
    assert "the Free plan's limit of 200000" in e["message"] and e["fix"].startswith("upgrade the plan, or use fewer steps: max_steps at most 200000")
    assert validate_scenario(small(max_steps=200_000), limits=free)["valid"]
    assert validate_scenario(small(max_steps=300_000), limits=SERVER)["valid"]


def test_sim_frames_stored_refuses_above_the_plan() -> None:
    free = for_plan(SERVER, FREE, "Free")
    e = errors(validate_scenario(small(frames=500), limits=free))["frames"]
    assert "the Free plan's limit of 200 stored frames" in e["message"] and e["fix"].startswith("upgrade the plan, or ask for at most 200 frames")
    assert validate_scenario(small(frames=200), limits=free)["valid"]
    assert validate_scenario(small(frames=500), limits=SERVER)["valid"]


def test_a_benchmark_case_without_max_steps_is_bounded_by_the_plan_not_refused() -> None:
    free = for_plan(SERVER, FREE, "Free")
    case = {"case": "lid_driven_cavity", "n": 64, "Re": 100, "estimate": "gci-3grid"}
    assert parse_case_within(case, free).max_steps == 200_000  # the 2,000,000 default, bounded
    assert parse_case_within(case, SERVER).max_steps == 2_000_000
    assert cap_refusals("field_metrics", {"case": case}, free) == []
    # A max_steps the case sets is kept, and refused above the plan; so is a grid over it.
    assert [g["perk"] for g in cap_refusals("field_metrics", {"case": {**case, "max_steps": 300_000}}, free)] == ["sim_max_steps"]
    assert [g["perk"] for g in cap_refusals("field_metrics", {"case": {**case, "n": 256}}, free)] == ["sim_grid_cells"]
    assert [g["perk"] for g in cap_refusals("lbm_flow", {"scenario": BIG}, free)] == ["sim_grid_cells"]


# -- the worker (a scenario wired from another node is only known there) ------------------------------


def test_the_worker_applies_the_plan_limits_before_allocating() -> None:
    impl = default_registry().get("lbm_flow")
    with pytest.raises(GuardRefused, match="Free plan's limit"):
        impl.run_classical(ClassicalContext(node_id="sim", params={}, inputs={"scenario": BIG}, sim_limits=FREE))


# -- through the API, with metering on ----------------------------------------------------------------


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    monkeypatch.delenv("QSTUDIO_PLANS_CONFIG", raising=False)
    bat.config.cache_clear()
    yield
    bat.config.cache_clear()


def login() -> dict[str, str]:
    body = client.post("/auth/dev/login", json={"email": f"u-{uuid.uuid4().hex[:8]}@example.com"}).json()
    return {"Authorization": f"Bearer {body['token']}"}


def test_validate_estimate_and_catalog_use_the_org_plan(on: Any) -> None:
    h = login()  # a new org is on the Free plan
    lim = client.get("/v1/multiphysics/catalog", headers=h).json()["limits"]
    assert (lim["max_grid_cells"], lim["max_steps"], lim["max_frames"]) == (16384, 200_000, 200)
    assert lim["plan"] == {"name": "Free", "caps": ["max_grid_cells", "max_steps", "max_frames"]}
    v = client.post("/v1/multiphysics/validate", json={"scenario": BIG}, headers=h).json()
    assert not v["valid"] and "upgrade the plan" in errors(v)["grid_cells"]["fix"]
    est = client.post("/v1/multiphysics/estimate", json={"scenario": small(max_steps=300_000)}, headers=h).json()
    assert not est["valid"] and any("Free plan" in e["message"] for e in est["errors"])


def test_catalog_without_metering_gives_the_server_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_AUTH", "off")
    monkeypatch.delenv("QSTUDIO_BATTERIES", raising=False)
    lim = client.get("/v1/multiphysics/catalog").json()["limits"]
    cap = load_limits()
    assert (lim["max_grid_cells"], lim["max_steps"], lim["max_frames"], lim["plan"]) == (cap.max_grid_cells, cap.max_steps, cap.max_frames, None)


@pytest.mark.parametrize(
    ("node", "params", "perk"),
    [
        ("lbm_flow", {"scenario": BIG}, "sim_grid_cells"),
        ("lbm_flow", {"scenario": small(max_steps=300_000)}, "sim_max_steps"),
        ("lbm_flow", {"scenario": small(frames=500)}, "sim_frames_stored"),
        ("field_metrics", {"case": {"case": "lid_driven_cavity", "n": 128, "Re": 100}}, "sim_grid_cells"),  # 130 x 129 cells
    ],
)
def test_run_admission_refuses_over_the_plan_with_reason_and_fix(on: Any, node: str, params: dict[str, Any], perk: str) -> None:
    h = login()
    graph = {"schema": "qstudio-graph/v0.3", "name": "sim", "nodes": [{"id": "sim", "type": node, "params": params}], "edges": []}
    r = client.post("/runs", json={"graph": graph, "no_cache": True}, headers=h)
    assert r.status_code == 402, r.text
    d = r.json()["detail"]
    assert d["code"] == "plan_limit" and d["perk"] == perk and d["plan"] == "free" and d["unlocked_by"] == "pro"
    assert "Free plan's limit" in d["message"] and "Fix: upgrade the plan, or" in d["message"] and "Pro unlocks it." in d["message"]

