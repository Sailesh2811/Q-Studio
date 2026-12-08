"""Parameter sweeps (Phase 1.6 M8): compile once, bind many; point cache; cost up front; export."""

from __future__ import annotations

import io
import math
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio import CircuitBlock, Graph, Measure
from qstudio_api.main import app, runs
from qstudio_api.runs import worker_kind
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig, RunError, RunPaused, Runner
from qstudio_exec.sweep import SweepError, expand, plan

client = TestClient(app)


class Memory:
    def __init__(self) -> None:
        self.d: dict[str, dict[str, Any]] = {}

    def get_many(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        return {k: self.d[k] for k in keys if k in self.d}

    def put_many(self, items: dict[str, dict[str, Any]]) -> None:
        self.d.update(items)


def rotations(n: int = 2) -> Graph:
    """ry(θ0) on qubit 0, a CX chain, ry(θ1) on the last qubit, measured."""
    ops = [{"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0}]}]
    ops += [{"op": "cx", "q": [i, i + 1]} for i in range(n - 1)]
    ops += [{"op": "ry", "q": [n - 1], "p": [{"sym": "theta", "i": 1}]}]
    g = Graph("sweep")
    b = g.add(CircuitBlock(num_qubits=n, ops=ops, symbols={"theta": 2}, bindings={"theta": [0.0, 0.0]}), "rot")
    m = g.add(Measure(), "m")
    g.connect(b.out, m["in"])
    return g


SWEEP = {"params": {"rot.theta[0]": {"range": {"start": 0, "stop": math.pi, "num": 5}}, "rot.theta[1]": {"grid": [0.0, 1.5]}}}


def sweep_of(result: dict[str, Any]) -> dict[str, Any]:
    return next(s["sweep"] for s in result["stages"] if s.get("sweep"))


# -- describing points ---------------------------------------------------------------------------


def test_grids_cross_lists_zip_ranges_and_samples() -> None:
    names, points, space = expand({"params": {"a": {"grid": [1, 2]}, "b": {"range": {"start": 0, "stop": 1, "num": 3}}}})
    assert names == ["a", "b"] and space == 6 and points[:3] == [(1.0, 0.0), (1.0, 0.5), (1.0, 1.0)]
    _, zipped, _ = expand({"params": {"x": {"list": [1, 2, 3]}, "y": {"list": [4, 5, 6]}, "g": {"grid": [0, 1]}}})
    assert len(zipped) == 6 and (0.0, 2.0, 5.0) in zipped  # g crossed with the zipped (x, y)
    _, stepped, _ = expand({"params": {"a": {"range": {"start": 0, "stop": 1, "step": 0.25}}}})
    assert [p[0] for p in stepped] == [0.0, 0.25, 0.5, 0.75, 1.0]
    sample = {"params": {"a": {"range": {"start": 0, "stop": 1, "num": 100}}}, "sample": {"n": 7, "seed": 3}}
    first, second = expand(sample)[1], expand(sample)[1]
    assert len(first) == 7 and first == second  # seeded


@pytest.mark.parametrize(
    ("sweep", "message"),
    [
        ({"params": {"x": {"list": [1, 2]}, "y": {"list": [1]}}}, "same length"),
        ({"params": {"x": {"powers": [1]}}}, "unknown kind"),
        ({"params": {"x": {"grid": [math.inf]}}}, "finite"),
        ({"params": {"x": {"range": {"start": 0, "stop": 1, "num": 200}}, "y": {"range": {"start": 0, "stop": 1, "num": 200}}}}, "the limit is 10,000"),
        ({"params": {}}, "needs params"),
    ],
)
def test_bad_sweeps_say_why(sweep: dict[str, Any], message: str) -> None:
    with pytest.raises(SweepError, match=message):
        expand(sweep)


def test_a_sweep_is_checked_against_the_graph() -> None:
    ir = get_build_factory().build(rotations().to_json()).data
    assert plan(ir, SWEEP)["stage"]["id"] == "s0"
    with pytest.raises(SweepError, match="has no symbol 'phi'"):
        plan(ir, {"params": {"rot.phi": {"grid": [1]}}})
    with pytest.raises(SweepError, match="name one, e.g. rot.theta"):
        plan(ir, {"params": {"rot.theta": {"grid": [1]}}})
    with pytest.raises(SweepError, match="no node 'nope'"):
        plan(ir, {"params": {"nope.theta[0]": {"grid": [1]}}})
    with pytest.raises(SweepError, match="2 element"):
        plan(ir, {"params": {"rot.theta[2]": {"grid": [1]}}})


# -- running ---------------------------------------------------------------------------------------


def test_compiled_once_and_every_point_follows_theory(monkeypatch: pytest.MonkeyPatch) -> None:
    import qstudio_exec.runner as runner_mod

    lowered = {"n": 0}
    real = runner_mod._lower

    def counting(*a: Any, **k: Any) -> Any:
        lowered["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(runner_mod, "_lower", counting)
    events: list[dict[str, Any]] = []
    ir = get_build_factory().build(rotations().to_json())
    result = Runner(ir, RunConfig(backends=["menos"], sweep=SWEEP, conditions={"menos": {"shots": 8000}}), emit=events.append).run()
    sweep = sweep_of(result)
    assert lowered["n"] == 1 and sweep["total"] == 10 and sweep["computed"] == 10
    assert result["stages"][0]["transpile_check"]["passed"] is True
    for point in sweep["points"]:
        counts = point["outputs"]["m.counts"]
        p1 = sum(c for k, c in counts.items() if k[-1] == "1") / sum(counts.values())
        assert abs(p1 - math.sin(point["values"]["rot.theta[0]"] / 2) ** 2) < 0.02  # P(q0 = 1) = sin²(θ0/2)
    progress = [e for e in events if e["type"] == "sweep_point"]
    assert progress[-1]["done"] == progress[-1]["total"] == 10


def test_a_point_equals_a_single_run_with_those_values() -> None:
    sweep = sweep_of(Runner(get_build_factory().build(rotations().to_json()), RunConfig(backends=["menos"], sweep=SWEEP)).run())
    point = sweep["points"][7]
    g = rotations()
    g.node("rot").params["bindings"] = {"theta": [point["values"]["rot.theta[0]"], point["values"]["rot.theta[1]"]]}
    single = Runner(get_build_factory().build(g.to_json()), RunConfig(backends=["menos"])).run()
    assert single["stages"][0]["outputs"]["m.counts"] == point["outputs"]["m.counts"]


def test_an_overlapping_sweep_computes_only_new_points() -> None:
    cache = Memory()
    ir = get_build_factory().build(rotations().to_json())
    first = sweep_of(Runner(ir, RunConfig(backends=["menos"], sweep=SWEEP, point_cache=cache)).run())
    wider = {"params": {**SWEEP["params"], "rot.theta[0]": {"range": {"start": 0, "stop": math.pi, "num": 9}}}}
    second = sweep_of(Runner(ir, RunConfig(backends=["menos"], sweep=wider, point_cache=cache)).run())
    assert (second["total"], second["cached"], second["computed"]) == (18, 10, 8)
    before = {tuple(p["values"].values()): p["outputs"] for p in first["points"]}
    for p in second["points"]:
        if p.get("cached"):
            assert before[tuple(p["values"].values())] == p["outputs"]
    # No seed: not deterministic, so nothing is cached.
    unseeded = sweep_of(Runner(ir, RunConfig(backends=["menos"], sweep=SWEEP, point_cache=Memory(), conditions={"menos": {"seed": None}})).run())
    assert unseeded["cached"] == 0


def test_pause_then_resume_computes_only_the_rest() -> None:
    ir = get_build_factory().build(rotations().to_json())
    saved: dict[str, Any] = {}
    calls = {"n": 0}

    def pause_after_two_chunks() -> bool:
        calls["n"] += 1
        return calls["n"] > 2

    with pytest.raises(RunPaused, match="paused after 2 of 10"):
        Runner(ir, RunConfig(backends=["menos"], sweep=SWEEP), should_pause=pause_after_two_chunks, on_checkpoint=saved.__setitem__).run()
    config = RunConfig(backends=["menos"], sweep=SWEEP)
    config.checkpoints = dict(saved)
    resumed = sweep_of(Runner(ir, config).run())
    whole = sweep_of(Runner(ir, RunConfig(backends=["menos"], sweep=SWEEP)).run())
    assert (resumed["resumed"], resumed["computed"]) == (2, 8)
    assert [p["outputs"] for p in resumed["points"]] == [p["outputs"] for p in whole["points"]]


def test_a_sweep_that_cannot_run_fails_before_any_stage() -> None:
    g = rotations()
    ir = get_build_factory().build(g.to_json())
    with pytest.raises(RunError, match="sweep: rot.theta\\[5\\]"):
        Runner(ir, RunConfig(backends=["menos"], sweep={"params": {"rot.theta[5]": {"grid": [1]}}})).run()


def test_hardware_points_go_as_one_sampler_job(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    ir = get_build_factory().build(rotations().to_json())
    result = Runner(ir, RunConfig(backends=["ibm_runtime"], sweep=SWEEP, conditions={"ibm_runtime": {"shots": 200}})).run()
    stage = result["stages"][0]
    assert stage["usage"]["tasks"] == 1 and stage["usage"]["shots"] == 200 * 10
    assert all(sum(p["outputs"]["m.counts"].values()) == 200 for p in stage["sweep"]["points"])


# -- on the platform ---------------------------------------------------------------------------------


def test_cost_up_front_then_the_run_and_its_exports() -> None:
    import pyarrow.parquet as pq

    graph = rotations(3).to_json()
    est = client.post("/graphs/sweep/estimate", json={"graph": graph, "sweep": SWEEP})
    assert est.status_code == 200, est.text
    e = est.json()
    assert e["points"] == 10 and e["new_points"] == 10 and e["per_point_ms"] > 0 and e["note"].startswith("~")
    r = client.post("/runs", json={"graph": graph, "sweep": SWEEP})
    assert r.status_code == 200 and r.headers["x-cache"] == "miss"
    rec = runs.wait(r.json()["run_id"], 60)
    assert rec is not None and rec["status"] == "succeeded", rec and rec.get("error")
    sweep = sweep_of(rec["result"])
    assert sweep["cached"] == 1 and sweep["computed"] == 9  # the estimate's measured point was kept
    csv = client.get(f"/runs/{rec['id']}/sweep.csv")
    assert csv.status_code == 200 and csv.text.startswith("point,rot.theta[0],rot.theta[1],cached,output,outcome,count,probability")
    table = pq.read_table(io.BytesIO(client.get(f"/runs/{rec['id']}/sweep.parquet").content))
    assert table.num_rows == len(csv.text.strip().splitlines()) - 1
    # The identical sweep again is served whole from the result cache.
    again = client.post("/runs", json={"graph": graph, "sweep": SWEEP})
    assert again.headers["x-cache"] == "hit"
    bad = client.post("/runs", json={"graph": graph, "sweep": {"params": {"rot.phi": {"grid": [1]}}}})
    assert bad.status_code == 422 and "no symbol 'phi'" in bad.json()["detail"]["errors"][0]["message"]


def test_sweeps_have_their_own_worker_pool() -> None:
    ir = get_build_factory().build(rotations().to_json())
    assert worker_kind(RunConfig(backends=["menos"], sweep=SWEEP), ir) == "sweep"
    assert worker_kind(RunConfig(backends=["menos"]), ir) == "sim"
