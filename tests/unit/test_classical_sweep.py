"""Phase 2.0 M7: sweeps of classical stages (``qstudio_exec.sweep``) and the heater pipeline end to end.

A tiny grid (n = 8, 60 steps) over six of the twelve sites keeps every run here under a few seconds; the
measured flagship is ``bench/multiphysics/m7_heater.py``.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from qstudio_exec import RunConfig
from qstudio_exec.runner import RunError, run_graph
from qstudio_exec.sweep import SweepError, expand, subsets

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "templates/workflows/mp-heater-placement.qstudio.json"
TINY = {"n": 8, "max_steps": 60}


class DictCache(dict):  # type: ignore[type-arg]
    def get_many(self, keys: list[str]) -> dict[str, Any]:
        return {k: self[k] for k in keys if k in self}

    def put_many(self, items: dict[str, Any]) -> None:
        self.update(items)


def tiny_graph(sites: int = 6, k: int = 3, qaoa: dict[str, Any] | None = None) -> dict[str, Any]:
    g = copy.deepcopy(json.loads(TEMPLATE.read_text())["graph"])
    for node in g["nodes"]:
        if node["type"] == "field_metrics":
            node["params"]["case"].update(TINY)
            if "sweep" not in node["params"]:
                continue  # a pick's simulation (sim_best, sim_qaoa, sim_brute_force)
            sizes = node["params"]["sweep"]["params"]["case.active_sites"]["subsets"]["sizes"]
            node["params"]["sweep"]["params"]["case.active_sites"] = {"subsets": {"of": sites, "sizes": sizes if sizes != [3] else [k]}}
        if node["type"] == "qubo_builder":
            node["params"].update(n=sites, k=k)
        if node["type"] == "qaoa_qubo":
            node["params"].update({"p": 1, "max_iters": 15, "shots": 1024, **(qaoa or {})})
    return g


def results(r: dict[str, Any]) -> dict[str, Any]:
    """Every node output of a run (from its stages), by ``node.port``."""
    out: dict[str, Any] = {}
    for stage in r["stages"]:
        out.update(stage.get("outputs") or {})
    return out


def test_subsets_axis_lists_every_subset_by_size() -> None:
    assert subsets(4, [0, 1, 2]) == [[], [0], [1], [2], [3], [0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]]
    order, points, space = expand({"params": {"m.case.active_sites": {"subsets": {"of": 12, "sizes": [0, 1, 2]}}}}, classical=True)
    assert order == ["m.case.active_sites"] and space == len(points) == 79
    order, points, _ = expand({"params": {"m.case.active_sites": {"subsets": {"of": 12, "sizes": [3]}}}}, classical=True)
    assert len(points) == 220


@pytest.mark.parametrize(
    "spec",
    [
        {"subsets": {"of": 12}},
        {"subsets": {"of": 12, "sizes": [13]}},
        {"subsets": {"of": 99, "sizes": [1]}},
        {"list": []},
        {"list": [float("nan")]},
    ],
)
def test_bad_classical_axes_are_refused(spec: dict[str, Any]) -> None:
    with pytest.raises(SweepError):
        expand({"params": {"m.case.active_sites": spec}}, classical=True)


def test_the_heater_pipeline_runs_end_to_end_and_reuses_every_point() -> None:
    cache = DictCache()
    events: list[dict[str, Any]] = []
    cfg = RunConfig(point_cache=cache, conditions={"menos": {"seed": 5}})
    first = run_graph(tiny_graph(), cfg, emit=events.append)
    out = results(first)
    qubo = out["qubo.qubo"]
    assert qubo["n"] == 6 and qubo["checks"]["penalty"]["minimum_is_feasible"]
    assert qubo["checks"]["ising_max_abs_error"] < 1e-9 and qubo["checks"]["inputs_reproduced_max_abs_error"] < 1e-12
    report = out["rank.report"]
    assert report["exhaustive"] and report["placements"] == 20
    assert set(report["candidates"]) >= {"classical.brute_force", "classical.simulated_annealing", "qaoa.most_frequent_feasible"}
    assert report["candidates"]["classical.brute_force"]["sites"] == report["model_error"]["model_best"]["sites"]
    qaoa = out["qaoa.result"]
    assert qaoa["n"] == 6 and qaoa["p"] == 1 and qaoa["shots"] == 1024 and 0 < qaoa["feasible_fraction"] <= 1
    sweeps = [s for s in first["stages"] if s.get("param_sweep")]
    assert [s["param_sweep"]["computed"] for s in sweeps] == [22, 20]  # 1 + 6 + 15, then C(6, 3)
    assert len(cache) == 42
    # Again with the same cache: every point is reused, and the results are the same.
    again = run_graph(tiny_graph(), cfg)
    assert [s["param_sweep"]["cached"] for s in again["stages"] if s.get("param_sweep")] == [22, 20]
    assert [s["param_sweep"]["computed"] for s in again["stages"] if s.get("param_sweep")] == [0, 0]
    assert results(again)["rank.report"]["model_error"] == report["model_error"]
    assert results(again)["qaoa.result"]["best_feasible"] == qaoa["best_feasible"]


def test_an_overlapping_sweep_computes_only_its_new_points() -> None:
    cache = DictCache()
    cfg = RunConfig(point_cache=cache)
    g = tiny_graph(sites=4, k=2)
    g["nodes"] = [n for n in g["nodes"] if n["id"] == "model_sweep"]
    g["edges"] = []
    run_graph(g, cfg)
    assert len(cache) == 11
    g["nodes"][0]["params"]["sweep"]["params"]["case.active_sites"] = {"subsets": {"of": 5, "sizes": [0, 1]}}
    r = run_graph(g, cfg)
    ps = r["stages"][0]["param_sweep"]
    assert (ps["total"], ps["cached"], ps["computed"]) == (6, 5, 1)


def test_the_xy_mixer_samples_only_feasible_placements_on_menos() -> None:
    r = run_graph(tiny_graph(qaoa={"mixer": "xy", "init": "dicke"}), RunConfig(point_cache=DictCache(), conditions={"menos": {"seed": 5}}))
    qaoa = results(r)["qaoa.result"]
    assert qaoa["mixer"] == "xy" and qaoa["init"] == "dicke"
    assert qaoa["feasible_fraction"] == 1.0  # the XY mixer keeps the Hamming weight (sampling noise cannot add any)


def test_a_run_config_sweep_of_a_classical_parameter() -> None:
    g = tiny_graph(sites=4, k=2)
    node = next(n for n in g["nodes"] if n["id"] == "model_sweep")
    node["params"].pop("sweep")
    g["nodes"], g["edges"] = [node], []
    cache = DictCache()
    cfg = RunConfig(point_cache=cache, sweep={"params": {"model_sweep.case.active_sites": {"list": [[0], [1], [0, 1]]}}})
    r = run_graph(g, cfg)
    sw = r["stages"][0]["sweep"]
    assert sw["total"] == 3 and sw["computed"] == 3
    assert [p["values"]["model_sweep.case.active_sites"] for p in sw["points"]] == [[0], [1], [0, 1]]
    assert all("model_sweep.metrics" in p["outputs"] for p in sw["points"])
    assert run_graph(g, cfg)["stages"][0]["sweep"]["cached"] == 3


def test_a_run_config_sweep_with_a_downstream_stage_points_to_the_node_parameter() -> None:
    g = tiny_graph(sites=4, k=2)
    node = next(n for n in g["nodes"] if n["id"] == "model_sweep")
    node["params"].pop("sweep")
    cfg = RunConfig(sweep={"params": {"model_sweep.case.active_sites": {"list": [[0]]}}})
    with pytest.raises(RunError, match="give model_sweep the parameter 'sweep'"):
        run_graph(g, cfg)


def test_a_failing_point_names_its_values() -> None:
    g = tiny_graph(sites=4, k=2)
    node = next(n for n in g["nodes"] if n["id"] == "model_sweep")
    node["params"]["sweep"]["params"]["case.active_sites"] = {"list": [[0], [12]]}
    g["nodes"], g["edges"] = [node], []
    with pytest.raises(RunError, match=r"sweep point 1 .*\[12\]"):
        run_graph(g, RunConfig())


def test_classical_sweep_rows_and_cost_preview() -> None:
    from qstudio_build import get_build_factory

    from qstudio_api.sweeps import estimate
    from qstudio_exec.sweep import rows

    g = tiny_graph(sites=4, k=2)
    node = next(n for n in g["nodes"] if n["id"] == "model_sweep")
    node["params"].pop("sweep")
    g["nodes"], g["edges"] = [node], []
    cache = DictCache()
    cfg = RunConfig(point_cache=cache, sweep={"params": {"model_sweep.case.active_sites": {"list": [[0], [1], [0, 1]]}}})
    ir = get_build_factory().build(g)
    first = estimate(ir, cfg, cache, 0.01)
    assert (first["new_points"], first["cached_points"]) == (3, 0) and first["per_point_ms"] > 0
    assert first["batteries"] == pytest.approx(first["seconds"] * 0.01, abs=1e-5)
    assert len(cache) == 1  # the timed point is kept
    second = estimate(ir, cfg, cache, 0.01)
    assert (second["new_points"], second["cached_points"]) == (2, 1)
    r = run_graph(g, cfg)
    table = rows(r)
    assert {row["outcome"] for row in table} >= {"J", "hotspot"}
    assert [row["model_sweep.case.active_sites"] for row in table if row["outcome"] == "J"] == ["[0]", "[1]", "[0, 1]"]


def test_a_paused_classical_sweep_resumes_from_its_checkpoint() -> None:
    from qstudio_build import get_build_factory

    from qstudio_exec import Runner
    from qstudio_exec.runner import RunPaused

    g = tiny_graph(sites=4, k=2)
    g["nodes"] = [n for n in g["nodes"] if n["id"] == "model_sweep"]
    g["edges"] = []
    ir = get_build_factory().build(g)
    saved: dict[str, Any] = {}
    calls = {"n": 0}

    def pause() -> bool:
        calls["n"] += 1
        return calls["n"] > 3  # after a few points

    runner = Runner(ir, RunConfig(), should_pause=pause, on_checkpoint=lambda sid, state: saved.update({sid: state}))
    with pytest.raises(RunPaused):
        runner.run()
    (sid, state), = saved.items()
    done = len(state["sweep"]["done"])
    assert 0 < done < 11
    resumed = Runner(ir, RunConfig(checkpoints={sid: state})).run()
    ps = resumed["stages"][0]["param_sweep"]
    assert (ps["resumed"], ps["computed"], ps["total"]) == (done, 11 - done, 11)
