"""Phase 2.0 M6: the block map, validate_scenario, estimate_run and the builder's templates."""

from __future__ import annotations

import copy
from typing import Any

import numpy as np
import pytest
from physicskit import cavity_scenario, channel_scenario, species_channel_scenario, thermal_cavity_scenario
from qstudio_physics import load_limits, parse_flow, parse_species, parse_thermal, run_flow, run_species, run_thermal_flow
from qstudio_physics.builder import CAPABILITIES, TEMPLATES, catalog, estimate_run, template, validate_scenario
from qstudio_physics.errors import ScenarioError
from qstudio_physics.scenario_map import expand, to_blocks, to_map

LIMITS = load_limits()
PARSE = {"flow": parse_flow, "thermal_flow": parse_thermal, "species": parse_species}
RUN = {"flow": run_flow, "thermal_flow": run_thermal_flow, "species": run_species}


def _cells(record: dict[str, Any]) -> list[tuple[str, list[tuple[int, int]]]]:
    """Each block's type and sorted cells, whatever form the record uses."""
    out = []
    for _, b in expand(record):
        if "rect" in b:
            i0, j0, i1, j1 = b["rect"]
            cells = [(i, j) for i in range(i0, i1 + 1) for j in range(j0, j1 + 1)]
        else:
            cells = [tuple(c) for c in b["cells"]]
        out.append((b["type"], sorted(cells)))
    return sorted(out)


@pytest.mark.parametrize("make", [cavity_scenario, channel_scenario, species_channel_scenario, thermal_cavity_scenario], ids=lambda f: f.__name__)
def test_a_map_holds_the_same_blocks_and_parses_to_the_same_solver(make: Any) -> None:
    record = make()
    mapped = to_map(record)
    assert "blocks" not in mapped and len(mapped["map"]["rows"]) == record["grid"]["ny"]
    assert all(len(r) == record["grid"]["nx"] for r in mapped["map"]["rows"])
    # solid blocks merge into one legend key; every other block keeps its own
    def merged(rec: dict[str, Any]) -> list[Any]:
        cells = _cells(rec)
        solid = sorted(c for t, cs in cells if t == "solid" for c in cs)
        return sorted([("solid", solid)] if solid else []) + [x for x in cells if x[0] != "solid"]

    assert sorted(merged(mapped)) == sorted(merged(record))
    parse = PARSE[record["module"]]
    a, b = parse(record, limits=LIMITS), parse(mapped, limits=LIMITS)
    assert np.array_equal(a.solid(), b.solid())
    assert a.mapping == b.mapping
    # and back to blocks
    again = to_map(to_blocks(mapped))
    assert again["map"] == mapped["map"]


def test_rows_are_top_first_and_the_legend_is_strict() -> None:
    s = {"module": "flow", "grid": {"nx": 4, "ny": 3, "length": {"value": 1, "unit": "m"}}, "map": {"legend": {"#": {"type": "solid"}, "M": {"type": "moving_wall", "velocity": {"value": 1, "unit": "m/s"}, "direction": "+x"}}, "rows": ["#MM#", "#..#", "####"]}}
    blocks = [b for _, b in expand(s)]
    assert blocks[1]["cells"] == [[1, 2], [2, 2]]  # the first row is the top (j = ny - 1)
    for edit, match in [
        (lambda m: m["rows"].append("####"), "expected 3 rows"),
        (lambda m: m["rows"].__setitem__(1, "#...#"), "has 5 characters"),
        (lambda m: m["rows"].__setitem__(1, "#X.#"), "not in the legend"),
        (lambda m: m["legend"].update({"Z": {"type": "solid"}}), "no cell uses 'Z'"),
        (lambda m: m["legend"].update({".": {"type": "solid"}}), "legend keys"),
        (lambda m: m["legend"]["#"].update(rect=[0, 0, 1, 1]), "takes its cells from the rows"),
    ]:
        bad = copy.deepcopy(s)
        edit(bad["map"])
        with pytest.raises(ScenarioError, match=match):
            expand(bad)



def test_a_large_map_is_expanded_as_arrays_within_a_small_budget() -> None:
    """M9 security review: a 1024 × 1024 map (1 MB of JSON, inside the 2 MB request cap) used to become a million
    small [i, j] lists (3.9 s and 114 MiB for 16 legend keys, measured); the parser now gets integer arrays."""
    import tracemalloc

    n = 1024
    keys = "#ABCDEFGHIJKLMNO"
    rec = {"grid": {"nx": n, "ny": n}, "map": {"legend": {k: {"type": "solid"} for k in keys}, "rows": [keys * (n // len(keys))] * n}}
    tracemalloc.start()
    try:
        blocks = expand(rec, as_arrays=True)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(blocks) == 16 and all(isinstance(b["cells"], np.ndarray) and b["cells"].shape == (n * n // 16, 2) for _, b in blocks)
    assert peak < 64 * 2**20
    # the same cells, in the same order (by j, then i), as the list form
    small = {"grid": {"nx": 5, "ny": 3}, "map": {"legend": {"#": {"type": "solid"}, "A": {"type": "solid"}}, "rows": ["#A..#", ".#A..", "#...A"]}}
    assert [b["cells"].tolist() for _, b in expand(small, as_arrays=True)] == [b["cells"] for _, b in expand(small)]
    assert expand(small)[0][1]["cells"] == [[0, 0], [1, 1], [0, 2], [4, 2]]


def test_a_stray_map_character_is_named_at_its_first_place_in_reading_order() -> None:
    s = {"grid": {"nx": 4, "ny": 3}, "map": {"legend": {"#": {"type": "solid"}}, "rows": ["#..#", "#.Y#", "X..#"]}}
    with pytest.raises(ScenarioError, match=r"character 'Y' at column 2 \(j = 1\)") as err:
        expand(s)
    assert err.value.path == "scenario.map.rows[1]"

def test_validate_reports_every_problem_as_data() -> None:
    ok = validate_scenario(cavity_scenario(16), limits=LIMITS)
    assert ok["valid"] and ok["errors"] == [] and ok["sha256"] and ok["node"] == "lbm_flow"
    assert {g["name"] for g in ok["guards"]} >= {"tau_positive", "mach", "reynolds_supported", "dimensions"}
    assert ok["fields"] == [{"name": "ux", "unit": "m/s"}, {"name": "uy", "unit": "m/s"}, {"name": "rho", "unit": "lattice"}]
    # a refuse guard: Re beyond the supported range
    s = cavity_scenario(16)
    s["parameters"]["Re"] = 5000
    bad = validate_scenario(s, limits=LIMITS)
    assert not bad["valid"]
    names = {e.get("guard") for e in bad["errors"]}
    assert "reynolds_supported" in names
    assert all(e["fix"] for e in bad["errors"] if e["code"] == "guard_refused")
    # 3D (Phase 2.1): a 2D map extruded over nz layers still needs walls on its front and back faces, and MRT is 2D only
    s = cavity_scenario(16)
    s["grid"]["nz"] = 4
    assert "face has cells in no block" in validate_scenario(s, limits=LIMITS)["errors"][0]["message"]
    s["periodic"] = {"z": True}
    s["blocks"] = [b for b in s["blocks"] if b["type"] == "solid"] + [{**s["blocks"][3], "rect": [0, 15, 15, 15]}]
    s["blocks"][1]["rect"], s["blocks"][2]["rect"] = [0, 1, 0, 14], [15, 1, 15, 14]
    s["parameters"]["collision"] = "mrt"
    assert "collision_3d" in {e.get("guard") for e in validate_scenario(s, limits=LIMITS)["errors"]}
    # a unit mistake names the dimension; geometry problems name the cells
    s = cavity_scenario(16)
    s["parameters"]["viscosity"] = {"value": 1e-3, "unit": "m/s"}
    err = validate_scenario(s, limits=LIMITS)["errors"][0]
    assert err["code"] == "unit_error" and "[length] ** 2 / [time]" in err["message"]
    s = cavity_scenario(16)
    s["blocks"] = [b for b in s["blocks"] if b["rect"][0] != 0 or b["rect"][2] != 0]  # drop the left wall
    err = validate_scenario(s, limits=LIMITS)["errors"][0]
    assert "left edge" in err["message"] and err["cells"] and all(c[0] == 0 for c in err["cells"])
    assert validate_scenario({"module": "plasma"}, limits=LIMITS)["errors"][0]["path"] == "scenario.module"
    assert validate_scenario("nope", limits=LIMITS)["valid"] is False


def test_an_unconnected_inlet_highlights_its_cells() -> None:
    s = channel_scenario()
    s["blocks"].append({"type": "solid", "rect": [10, 1, 10, s["grid"]["ny"] - 2]})
    err = validate_scenario(s, limits=LIMITS)["errors"][0]
    assert "not connected" in err["message"] and {tuple(c) for c in err["cells"]} == {(0, j) for j in range(1, s["grid"]["ny"] - 1)}


def test_estimates_are_measured_and_labelled() -> None:
    e = estimate_run(cavity_scenario(16, max_steps=1000), limits=LIMITS, battery_rate=0.5)
    assert e["kind"] == "estimate" and e["valid"] and e["cells"] == 16 * 16 and e["steps"] == 1000
    assert e["cpu_seconds"] == pytest.approx(e["cells"] * 1000 * e["basis"]["seconds_per_cell_step"])
    assert e["batteries"] == pytest.approx(e["cpu_seconds"] * 0.5)
    assert e["basis"]["timing_run"]["seconds"] > 0 and "upper bound" in e["steps_note"]
    assert estimate_run(cavity_scenario(16, max_steps=1000), limits=LIMITS)["batteries"] is None
    bad = estimate_run({"module": "flow"}, limits=LIMITS)
    assert bad["valid"] is False and "cpu_seconds" not in bad


@pytest.mark.parametrize("tid", sorted(TEMPLATES))
def test_every_template_is_valid_without_warnings_and_runs(tid: str) -> None:
    t = template(tid)
    v = validate_scenario(t["scenario"], limits=LIMITS)
    assert v["valid"] and v["warnings"] == [], (tid, v["errors"], v["warnings"])
    short = copy.deepcopy(t["scenario"])
    short["parameters"].update(max_steps=200, frames=0)
    out = RUN[t["module"]](short, limits=LIMITS)
    assert out["diagnostics"]["steps"] == 200 or out["diagnostics"]["converged"]


def test_catalog_and_capabilities() -> None:
    c = catalog()
    assert c["node_of"] == {"flow": "lbm_flow", "thermal_flow": "lbm_thermal_flow", "species": "lbm_species"}
    assert set(c["block_properties"]) == set(c["all_block_types"])
    assert {r["feature"] for r in CAPABILITIES["not_supported"]} >= {"3d_inlets_outlets", "turbulence", "compressible"}
    with pytest.raises(ScenarioError, match="unknown template"):
        template("nope")
