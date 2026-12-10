"""The Reliability Analyzer (extensions/reliability, id qaulium.reliability): the SDK core (qaulium_sdk.reliability) on circuits
whose answers are known exactly, and every command through a signed install, on the GHZ workflow."""

from __future__ import annotations

import ast
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from extkit import make_key
from qiskit import QuantumCircuit

from qaulium_sdk import noise
from qaulium_sdk import reliability as rel
from qstudio_ext import package, trust
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions" / "reliability"
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}}
P = {**WF, "target": "sdk:fake_manila"}


def test_manifest_is_clean_ui_is_in_sync_and_files_exist() -> None:
    from qstudio_ext.manifest import parse

    m = json.loads((EXT / "extension.json").read_text())
    files = {p.relative_to(EXT).as_posix() for p in EXT.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    parsed = parse(m, files=files)
    assert parsed.rejected == [] and parsed.warnings == []
    assert m["id"] == "qaulium.reliability" and m["version"] == "2.0.0" and m["categories"] == ["Testing Tools", "Quantum Computing"]
    shared = ROOT / "extensions" / "_shared" / "ui"
    for f in ("client.js", "kit.js", "style.css"):
        assert (EXT / "ui" / f).read_bytes() == (shared / f).read_bytes(), "run scripts/sync_extension_ui.py"
    cat = json.loads((EXT / "catalog.json").read_text())
    assert {"keywords", "languages", "functionality", "features", "specs", "previews", "interop", "limitations"} <= set(cat)
    assert all(set(x) == {"title", "body"} for x in cat["features"]) and all(set(x) == {"title", "description"} for x in cat["previews"])


# -- the core on known answers -------------------------------------------------------------------------------

ALL_PARAMS = {
    "depolarizing": {"p": 0.1}, "depolarizing2": {"p": 0.1}, "bit_flip": {"p": 0.2}, "phase_flip": {"p": 0.2}, "amplitude_damping": {"gamma": 0.3}, "phase_damping": {"lambda": 0.3},
    "thermal_relaxation": {"t1": 1e-4, "t2": 1.5e-4, "time": 1e-6}, "generalized_amplitude_damping": {"gamma": 0.3, "p_excited": 0.2}, "pauli": {"px": 0.1, "py": 0.05, "pz": 0.2},
    "coherent_rotation": {"angle": 0.1, "axis": "X"}, "correlated_pauli2": {"p": 0.1, "pauli": "X"}, "crosstalk": {"p": 0.1, "coupling": [[0, 1]]}, "leakage_proxy": {"p": 0.1},
}


@pytest.mark.parametrize("channel", list(ALL_PARAMS))
def test_every_channel_is_trace_preserving(channel: str) -> None:
    assert noise.check_kraus(rel.kraus(channel, ALL_PARAMS[channel])) < 1e-12
    assert rel.validate_model([{"channel": channel, "params": ALL_PARAMS[channel]}])["ok"]


def test_generalised_amplitude_damping_reaches_the_thermal_state() -> None:
    ops = rel.kraus("generalized_amplitude_damping", {"gamma": 1.0, "p_excited": 0.25})
    rho = np.diag([1.0, 0.0]).astype(complex)
    out = sum(k @ rho @ k.conj().T for k in ops)
    assert out[1, 1].real == pytest.approx(0.25)


def test_validation_names_each_problem() -> None:
    v = rel.validate_model([{"channel": "bit_flip", "params": {"p": 1.5}}, {"channel": "nope"}, {"channel": "thermal_relaxation", "params": {"t1": 1, "t2": 3, "time": 0.1}},
                            {"channel": "depolarizing"}, {"channel": "leakage_proxy", "params": {"p": 0.1}, "qubits": [9]}], num_qubits=2)
    msgs = " | ".join(i["message"] for i in v["issues"])
    assert not v["ok"] and "not a probability" in msgs and "unknown channel" in msgs and "T2 must not exceed" in msgs and "missing parameter" in msgs
    assert [r["channel"] for r in v["rules"]] == ["leakage_proxy"]  # only the usable one stays, with its warnings
    assert any(i["level"] == "warning" and "stand-in" in i["message"] for i in v["issues"])
    assert not rel.validate_model([{"channel": "custom_kraus", "params": {"kraus": [[[[2, 0], [0, 0]], [[0, 0], [1, 0]]]]}}])["ok"]  # not trace preserving


def test_model_document_round_trips_and_refuses_bad_input() -> None:
    rules = [{"channel": "depolarizing", "params": {"p": 0.01}, "gates": ["sx"], "qubits": [0]}, {"channel": "readout", "p01": 0.02, "p10": 0.03, "qubits": [1]}]
    doc = rel.export_model(rules, name="t", assumptions=["a"])
    assert doc["schema"] == rel.MODEL_SCHEMA
    back = rel.import_model(json.dumps(doc))
    assert back["rules"] == doc["rules"] and back["name"] == "t" and rel.import_model(doc["rules"])["rules"] == doc["rules"]
    for bad in ("{not json", {"schema": "other/v9", "rules": []}, {"rules": [{"channel": "bit_flip", "params": {"p": 3}}]}, 5):
        with pytest.raises(rel.ReliabilityError):
            rel.import_model(bad)


def test_qiskit_code_is_valid_python_and_reports_what_it_cannot_export() -> None:
    rules = [{"channel": "depolarizing", "params": {"p": 0.01}, "gates": ["sx", "x"], "qubits": [0]}, {"channel": "depolarizing2", "params": {"p": 0.02}, "gates": ["cx"], "qubits": [0, 1]},
             {"channel": "readout", "p01": 0.02, "p10": 0.03}, {"channel": "crosstalk", "params": {"p": 0.1, "coupling": [[0, 1]]}}]
    code, skipped = rel.qiskit_code(rules)
    ast.parse(code)
    assert "add_quantum_error" in code and "add_all_qubit_readout_error" in code and len(skipped) == 1 and "crosstalk" in skipped[0]
    out = rel.qiskit_noise_model(rules)
    import importlib.util

    if importlib.util.find_spec("qiskit_aer") is None:  # never import Aer into this process: it breaks MENOS's LAPACK
        assert out["available"] is False and "qiskit-aer" in out["reason"]
    else:
        assert out["available"] is True and out["model"]["errors"]


def run(qc: QuantumCircuit, model: list[dict[str, Any]], shots: int = 400) -> dict[str, int]:
    return rel.run_model(qc, rel.validate_model(model)["rules"], shots=shots, seed=1)["counts"]


def test_extended_channels_on_deterministic_circuits() -> None:
    x = QuantumCircuit(1, 1)
    x.x(0)
    x.measure(0, 0)
    assert run(x, [{"channel": "bit_flip", "params": {"p": 1}}]) == {"0": 400}
    assert run(x, [{"channel": "coherent_rotation", "params": {"angle": math.pi, "axis": "X"}}]) == {"0": 400}  # an over-rotation by pi undoes the X
    z = QuantumCircuit(1, 1)
    z.id(0)
    z.measure(0, 0)
    assert run(z, [{"channel": "leakage_proxy", "params": {"p": 1}}]) == {"1": 400}
    assert run(z, [{"channel": "readout", "p01": 1.0, "p10": 0.0}]) == {"1": 400}
    cx = QuantumCircuit(3, 3)  # qubit 2 is a spectator of the cx on 0, 1
    cx.cx(0, 1)
    cx.measure([0, 1, 2], [0, 1, 2])
    assert run(cx, [{"channel": "crosstalk", "params": {"p": 1, "pauli": "X", "coupling": [[1, 2]]}}]) == {"100": 400}
    assert run(cx, [{"channel": "correlated_pauli2", "params": {"p": 1, "pauli": "X"}}]) == {"011": 400}
    ident = [[[1, 0], [0, 0]], [[0, 0], [1, 0]]]
    assert run(x, [{"channel": "custom_kraus", "params": {"kraus": [ident]}}]) == {"1": 400}


def test_a_rule_restricted_to_qubits_and_gates_applies_only_there() -> None:
    qc = QuantumCircuit(2, 2)
    qc.x(0)
    qc.x(1)
    qc.measure([0, 1], [0, 1])
    got = run(qc, [{"channel": "bit_flip", "params": {"p": 1}, "gates": ["x"], "qubits": [1]}])
    assert got == {"01": 400}  # only qubit 1 flipped back to 0 (rightmost character = qubit 0)


def test_compaction_lets_a_wide_device_circuit_run() -> None:
    qc = QuantumCircuit(40, 1)  # far too wide for a density matrix unless only the qubits in use are kept
    qc.x(37)
    qc.measure(37, 0)
    out = rel.run_model(qc, [{"channel": "bit_flip", "params": {"p": 1}, "qubits": [37]}], shots=100, seed=2)
    assert out["counts"] == {"0": 100} and out["active_qubits"] == 1


def test_depolarizing_matches_the_exact_formula() -> None:
    qc = QuantumCircuit(1, 1)
    qc.x(0)
    qc.measure(0, 0)
    p = 0.3  # after X: P(read 0) = p/2
    out = rel.run_model(qc, [{"channel": "depolarizing", "params": {"p": p}}], shots=20000, seed=5)["counts"]
    assert out.get("0", 0) / 20000 == pytest.approx(p / 2, abs=0.012)


def test_compare_models_orders_configurations_by_their_noise() -> None:
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.cx(0, 1)
    qc.measure([0, 1], [0, 1])
    cmp = rel.compare_models(qc, {"weak": [{"channel": "depolarizing", "params": {"p": 0.02}}], "strong": [{"channel": "depolarizing", "params": {"p": 0.3}}]}, shots=6000)
    assert cmp["to_ideal"]["strong"]["tvd"] > cmp["to_ideal"]["weak"]["tvd"] and cmp["pairwise"][0]["tvd"] > 0.05
    iv = cmp["to_ideal"]["strong"]["tvd_interval"]
    assert iv["low"] <= cmp["to_ideal"]["strong"]["tvd"] <= iv["high"]


def test_budget_terms_on_a_known_target_and_circuit() -> None:
    from qaulium_sdk import qtd, workload

    st = workload.stages(P, "sdk:fake_manila", optimization_level=1)["stages"][0]
    t = qtd.get("sdk:fake_manila")
    b = rel.error_budget(st["source"], st["compiled"], t, crosstalk_error=0.001)
    errs = {(i["name"], tuple(pq["qubits"])): pq["error"] for i in t["instructions"] for pq in i.get("per_qubits") or [] if pq.get("error") is not None}
    comp = st["compiled"]
    two = sum(errs[(i.operation.name, tuple(comp.find_bit(q).index for q in i.qubits))] for i in comp.data if len(i.qubits) == 2)
    assert b["two_qubit"] == pytest.approx(two, rel=1e-12)
    assert 0 < b["estimated_fidelity"] <= b["operation_success_product"] <= 1
    assert b["crosstalk"]["available"] and b["crosstalk"]["estimate"] == pytest.approx(b["crosstalk"]["simultaneous_adjacent_two_qubit_pairs"] * 0.001)
    assert b["regions"] and sum(r["error_sum"] for r in b["regions"]) <= b["one_qubit"] + b["two_qubit"] + b["readout"] + 1e-12
    mds = rel.error_budget(st["source"], st["compiled"], qtd.get("backend:menos"))
    assert mds["estimated_fidelity"] is None or mds["rated_operations"] == 0  # no data: nothing is invented
    assert mds["crosstalk"]["available"] is False


def test_surface_code_distance_and_distillation_follow_the_published_formulas() -> None:
    assert rel.min_distance(1e-3, 1e-2, 0.1, 1e-9) == 15
    assert rel.surface_code_logical_error(15, 1e-3, 1e-2, 0.1) == pytest.approx(1e-9)
    d = rel.distillation_levels(1e-3, 1e-9)
    assert d["levels"] == 2 and d["errors"][1] == pytest.approx(35e-9) and d["reached"]
    assert rel.distillation_levels(0.2, 1e-9)["reached"] is False  # above break-even: no improvement
    e = rel.ft_estimate(p=1e-3, p_th=1e-2, a=0.1, eps_l=1e-9, cycle_s=1e-6, logical_qubits=10, logical_ops=1000, t_count=100, rotations=4, synth_eps=1e-6)
    assert e["distance"] == 15 and e["data_and_measurement_qubits"] == 10 * 449
    assert e["t_count_total"] == 100 + math.ceil(4 * 4 * math.log2(1e6)) and e["factory"]["raw_states_per_output"] == 225
    assert e["runtime_s"] == pytest.approx(1000 * 15 * 1e-6)
    assert rel.ft_estimate(p=2e-2, p_th=1e-2, a=0.1, eps_l=1e-9, cycle_s=1e-6, logical_qubits=1, logical_ops=1)["ok"] is False
    assert rel.ft_estimate(p=1e-3, p_th=1e-2, a=0.1, eps_l=1e-9, cycle_s=1e-6, logical_qubits=1, logical_ops=1, distance=5)["distance"] == 5


def test_t_counts_are_exact_or_absent() -> None:
    qc = QuantumCircuit(2)
    qc.h(0)
    qc.t(0)
    qc.cx(0, 1)
    qc.tdg(1)
    qc.t(1)
    got = rel.t_counts(qc)
    assert got["t_count"] == 3 and got["t_depth"] == 3  # t(0), then tdg(1), t(1) after the cx and got["rotations"] == 0
    rot = QuantumCircuit(1)
    rot.rz(0.3, 0)
    r = rel.t_counts(rot)
    assert r["t_count"] is None and r["rotations"] == 1 and "no exact Clifford+T form" in r["why"]


def test_verification_helpers() -> None:
    a = QuantumCircuit(2)
    a.h(0)
    a.cx(0, 1)
    c = QuantumCircuit(2)
    c.h(0)
    c.cx(0, 1)
    c.z(1)
    assert rel.unitary_comparison(a, a.copy())["equivalent"] and rel.unitary_comparison(a, a)["process_fidelity"] == pytest.approx(1)
    assert rel.state_equivalence(a, a)["equivalent"] and not rel.state_equivalence(a, c)["equivalent"]
    assert rel.randomised_equivalence(a, a.copy())["equivalent"]
    diff = rel.randomised_equivalence(a, c)
    assert diff["equivalent"] is False and diff["worst_fidelity"] < 0.9
    assert rel.pauli_comparison(a, c)["max_difference"] > 0.9  # <XX> is +1 for the Bell state, -1 once Z is applied
    mid = QuantumCircuit(1, 1)
    mid.h(0)
    mid.measure(0, 0)
    mid.h(0)
    with pytest.raises(rel.ReliabilityError, match="not a unitary"):
        rel.unitary_comparison(mid, a)


def test_distribution_comparison_separates_shot_noise_from_a_real_difference() -> None:
    rng = np.random.default_rng(0)
    same_a = dict(zip(("00", "11"), rng.multinomial(4000, [0.5, 0.5]).tolist(), strict=True))
    same_b = dict(zip(("00", "11"), rng.multinomial(4000, [0.5, 0.5]).tolist(), strict=True))
    other = {"00": 2600, "11": 1400}
    assert rel.distribution_comparison(same_a, same_b)["same_distribution_at_1pct"] is True
    d = rel.distribution_comparison(same_a, other)
    assert d["same_distribution_at_1pct"] is False and d["low"] > d["null_tvd_95"]


def test_regression_baseline_detects_what_changed() -> None:
    a = QuantumCircuit(2, 2)
    a.h(0)
    a.cx(0, 1)
    a.measure([0, 1], [0, 1])
    rec = rel.baseline_record(a, name="bell")
    assert rec["probabilities"] == {"00": pytest.approx(0.5), "11": pytest.approx(0.5)}
    assert rel.baseline_compare(rec, a.copy())["verdict"] == "unchanged"
    same_behaviour = QuantumCircuit(2, 2)
    same_behaviour.h(0)
    same_behaviour.id(0)
    same_behaviour.cx(0, 1)
    same_behaviour.measure([0, 1], [0, 1])
    c1 = rel.baseline_compare(rec, same_behaviour)
    assert c1["verdict"] == "text changed, behaviour the same" and c1["metric_changes"]["gates"] == [2, 3]
    changed = QuantumCircuit(2, 2)
    changed.h(0)
    changed.measure([0, 1], [0, 1])
    c2 = rel.baseline_compare(rec, changed)
    assert c2["verdict"] == "behaviour changed" and c2["probability_tvd"] == pytest.approx(0.5)


def counts(rng: np.random.Generator, p: float, shots: int = 2000) -> dict[str, int]:
    k = int(rng.binomial(shots, p))
    return {"00": k, "11": shots - k}


def test_experiment_statistics_on_stable_and_drifting_runs() -> None:
    rng = np.random.default_rng(7)
    stable = [{"id": f"r{i}", "created": i, "counts": counts(rng, 0.5)} for i in range(8)]
    e = rel.experiment_stats(stable)
    assert e["homogeneity"]["consistent_at_1pct"] and e["assessment"]["verdict"] == "reproducible" and e["drift"]["drift_detected_at_1pct"] is False
    assert all(p["top_low"] <= p["top_frequency"] <= p["top_high"] for p in e["per_run"])
    drifting = [{"id": f"r{i}", "created": i, "counts": counts(rng, 0.40 + 0.03 * i)} for i in range(8)]
    d = rel.experiment_stats(drifting)
    assert d["drift"]["drift_detected_at_1pct"] and d["dispersion"]["ratio"] > 2
    few = rel.experiment_stats(stable[:3])
    assert few["drift"] is None and few["dispersion"] is not None  # drift needs 5 runs, dispersion 3
    with pytest.raises(rel.ReliabilityError):
        rel.experiment_stats(stable[:1])


def test_calibration_aware_comparison_groups_runs_by_recorded_calibration() -> None:
    rng = np.random.default_rng(3)
    runs = [{"id": f"a{i}", "created": i, "counts": counts(rng, 0.5), "calibration": {"ref": "cal-A", "date": "d1"}} for i in range(3)]
    runs += [{"id": f"b{i}", "created": 10 + i, "counts": counts(rng, 0.7), "calibration": {"ref": "cal-B", "date": "d2"}} for i in range(3)]
    cal = rel.experiment_stats(runs)["calibration"]
    assert set(cal["groups"]) == {"cal-A", "cal-B"} and cal["p_value"] < 1e-6 and cal["tvd_between_groups"][0]["tvd"] == pytest.approx(0.2, abs=0.05)
    assert "no calibration identifier" in rel.experiment_stats([{k: v for k, v in r.items() if k != "calibration"} for r in runs])["calibration"]["reason"]
    assert rel.find_calibration({"stages": [{"x": {"calibration_ref": "abc"}}]}) == {"ref": "abc", "date": None}


# -- the commands, through a signed install ------------------------------------------------------------------


@pytest.fixture(scope="module")
def sup(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("rel")
    mp = pytest.MonkeyPatch()
    mp.setenv("HOME", str(tmp / "home"))
    mp.setenv("USERPROFILE", str(tmp / "home"))
    pem, key = make_key(tmp)
    trust.use_keys([key])
    store = Store(tmp / "exts")
    s = Supervisor(store)
    pkg = package.read(package.build(EXT, private_key_pem=pem))
    store.install(pkg, granted=pkg.manifest.permissions, activation=Activation(check=lambda i, f, m: s.activate_check(i, f, m)))
    yield s
    s.stop_all()
    trust.use_keys(None)
    mp.undo()


def call(s: Supervisor, fn: str, payload: dict[str, Any]) -> Any:
    return s.call("qaulium.reliability", f"reliability.main:{fn}", payload)["value"]


def section(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return next(x for x in rep["sections"] if x.get("title", "").startswith(start))


def kv(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return dict(section(rep, start)["items"])


COMMANDS = ["noise", "designer", "budget", "resources", "verify", "regression", "recommend", "report"]


@pytest.mark.parametrize("fn", COMMANDS)
def test_every_command_answers_on_the_ghz_workflow(sup: Supervisor, fn: str) -> None:
    extra = {"action": "list"} if fn in ("designer", "regression") else {}
    rep = call(sup, fn, {**P, **extra})
    assert rep["title"] and isinstance(rep["sections"], list) and rep["sections"]


def test_every_estimate_section_is_marked_and_every_simulation_says_so(sup: Supervisor) -> None:
    b = call(sup, "budget", P)
    assert all(x.get("estimate") is True for x in b["sections"])
    titles = [x["title"] for x in b["sections"]]
    assert any(t.startswith("Crosstalk analysis") for t in titles) and any(t.startswith("Error-sensitive regions") for t in titles)
    contrib = {i["label"]: i["value"] for i in section(b, "Contributions")["items"]}
    assert contrib["crosstalk"] is None and contrib["control"] is None
    assert kv(b, "Totals")["estimated fidelity under the assumptions below (gates × readout × idle dephasing)"] is not None
    n = call(sup, "noise", {**P, "model": "depolarizing", "p": 0.05, "shots": 4000})
    assert any("Simulated" in x for x in n["notes"])
    assert "simulated" in section(n, "Distributions")["title"] and "(simulated)" in section(n, "Effect")["title"]
    assert kv(n, "Effect")["Hellinger fidelity of the distributions"] < 1


def test_noise_with_new_channels_and_an_imported_document(sup: Supervisor) -> None:
    rep = call(sup, "noise", {**P, "model": "calibration"})
    assert section(rep, "Model")["items"][0][1] == "the target's calibration"
    doc = json.loads(section(rep, "Model (")["text"])
    assert doc["schema"] == rel.MODEL_SCHEMA and doc["source"]["target"] == "sdk:fake_manila"
    again = call(sup, "noise", {**P, "model_json": json.dumps(doc)})
    assert kv(again, "Model")["rules"] == kv(rep, "Model")["rules"]
    pauli = call(sup, "noise", {**P, "model": "pauli", "px": 0.05, "py": 0.0, "pz": 0.05, "shots": 2000})
    assert kv(pauli, "Effect")["total variation distance"] > 0.02
    with pytest.raises(Exception, match="not a probability"):
        call(sup, "noise", {**P, "model": "bit_flip", "p": 2})


def test_designer_calibration_preview_compare_export_and_saved_models(sup: Supervisor) -> None:
    cal = call(sup, "designer", {**P, "action": "calibration"})
    model = cal["data"]["model"]
    assert any(r["channel"] == "readout" for r in model) and cal["data"]["source"]["calibration_ref"]
    with pytest.raises(Exception, match="no calibration"):
        call(sup, "designer", {**WF, "target": "backend:menos", "action": "calibration"})
    one = [{"channel": "depolarizing", "params": {"p": 0.05}, "gates": ["cx"]}, {"channel": "readout", "p01": 0.03, "p10": 0.05, "qubits": [0]}]
    prev = call(sup, "designer", {**P, "action": "preview", "model": one, "shots": 4000})
    assert prev["data"]["hellinger_fidelity"] < 1 and prev["data"]["tvd"] > 0.01
    cmp = call(sup, "designer", {**P, "action": "compare", "shots": 4000, "models": [{"name": "calibration", "model": model}, {"name": "mine", "model": one}]})
    assert len(section(cmp, "Each configuration")["rows"]) == 2 and section(cmp, "Configurations against each other")["rows"]
    bad = call(sup, "designer", {"action": "validate", "model": [{"channel": "bit_flip", "params": {"p": 5}}]})
    assert bad["data"]["ok"] is False and bad["data"]["issues"][0]["level"] == "error"
    exp = call(sup, "designer", {**P, "action": "export", "model": one, "name": "my model", "save": True})
    ast.parse(exp["data"]["qiskit_code"])
    assert exp["data"]["document"]["schema"] == rel.MODEL_SCHEMA and exp["data"]["saved"].endswith("my_model.json")
    assert call(sup, "designer", {"action": "list"})["data"]["names"] == ["my_model"]
    loaded = call(sup, "designer", {"action": "load", "name": "my model"})
    assert loaded["data"]["model"] == exp["data"]["document"]["rules"]
    imported = call(sup, "designer", {"action": "import", "text": exp["data"]["json"]})
    assert imported["data"]["model"] == loaded["data"]["model"]
    with pytest.raises(Exception, match="name"):
        call(sup, "designer", {"action": "load", "name": "../"})


def test_resources_estimates_are_models_with_cited_formulas(sup: Supervisor) -> None:
    consts = {"p": 1e-3, "p_th": 1e-2, "A": 0.1, "eps_L": 1e-9, "cycle_s": 1e-6}
    rep = call(sup, "resources", {**P, **consts})
    ft = kv(rep, "Fault-tolerant estimate")
    assert ft["code distance d"] == 15 and ft["physical qubits (data + measurement)"] == 4 * 449
    assert section(rep, "Fault-tolerant estimate")["estimate"] is True and not section(rep, "Near-term").get("estimate")
    assert any("Fowler" in n for n in section(rep, "Fault-tolerant estimate")["notes"])
    assert kv(rep, "T gates")["T-count"] == 0
    assert "needs" in kv(call(sup, "resources", P), "Fault-tolerant estimate")  # nothing assumed without constants or a preset
    pre = call(sup, "resources", {**P, "preset": "fowler2012", "p": 1e-3, "eps_L": 1e-9, "cycle_s": 1e-6, "t_count": 50})
    assert kv(pre, "Fault-tolerant estimate")["code distance d"] == 15
    fac = kv(pre, "Magic-state factory")
    assert fac["T states needed"] == 50 and fac["15-to-1 distillation levels needed"] == 2 and any("assumed equal to p" in k for k in fac)
    assert section(pre, "Magic-state factory")["estimate"] is True
    sized = kv(call(sup, "resources", {**P, **consts, "t_count": 50, "factory_tiles": 11, "factory_cycles": 5, "n_factories": 2}), "Magic-state factory")
    assert sized["factory physical qubits"] == 22 * 449 and sized["T-state production time (s), all factories"] == pytest.approx(50 * 2 * 5 * 1e-6 / 2)
    with pytest.raises(Exception, match="unknown preset"):
        call(sup, "resources", {**P, "preset": "x"})


def test_verify_runs_every_check(sup: Supervisor) -> None:
    a = 'OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; h q[0]; cx q[0], q[1];'
    b = 'OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; h q[0]; h q[1]; cz q[0], q[1]; h q[1];'
    rep = call(sup, "verify", {**P, "all_levels": "1", "qasm_a": a, "qasm_b": b, "counts_a": '{"00": 500, "11": 500}', "counts_b": '{"00": 505, "11": 495}'})
    assert [r[1] for r in section(rep, "Compiler transformation validation")["rows"]] == [True] * 4
    assert kv(rep, "Your two circuits")["equivalent (exact unitary, up to global phase)"] is True
    assert kv(rep, "Randomised testing")["no counterexample found"] is True
    assert kv(rep, "State equivalence")["same state up to global phase"] is True
    assert kv(rep, "Your two measured")["consistent with one distribution at 1%"] is True
    assert kv(rep, "Measured distributions")["p-value: same distribution"] > 0.01
    c = 'OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; h q[0]; cx q[0], q[1]; z q[1];'
    assert kv(call(sup, "verify", {**P, "qasm_a": a, "qasm_b": c}), "Randomised testing")["no counterexample found"] is False
    with pytest.raises(Exception, match="JSON counts"):
        call(sup, "verify", {**P, "counts_a": "nope", "counts_b": "{}"})


def test_regression_saves_and_compares_baselines(sup: Supervisor) -> None:
    saved = call(sup, "regression", {**P, "action": "save", "name": "ghz-v1"})
    assert section(saved, "Stored")["items"]
    same = call(sup, "regression", {**P, "action": "compare", "name": "ghz-v1"})
    assert kv(same, "Source circuit")["verdict"] == "unchanged" and kv(same, "Compiled circuit")["verdict"] == "unchanged"
    other = call(sup, "regression", {**P, "action": "compare", "name": "ghz-v1", "level": 0})
    assert any("same target and level" in n for n in other["notes"])
    assert call(sup, "regression", {"action": "list"})["sections"][0]["items"] == ["ghz-v1"]
    with pytest.raises(Exception, match="no baseline"):
        call(sup, "regression", {**P, "action": "compare", "name": "missing"})
    call(sup, "regression", {"action": "delete", "name": "ghz-v1"})
    assert call(sup, "regression", {"action": "list"})["sections"][0]["items"] == ["none yet"]


def test_experiment_command_on_real_menos_counts_and_pasted_counts(sup: Supervisor) -> None:
    from qaulium_sdk import workload

    comp = workload.stages(P, "sdk:fake_manila", optimization_level=1)["stages"][0]["compiled"]
    runs = []
    for i in range(5):
        c = rel.run_model(comp, [], shots=2000, seed=100 + i)["counts"]
        runs.append({"id": f"run-{i}", "created": 1000 + i, "qeg": {"stages": [{"results": {"outputs": {"counts": c}}}]}})
    rep = call(sup, "experiment", {"runs": runs})
    assert len(section(rep, "Runs")["rows"]) == 5
    assert kv(rep, "Are the runs from the same distribution?")["consistent at 1%"] is True
    assert "drift detected at 1%" in kv(rep, "Drift") and kv(rep, "Reproducibility")["verdict"] == "reproducible"
    assert "Not available" in section(rep, "Calibration-aware")["text"] and section(rep, "Noise variation")["title"]
    two = call(sup, "experiment", {"manual": [{"id": "a", "counts": {"00": 500, "11": 500}}, {"id": "b", "counts": {"00": 100, "11": 900}}]})
    assert kv(two, "Reproducibility")["verdict"] == "not reproducible within shot noise" and "Not assessed" in section(two, "Drift")["text"]
    with pytest.raises(Exception, match="at least two"):
        call(sup, "experiment", {"runs": runs[:1]})
