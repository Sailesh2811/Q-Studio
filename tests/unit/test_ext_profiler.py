"""Quantum Profiler (qaulium.profiler): the SDK's profiling core checked against hand-computed schedules, the extension's
commands on the GHZ workflow, the package itself (manifest, shared UI in sync, catalog), and the honesty rules (estimates
marked, missing data stated, nothing fabricated)."""

from __future__ import annotations

import importlib.util
import json
import math
import types
from pathlib import Path
from typing import Any

import pytest
from extkit import make_key
from qiskit import QuantumCircuit

from qaulium_sdk import profiling, report, workload
from qstudio_ext import package, trust
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions" / "profiler"
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}}


def load_main() -> Any:
    spec = importlib.util.spec_from_file_location("profiler_main_under_test", EXT / "python" / "profiler" / "main.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ctx(tmp_path_factory: pytest.TempPathFactory) -> Any:
    import qaulium_sdk

    return types.SimpleNamespace(sdk=qaulium_sdk, data=tmp_path_factory.mktemp("data"), log=lambda *a, **k: None)


@pytest.fixture(scope="module")
def main_mod() -> Any:
    return load_main()


def section(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return next(s for s in rep["sections"] if s.get("title", "").startswith(start))


def kv(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return dict(section(rep, start)["items"])


# -- a hand-made target: durations in seconds so every number below can be checked by hand ------------------------


def qtd(*, durations: bool = True, t2: float | None = 1e-3, e2: float | None = 0.01, edges: list[list[int]] | None = None) -> dict[str, Any]:
    d = (lambda v: v) if durations else (lambda v: None)
    n = 3
    edges = edges if edges is not None else [[0, 1], [1, 0], [1, 2], [2, 1]]
    return {
        "qtd": "qaulium-qtd/v1", "id": "test:line3", "kind": "hardware", "source": {"kind": "test", "detail": "hand-made", "calibration_date": None, "calibration_ref": "ref1", "fetched_at": "now"},
        "qubits": {"count": n, "properties": [{"index": i, "t1_s": 2 * t2 if t2 else None, "t2_s": t2, "readout_error": 0.02} for i in range(n)]},
        "connectivity": {"all_to_all": False, "directed_edges": edges}, "capabilities": {"mid_circuit_measure": True}, "dt_s": None,
        "instructions": [
            {"name": "x", "arity": 1, "per_qubits": [{"qubits": [i], "duration_s": d(10.0), "error": 0.001} for i in range(n)]},
            {"name": "h", "arity": 1, "per_qubits": [{"qubits": [i], "duration_s": d(10.0), "error": 0.001} for i in range(n)]},
            {"name": "cx", "arity": 2, "per_qubits": [{"qubits": list(e), "duration_s": d(100.0), "error": e2} for e in edges]},
            {"name": "measure", "arity": 1, "per_qubits": [{"qubits": [i], "duration_s": d(50.0), "error": 0.02} for i in range(n)]},
        ],
    }


def sample() -> QuantumCircuit:
    """q0: h(10) cx01(100)  q1: x(10) cx01 cx12(100)  q2: x(5->10) ... ; q2's first x has slack until cx12."""
    qc = QuantumCircuit(3, 3)
    qc.h(0)  # id 0: 0-10
    qc.x(1)  # id 1: 0-10
    qc.x(2)  # id 2: 0-10 (slack 100: cx12 waits for cx01)
    qc.cx(0, 1)  # id 3: 10-110
    qc.cx(1, 2)  # id 4: 110-210
    qc.measure(2, 2)  # id 5: 210-260
    return qc


# -- timeline, critical path, slack ------------------------------------------------------------------------------


def test_timeline_matches_the_hand_computed_schedule() -> None:
    tl = profiling.timeline(sample(), qtd())
    by = {it["id"]: it for it in tl["items"]}
    assert tl["unit"] == "seconds" and tl["total"] == 260.0
    assert (by[3]["start"], by[3]["end"]) == (10.0, 110.0) and (by[4]["start"], by[4]["end"]) == (110.0, 210.0) and (by[5]["start"], by[5]["end"]) == (210.0, 260.0)
    assert sorted(by[4]["preds"]) == [2, 3]  # cx(1,2) waits for q2's x and for cx(0,1) through q1
    # critical path: one of the two 10-long first gates feeding cx01, then cx01 -> cx12 -> measure
    assert tl["critical_path"][-3:] == [3, 4, 5] and len(tl["critical_path"]) == 4
    assert by[2]["slack"] == 100.0 and not by[2]["critical"]  # x on q2 could start 100 later
    assert by[0]["slack"] == 0.0 and by[0]["critical"] and by[1]["critical"]
    assert all(by[i]["critical"] for i in (3, 4, 5))


def test_without_target_durations_the_unit_is_layers_and_says_so() -> None:
    tl = profiling.timeline(sample(), None)
    assert tl["unit"] == "layers" and tl["timed"] is False and tl["total"] == 4.0 and "no target durations" in tl["note"]
    assert all(it["duration"] is None for it in tl["items"])
    a = profiling.analyse(sample(), None)
    rl = a["roofline"]
    assert rl["available"] is False and "durations" in rl["reason"]  # no time axis: nothing is invented
    assert a["errors"]["sum"] is None and a["errors"]["estimated_success"] is None


def test_barrier_orders_but_is_not_an_instruction() -> None:
    qc = QuantumCircuit(2)
    qc.x(0)
    qc.barrier()
    qc.x(1)
    tl = profiling.timeline(qc, None)
    assert [it["name"] for it in tl["items"]] == ["x", "x"]
    assert tl["items"][1]["start"] == 1.0 and tl["items"][1]["preds"] == [0]  # waits for q0's x through the barrier


def test_a_target_that_times_few_instructions_falls_back_to_layers() -> None:
    qc = QuantumCircuit(1)
    qc.rx(0.3, 0)
    qc.ry(0.3, 0)
    tl = profiling.timeline(qc, qtd())  # neither rx nor ry has a duration in the target
    assert tl["unit"] == "layers"


def test_missing_durations_among_timed_ones_are_counted_zero_and_flagged() -> None:
    qc = QuantumCircuit(1)
    qc.x(0)
    qc.h(0)
    qc.s(0)  # not in the hand-made target
    tl = profiling.timeline(qc, qtd())
    assert tl["unit"] == "seconds" and tl["durations_missing"] == {"s": 1} and tl["total"] == 20.0
    assert [it["missing"] for it in tl["items"]] == [False, False, True] and "1 instruction" in tl["note"]


# -- idle, parallelism, measurement ----------------------------------------------------------------------------------


def test_idle_intervals_say_what_each_waited_for_and_alap_removes_the_slack_gap() -> None:
    tl = profiling.timeline(sample(), qtd())
    idle = profiling.idle_analysis(tl, qtd())
    q0 = idle["per_qubit"]["0"]
    assert q0["busy"] == 110.0 and q0["idle"] == 0.0 and q0["tail"] == 150.0  # h, cx; then nothing until the end
    q2 = idle["per_qubit"]["2"]
    assert q2["idle"] == 100.0  # x ends at 10, cx12 starts at 110
    iv = next(i for i in idle["intervals"] if i["qubit"] == 2)
    assert (iv["start"], iv["end"], iv["duration"]) == (10.0, 110.0, 100.0) and iv["waiting_on"]["name"] == "cx" and iv["waiting_on"]["qubits"] == [0, 1]
    # ALAP starts q2's x at 100, closing the gap with no change to the 260 total
    assert idle["alap"]["reduction"] == 100.0 and idle["per_qubit"]["2"]["idle_alap"] == 0.0 and idle["alap"]["reduction_share"] == 1.0
    assert idle["per_qubit"]["2"]["idle_over_t2"] == pytest.approx(100.0 / 1e-3)


def test_parallelism_is_work_over_span_and_blocks_are_connected_components() -> None:
    tl = profiling.timeline(sample(), qtd())
    p = profiling.parallelism(tl)
    work = 10 * 3 + 100 + 100 + 50
    assert p["work"] == work and p["mean_concurrent"] == pytest.approx(work / 260.0) and p["peak_concurrent"] == 3
    assert p["time_at_concurrency"]["3"] == 10.0 and p["time_at_concurrency"]["1"] == 250.0
    assert p["independent_blocks"] == 1 and p["two_qubit_peak_concurrent"] == 1
    qc = QuantumCircuit(4)
    qc.cx(0, 1)
    qc.cx(2, 3)
    pp = profiling.parallelism(profiling.timeline(qc, None))
    assert pp["independent_blocks"] == 2 and pp["block_sizes"] == [2, 2] and pp["peak_concurrent"] == 2 and pp["layers"] == [2]


def test_measurement_and_feed_forward_intervals() -> None:
    qc = QuantumCircuit(2, 1)
    qc.h(0)
    qc.measure(0, 0)
    with qc.if_test((qc.clbits[0], 1)):
        qc.x(1)
    qc.x(0)
    t = qtd()
    m = profiling.measurement_profile(profiling.timeline(qc, t), t)
    assert m["count"] == 1 and m["mid_circuit"] == 1 and m["terminal"] == 0
    assert m["feed_forward_count"] == 1 and m["feed_forward"][0]["consumer_name"] == "if_else"
    assert m["classical_latency"] is None and "no classical-processing latency" in m["classical_note"]
    none = profiling.measurement_profile(profiling.timeline(sample(), t), t)
    assert none["feed_forward_count"] == 0 and "no classical dependency" in none["classical_note"] and none["terminal"] == 1


# -- hardware, errors, bottlenecks, roofline ---------------------------------------------------------------------------


def test_error_exposure_is_an_estimate_from_the_targets_rates_only() -> None:
    t = qtd()
    e = profiling.error_exposure(profiling.timeline(sample(), t), t)
    assert e["sum"] == pytest.approx(3 * 0.001 + 2 * 0.01 + 0.02) and e["rated"] == 6 and e["unrated"] == 0
    assert e["measured"] is None and "estimate" in e["note"]
    survive = 3 * -math.log(1 - 0.001) + 2 * -math.log(1 - 0.01) + -math.log(1 - 0.02)
    assert e["estimated_success"] == pytest.approx(math.exp(-(survive + 100 / 1e-3)), rel=1e-6) or e["estimated_success"] < 1e-9  # idle/T2 = 1e5 here: exposure is huge
    unrated = profiling.error_exposure(profiling.timeline(sample(), qtd(e2=None)), qtd(e2=None))
    assert unrated["unrated"] == 2 and unrated["rated"] == 4


def test_roofline_walls_follow_the_stated_model() -> None:
    t = qtd(t2=1e5)  # T2 long enough that the walls are inside the picture
    a = profiling.analyse(sample(), t, coherence_fraction=0.5, success_target=0.5)
    rl = a["roofline"]
    assert rl["available"] and rl["point"] == {"T": 260.0, "N": 2}
    assert rl["parallel_capacity"] == 1  # the path 0-1-2 holds at most one disjoint pair
    assert rl["t2q_mean"] == 100.0 and rl["utilisation"] == pytest.approx(200.0 / 260.0) and rl["capacity_floor_T"] == 200.0
    assert rl["wall_T"] == pytest.approx(0.5 * 1e5) and rl["headroom"]["coherence"] == pytest.approx(0.5 * 1e5 / 260.0)
    other = a["errors"]["neg_log_survival"] - a["errors"]["neg_log_by_kind"]["2q"]
    expect_n = (math.log(2) - other - a["errors"]["idle_over_t2"]) / -math.log(1 - 0.01)
    assert rl["wall_N"] == pytest.approx(expect_n) and rl["headroom"]["errors"] == pytest.approx(expect_n / 2)
    assert "estimates" in rl["model"] and rl["assumptions"] == {"coherence_fraction": 0.5, "success_target": 0.5}
    assert rl["limiting"] in ("coherence (critical-path duration)", "gate errors")
    svg = profiling.roofline_svg([rl])
    assert svg.startswith("<svg") and "parallel-capacity roof" in svg and "coherence wall" in svg and "error wall" in svg


def test_roofline_states_what_is_missing() -> None:
    no_t2 = profiling.analyse(sample(), qtd(t2=None))["roofline"]
    assert no_t2["available"] and no_t2["wall_T"] is None and any("T2" in c for c in no_t2["caveats"])
    no_err = profiling.analyse(sample(), qtd(e2=None))["roofline"]
    assert no_err["wall_N"] is None and any("error" in c for c in no_err["caveats"])
    one_q = QuantumCircuit(1)
    one_q.x(0)
    assert profiling.analyse(one_q, qtd())["roofline"]["reason"] == "no two-qubit gates in the compiled circuit"
    assert "not available" in profiling.roofline_svg([profiling.analyse(one_q, qtd())["roofline"]])


def test_bottleneck_rules_carry_value_threshold_and_evidence() -> None:
    serial = QuantumCircuit(2)
    for _ in range(6):
        serial.cx(0, 1)
    a = profiling.analyse(serial, qtd(), source=serial)
    rules = {r["id"]: r for r in a["bottlenecks"]}
    lp = rules["limited-parallelism"]
    assert lp["status"] == "triggered" and lp["threshold"] == profiling.THRESHOLDS["low_parallelism"] and lp["value"] == pytest.approx(1.0) and "in flight" in lp["evidence"]
    assert rules["two-qubit-bottleneck"]["status"] == "triggered" and "two-qubit gates" in rules["two-qubit-bottleneck"]["evidence"]
    assert rules["stale-calibration"]["status"] == "not available" and "calibration date" in rules["stale-calibration"]["evidence"]
    assert {r["rule"] for r in a["opportunities"]} <= {r["id"] for r in a["bottlenecks"] if r["status"] == "triggered"}
    no_src = {r["id"]: r for r in profiling.analyse(serial, qtd())["bottlenecks"]}
    assert no_src["excess-depth"]["status"] == "not available" and no_src["expensive-decomposition"]["status"] == "not available"


def test_connectivity_counts_pairs_and_reports_couplings_the_device_lacks() -> None:
    qc = QuantumCircuit(3)
    qc.cx(0, 2)  # not an edge of the line 0-1-2
    qc.cx(0, 1)
    hw = profiling.analyse(qc, qtd())["hardware"]
    assert hw["connectivity"]["pairs_not_on_device_edges"] == ["0-2"] and hw["connectivity"]["pair_counts"] == {"0-2": 1, "0-1": 1}
    assert hw["parallel_capacity"]["max_simultaneous_2q"] == 1 and hw["qubits_used"] == 3 and hw["qubit_utilisation"] == 1.0
    assert hw["contention"]["observable"] is False and "not available" in hw["contention"]["note"]


# -- compare, reproducibility, reports --------------------------------------------------------------------------------


def test_compare_marks_the_better_side_and_computes_differences() -> None:
    qc = sample()
    a = profiling.analyse(qc, qtd(), label="A")
    longer = QuantumCircuit(3, 3)
    longer.compose(qc, inplace=True)
    longer.x(0)
    longer.x(0)
    longer.measure(0, 0)
    b = profiling.analyse(longer, qtd(), label="B")
    c = profiling.compare([("A", a), ("B", b)])
    row = next(r for r in c["rows"] if r["key"] == "gates")
    assert row["values"] == [a["metrics"]["gates"], b["metrics"]["gates"]] and row["delta"] == [0, b["metrics"]["gates"] - a["metrics"]["gates"]] and row["best"] == 0
    assert next(r for r in c["rows"] if r["key"] == "native_ratio")["direction"] == "higher"
    assert [r["label"] for r in c["roofline"]] == ["A", "B"]


def test_reproducibility_hashes_follow_the_circuit_and_the_target() -> None:
    t = qtd()
    r1 = profiling.analyse(sample(), t)["repro"]
    r2 = profiling.analyse(sample(), qtd())["repro"]
    assert r1["hashes"] == r2["hashes"] and r1["hashes"]["compiled_circuit"].startswith("sha256:") and r1["hashes"]["source_circuit"] is None
    other = QuantumCircuit(3, 3)
    other.x(0)
    assert profiling.analyse(other, t)["repro"]["hashes"]["compiled_circuit"] != r1["hashes"]["compiled_circuit"]
    assert profiling.analyse(sample(), qtd(e2=0.5))["repro"]["hashes"]["target"] != r1["hashes"]["target"]
    assert {"python", "qiskit", "numpy", "qaulium-sdk"} <= set(r1["versions"]) and r1["generated_at"].endswith("Z") and r1["thresholds"] == profiling.THRESHOLDS


def test_saved_report_is_html_with_inline_svg_and_json(tmp_path: Path) -> None:
    a = profiling.analyse(sample(), qtd())
    rep = report.report("t", profiling.stage_sections(report, "s0", a), data={"k": 1})
    rep["figures"] = [{"title": "roofline", "svg": profiling.roofline_svg([a["roofline"]]), "caption": "c"}, {"title": "timeline", "svg": profiling.timeline_svg(a)}]
    paths = profiling.save_report(rep, tmp_path, "p")
    page = Path(paths["html"]).read_text(encoding="utf-8")
    assert page.count("<svg") == 2 and "<script" not in page and "estimate" in page
    assert json.loads(Path(paths["json"]).read_text(encoding="utf-8"))["figures"][0]["title"] == "roofline"


def test_estimates_are_marked_and_exact_counts_are_not() -> None:
    secs = {s["title"]: s for s in profiling.stage_sections(report, "s0", profiling.analyse(sample(), qtd(), source=sample()))}
    for t in ("hardware-aware figures", "resource-efficiency view", "quantum roofline"):
        assert secs[f"Stage s0: {t}"].get("estimate") is True
    assert not secs["Stage s0: circuit metrics (compiled)"].get("estimate")


# -- the extension's commands, on the GHZ workflow ---------------------------------------------------------------------


def test_profile_keeps_the_known_sections_and_returns_view_data(ctx: Any, main_mod: Any) -> None:
    rep = main_mod.profile(ctx, {**WF, "target": "sdk:fake_manila", "level": "1"})
    st = workload.stages(WF, "sdk:fake_manila", optimization_level=1)["stages"][0]
    m = kv(rep, "Stage s0: circuit metrics")
    comp = st["compiled"]
    assert m["depth"] == comp.depth() and m["two-qubit"] == sum(1 for i in comp.data if len(i.qubits) == 2) and m["measurements"] == comp.count_ops().get("measure", 0)
    assert kv(rep, "Stage s0: hardware-aware figures")["target"] == "sdk:fake_manila"
    a = rep["data"]["stages"][0]["analysis"]
    assert a["timeline"]["unit"] == "seconds" and a["timeline"]["total"] > 0 and a["roofline"]["available"]
    assert a["timeline"]["critical_path"] and all(i["id"] in {x["id"] for x in a["timeline"]["items"]} for i in a["timeline"]["items"] if i["critical"])
    assert a["correlation"]["compile_ms"] is not None and a["bottlenecks"] and rep["data"]["stages"][0]["roofline_svg"].startswith("<svg")
    saved = rep["data"]["saved"]
    assert Path(saved["html"]).is_file() and Path(saved["json"]).is_file() and "<svg" in Path(saved["html"]).read_text(encoding="utf-8")
    json.dumps(rep)  # everything the view receives is plain JSON


def test_profile_on_menos_is_in_layers_with_no_roofline(ctx: Any, main_mod: Any) -> None:
    rep = main_mod.profile(ctx, {**WF, "target": "backend:menos", "level": "0"})
    a = rep["data"]["stages"][0]["analysis"]
    assert a["timeline"]["unit"] == "layers" and a["roofline"]["available"] is False and a["errors"]["sum"] is None


def test_compare_levels_source_and_routing_strategies(ctx: Any, main_mod: Any) -> None:
    sides = [{"target": "sdk:fake_manila", "level": "source"}, {"target": "sdk:fake_manila", "level": 0}, {"target": "sdk:fake_manila", "level": 3}, {"target": "sdk:fake_manila", "level": 1, "routing_method": "basic", "layout_method": "trivial"}]
    rep = main_mod.compare(ctx, {**WF, "sides": sides})
    c = rep["data"]["comparison"]
    assert len(c["labels"]) == 4 and c["labels"][0].startswith("A:") and c["rows"] and rep["data"]["roofline_svg"].startswith("<svg")
    gates = next(r for r in c["rows"] if r["key"] == "gates")
    st = workload.stages(WF, "sdk:fake_manila", optimization_level=0)["stages"][0]
    assert gates["values"][0] == sum(1 for i in st["source"].data if i.operation.name not in ("measure", "barrier", "reset", "delay"))  # as authored
    legacy = main_mod.compare(ctx, {**WF, "target_a": "sdk:fake_manila", "level_a": 1, "target_b": "sdk:fake_manila", "level_b": 3})
    assert len(legacy["data"]["comparison"]["labels"]) == 2
    with pytest.raises(ValueError, match="two to six"):
        main_mod.compare(ctx, {**WF, "sides": sides[:1]})


def test_compare_reports_a_side_that_cannot_compile_and_still_compares_the_rest(ctx: Any, main_mod: Any) -> None:
    sides = [{"target": "sdk:fake_manila", "level": 1}, {"target": "sdk:fake_manila", "level": 1, "routing_method": "no-such-method"}, {"target": "sdk:fake_manila", "level": 3}]
    rep = main_mod.compare(ctx, {**WF, "sides": sides})
    assert any("could not be profiled" in n for n in rep["notes"]) and len(rep["data"]["comparison"]["labels"]) == 2


def test_runtime_profiles_a_stored_program_without_rerunning(ctx: Any, main_mod: Any) -> None:
    doc = workload.stages(WF, "sdk:fake_manila", optimization_level=1)["qeg"]
    rep = main_mod.runtime(ctx, {"qeg": doc})
    assert rep["data"]["kind"] == "runtime" and rep["data"]["runs"][0]["stages"][0]["analysis"]["metrics"]["two_qubit"] == 3
    two = main_mod.runtime(ctx, {"qeg": doc, "qeg_b": doc})
    assert any(s["title"] == "Run B against run A" for s in two["sections"])
    for bad in (None, {}, {"qeg": "nope"}):
        with pytest.raises(ValueError, match="choose a run first"):
            main_mod.runtime(ctx, bad)


def test_measure_answers_with_menos_numbers_or_menos_own_failure(ctx: Any, main_mod: Any) -> None:
    rep = main_mod.measure(ctx, {**WF, "shots": 500, "seed": 3})
    stage = rep["data"]["stages"][0]
    if "error" in stage:  # MENOS declined or failed on this machine: its message is the answer, nothing is substituted
        assert "MENOS could not run" in section(rep, "Stage s0: MENOS")["text"]
    else:
        assert stage["execute_seconds"] >= 0 and stage["process"]["wall_s"] > 0 and kv(rep, "Stage s0: MENOS")["engine"]
        assert kv(rep, "Stage s0: the circuit MENOS ran")["qubits in use"] == 4


# -- the package ----------------------------------------------------------------------------------------------------


def test_manifest_category_ui_sync_and_catalog() -> None:
    from qstudio_ext.manifest import parse

    manifest = json.loads((EXT / "extension.json").read_text())
    files = {p.relative_to(EXT).as_posix() for p in EXT.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    m = parse(manifest, files=files)
    assert m.rejected == [] and m.warnings == []
    assert manifest["id"] == "qaulium.profiler" and manifest["version"] == "2.0.0" and manifest["categories"] == ["Performance Engineering"]
    for f in ("client.js", "kit.js", "style.css"):
        assert (EXT / "ui" / f).read_bytes() == (ROOT / "extensions" / "_shared" / "ui" / f).read_bytes(), f"profiler/ui/{f}: run scripts/sync_extension_ui.py"
    index = (EXT / "ui" / "index.html").read_text()
    assert all(f in index and (EXT / "ui" / f).is_file() for f in ("views.js", "app.js", "profiler.css"))
    assert "2.0.0" in (EXT / "CHANGELOG.md").read_text() and (EXT / "README.md").is_file()
    cat = json.loads((EXT / "catalog.json").read_text())
    assert {"keywords", "languages", "functionality", "features", "specs", "previews", "interop", "limitations"} <= set(cat)
    assert all({"title", "body"} <= set(f) for f in cat["features"]) and all(len(s) == 2 for s in cat["specs"]) and all({"title", "description"} <= set(p) for p in cat["previews"])


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("fp")
    mp = pytest.MonkeyPatch()
    mp.setenv("HOME", str(tmp / "home"))
    mp.setenv("USERPROFILE", str(tmp / "home"))
    pem, key = make_key(tmp)
    trust.use_keys([key])
    store = Store(tmp / "exts")
    sup = Supervisor(store)
    pkg = package.read(package.build(EXT, private_key_pem=pem))
    store.install(pkg, granted=pkg.manifest.permissions, activation=Activation(check=lambda i, f, m: sup.activate_check(i, f, m)))
    yield sup
    sup.stop_all()
    trust.use_keys(None)
    mp.undo()


def test_every_service_command_answers_through_the_extension_host(installed: Supervisor) -> None:
    manifest = json.loads((EXT / "extension.json").read_text())
    qeg = workload.stages(WF, "sdk:fake_manila", optimization_level=1)["qeg"]
    payloads = {"qaulium.profiler.runtime": {"qeg": qeg}, "qaulium.profiler.compare": {**WF, "sides": [{"target": "sdk:fake_manila", "level": 0}, {"target": "sdk:fake_manila", "level": 3}]}}
    for c in manifest["contributes"]["commands"]:
        if c["run"]["kind"] != "service":
            continue
        if c["id"] == "qaulium.profiler.measure":
            continue  # runs MENOS in the service process; covered in-process above
        rep = installed.call("qaulium.profiler", c["run"]["function"], payloads.get(c["id"], {**WF, "target": "sdk:fake_manila", "shots": 200}))["value"]
        assert rep.get("title") and rep["sections"] and rep["data"]["kind"] in ("profile", "compare", "runtime", "measure"), c["id"]
