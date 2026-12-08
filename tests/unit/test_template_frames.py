"""Every shipped multiphysics template stores frames to watch (fix/template-frames).

Live, the four ``mp-*`` templates ran and ``GET /v1/runs/{id}/frames`` listed no frame set: their ``field_metrics``
case path ran the solver on three grids and stored nothing, so the Simulation window had nothing to open. Now the
case path stores the finest grid's frames (``cases.run_case_stored``) and the heater template simulates the
exhaustive best and each method's pick again with frames. Each template runs here on a tiny grid through the real
runner; the frame sets are read the way the frame API reads them (``qstudio_api.frames.frame_sets``).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from qstudio_api.frames import frame_sets
from qstudio_exec import RunConfig
from qstudio_exec.runner import run_graph
from qstudio_nodes import ClassicalContext, default_registry
from qstudio_nodes.library.physics import FieldMetrics
from qstudio_physics import load_limits
from qstudio_physics.cases import run_case, run_case_stored
from qstudio_physics.frames import MemoryFieldStore, read_final, read_manifest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "templates" / "workflows"
#: Small grids with the steps capped and one grid (a capped three-grid study has no finite order, which the
#: contract refuses): these runs check the frames, not the physics. The three-grid path is checked below.
TINY: dict[str, dict[str, Any]] = {
    "lid_driven_cavity": {"n": 16, "max_steps": 300, "estimate": "none"},
    "heated_cavity": {"n": 16, "max_steps": 300, "estimate": "none"},
    "channel_reaction": {"n": 8, "max_steps": 200, "estimate": "none"},
    "heater_placement": {"n": 8, "max_steps": 200},
    "lid_driven_cavity_3d": {"n": 8, "max_steps": 100, "estimate": "none"},
    "heated_cavity_3d": {"n": 8, "max_steps": 100, "estimate": "none"},
}


class DictCache(dict):  # type: ignore[type-arg]
    def get_many(self, keys: list[str]) -> dict[str, Any]:
        return {k: self[k] for k in keys if k in self}

    def put_many(self, items: dict[str, Any]) -> None:
        self.update(items)


def tiny(template: str) -> dict[str, Any]:
    """The template's graph on a tiny grid; the heater sweeps over 4 sites (k = 2) instead of 12 (k = 3)."""
    g = copy.deepcopy(json.loads((TEMPLATES / f"{template}.qstudio.json").read_text(encoding="utf-8"))["graph"])
    for node in g["nodes"]:
        if node["type"] == "field_metrics":
            node["params"]["case"].update(TINY[node["params"]["case"]["case"]])
            sweep = node["params"].get("sweep")
            if sweep:
                sizes = sweep["params"]["case.active_sites"]["subsets"]["sizes"]
                sweep["params"]["case.active_sites"] = {"subsets": {"of": 4, "sizes": [2] if sizes == [3] else sizes}}
        if node["type"] == "qubo_builder":
            node["params"].update(n=4, k=2)
        if node["type"] == "qaoa_qubo":
            node["params"].update(p=1, max_iters=10, shots=512)
    return g


def templates() -> list[str]:
    return sorted(p.name.removesuffix(".qstudio.json") for p in TEMPLATES.glob("mp-*.qstudio.json"))


def test_every_physics_template_is_covered() -> None:
    assert templates() == [
        "mp-channel-mixing-reaction",
        "mp-heated-cavity",
        "mp-heated-cavity-3d",
        "mp-heater-placement",
        "mp-lid-driven-cavity",
        "mp-lid-driven-cavity-3d",
    ]


@pytest.mark.parametrize("template", templates())
def test_each_physics_template_stores_frames_to_watch(template: str) -> None:
    events: list[dict[str, Any]] = []
    run = run_graph(tiny(template), RunConfig(backends=["menos"], point_cache=DictCache(), conditions={"menos": {"seed": 5}}), emit=events.append)
    sets = frame_sets({"result": run})
    assert sets, f"{template}: no frame set"
    for s in sets:
        ref = s["ref"]
        assert s["port"] == "field_ref" and ref["stored"] and ref["frames"] >= 2, s
    outputs = {k: v for st in run["stages"] for k, v in (st.get("outputs") or {}).items()}
    if template == "mp-heater-placement":
        # The exhaustive best and each method's pick, each its own labelled set; none of the 17 sweep points.
        assert sorted(s["node"] for s in sets) == ["sim_best", "sim_brute_force", "sim_qaoa"]
        report = outputs["rank.report"]
        for node, port in (("sim_best", "best"), ("sim_qaoa", "qaoa_pick"), ("sim_brute_force", "brute_force_pick")):
            pick = outputs[f"rank.{port}"]
            assert pick["sites"] and outputs[f"{node}.metrics"]["case"]["active_sites"] == pick["sites"]
            # The same simulation as the sweep's point: the same J, to the last bit.
            assert outputs[f"{node}.metrics"]["metrics"]["J"]["value"] == pick["J"]
        assert outputs["rank.best"]["sites"] == report["best"]["sites"]
    else:
        assert [s["node"] for s in sets] == ["metrics"]
        n = outputs["metrics.metrics"]["case"]["n"]
        assert sets[0]["ref"]["grid"]["nx"] >= n
    # The runner told the frame events (what the live Simulation window follows).
    assert any(e.get("type") == "frame" and e.get("stored") for e in events)


@pytest.mark.parametrize(
    "case",
    [
        {"case": "lid_driven_cavity", "n": 32, "Re": 10, "estimate": "gci-3grid", "max_steps": 400},
        {"case": "heated_cavity", "n": 32, "Ra": 1000, "estimate": "gci-3grid", "max_steps": 400},
        {"case": "channel_reaction", "n": 32, "Re": 10, "Sc": 1, "Da": 1, "estimate": "gci-3grid", "max_steps": 200},
        {"case": "heater_placement", "n": 8, "active_sites": [0, 5, 9], "max_steps": 400},
        {"case": "lid_driven_cavity_3d", "n": 8, "Re": 10, "estimate": "none", "max_steps": 100},
        {"case": "heated_cavity_3d", "n": 8, "Ra": 1000, "estimate": "none", "max_steps": 100},
    ],
)
def test_storing_frames_leaves_the_metrics_identical(case: dict[str, Any]) -> None:
    """Nothing fake: the frames are read between steps and never change the state, so the metrics record is the same,
    byte for byte, with and without a store; and the stored final fields are the finest grid's."""
    limits = load_limits()
    plain = run_case(case, limits=limits)
    store = MemoryFieldStore()
    frames: list[tuple[Any, ...]] = []
    stored, ref = run_case_stored(case, limits=limits, store=store, on_frame=lambda *a: frames.append(a))
    assert json.dumps(stored, sort_keys=True) == json.dumps(plain, sort_keys=True)
    assert ref is not None and ref["stored"] and ref["frames"] == len(frames) >= 2
    manifest = read_manifest(store, ref)
    final = read_final(store, manifest)
    assert manifest["time"]["final_step"] == plain["grids"][0]["steps"]
    assert next(iter(final.values())).shape[-1] == ref["grid"]["nx"]


def test_the_node_outputs_its_field_ref_and_the_same_metrics() -> None:
    case = {"case": "heater_placement", "n": 8, "active_sites": [1, 4], "max_steps": 300}
    node = default_registry().get("field_metrics")
    assert isinstance(node, FieldMetrics)
    alone = node.run_classical(ClassicalContext(node_id="m", params={"case": case}, inputs={}))
    assert alone["field_ref"]["stored"] is False and "outside a runner" in alone["field_ref"]["reason"]
    inside = node.run_classical(ClassicalContext(node_id="m", params={"case": case}, inputs={}, field_store=MemoryFieldStore()))
    assert inside["field_ref"]["stored"] and inside["metrics"] == alone["metrics"]
    # No heater: nothing is simulated, so nothing is stored, and the ref says why.
    none = node.run_classical(ClassicalContext(node_id="m", params={"case": {**case, "active_sites": []}}, inputs={}, field_store=MemoryFieldStore()))
    assert none["field_ref"]["stored"] is False and "no heater" in none["field_ref"]["reason"]
    # A pick of placement_rank sets the sites; a pick without sites is skipped, said so, not failed.
    picked = node.run_classical(ClassicalContext(node_id="m", params={"case": case}, inputs={"placement": {"sites": [2, 3]}}, field_store=MemoryFieldStore()))
    assert picked["metrics"]["case"]["active_sites"] == [2, 3] and picked["field_ref"]["stored"]
    skipped = node.run_classical(ClassicalContext(node_id="m", params={"case": case}, inputs={"placement": {"sites": None, "label": "QAOA pick", "reason": "no feasible sample"}}))
    assert skipped["metrics"]["simulated"] is False and "no feasible sample" in skipped["field_ref"]["reason"]


def test_sweep_points_store_no_frames() -> None:
    """A sweep's hundreds of points store nothing (a sweep record is not a frame set); a node's own run does."""
    g = tiny("mp-heater-placement")
    g["nodes"] = [n for n in g["nodes"] if n["id"] == "model_sweep"]
    g["edges"] = []
    store = MemoryFieldStore()
    run = run_graph(g, RunConfig(point_cache=DictCache(), field_store=store))
    assert not frame_sets({"result": run}) and not store._data
