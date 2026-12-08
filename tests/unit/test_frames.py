"""Phase 2.0 M4: frames and fields (Arrow IPC + zstd), the field reference, the frame API and the exports.

Small grids only (16² and smaller), so the whole file runs in seconds.
"""

from __future__ import annotations

import io
import json
import time
import xml.etree.ElementTree as ET
from typing import Any

import numpy as np
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from physicskit import cavity_scenario, species_channel_scenario, thermal_cavity_scenario
from qstudio_physics import GuardRefused, PhysicsError, load_limits, parse_flow, run_flow, run_species, run_thermal_flow
from qstudio_physics.export import colormap_lut, csv_text, npz_bytes, render, vti_text
from qstudio_physics.frames import FIELD_REF_KIND, MANIFEST_KIND, FieldInfo, FrameRecorder, FrameSettings, MemoryFieldStore, dequantise, quantise, read_batch, read_final, read_manifest

LIMITS = load_limits()


def _flow(store: MemoryFieldStore | None = None, **params: Any) -> dict[str, Any]:
    return run_flow(cavity_scenario(16, **{"max_steps": 1200, **params}), limits=LIMITS, store=store if store is not None else MemoryFieldStore())


# -- the recorder and the files ---------------------------------------------------------------------


def test_frames_round_trip_through_arrow_ipc_with_zstd() -> None:
    store = MemoryFieldStore()
    out = _flow(store)
    ref = out["field_ref"]
    assert ref["kind"] == FIELD_REF_KIND and ref["stored"] is True and ref["fields"] == ["ux", "uy", "rho"]
    m = read_manifest(store, ref)
    assert m["kind"] == MANIFEST_KIND and m["format"]["compression"] == "zstd" and m["grid"] == {"nx": 16, "ny": 16, "nz": 1, "dx": {"value": 1 / 15, "unit": "m"}, "origin": {"x": 0.0, "y": 0.0, "unit": "m"}}
    assert [f["unit"] for f in m["fields"]] == ["m/s", "m/s", "lattice"]
    fr = m["frames"]
    assert fr["count"] == 13 and fr["steps"] == list(range(0, 1300, 100)) and fr["raw_indices"] == [0, 10, 12]
    assert m["time"]["dt_physical"]["unit"] == "s" and fr["t_physical"][1] == pytest.approx(100 * m["time"]["dt_physical"]["value"])
    assert m["solver"]["version"] == out["fields"]["solver"]["version"] and m["scenario_sha256"] == out["fields"]["scenario_sha256"] and m["seed"] is None
    # Every file is an Arrow IPC file whose buffers are zstd-compressed, one record batch per frame.
    for name, count in (("display", 13), ("raw", 3), ("final", 1)):
        data = store.get(m["files"][name]["sha256"])
        reader = pa.ipc.open_file(pa.BufferReader(data))
        assert reader.num_record_batches == count
        assert json.loads(reader.schema.metadata[b"qstudio"])["file"] == name
    # The final file holds the solver's float64 fields exactly (the summary's SHA-256 is over the same arrays).
    final = read_final(store, m)
    s = parse_flow(cavity_scenario(16, max_steps=1200), limits=LIMITS)
    scale = s.mapping.velocity_to_physical(1.0)
    assert final["ux"].dtype == np.float64 and final["solid"].dtype == bool and int((~final["solid"]).sum()) == out["fields"]["grid"]["fluid_cells"]
    assert float(final["ux"][~final["solid"]].max()) == pytest.approx(out["fields"]["fields"]["ux"]["max"])
    assert scale > 0


def test_display_values_are_within_half_a_step_of_the_raw_values() -> None:
    store = MemoryFieldStore()
    m = read_manifest(store, _flow(store)["field_ref"])
    fluid = ~read_final(store, m)["solid"].ravel()
    disp, raw = store.get(m["files"]["display"]["sha256"]), store.get(m["files"]["raw"]["sha256"])
    for pos, index in enumerate(m["frames"]["raw_indices"]):
        rcols, rmeta = read_batch(raw, pos)
        dcols, dmeta = read_batch(disp, index)
        assert rmeta == dmeta == {"index": str(index), "step": str(m["frames"]["steps"][index])}
        for f in m["fields"]:
            d = f["display"]
            back = dequantise(dcols[f["name"]], d["scale"], d["offset"])
            assert np.abs(back - rcols[f["name"]])[fluid].max() <= d["scale"] / 2 + 1e-6 * max(1.0, abs(d["offset"]))


def test_the_same_run_writes_the_same_bytes() -> None:
    a, b = _flow()["field_ref"], _flow()["field_ref"]
    assert a == b  # every SHA-256: manifest, display, raw and final


def test_thermal_and_species_runs_store_their_scalar() -> None:
    st = MemoryFieldStore()
    t = run_thermal_flow(thermal_cavity_scenario(8, max_steps=300), limits=LIMITS, store=st)["field_ref"]
    assert t["fields"] == ["ux", "uy", "rho", "T"] and t["units"]["T"] == "K"
    final = read_final(st, read_manifest(st, t))
    fluid_t = final["T"][~final["solid"]]
    assert 293.15 - 1e-9 <= fluid_t.min() < fluid_t.max() <= 303.15 + 1e-9  # between the 20 °C and 30 °C walls, in K
    s = run_species(species_channel_scenario(max_steps=300), limits=LIMITS, store=st)["field_ref"]
    assert s["fields"] == ["ux", "uy", "rho", "c"] and s["units"]["c"] == "mol/m**3"


def test_the_frame_budget_doubles_the_interval_and_keeps_the_last_step() -> None:
    fluid = np.ones((2, 3), dtype=bool)
    rec = FrameRecorder(nx=3, ny=2, fields=[FieldInfo("a", None, "")], settings=FrameSettings(target=4, every=1, raw_every=2), dt_physical=None, fluid=fluid)
    for step in range(0, 20):
        if rec.wants(step):
            rec.capture(step, {"a": np.full((2, 3), float(step))})
    rec.capture_last(19, {"a": np.full((2, 3), 19.0)})
    assert rec.steps == [0, 8, 16, 19] and rec.every == 8
    out = rec.finish(final={"a": np.zeros((2, 3))}, final_step=19, solid=~fluid, meta={"dx": 1.0}, converged=False)
    assert out.manifest["frames"]["steps"] == [0, 8, 16, 19] and out.manifest["frames"]["raw_indices"] == [0, 2, 3]
    assert out.manifest["fields"][0]["display"]["min"] == 0.0 and out.manifest["fields"][0]["display"]["max"] == 19.0


def test_frames_zero_stores_only_the_final_fields_and_too_many_are_refused() -> None:
    store = MemoryFieldStore()
    ref = _flow(store, frames=0)["field_ref"]
    m = read_manifest(store, ref)
    assert ref["frames"] == 0 and set(m["files"]) == {"final"} and m["frames"]["count"] == 0
    with pytest.raises(GuardRefused, match="frames"):
        parse_flow(cavity_scenario(16, frames=LIMITS.max_frames + 1), limits=LIMITS)
    guard = next(g for g in parse_flow(cavity_scenario(16), limits=LIMITS).guards if g.name == "frames")
    assert guard.level == "ok" and guard.value == LIMITS.default_frames


def test_quantisation_handles_constant_and_non_finite_values() -> None:
    assert quantise(np.array([1.0, 1.0]), 0.0, 1.0).tolist() == [0, 0]
    assert quantise(np.array([np.nan, 2.0, 99.0, -5.0]), 1.0, 0.0).tolist() == [0, 2, 99, 0]
    assert quantise(np.array([300.0]), 1.0, 0.0).tolist() == [255]


# -- exports (pure NumPy) ----------------------------------------------------------------------------


def test_vti_follows_the_documented_image_data_structure() -> None:
    """[R6]: VTKFile type ImageData, WholeExtent/Origin/Spacing, Piece Extent, PointData DataArrays, x fastest."""
    nx, ny = 3, 2
    a = np.arange(6, dtype=np.float64).reshape(ny, nx)  # a[j, i] = 3j + i
    root = ET.fromstring(vti_text({"a": a}, np.zeros((ny, nx), dtype=bool), nx, ny, 0.5, units={"a": "K"}))
    assert root.tag == "VTKFile" and root.get("type") == "ImageData"
    img = root.find("ImageData")
    assert img is not None and img.get("WholeExtent") == "0 2 0 1 0 0" and img.get("Origin") == "0 0 0" and img.get("Spacing") == "0.5 0.5 0.5"
    piece = img.find("Piece")
    assert piece is not None and piece.get("Extent") == img.get("WholeExtent")
    arrays = piece.findall("PointData/DataArray")
    assert [(d.get("type"), d.get("Name"), d.get("NumberOfComponents"), d.get("format")) for d in arrays] == [("Float64", "a [K]", "1", "ascii"), ("UInt8", "solid", "1", "ascii")]
    values = [float(v) for v in (arrays[0].text or "").split()]
    assert values == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]  # x increases fastest, then y [R6]


def test_csv_and_npz_exports() -> None:
    a = np.array([[1.5, 2.5], [3.5, 4.5]])
    text = csv_text("T", "K", a, np.array([[True, False], [False, False]]), 2, 2, 0.1)
    lines = text.splitlines()
    assert lines[0] == "x [m],y [m],T [K],solid" and lines[1] == "0.0,0.0,1.5,1" and lines[2] == "0.1,0.0,2.5,0" and len(lines) == 5
    data = np.load(io.BytesIO(npz_bytes({"T": a}, {"kind": MANIFEST_KIND})), allow_pickle=False)
    assert data["T"].tolist() == a.tolist() and json.loads(str(data["manifest"]))["kind"] == MANIFEST_KIND
    with pytest.raises(ValueError, match="reserved"):
        npz_bytes({"manifest": a}, {})


def test_the_cpu_colormap_render_is_fixed_range_and_flips_y() -> None:
    gray, bwr = colormap_lut("gray"), colormap_lut("bwr")
    assert gray[0].tolist() == [0, 0, 0] and gray[255].tolist() == [255, 255, 255]
    assert bwr[0].tolist() == [0, 0, 255] and bwr[255].tolist() == [255, 0, 0] and bwr[127].tolist() == [254, 254, 255]
    px = render(np.array([0, 255], dtype=np.uint8), 1, 2, gray, scale=2)  # row 0 (y = 0) at the bottom
    assert px.shape == (4, 2, 3) and px[0, 0].tolist() == [255, 255, 255] and px[3, 1].tolist() == [0, 0, 0]
    with pytest.raises(ValueError):
        colormap_lut("viridis")


# -- the runner: frame events and fields by reference ------------------------------------------------


def _graph(steps: int = 1200, **metrics: Any) -> dict[str, Any]:
    return {
        "schema": "qstudio-graph/v0.3",
        "name": "frames",
        "nodes": [
            {"id": "flow", "type": "lbm_flow", "params": {"scenario": cavity_scenario(16, max_steps=steps)}},
            {"id": "m", "type": "field_metrics", "params": metrics},
        ],
        "edges": [{"id": "e1", "source": "flow", "sourcePort": "field_ref", "target": "m", "targetPort": "fields"}],
    }


def test_field_metrics_reads_a_solvers_stored_fields_without_rerunning() -> None:
    from qstudio_build import get_build_factory
    from qstudio_exec import RunConfig, Runner

    ir = get_build_factory().build(_graph(probes=[{"name": "centre", "i": 8, "j": 8}], lines=[{"field": "ux", "axis": "y", "i": 8}]))
    events: list[dict[str, Any]] = []
    store = MemoryFieldStore()
    result = Runner(ir, RunConfig(backends=["menos"], field_store=store), emit=events.append).run()
    flow, metrics = result["stages"][0], result["stages"][-1]
    ref = flow["outputs"]["flow.field_ref"]
    # The edge crosses by reference: the IR's binding names the ref format, and the value is a small descriptor.
    (binding,) = [b for b in ir.data["bindings"] if b["from"]["port"] == "field_ref"]
    assert binding["boundary"]["format"] == "ref" and len(json.dumps(ref)) < 4096
    m = metrics["outputs"]["m.metrics"]
    final = read_final(store, read_manifest(store, ref))
    fluid = ~final["solid"]
    assert m["kind"] == "qstudio.field-metrics/v1" and m["source"]["manifest_sha256"] == ref["manifest_sha256"]
    assert m["fields"]["ux"]["max"] == {"value": float(final["ux"][fluid].max()), "unit": "m/s"}
    assert m["probes"][0]["values"]["uy"]["value"] == float(final["uy"][8, 8]) and m["lines"][0]["values"] == final["ux"][:, 8].tolist()
    # Only one solver run: field_metrics read the stored fields (no case was run).
    assert sum(1 for e in events if e["type"] == "stage_start") == 2 and "grids" not in m
    # Frame events are small notices (never arrays), at most two a second plus the final one.
    frames = [e for e in events if e["type"] == "frame"]
    assert frames[-1]["final"] is True and frames[-1]["frames"] == ref["frames"] and frames[-1]["stored"] is True
    assert all(len(json.dumps(e)) < 512 for e in frames)
    live = [e for e in frames if not e.get("final")]
    span = max(live[-1]["t"] - live[0]["t"], 1e-9)
    assert len(live) <= 1 + 2 * span + 1


def test_field_metrics_refuses_unstored_fields_and_bad_probes() -> None:
    from qstudio_nodes import ClassicalContext, default_registry

    impl = default_registry().get("field_metrics")
    with pytest.raises(ValueError, match="not stored"):
        impl.run_classical(ClassicalContext(node_id="m", params={}, inputs={"fields": {"kind": FIELD_REF_KIND, "stored": False, "reason": "x"}}, field_store=MemoryFieldStore()))
    assert "probes" in impl.validate_params({"probes": [{"i": 1}]})[0]
    assert "lines[0]" in impl.validate_params({"lines": [{"field": "ux", "axis": "x", "i": 3}]})[0]
    store = MemoryFieldStore()
    ref = _flow(store)["field_ref"]
    with pytest.raises(PhysicsError, match="cell index"):
        impl.run_classical(ClassicalContext(node_id="m", params={"probes": [{"i": 99, "j": 0}]}, inputs={"fields": ref}, field_store=store))
    with pytest.raises(ValueError, match="gone"):
        impl.run_classical(ClassicalContext(node_id="m", params={}, inputs={"fields": ref}, field_store=MemoryFieldStore()))


# -- the API: frame endpoints, exports, tenancy, caps, lineage ----------------------------------------

client = TestClient(__import__("qstudio_api.main", fromlist=["app"]).app)


def _wait(run_id: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    for _ in range(2400):
        rec = client.get(f"/runs/{run_id}", headers=headers or {}).json()
        if rec["status"] in ("succeeded", "failed", "cancelled"):
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _run(graph: dict[str, Any], headers: dict[str, str] | None = None, **extra: Any) -> dict[str, Any]:
    body = {"graph": graph, "backends": ["menos"], "workflow": {"id": f"wf-{time.time_ns()}", "name": "Frames", **extra.pop("workflow", {})}, **extra}
    r = client.post("/runs", json=body, headers=headers or {})
    assert r.status_code == 200, r.text
    return _wait(r.json()["run_id"], headers)


@pytest.fixture(scope="module")
def done() -> dict[str, Any]:
    rec = _run(_graph(), workflow={"project_id": "proj-frames"})
    assert rec["status"] == "succeeded", rec.get("error")
    return rec


def test_the_frame_endpoints_serve_display_raw_and_json_frames(done: dict[str, Any]) -> None:
    rid = done["id"]
    sets = client.get(f"/v1/runs/{rid}/frames").json()["sets"]
    assert [(s["node"], s["port"]) for s in sets] == [("flow", "field_ref")]
    m = sets[0]["manifest"]
    one = client.get(f"/v1/runs/{rid}/frames/3", params={"field": "uy"})
    head = json.loads(one.headers["x-qstudio-frame"])
    assert one.status_code == 200 and len(one.content) == 16 * 16 and head["dtype"] == "uint8" and head["step"] == 300 and head["field"] == "uy"
    assert head["scale"] == m["fields"][1]["display"]["scale"] and "immutable" in one.headers["cache-control"] and one.headers["etag"]
    raw = client.get(f"/v1/runs/{rid}/frames/10", params={"format": "f32"})
    assert raw.status_code == 200 and len(raw.content) == 16 * 16 * 4
    js = client.get(f"/v1/runs/{rid}/frames/10", params={"format": "json"}).json()
    assert js["source"] == "raw float32" and np.allclose(np.frombuffer(raw.content, "<f4"), js["values"])
    assert client.get(f"/v1/runs/{rid}/frames/3", params={"format": "json"}).json()["source"].startswith("8-bit display values")
    not_raw = client.get(f"/v1/runs/{rid}/frames/3", params={"format": "f32"})
    assert not_raw.status_code == 409 and not_raw.json()["detail"]["nearest_raw"] == [0, 10]
    rng = client.get(f"/v1/runs/{rid}/frames/range", params={"start": 2, "stop": 5, "field": "ux"})
    assert rng.status_code == 200 and len(rng.content) == 3 * 256 and json.loads(rng.headers["x-qstudio-frames"])["steps"] == [200, 300, 400]
    assert rng.content[256:512] == client.get(f"/v1/runs/{rid}/frames/3", params={"field": "ux"}).content
    assert client.get(f"/v1/runs/{rid}/frames/99").status_code == 404
    assert client.get(f"/v1/runs/{rid}/frames/1", params={"field": "T"}).status_code == 422
    assert client.get(f"/v1/runs/{rid}/frames/range", params={"start": 5, "stop": 2}).status_code == 422
    solid = client.get(f"/v1/runs/{rid}/frames/solid")
    mask = np.frombuffer(solid.content, np.uint8)
    final = np.load(io.BytesIO(client.get(f"/v1/runs/{rid}/frames/export", params={"format": "npz", "frame": "raw"}).content), allow_pickle=False)["solid"]
    assert solid.status_code == 200 and json.loads(solid.headers["x-qstudio-frame"])["meaning"] == "1 = solid" and mask.size == 256
    assert set(mask.tolist()) <= {0, 1} and np.array_equal(mask.reshape(16, 16).astype(bool), final)


def test_the_exports(done: dict[str, Any]) -> None:
    from PIL import Image

    rid = done["id"]
    get = lambda **p: client.get(f"/v1/runs/{rid}/frames/export", params=p)  # noqa: E731
    png = get(format="png", field="ux", frame="12", scale=3, colormap="bwr")
    img = Image.open(io.BytesIO(png.content))
    assert png.status_code == 200 and img.format == "PNG" and img.size == (48, 48) and img.text["qstudio:field"] == "ux"
    gif = get(format="gif", field="ux", start=0, stop=13, every=2, scale=1, ms=50)
    anim = Image.open(io.BytesIO(gif.content))
    assert gif.status_code == 200 and anim.format == "GIF" and anim.size == (16, 16)
    # Frames 0, 2, …, 12 at 50 ms each (Pillow merges identical consecutive frames, adding their durations).
    total = 0
    for k in range(anim.n_frames):
        anim.seek(k)
        total += anim.info["duration"]
    assert 1 < anim.n_frames <= 7 and total == 7 * 50
    npz = np.load(io.BytesIO(get(format="npz").content), allow_pickle=False)
    assert npz["ux"].shape == (16, 16) and npz["ux"].dtype == np.float64 and int(npz["step"]) == 1200 and json.loads(str(npz["manifest"]))["kind"] == MANIFEST_KIND
    raws = np.load(io.BytesIO(get(format="npz", frame="raw").content), allow_pickle=False)
    assert raws["uy"].shape == (3, 16, 16) and raws["uy"].dtype == np.float32 and raws["frame_index"].tolist() == [0, 10, 12]
    csv = get(format="csv", field="uy", frame="10")
    assert csv.status_code == 200 and csv.text.splitlines()[0] == "x [m],y [m],uy [m/s],solid" and len(csv.text.splitlines()) == 257
    assert get(format="csv", frame="3").status_code == 409  # a display-only frame has no float values
    vti = ET.fromstring(get(format="vti").content)
    assert vti.get("type") == "ImageData" and len(vti.findall("ImageData/Piece/PointData/DataArray")) == 4
    webm = get(format="webm")
    assert webm.status_code == 501 and "not built" in webm.json()["detail"]
    assert get(format="png", colormap="viridis").status_code == 422 and get(format="png", scale=99).status_code == 422


def test_responses_over_the_configured_cap_are_refused(done: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    import dataclasses

    import qstudio_api.frames as frames_api

    small = dataclasses.replace(LIMITS, max_response_bytes=1000)
    monkeypatch.setattr(frames_api, "load_limits", lambda: small)
    rid = done["id"]
    assert client.get(f"/v1/runs/{rid}/frames/range", params={"start": 0, "stop": 3}).status_code == 200  # 768 B
    big = client.get(f"/v1/runs/{rid}/frames/range", params={"start": 0, "stop": 4})  # 1024 B
    assert big.status_code == 413 and "max_response_bytes" in big.json()["detail"]
    assert client.get(f"/v1/runs/{rid}/frames/export", params={"format": "png", "scale": 2}).status_code == 413
    assert client.get(f"/v1/runs/{rid}/frames/export", params={"format": "vti"}).status_code == 413


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login(email: str) -> dict[str, str]:
        body = client.post("/auth/dev/login", json={"email": email}).json()
        return {"Authorization": f"Bearer {body['token']}"}

    return login


def test_frames_are_scoped_to_the_runs_org_and_project(dev: Any) -> None:
    a, b = dev(f"fr-a-{time.time_ns()}@example.com"), dev(f"fr-b-{time.time_ns()}@example.com")
    rec = _run(_graph(steps=200), headers=a, workflow={"project_id": "proj-a"})
    assert rec["status"] == "succeeded", rec.get("error")
    rid = rec["id"]
    paths = [f"/v1/runs/{rid}/frames", f"/v1/runs/{rid}/frames/0", f"/v1/runs/{rid}/frames/range", f"/v1/runs/{rid}/frames/export?format=npz", f"/v1/runs/{rid}/frames/solid"]
    for path in paths:
        assert client.get(path, headers=a).status_code == 200, path
        assert client.get(path, headers=b).status_code == 404, path  # another org: as if it did not exist
        sep = "&" if "?" in path else "?"
        assert client.get(f"{path}{sep}project_id=proj-other", headers=a).status_code == 404, path
        assert client.get(f"{path}{sep}project_id=proj-a", headers=a).status_code == 200, path


def test_stored_fields_become_artifacts_with_lineage_and_re_run_exactly_reproduces_them(done: dict[str, Any]) -> None:
    items = client.get("/v1/artifacts", params={"run_id": done["id"]}).json()["items"]
    ours = {a["name"]: a for a in items if a["kind"] in ("fields", "frames")}
    assert set(ours) == {f"flow.field_ref {n}" for n in ("field reference", "frames manifest", "display frames (uint8)", "raw frames (float32)", "final fields (float64)")}
    ref = next(s for s in done["result"]["stages"] if "flow.field_ref" in s["outputs"])["outputs"]["flow.field_ref"]
    assert ours["flow.field_ref final fields (float64)"]["sha256"] == ref["files"]["final"]["sha256"] and ours["flow.field_ref final fields (float64)"]["format"] == "arrow"
    final = ours["flow.field_ref final fields (float64)"]
    lin = client.get(f"/v1/artifacts/{final['id']}/lineage").json()["lineage"]
    assert lin["solver_version"] == ref["solver"]["version"] and lin["scenario_sha256"] == ref["scenario_sha256"] and lin["seed"] is None
    assert lin["versions"]["physics_solver"] == ref["solver"]["version"]
    # Re-run exactly (cache bypassed): the solver recomputes the same bytes.
    again = _wait(client.post(f"/v1/artifacts/{final['id']}/rerun").json()["run_id"])
    assert again["rerun_of"] == done["id"] and not again.get("cached_from")
    check = client.get(f"/v1/artifacts/{final['id']}/reproduced", params={"run_id": again["id"]}).json()
    assert check["match"] is True
    # The same graph again is served from the run cache: no new bytes, the same frames.
    cached = _run(_graph(), workflow={"project_id": "proj-frames"})
    assert cached["cached_from"] is not None
    assert client.get(f"/v1/runs/{cached['id']}/frames/3").content == client.get(f"/v1/runs/{done['id']}/frames/3").content


def test_a_run_whose_fields_exceed_the_storage_limit_fails_with_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_api.frames import BlobFieldStore, FieldStoreFull
    from qstudio_api.main import blobs, runs

    monkeypatch.setattr(runs, "field_store_for", lambda org: BlobFieldStore(blobs, org, lambda o: {"storage_limit": 10, "stored": 0}))
    rec = _run(_graph(steps=150))
    assert rec["status"] == "failed" and "storage limit" in rec["error"] and "frames" in rec["error"]
    store = BlobFieldStore(blobs, "local", lambda o: {"storage_limit": 10, "stored": 0})
    with pytest.raises(FieldStoreFull):
        store.put(b"x" * 11 + str(time.time_ns()).encode(), "application/octet-stream")


def test_a_refused_reservation_writes_nothing() -> None:
    """The API's store checks the storage limit for all the files before writing any (no orphaned blobs)."""

    class Full(MemoryFieldStore):
        def reserve(self, nbytes: int) -> None:
            raise RuntimeError(f"no room for {nbytes} bytes")

    rec = FrameRecorder(nx=2, ny=2, fields=[FieldInfo("a", None, "")], settings=FrameSettings(target=2, every=1, raw_every=1), dt_physical=None, fluid=np.ones((2, 2), dtype=bool))
    rec.capture(0, {"a": np.zeros((2, 2))})
    stored = rec.finish(final={"a": np.zeros((2, 2))}, final_step=0, solid=np.zeros((2, 2), dtype=bool), meta={"dx": 1.0}, converged=True)
    full = Full()
    with pytest.raises(RuntimeError, match="no room"):
        stored.store(full)
    assert not any(full.exists(f["sha256"]) for f in stored.manifest["files"].values())


# -- a run that diverges keeps the frames written before the stop (PLAN.md §7) --------------------------


def _blow_up_at(monkeypatch: pytest.MonkeyPatch, cls: Any, step: int) -> None:
    """Poison one fluid cell's populations after ``step`` steps (a NaN that spreads, as a real blow-up does)."""
    original = cls.step

    def step_then_poison(self: Any, n: int = 1) -> None:
        original(self, n)
        flow = getattr(self, "flow", self)
        if flow.t == step:
            flow.f[:, 0, 5, 5] = np.nan

    monkeypatch.setattr(cls, "step", step_then_poison)


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_a_diverged_run_keeps_its_frames_before_the_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_physics import Diverged
    from qstudio_physics.solver import FlowSolver

    _blow_up_at(monkeypatch, FlowSolver, 450)
    store = MemoryFieldStore()
    with pytest.raises(Diverged) as info:
        _flow(store, max_steps=1200)
    exc = info.value
    assert exc.step == 500  # caught at the next check (check_every = 100)
    ref = (exc.partial_outputs or {})["field_ref"]
    assert ref["kind"] == FIELD_REF_KIND and ref["stored"] is True and ref["frames"] == 5
    assert ref["diverged"]["step"] == 500 and ref["diverged"]["last_frame_step"] == 400
    m = read_manifest(store, ref)
    # Frames 0..400 are kept; the frame at step 500 already held NaN and is dropped.
    assert m["frames"]["steps"] == [0, 100, 200, 300, 400] and m["frames"]["steady_index"] is None
    assert m["diverged"] == {**ref["diverged"]} and m["diverged"]["field"] in ("rho", "ux", "uy") and len(m["diverged"]["cell"]) == 3
    assert "diverged" in m["diverged"]["message"]
    # Every stored value is finite, and the final file is the last kept frame (its float32 values).
    reader = pa.ipc.open_file(pa.BufferReader(store.get(m["files"]["raw"]["sha256"])))
    for k in range(reader.num_record_batches):
        batch = reader.get_batch(k)
        assert all(np.isfinite(batch.column(c).to_numpy()).all() for c in batch.schema.names)
    final = read_final(store, m)
    last, meta = read_batch(store.get(m["files"]["raw"]["sha256"]), reader.num_record_batches - 1)
    assert meta["step"] == "400" and m["time"]["final_step"] == 400 and "last frame kept before the run diverged" in m["files"]["final"]["source"]
    assert np.array_equal(final["ux"].ravel(), last["ux"].astype(np.float64))


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_a_diverged_thermal_run_also_keeps_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_physics import Diverged
    from qstudio_physics.coupling import CoupledSolver

    _blow_up_at(monkeypatch, CoupledSolver, 250)
    store = MemoryFieldStore()
    with pytest.raises(Diverged) as info:
        run_thermal_flow(thermal_cavity_scenario(12, max_steps=2000), limits=LIMITS, store=store)
    ref = (info.value.partial_outputs or {})["field_ref"]
    m = read_manifest(store, ref)
    assert ref["stored"] and m["frames"]["steps"] == [0, 100, 200] and m["diverged"]["step"] == 300
    assert [f["name"] for f in m["fields"]] == ["ux", "uy", "rho", "T"] and m["solver"]["module"] == "thermal_flow"


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_without_frames_a_divergence_stores_nothing_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_physics import Diverged
    from qstudio_physics.solver import FlowSolver

    _blow_up_at(monkeypatch, FlowSolver, 150)
    store = MemoryFieldStore()
    with pytest.raises(Diverged) as info:
        _flow(store, max_steps=1200, frames=0)
    ref = (info.value.partial_outputs or {})["field_ref"]
    assert ref["stored"] is False and "before any finite frame" in ref["reason"] and ref["diverged"]["step"] == 200
    # and without a field store nothing is kept at all
    with pytest.raises(Diverged) as bare:
        run_flow(cavity_scenario(16, max_steps=1200), limits=LIMITS)
    assert bare.value.partial_outputs is None


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_a_diverged_run_fails_but_its_frames_are_served_and_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_physics.solver import FlowSolver

    _blow_up_at(monkeypatch, FlowSolver, 450)
    rec = _run(_graph(steps=1300))
    assert rec["status"] == "failed" and "diverged" in rec["error"]
    # The failed stage and its frames stay on the record as a partial result.
    assert rec["result"]["partial"] is True
    (stage,) = [s for s in rec["result"]["stages"] if s.get("failed")]
    assert stage["outputs"]["flow.field_ref"]["diverged"]["step"] == 500 and stage["elapsed_ms"] > 0 and "diverged" in stage["error"]
    events = [e for e in rec["events"] if e["type"] == "frame" and e.get("diverged")]
    assert len(events) == 1 and events[0]["frames"] == 5 and events[0]["final"] is True
    rid = rec["id"]
    sets = client.get(f"/v1/runs/{rid}/frames").json()["sets"]
    m = sets[0]["manifest"]
    assert m["diverged"]["step"] == 500 and m["frames"]["count"] == 5
    assert client.get(f"/v1/runs/{rid}/frames/4", params={"format": "f32"}).status_code == 200
    assert client.get(f"/v1/runs/{rid}/frames/solid").status_code == 200
    assert client.get(f"/v1/runs/{rid}/frames/export", params={"format": "vti"}).status_code == 200
    # Its artifacts are saved as incomplete (what a failed run had finished).
    items = client.get("/v1/artifacts", params={"run_id": rid}).json()["items"]
    sims = [a for a in items if a["kind"] in ("fields", "frames")]
    assert sims and all(a["complete"] is False for a in sims)


# -- M9 security review ------------------------------------------------------------------------------------


def test_download_names_keep_only_safe_characters() -> None:
    from qstudio_api.frames import safe_filename

    assert safe_filename('fl"ow;\r\nSet-Cookie: a=b-1234abcd') == "fl_ow_Set-Cookie_a_b-1234abcd"
    assert safe_filename("../../etc/passwd") == "_.._etc_passwd" and safe_filename("") == "export"
    assert safe_filename("ünïcode-ux-3.png") == "_n_code-ux-3.png" and len(safe_filename("x" * 500)) == 120


def test_an_export_names_its_file_safely_whatever_the_node_id() -> None:
    graph = {"schema": "qstudio-graph/v0.3", "name": "frames", "nodes": [{"id": 'fl"ow; x=1', "type": "lbm_flow", "params": {"scenario": cavity_scenario(16, max_steps=200)}}], "edges": []}
    rec = _run(graph)
    assert rec["status"] == "succeeded", rec.get("error")
    r = client.get(f"/v1/runs/{rec['id']}/frames/export", params={"format": "png", "field": "ux", "frame": "1"})
    assert r.status_code == 200
    assert r.headers["content-disposition"] == f'attachment; filename="fl_ow_x_1-{rec["id"][:8]}-ux-1.png"'


def test_a_range_or_a_gif_reads_the_display_file_once(done: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A range or a GIF of k frames used to read (and decompress) the whole display file k times."""
    from qstudio_api.frames import Frames

    reads: list[str] = []
    real = Frames._read

    def counted(self: Frames, rec: dict[str, Any], sha: str) -> bytes:
        reads.append(sha)
        return real(self, rec, sha)

    monkeypatch.setattr(Frames, "_read", counted)
    rid = done["id"]
    assert client.get(f"/v1/runs/{rid}/frames/range", params={"start": 0, "stop": 13}).status_code == 200
    assert len(reads) == 2  # the manifest and the display file
    reads.clear()
    assert client.get(f"/v1/runs/{rid}/frames/export", params={"format": "gif", "start": 0, "stop": 13, "scale": 1}).status_code == 200
    assert len(reads) == 2
    reads.clear()
    assert client.get(f"/v1/runs/{rid}/frames/export", params={"format": "npz", "frame": "raw"}).status_code == 200
    assert len(reads) == 3  # the manifest, the raw file once (3 raw frames), the final fields (solid)


def test_a_json_frame_is_within_the_response_cap(done: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    import dataclasses

    import qstudio_api.frames as frames_api

    monkeypatch.setattr(frames_api, "load_limits", lambda: dataclasses.replace(LIMITS, max_response_bytes=16 * 16 * 24 - 1))
    r = client.get(f"/v1/runs/{done['id']}/frames/10", params={"format": "json"})
    assert r.status_code == 413 and "as JSON" in r.json()["detail"]
