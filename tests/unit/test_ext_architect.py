"""Quantum Architect 2.0 (qaulium.architect): the design model in the SDK (check, build, convert, compose,
decompose, trace) against exact linear algebra, and the extension installed as a signed .qext with every command
answering through the supervisor."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from extkit import make_key
from qiskit.quantum_info import Operator

from qaulium_sdk import design
from qstudio_ext import package, trust
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions" / "architect"
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}}


def model(ops: list[dict[str, Any]], qubits: int = 3, cl: int = 0, gates: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"qubits": qubits, "cregs": [{"name": "c", "size": cl}] if cl else [], "gates": gates or {}, "ops": ops}


BELL = {"qubits": 2, "params": [], "ops": [{"name": "h", "targets": [0]}, {"name": "cx", "targets": [0, 1]}]}


# -- the design model against exact linear algebra --------------------------------------------------------------------


def test_multi_controlled_gate_is_the_exact_operator() -> None:
    m = model([{"name": "x", "targets": [3], "controls": [0, 1, 2]}], qubits=4)
    u = Operator(design.to_qiskit(m)).data
    want = np.eye(16, dtype=complex)
    want[[7, 15], :] = want[[15, 7], :]  # X on qubit 3 when qubits 0, 1 and 2 are all 1 (Qiskit order: rightmost bit is qubit 0)
    assert np.allclose(u, want)


def test_open_controls_fire_on_zero() -> None:
    m = model([{"name": "x", "targets": [2], "controls": [0, 1], "ctrl_state": [1, 0]}])
    u = Operator(design.to_qiskit(m)).data
    # control 0 = 1 and control 1 = 0: basis |q2 q1 q0> = 001 -> 101
    assert np.isclose(u[0b101, 0b001], 1) and np.isclose(u[0b110, 0b110], 1)


def test_custom_gate_keeps_declared_parameter_order() -> None:
    gates = {"rot": {"qubits": 1, "params": ["b", "a"], "ops": [{"name": "rx", "targets": [0], "params": ["a"]}, {"name": "rz", "targets": [0], "params": ["2*b"]}]}}
    m = model([{"name": "rot", "targets": [0], "params": ["pi/2", "0.3"]}], qubits=1, gates=gates)  # b = pi/2, a = 0.3
    from qiskit import QuantumCircuit

    ref = QuantumCircuit(1)
    ref.rx(0.3, 0)
    ref.rz(math.pi, 0)
    assert Operator(design.to_qiskit(m)).equiv(Operator(ref))


def test_custom_gate_with_controls_expands_to_controlled_operations() -> None:
    m = model([{"name": "bell", "targets": [1, 2], "controls": [0]}], gates={"bell": BELL})
    expanded = design.expand_custom_model(m)
    assert not expanded["gates"] and all(o["controls"][0] == 0 for o in expanded["ops"])
    assert Operator(design.to_qiskit(m)).equiv(Operator(design.to_qiskit(expanded)))


def test_check_names_each_problem_and_where() -> None:
    bad = model([{"name": "h", "targets": [5]}, {"name": "cx", "targets": [0]}, {"name": "rx", "targets": [0], "params": ["theta"]}, {"name": "measure", "targets": [0], "clbits": [9]}, {"name": "frob", "targets": [0]}], cl=1)
    msgs = {tuple(i["path"]): i["message"] for i in design.check(bad)}
    assert "qubit 5 does not exist" in msgs[(0,)]
    assert "acts on 2 qubit(s)" in msgs[(1,)]
    assert "unknown name 'theta'" in msgs[(2,)]
    assert "classical bit 9 does not exist" in msgs[(3,)]
    assert "unknown gate 'frob'" in msgs[(4,)]
    with pytest.raises(design.DesignError):
        design.to_qiskit(bad)


def test_a_custom_gate_cannot_contain_itself_or_a_measurement() -> None:
    loop = {"a": {"qubits": 1, "params": [], "ops": [{"name": "b", "targets": [0]}]}, "b": {"qubits": 1, "params": [], "ops": [{"name": "a", "targets": [0]}]}}
    assert any("contains itself" in i["message"] for i in design.check(model([{"name": "a", "targets": [0]}], gates=loop)))
    meas = {"m": {"qubits": 1, "params": [], "ops": [{"name": "measure", "targets": [0], "clbits": [0]}]}}
    assert any("unitary" in i["message"] for i in design.check(model([], gates=meas)))


def test_parameter_expressions_are_evaluated_safely() -> None:
    assert design.evaluate("2*pi/4 + sqrt(4)") == pytest.approx(math.pi / 2 + 2)
    for hostile in ("__import__('os').system('x')", "pi.real", "[1][0]", "lambda: 1"):
        with pytest.raises(design.DesignError):
            design.evaluate(hostile)
    assert design.nice(math.pi / 4) == "pi/4" and design.nice(0.3) == 0.3


def test_qasm3_round_trip_with_registers_conditions_and_custom_gates() -> None:
    m = model([{"name": "bell", "targets": [0, 1]}, {"name": "measure", "targets": [0], "clbits": [0]},
               {"name": "x", "targets": [1], "condition": {"clbit": 0, "value": 1}},
               {"name": "if", "condition": {"creg": "c", "value": 1}, "then": [{"name": "h", "targets": [2]}], "else": [{"name": "z", "targets": [2]}]}], cl=2, gates={"bell": BELL})
    out = design.export(m, "qasm3")
    assert out["text"] and "if (c == 1)" in out["text"] and "gate bell" in out["text"]
    back = design.from_text(out["text"], "qasm3")
    assert back["cregs"] == [{"name": "c", "size": 2}] and "bell" in back["gates"]
    assert [o["name"] for o in back["ops"]] == ["bell", "measure", "if", "if"]
    again = design.export({k: v for k, v in back.items() if k != "warnings"}, "qasm3")["text"]
    assert again == out["text"]


def test_qasm2_refuses_what_it_cannot_hold_with_the_reason() -> None:
    m = model([{"name": "measure", "targets": [0], "clbits": [0]}, {"name": "if", "condition": {"clbit": 0, "value": 1}, "then": [{"name": "x", "targets": [1]}]}], cl=1)
    out = design.export(m, "qasm2")
    assert out["text"] is None and "OpenQASM 2" in out["reason"]
    ok = design.export(model([{"name": "h", "targets": [0]}, {"name": "cx", "targets": [0, 1]}]), "qasm2")
    assert ok["text"].startswith("OPENQASM 2.0;")


def test_qiskit_python_export_builds_the_same_circuit() -> None:
    m = model([{"name": "bell", "targets": [0, 1]}, {"name": "x", "targets": [2], "controls": [0, 1], "ctrl_state": [1, 0]}, {"name": "rzz", "targets": [0, 2], "params": ["pi/4"]},
               {"name": "cswap", "targets": [0, 1, 2]}], gates={"bell": BELL})
    text = design.export(m, "qiskit")["text"]
    ns: dict[str, Any] = {}
    exec(text, ns)  # the generated text, run here only to prove it builds the circuit  # noqa: S102
    assert Operator(ns["qc"]).equiv(Operator(design.to_qiskit(m)))


def test_cirq_text_is_generated_and_says_what_it_left_out() -> None:
    m = model([{"name": "h", "targets": [0]}, {"name": "cx", "targets": [0, 1]}, {"name": "x", "targets": [2], "controls": [0, 1]}, {"name": "u", "targets": [0], "params": ["0.1", "0.2", "0.3"]},
               {"name": "barrier", "targets": [0, 1]}, {"name": "measure", "targets": [0], "clbits": [0]}], cl=1)
    out = design.export(m, "cirq")
    assert "cirq.H.on(q[0])" in out["text"] and "cirq.X.controlled(1).on(q[0], q[1])" in out["text"] and "cirq.X.controlled(2).on(q[0], q[1], q[2])" in out["text"]
    assert "cirq.measure(q[0], key='c[0]')" in out["text"] and "# not exported: u" in out["text"]
    assert any("'u'" in w for w in out["warnings"]) and any("barrier" in w for w in out["warnings"])


def test_qir_reports_the_missing_toolchain_instead_of_pretending() -> None:
    out = design.export(model([{"name": "h", "targets": [0]}]), "qir")
    tc = design.toolchains()["qir"]
    if not tc["available"]:
        assert out["text"] is None and out["reason"].startswith("not available: needs qiskit-qir")


def test_ir_is_not_applicable_to_a_gate_list_and_says_so() -> None:
    out = design.export(model([{"name": "h", "targets": [0]}]), "ir")
    assert out["text"] is None and "node" in out["reason"]


def test_python_source_is_never_imported() -> None:
    with pytest.raises(design.DesignError, match="running arbitrary code"):
        design.from_text("import os", "qiskit")


@pytest.mark.skipif(not design.toolchains()["pytket"]["available"], reason="pytket-qiskit is not installed")
def test_tket_json_round_trip_keeps_the_operation() -> None:
    m = model([{"name": "h", "targets": [0]}, {"name": "cx", "targets": [0, 1]}, {"name": "rz", "targets": [1], "params": ["pi/3"]}], qubits=2)
    out = design.export(m, "tket")
    back = design.from_text(out["text"], "tket")
    assert Operator(design.to_qiskit(m)).equiv(Operator(design.to_qiskit(back)))
    opt = design.tket_optimise(m, ["RemoveRedundancies"])
    assert Operator(design.to_qiskit(m)).equiv(Operator(design.to_qiskit(opt["design"])))


@pytest.mark.parametrize(("mode", "kw"), [("custom", {}), ("one_level", {}), ("full", {}), ("basis", {"basis": ["rz", "sx", "x", "cx"]})])
def test_decomposition_is_checked_equal_to_the_original(mode: str, kw: dict[str, Any]) -> None:
    m = model([{"name": "bell", "targets": [0, 1]}, {"name": "x", "targets": [2], "controls": [0, 1]}, {"name": "cswap", "targets": [0, 1, 2]}], gates={"bell": BELL})
    res = design.decompose(m, None, mode, **kw)
    assert res["equivalent"] is True
    names = {o["name"] for o in res["design"]["ops"]}
    if mode == "basis":
        assert names <= {"rz", "sx", "x", "cx"}
    if mode == "custom":
        assert "bell" not in names and not res["design"]["gates"]


def test_make_gate_refuses_a_reordering_and_keeps_the_circuit_the_same() -> None:
    m = model([{"name": "h", "targets": [0]}, {"name": "cx", "targets": [0, 1]}, {"name": "x", "targets": [1], "controls": [0]}, {"name": "z", "targets": [2]}])
    new = design.make_gate(m, [1, 2], "blk")
    assert [o["name"] for o in new["ops"]] == ["h", "blk", "z"] and new["gates"]["blk"]["qubits"] == 2
    assert Operator(design.to_qiskit(m)).equiv(Operator(design.to_qiskit(new)))
    clash = model([{"name": "h", "targets": [0]}, {"name": "cx", "targets": [0, 1]}, {"name": "h", "targets": [0]}])
    with pytest.raises(design.DesignError, match="lies between"):
        design.make_gate(clash, [0, 2], "bad")
    with pytest.raises(design.DesignError, match="unitary"):
        design.make_gate(model([{"name": "measure", "targets": [0], "clbits": [0]}], cl=1), [0], "m")


def test_wrap_and_unwrap_if() -> None:
    m = model([{"name": "measure", "targets": [0], "clbits": [0]}, {"name": "x", "targets": [1]}, {"name": "h", "targets": [2]}], cl=1)
    w = design.wrap_if(m, [1], {"clbit": 0, "value": 1})
    assert w["ops"][1]["name"] == "if" and design.check(w) == []
    assert [o["name"] for o in design.unwrap_if(w, 1)["ops"]] == ["measure", "x", "h"]


def test_compose_inline_and_as_a_gate() -> None:
    a = model([{"name": "h", "targets": [0]}], qubits=2)
    out = design.compose(a, model([{"name": "bell", "targets": [0, 1]}], qubits=2, gates={"bell": BELL}), [1, 2])
    assert out["qubits"] == 3 and out["ops"][-1] == {"name": "bell", "targets": [1, 2]}
    gate = design.compose(model([], qubits=4), model(BELL["ops"], qubits=2), [3, 1], mode="gate", name="b")
    assert gate["ops"] == [{"name": "b", "targets": [3, 1]}] and gate["gates"]["b"]["qubits"] == 2
    renamed = design.compose(model([], qubits=1, cl=1), model([{"name": "measure", "targets": [0], "clbits": [0]}], qubits=1, cl=1), [0])
    assert [c["name"] for c in renamed["cregs"]] == ["c", "c_1"] and renamed["ops"][0]["clbits"] == [1]


def test_blocks_are_saved_checked_and_removed(tmp_path: Path) -> None:
    design.block_save(tmp_path, "bell_pair", model(BELL["ops"], qubits=2), "note")
    assert design.block_load(tmp_path)["bell_pair"]["design"]["qubits"] == 2
    with pytest.raises(design.DesignError):
        design.block_save(tmp_path, "broken", model([{"name": "h", "targets": [4]}], qubits=2))
    assert design.block_delete(tmp_path, "bell_pair") and not design.block_load(tmp_path)


def test_trace_of_a_bell_circuit_is_exact() -> None:
    tr = design.trace(model(BELL["ops"], qubits=2))
    last = tr["steps"][-1]
    assert last["probabilities"] == pytest.approx({"00": 0.5, "11": 0.5})
    assert all(np.allclose(v, 0) for v in last["bloch"]) and tr["entanglement"]["per_qubit_entropy"] == pytest.approx([1, 1])
    assert np.allclose(np.array(last["unitary"])[..., 0] + 1j * np.array(last["unitary"])[..., 1], Operator(design.to_qiskit(model(BELL["ops"], qubits=2))).data)
    stopped = design.trace(model([{"name": "h", "targets": [0]}, {"name": "measure", "targets": [0], "clbits": [0]}, {"name": "x", "targets": [0]}], qubits=1, cl=1))
    assert not stopped["complete"] and len(stopped["steps"]) == 2


def test_instruction_info_has_exact_forms() -> None:
    h = design.instruction_info("h")
    assert h["matrix_text"] == [["1/√2", "1/√2"], ["1/√2", "-1/√2"]] and h["hermitian"] and h["clifford"]
    assert design.instruction_info("t")["matrix_text"][1][1] == "(1+i)/√2"
    assert design.instruction_info("rx", ["pi"])["exact_text"] is False
    with pytest.raises(design.DesignError):
        design.instruction_info("rx", [])


# -- the installed extension --------------------------------------------------------------------------------------------


def test_the_package_is_clean_and_the_catalog_has_its_shape() -> None:
    from qstudio_ext.manifest import parse

    files = {p.relative_to(EXT).as_posix() for p in EXT.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    m = json.loads((EXT / "extension.json").read_text(encoding="utf-8"))
    parsed = parse(m, files=files)
    assert parsed.rejected == [] and parsed.warnings == []
    assert m["id"] == "qaulium.architect" and m["categories"] == ["Quantum Development", "Quantum Architecture"]
    for f in ("client.js", "kit.js", "style.css"):
        assert (EXT / "ui" / f).read_bytes() == (ROOT / "extensions" / "_shared" / "ui" / f).read_bytes(), f"run scripts/sync_extension_ui.py ({f})"
    html = (EXT / "ui" / "index.html").read_text(encoding="utf-8")
    for src in __import__("re").findall(r'src="([^"]+)"', html):
        assert (EXT / "ui" / src).is_file(), src
    cat = json.loads((EXT / "catalog.json").read_text(encoding="utf-8"))
    assert set(cat) == {"keywords", "languages", "functionality", "features", "specs", "previews", "interop", "limitations"}
    assert all({"title", "body"} <= set(f) for f in cat["features"]) and all(len(s) == 2 for s in cat["specs"]) and all({"title", "description"} <= set(p) for p in cat["previews"])
    assert cat["limitations"] and cat["interop"]
    assert "Quantum Architect" in (EXT / "README.md").read_text(encoding="utf-8") and "2.0.0" in (EXT / "CHANGELOG.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def sup(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("arch")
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


def call(s: Supervisor, fn: str, payload: dict[str, Any] | None = None) -> Any:
    return s.call("qaulium.architect", f"architect.main:{fn}", payload or {})["value"]


def test_every_command_of_the_manifest_resolves_to_a_function() -> None:
    import importlib
    import sys

    sys.path.insert(0, str(EXT / "python"))
    try:
        main = importlib.import_module("architect.main")
        for c in json.loads((EXT / "extension.json").read_text())["contributes"]["commands"]:
            if c["run"]["kind"] == "service":
                assert callable(getattr(main, c["run"]["function"].split(":")[1])), c["id"]
    finally:
        sys.path.remove(str(EXT / "python"))


def test_palette_and_profiles(sup: Supervisor) -> None:
    d = call(sup, "palette")["data"]
    names = {g["name"] for grp in d["palette"]["groups"] for g in grp["gates"]}
    assert {"h", "cx", "ccx", "rzz"} <= names and {f["id"] for f in d["formats"]} >= {"qasm3", "qasm2", "qiskit", "cirq", "qir", "tket", "ir"}
    assert set(d["profiles"]) == {"superconducting", "trapped_ion", "neutral_atom", "photonic", "spin", "annealing", "analogue", "mbqc"}
    prof = call(sup, "templates")["data"]["profiles"]
    assert all(p["in_studio"] and p["constraints"] for p in prof.values())


def test_validate_reports_problems_instead_of_raising(sup: Supervisor) -> None:
    rep = call(sup, "validate_circuit", {"design": model([{"name": "h", "targets": [7]}])})
    assert rep["data"]["ok"] is False and rep["data"]["issues"][0]["path"] == [0]
    ok = call(sup, "validate_circuit", {"design": model(BELL["ops"], qubits=2, cl=2) | {"ops": BELL["ops"] + [{"name": "measure", "targets": [0], "clbits": [0]}]}})
    assert ok["data"]["ok"] and ok["data"]["metrics"]["two_qubit"] == 1 and ok["data"]["menos"]["can_run"] is True


def test_export_import_transform_and_blocks_through_the_service(sup: Supervisor) -> None:
    m = model(BELL["ops"] + [{"name": "x", "targets": [2], "controls": [0, 1]}])
    text = call(sup, "design_export", {"design": m, "format": "qasm3"})["data"]["text"]
    imported = call(sup, "design_import", {"text": text, "format": "qasm3"})["data"]
    assert imported["ok"] and imported["design"]["qubits"] == 3
    tr = call(sup, "design_transform", {"action": "decompose", "design": m, "mode": "full"})["data"]
    assert tr["equivalent"] is True and tr["operations_after"] > tr["operations_before"]
    assert call(sup, "design_transform", {"action": "make_gate", "design": m, "indexes": [0, 1], "name": "mybell"})["data"]["design"]["gates"]["mybell"]["qubits"] == 2
    call(sup, "design_blocks", {"action": "save", "name": "bellpair", "design": model(BELL["ops"], qubits=2)})
    assert "bellpair" in call(sup, "design_blocks", {"action": "list"})["data"]["blocks"]
    comp = call(sup, "design_transform", {"action": "compose", "design": model([], qubits=3), "block": "bellpair", "qubit_map": [1, 2], "mode": "inline"})["data"]["design"]
    assert [o["targets"] for o in comp["ops"]] == [[1], [1, 2]]
    call(sup, "design_blocks", {"action": "delete", "name": "bellpair"})
    assert call(sup, "design_blocks", {"action": "list"})["data"]["blocks"] == {}
    with pytest.raises(Exception, match="unknown action"):
        call(sup, "design_transform", {"action": "frob", "design": m})


def test_simulate_checks_menos_against_exact_linear_algebra(sup: Supervisor) -> None:
    m = model(BELL["ops"], qubits=2)
    d = call(sup, "design_simulate", {"design": m})
    assert d["data"]["trace"]["steps"][-1]["probabilities"] == pytest.approx({"00": 0.5, "11": 0.5})
    check = dict(next(s for s in d["sections"] if s["title"] == "Cross-check")["items"])
    assert check["fidelity of MENOS's state with exact linear algebra"] == pytest.approx(1, abs=1e-9)
    measured = call(sup, "design_simulate", {"design": model(BELL["ops"] + [{"name": "measure", "targets": [0], "clbits": [0]}, {"name": "measure", "targets": [1], "clbits": [1]}], qubits=2, cl=2), "shots": 2000, "seed": 3})
    counts = measured["data"]["menos"]["counts"]
    assert set(counts) <= {"00", "11"} and sum(counts.values()) == 2000 and abs(counts["00"] - 1000) < 150


def test_explorer_topology_and_verdicts(sup: Supervisor) -> None:
    ex = call(sup, "explore", {"target": "sdk:fake_manila", "compare": "backend:menos", "design": model(BELL["ops"], qubits=2)})
    assert {r["name"] for r in ex["data"]["targets"][0]["rows"]} >= {"cx", "rz", "sx", "x"} and ex["data"]["circuit"][0]["gates"]
    inst = call(sup, "instruction", {"gate": "rx", "params": "pi/2"})["data"]
    assert np.allclose(np.array(inst["matrix"])[..., 0], [[2**-0.5, 0], [0, 2**-0.5]]) and inst["definition_text"]
    topo = call(sup, "topology", {"target": "sdk:fake_manila", "design": model([{"name": "h", "targets": [0]}, {"name": "cx", "targets": [0, 2]}], qubits=3)})["data"]
    assert len(topo["nodes"]) == 5 and topo["nodes"][0]["readout_error"] is not None and sorted(m["logical"] for m in topo["mapping"]) == [0, 1, 2]
    assert call(sup, "topology", {"target": "backend:menos"})["data"]["nodes"] == []
    assert call(sup, "topology", {"target": "template:photonic"})["data"]["reason"] == "a template, not a device"
    v = call(sup, "verdict", {**WF, "target": "sdk:fake_manila"})
    assert v["data"]["compatible"] is True
    cv = call(sup, "verdict", {"design": model(BELL["ops"], qubits=2), "target": "sdk:fake_manila"})
    assert cv["data"]["compatible"] is True
    wide = call(sup, "verdict", {"design": model([{"name": "h", "targets": [0]}], qubits=9), "target": "sdk:fake_manila"})
    assert wide["data"]["compatible"] is False and "9 qubits, the target has 5" in wide["data"]["reasons"][0]
    feed = model([{"name": "measure", "targets": [0], "clbits": [0]}, {"name": "x", "targets": [1], "condition": {"clbit": 0, "value": 1}}], qubits=2, cl=1)
    assert call(sup, "verdict", {"design": feed, "target": "backend:menos"})["data"]["compatible"] is False


def test_workflow_stages_import_into_the_designer(sup: Supervisor) -> None:
    d = call(sup, "design_import_workflow", WF)["data"]
    assert d["ir"]["schema"] == "qstudio-ir/v0.4" and d["ir"]["content_hash"] and d["stages"][0]["design"]["qubits"] == 4
    from qaulium_sdk import circuit

    state = circuit.statevector(design.to_qiskit(d["stages"][0]["design"]))
    assert abs(state[0]) == pytest.approx(2**-0.5) and abs(state[-1]) == pytest.approx(2**-0.5)


def test_palette_commands_fall_back_to_the_open_workflow(sup: Supervisor) -> None:
    out = call(sup, "design_export", {**WF, "format": "qasm3"})["data"]
    assert out["text"].startswith("OPENQASM 3.0;")
    assert call(sup, "design_simulate", {**WF})["data"]["trace"]["qubits"] == 4
