"""3D runs, frames, exports, the frame API, maps and the SDK (Phase 2.1; PLAN.md "3D as built", milestone 3)."""

from __future__ import annotations

import copy
from typing import Any

import numpy as np
import pytest

from qstudio_physics import GuardRefused
from qstudio_physics.builder import TEMPLATES, validate_scenario
from qstudio_physics.cases import cube_scenario, parse_case, parse_case_within
from qstudio_physics.errors import ScenarioError
from qstudio_physics.export import csv_text, vti_text
from qstudio_physics.frames import MemoryFieldStore, grid_shape, read_final, read_manifest, slice_dims, take_slice
from qstudio_physics.limits import Limits, load_limits
from qstudio_physics.metrics import from_fields
from qstudio_physics.run import run_flow, run_thermal_flow
from qstudio_physics.scenario import parse_flow, parse_thermal
from qstudio_physics.scenario_map import to_blocks, to_map
from qstudio_physics.solver3d import CoupledSolver3D, FlowSolver3D


def lid(n: int = 6, **params: Any) -> dict[str, Any]:
    return cube_scenario("lid_driven_cavity_3d", n, {"Re": 50}, {"max_steps": 60, "frames": 4, "frame_every": 20, **params})


def heated(n: int = 6, **params: Any) -> dict[str, Any]:
    return cube_scenario("heated_cavity_3d", n, {"Ra": 1e3, "Pr": 0.71}, {"max_steps": 60, "frames": 4, "frame_every": 20, **params})


def guards(rec: dict[str, Any], parse: Any = parse_flow) -> dict[str, str]:
    return {g.name: g.level for g in parse(rec, limits=load_limits(), enforce_guards=False).guards}


def test_3d_flow_run_stores_volume_frames() -> None:
    store = MemoryFieldStore()
    out = run_flow(lid(), limits=load_limits(), store=store)
    ref = out["field_ref"]
    assert ref["grid"]["nz"] == 8 and ref["fields"] == ["ux", "uy", "uz", "rho"]
    assert out["fields"]["solver"]["version"].startswith("qstudio-physics/lbm-d3q19") and "uz" in out["fields"]["fields"]
    m = read_manifest(store, ref)
    assert m["format"]["layout"].startswith("one record batch per frame") and "[z][y][x]" in m["format"]["layout"]
    assert grid_shape(m) == (8, 8, 8) and m["frames"]["count"] >= 3
    final = read_final(store, m)
    assert final["ux"].shape == (8, 8, 8) and final["solid"].dtype == bool
    assert out["diagnostics"]["mass_residual"] < 1e-12
    # a slice: the plane normal to z at layer 4 is (y, x)
    w, h, layers = slice_dims(m, "z")
    plane = take_slice(final["ux"].ravel(), grid_shape(m), "z", 4)
    assert (w, h, layers) == (8, 8, 8) and np.array_equal(plane, final["ux"][4].ravel())
    assert np.array_equal(take_slice(final["ux"].ravel(), grid_shape(m), "x", 2), final["ux"][:, :, 2].ravel())
    assert np.array_equal(take_slice(final["ux"].ravel(), grid_shape(m), "y", 3), final["ux"][:, 3, :].ravel())
    stats = from_fields(final, m, probes=[{"i": 4, "j": 6, "k": 4}], lines=[{"field": "ux", "axis": "y", "i": 4}])
    assert stats["grid"]["nz"] == 8 and stats["probes"][0]["k"] == 4 and len(stats["lines"][0]["values"]) == 8
    assert stats["probes"][0]["values"]["ux"]["value"] == pytest.approx(float(final["ux"][4, 6, 4]))
    # deterministic: the same scenario gives the same fields hash
    again = run_flow(lid(), limits=load_limits(), store=MemoryFieldStore())
    assert again["fields"]["sha256"] == out["fields"]["sha256"] and again["field_ref"]["manifest_sha256"] == ref["manifest_sha256"]


def test_3d_thermal_run_reports_nusselt_per_wall() -> None:
    out = run_thermal_flow(heated(), limits=load_limits(), store=MemoryFieldStore())
    nus = {b["type"]: b for b in out["metrics"]["nusselt"]}
    assert nus["heater"]["faces"] == 36 and nus["cooler"]["faces"] == 36  # 6 x 6 wall faces
    assert out["diagnostics"]["verification"]["conserved"] is True
    assert out["field_ref"]["fields"] == ["ux", "uy", "uz", "rho", "theta"]


def test_3d_exports() -> None:
    vals = np.arange(2 * 3 * 4, dtype=float)
    solid = np.zeros(24, dtype=bool)
    text = vti_text({"T": vals}, solid, 4, 3, 0.5, units={"T": "K"}, nz=2)
    assert 'WholeExtent="0 3 0 2 0 1"' in text and text.count("DataArray type=") == 2
    csv = csv_text("T", "K", vals, solid, 4, 3, 0.5, nz=2).splitlines()
    assert csv[0] == "x [m],y [m],z [m],T [K],solid" and len(csv) == 25
    assert csv[-1] == "1.5,1.0,0.5,23.0,0"
    # 2D output is unchanged by the new keyword
    assert vti_text({"T": vals[:12]}, solid[:12], 4, 3, 0.5) == vti_text({"T": vals[:12]}, solid[:12], 4, 3, 0.5, nz=1)


def test_3d_map_round_trip_keeps_stacked_blocks() -> None:
    rec = lid()
    mapped = to_map(copy.deepcopy(rec))
    assert len(mapped["blocks"]) == 2 and all(b["z"] in ([0, 0], [7, 7]) for b in mapped["blocks"])
    assert all("z" in v for v in mapped["map"]["legend"].values())
    a = parse_flow(rec, limits=load_limits())
    b = parse_flow(mapped, limits=load_limits())
    assert np.array_equal(a.solid(), b.solid()) and np.array_equal(a.wall_velocity(), b.wall_velocity())
    assert np.array_equal(parse_flow(to_blocks(mapped), limits=load_limits()).solid(), a.solid())


def test_sdk_scenario_3d_round_trip() -> None:
    from qstudio import Scenario

    s = Scenario.from_record(lid())
    r = s.record()
    assert r["grid"]["nz"] == 8 and len(r["blocks"]) == 2
    assert Scenario.from_record(r).record() == r
    t = Scenario("thermal_flow", 10, 10, (1, "m"), nz=10).box().heater(0, 1, 0, 8, theta=1, z=(1, 8)).cooler(9, 1, 9, 8, theta=0, z=(1, 8))
    t.set(Ra=1e3, Pr=0.71, max_steps=40, reference_length=(1, "m"))
    v = t.validate()
    assert v.valid, v.errors
    with pytest.raises(ValueError, match="3D"):
        Scenario("flow", 8, 8).wall(0, 0, 7, 0, z=(0, 0))


def test_3d_builder_templates_and_cases() -> None:
    for tid in ("lid_cube", "heated_cube"):
        v = validate_scenario(TEMPLATES[tid]["scenario"], limits=load_limits())
        assert v["valid"] and v["summary"]["nz"] == 18 and v["summary"]["cells"] == 18**3


# -- the frame API serves a 3D run as slices -------------------------------------------------------


def test_the_frame_api_serves_3d_slices() -> None:
    import io
    import json
    import time
    import xml.etree.ElementTree as ET

    from fastapi.testclient import TestClient

    client = TestClient(__import__("qstudio_api.main", fromlist=["app"]).app)
    graph = {"schema": "qstudio-graph/v0.3", "name": "cube", "nodes": [{"id": "flow", "type": "lbm_flow", "params": {"scenario": lid()}}], "edges": []}
    r = client.post("/runs", json={"graph": graph, "backends": ["menos"], "workflow": {"id": f"wf-{time.time_ns()}", "name": "Cube"}})
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    for _ in range(2400):
        rec = client.get(f"/runs/{rid}").json()
        if rec["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.05)
    assert rec["status"] == "succeeded", rec.get("error")
    m = client.get(f"/v1/runs/{rid}/frames").json()["sets"][0]["manifest"]
    assert m["grid"]["nz"] == 8
    # one frame: the middle z slice by default, any axis and layer on request
    one = client.get(f"/v1/runs/{rid}/frames/1", params={"field": "ux"})
    head = json.loads(one.headers["x-qstudio-frame"])
    assert len(one.content) == 64 and head["axis"] == "z" and head["layer"] == 4 and head["grid"] == {"nx": 8, "ny": 8, "nz": 8}
    xs = client.get(f"/v1/runs/{rid}/frames/1", params={"field": "ux", "axis": "x", "layer": 2})
    assert json.loads(xs.headers["x-qstudio-frame"])["nx"] == 8 and len(xs.content) == 64
    assert client.get(f"/v1/runs/{rid}/frames/1", params={"axis": "x", "layer": 8}).status_code == 422
    assert client.get(f"/v1/runs/{rid}/frames/1", params={"axis": "w"}).status_code == 422
    rng = client.get(f"/v1/runs/{rid}/frames/range", params={"start": 0, "stop": 2, "field": "uz", "axis": "y", "layer": 3})
    assert rng.status_code == 200 and len(rng.content) == 2 * 64
    # the whole voxel mask without an axis (the 3D view), a slice with one
    vol = client.get(f"/v1/runs/{rid}/frames/solid")
    assert len(vol.content) == 512 and json.loads(vol.headers["x-qstudio-frame"])["nz"] == 8
    sl = client.get(f"/v1/runs/{rid}/frames/solid", params={"axis": "z", "layer": 0})
    assert len(sl.content) == 64 and set(sl.content) == {1}  # the front wall
    # exports: images are slices, files hold the volume
    get = lambda **p: client.get(f"/v1/runs/{rid}/frames/export", params=p)  # noqa: E731
    from PIL import Image

    png = get(format="png", field="ux", frame="1", scale=2, axis="x", layer=4)
    assert png.status_code == 200 and Image.open(io.BytesIO(png.content)).size == (16, 16)
    npz = np.load(io.BytesIO(get(format="npz").content), allow_pickle=False)
    raws = np.load(io.BytesIO(get(format="npz", frame="raw").content), allow_pickle=False)
    assert npz["ux"].shape == (8, 8, 8) and raws["solid"].shape == (8, 8, 8) and raws["uz"].shape[1:] == (8, 8, 8)
    vti = ET.fromstring(get(format="vti").content)
    assert vti.find("ImageData").get("WholeExtent") == "0 7 0 7 0 7"
    csv = get(format="csv", field="uz")
    assert csv.text.splitlines()[0].startswith("x [m],y [m],z [m],uz") and len(csv.text.splitlines()) == 513
    assert get(format="npz", axis="z").status_code == 422
