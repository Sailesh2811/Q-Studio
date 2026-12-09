"""Qaulium Quantum Debugger (extensions/debugger): the SDK's debugging core (stepping, breakpoints, checkpoints, replay,
invalid instructions, state analysis, hardware-observable view, engine comparison) checked against exact linear
algebra, and the extension installed and called through the supervisor."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from extkit import make_key

# MENOS first: on Windows its SVD fails when another LAPACK (Aer, PennyLane) was loaded before it.
import menos  # noqa: F401  # isort: skip
from qaulium_sdk import debugging as dbg
from qstudio_ext import package, trust
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions" / "debugger"
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}}

BELL = 'OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; bit[2] c; h q[0]; cx q[0], q[1]; c = measure q;'
# a custom gate (a sub-circuit) and a Clifford tail
CUSTOM = """OPENQASM 3.0;
include "stdgates.inc";
gate bell a, b { h a; cx a, b; }
qubit[3] q; bit[3] c;
bell q[0], q[1];
h q[2]; s q[2];
c[0] = measure q[0]; c[1] = measure q[1]; c[2] = measure q[2];
"""
UNBOUND = 'OPENQASM 3.0; include "stdgates.inc"; input float[64] theta; qubit[1] q; rx(theta) q[0];'
MIDCIRCUIT = 'OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; bit[2] c; h q[0]; c[0] = measure q[0]; h q[1]; cx q[0], q[1]; c[1] = measure q[1];'


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("dbg")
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


def call(sup: Supervisor, fn: str, payload: dict[str, Any]) -> Any:
    return sup.call("qaulium.debugger", f"debugger.main:{fn}", payload)["value"]


def section(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return next(s for s in rep["sections"] if s.get("title", "").startswith(start))


# -- packaging -----------------------------------------------------------------------------------------------------


def test_manifest_ui_catalog_and_docs() -> None:
    from qstudio_ext.manifest import parse

    files = {p.relative_to(EXT).as_posix() for p in EXT.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    m = parse(json.loads((EXT / "extension.json").read_text()), files=files)
    assert m.rejected == [] and m.warnings == []
    assert m.id == "qaulium.debugger" and m.version == "2.0.0"
    assert json.loads((EXT / "extension.json").read_text())["categories"] == ["Debugging Tools", "Quantum Simulation"]
    for f in ("client.js", "kit.js", "style.css"):
        assert (EXT / "ui" / f).read_bytes() == (ROOT / "extensions" / "_shared" / "ui" / f).read_bytes(), "run scripts/sync_extension_ui.py"
    for f in ("bloch.js", "debug.js", "debug.css", "app.js"):
        assert (EXT / "ui" / f).is_file() and f in (EXT / "ui" / "index.html").read_text()
    cat = json.loads((EXT / "catalog.json").read_text())
    assert {"keywords", "languages", "functionality", "features", "specs", "previews", "interop", "limitations"} <= set(cat)
    assert all({"title", "body"} <= set(f) for f in cat["features"]) and all({"title", "description"} <= set(p) for p in cat["previews"])
    assert "simulator-only" in (EXT / "README.md").read_text().lower() and "hardware" in (EXT / "README.md").read_text().lower()


# -- the core: stepping and exact state -------------------------------------------------------------------------------


def test_stepping_state_matches_exact_linear_algebra() -> None:
    s = dbg.DebugSession(CUSTOM, seed=1)
    assert s.position == "0" and all(i["severity"] != "error" for i in s.issues)
    s.step_over()  # the composite gate `bell`, whole
    bell = np.array([1, 0, 0, 1]) / np.sqrt(2)
    v = s.view()
    amp = {a["basis"]: complex(a["re"], a["im"]) for a in v["amplitudes"]}
    assert set(amp) == {"000", "011"} and all(abs(x - bell[0]) < 1e-12 for x in amp.values())
    assert [round(b["entropy"], 9) for b in v["bloch"]] == [1.0, 1.0, 0.0]  # Bell pair: maximally entangled; q2 untouched
    pair = next(p for p in v["entanglement"]["pairs"] if (p["a"], p["b"]) == (0, 1))
    assert pair["concurrence"] == pytest.approx(1.0, abs=1e-9)
    assert v["density"]["purity"] == 1.0 and np.allclose(np.array(v["density"]["re"]), np.outer(s.psi, s.psi.conj()).real)
    assert v["scope"].startswith("simulator-only")


def test_step_into_enters_a_composite_gate_and_step_over_runs_it_whole() -> None:
    a = dbg.DebugSession(CUSTOM)
    ev = a.step_into()
    assert ev["type"] == "enter" and a.position == "0.0" and a.depth == 1 and [f["label"] for f in a.frame_listing()] == ["main", "bell"]
    a.step_over()  # h inside
    assert np.allclose(np.abs(a.psi) ** 2, [0.5, 0.5, 0, 0, 0, 0, 0, 0])  # h on q0 only
    a.step_out()
    assert a.depth == 0 and a.position == "1"
    b = dbg.DebugSession(CUSTOM)
    b.step_over()
    assert b.position == "1" and np.allclose(a.psi, b.psi)  # into+out and over land on the same state
    plain = dbg.DebugSession(BELL)
    e = plain.step_into()  # `h` is not composite: runs as one instruction, and says so
    assert "not a composite" in e["detail"] and plain.depth == 0
    with pytest.raises(dbg.DebugError, match="not inside"):
        plain.step_out()


def test_dependencies_follow_wires() -> None:
    dep = dbg.dependencies(dbg.load_circuit(CUSTOM))
    rows = {r["index"]: r for r in dep["instructions"]}
    assert rows[0]["after"] == [] and rows[1]["after"] == [] and rows[1]["layer"] == 0  # bell(q0,q1) and h(q2) are independent
    assert rows[2]["after"] == [1] and rows[3]["after"] == [0]  # s after h on q2; measure q0 after bell
    assert dep["layers"] == 3 and dep["critical_path"][-1] in (4, 5, 6)


def test_instruction_and_conditional_breakpoints() -> None:
    s = dbg.DebugSession(CUSTOM)
    s.add_breakpoint(at=1)
    r = s.run()
    assert r["reason"] == "breakpoint" and s.position == "1" and s.breakpoints[0].hits == 1
    r = s.run()  # continues past the breakpoint it stopped at
    assert r["reason"] == "finished"
    s.reset()
    s.breakpoints.clear()
    s.add_breakpoint(condition="entropy(q0) > 0.9")  # a data breakpoint: after the step that entangles q0
    r = s.run()
    assert r["reason"] == "breakpoint" and r["position"] == "1" and s.sv is not None
    assert dbg._entropy(dbg._reduced(s.psi, [0])) == pytest.approx(1.0, abs=1e-9)
    s.reset()
    s.breakpoints.clear()
    s.add_breakpoint(op="measure", condition="p(011) > 0.2")  # before a measurement, if the state has that probability
    assert s.run()["reason"] == "breakpoint" and s.current().name == "measure"
    s.reset()
    s.breakpoints.clear()
    s.add_breakpoint(condition="bit(c0) == 1")  # a measured value
    r = s.run()
    assert (r["reason"] == "breakpoint") == (s.clbits[0] == 1)
    s.reset()
    s.breakpoints.clear()
    s.add_breakpoint(condition="p(011) > 0.9")
    assert s.run()["reason"] == "finished"  # never true
    with pytest.raises(dbg.DebugError, match="condition"):
        s.add_breakpoint(condition="nonsense")
    with pytest.raises(dbg.DebugError, match="not a qubit"):
        s.add_breakpoint(condition="entropy(q9) > 0.1")


def test_checkpoints_restore_and_replay_from_the_seed() -> None:
    s = dbg.DebugSession(MIDCIRCUIT, seed=11)
    s.step_over()
    s.checkpoint("before measure")
    s.run()
    first = (list(s.clbits), s.psi.copy())
    assert None not in s.clbits and s.view()["state_is_sampled_branch"] is True
    s.restore("before measure")
    assert s.position == "1" and s.clbits == [None, None]
    s.run()
    assert (s.clbits, np.allclose(s.psi, first[1])) == (first[0], True)  # the same seed gives the same outcomes
    # the whole session is rebuilt from its state alone
    again = dbg.DebugSession.from_state(json.loads(json.dumps(s.to_state())))
    assert again.clbits == s.clbits and np.allclose(again.psi, s.psi) and [e["type"] for e in again.trace] == [e["type"] for e in s.trace]
    ones = sum(_first_bit(k) for k in range(200))
    assert 60 < ones < 140  # a fair coin on |+>
    with pytest.raises(dbg.DebugError, match="no checkpoint"):
        s.restore("nope")


def _first_bit(seed: int) -> int:
    s = dbg.DebugSession(MIDCIRCUIT, seed=seed)
    s.step_over()
    s.step_over()
    return int(s.clbits[0] or 0)


def test_pause_and_cancel_at_instruction_boundaries() -> None:
    long = "OPENQASM 3.0; include \"stdgates.inc\"; qubit[3] q; " + " ".join("h q[0]; cx q[0], q[1]; cx q[1], q[2];" for _ in range(300))
    s = dbg.DebugSession(long)
    r = s.run(max_steps=40)  # the chunk limit: a pause point the view uses
    assert r["reason"] == "step_limit" and r["steps"] == 40 and len(s.actions) == 40
    r = s.run(time_budget_s=0.0)
    assert r["reason"] == "time_budget" and r["steps"] == 0
    t = threading.Timer(0.05, s.pause)
    t.start()
    r = s.run()
    assert r["reason"] in ("paused", "finished")
    s.cancel()
    assert s.run()["reason"] == "cancelled"
    with pytest.raises(dbg.DebugError, match="cancelled"):
        s.step_over()
    s.reset()
    assert s.position == "0" and s.step_over()


def test_invalid_instruction_detection() -> None:
    s = dbg.DebugSession(UNBOUND)
    err = [i for i in s.issues if i["severity"] == "error"]
    assert err and err[0]["code"] == "unbound_parameter" and err[0]["path"] == "0"
    with pytest.raises(dbg.DebugError, match="invalid"):
        s.step_over()
    assert s.failure and s.failure["path"] == "0"
    r = s.run()
    assert r["reason"] == "error"
    ctrl = 'OPENQASM 3.0; include "stdgates.inc"; qubit[1] q; bit[1] c; h q[0]; c[0] = measure q[0]; if (c[0]) { x q[0]; }'
    assert any(i["code"] == "control_flow" for i in dbg.check(dbg.load_circuit(ctrl)))
    wide = dbg.check(dbg.load_circuit('OPENQASM 3.0; include "stdgates.inc"; qubit[3] q; h q[0];'), max_qubits=2)
    assert wide[0]["code"] == "too_many_qubits"
    with pytest.raises(dbg.DebugError, match="qubits"):
        dbg.DebugSession('OPENQASM 3.0; include "stdgates.inc"; qubit[3] q; h q[0];', max_qubits=2)


def test_reference_fidelity_and_condition() -> None:
    s = dbg.DebugSession(CUSTOM, reference={"final": True})
    assert 0 <= s.fidelity() < 1  # |000> against the final state
    s.add_breakpoint(condition="fidelity() > 0.999")
    assert s.run()["reason"] == "breakpoint" and s.position == "3"  # after bell and the h, s on q2 (the final state: measurements follow)
    assert s.view()["fidelity"]["value"] == pytest.approx(1.0, abs=1e-9)
    with pytest.raises(dbg.DebugError, match="reference"):
        dbg.DebugSession(BELL).add_breakpoint(condition="fidelity() > 0.9")
    with pytest.raises(dbg.DebugError, match="amplitudes"):
        dbg.DebugSession(BELL, reference={"state": [[1, 0], [0, 0]]})


# -- cross-checking engines (MENOS primary) ----------------------------------------------------------------------------------


def test_the_state_agrees_across_engines() -> None:
    s = dbg.DebugSession('OPENQASM 3.0; include "stdgates.inc"; qubit[4] q; h q[0]; cx q[0], q[1]; ry(0.7) q[2]; cx q[2], q[3]; t q[3];')
    s.run()
    ver = s.verify_position()
    rows = {r["engine"]: r for r in ver["rows"]}
    assert rows["MENOS"]["available"] and rows["MENOS"]["fidelity"] == pytest.approx(1, abs=1e-9)
    assert rows["Qiskit quantum_info.Statevector"]["fidelity"] == pytest.approx(1, abs=1e-9)
    assert ver["agree"] is True
    m = dbg.DebugSession(MIDCIRCUIT)
    m.run()
    refused = {r["engine"]: r for r in m.verify_position()["rows"]}
    assert refused["MENOS"]["available"] is False and "sampled branch" in refused["MENOS"]["reason"]


def test_compare_engines_menos_against_the_exact_reference() -> None:
    c = dbg.compare_engines(CUSTOM, shots=6000, seed=5)
    rows = {r["engine"].split(" ")[0]: r for r in c["engines"]}
    assert rows["MENOS"]["state_fidelity"] == pytest.approx(1, abs=1e-9) and rows["MENOS"]["chi2_passed_99"] is True
    assert rows["MENOS"]["counts_tvd_vs_exact"] < 0.05
    if rows["Aer"]["available"]:
        assert rows["Aer"]["state_fidelity"] == pytest.approx(1, abs=1e-9)
    else:
        assert rows["Aer"]["reason"]


# -- hardware-observable view: counts only ------------------------------------------------------------------------------------


def test_hardware_view_uses_counts_only_and_tomography_matches_the_state() -> None:
    s = dbg.DebugSession('OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; h q[0]; s q[0]; cx q[0], q[1];')
    s.run()
    hw = s.hardware_view(shots=6000, seed=3, tomography_qubits=[0, 1])
    assert hw["scope"].startswith("hardware-observable") and "statevector" not in json.dumps(hw["analysis"]).lower()
    assert set(hw["counts"]) <= {"00", "11"} and sum(hw["counts"].values()) == 6000
    assert any("statevector" in x for x in hw["not_observable"]) and any("density matrix" in x for x in hw["not_observable"])
    t = hw["tomography"]
    est = np.array(t["rho_re"]) + 1j * np.array(t["rho_im"])
    truth = dbg._reduced(s.psi, [0, 1])
    assert dbg._trace_distance(est, truth) < 0.1  # error of linear inversion at 6000 shots per setting
    one = s.hardware_view(shots=8000, seed=4, tomography_qubits=[1])["tomography"]
    assert one["bloch"] is not None and np.linalg.norm(one["bloch"]) < 0.1  # one qubit of a Bell pair: maximally mixed
    mid = dbg.DebugSession(MIDCIRCUIT)
    mid.run()
    with pytest.raises(dbg.DebugError, match="sampled branch"):
        mid.hardware_view()


def test_shot_sequence_converges_and_counts_are_analysed() -> None:
    seq = dbg.sequence_from_distribution({"00": 0.5, "11": 0.5}, 5000, 3)
    assert len(seq["first"]) == 50 and seq["convergence"][-1]["tvd"] < 0.05 < seq["convergence"][0]["tvd"] + 1
    qc = dbg.load_circuit(BELL)
    exp = dbg.exact_distribution(qc)
    assert exp == pytest.approx({"00": 0.5, "11": 0.5})
    a = dbg.analyze_counts({"00": 2480, "11": 2520}, exp)
    assert a["against_exact"]["passed"] is True and a["impossible"] == []
    assert a["correlations"][0]["zz"] == pytest.approx(1.0) and a["shannon_entropy_bits"] == pytest.approx(1.0, abs=1e-3)
    bad = dbg.analyze_counts({"00": 2000, "01": 500, "11": 2500}, exp)
    assert bad["impossible"] == [["01", 500]] and bad["against_exact"]["passed"] is False
    with pytest.raises(dbg.DebugError, match="after it is measured"):
        dbg.exact_distribution(dbg.load_circuit(MIDCIRCUIT))


# -- bundles --------------------------------------------------------------------------------------------------------------------


def test_bundle_reproduces_the_state_and_the_failure() -> None:
    s = dbg.DebugSession(MIDCIRCUIT, seed=5)
    s.add_breakpoint(op="cx")
    s.run()
    b = json.loads(json.dumps(s.bundle("stopped before cx")))
    assert b["schema"] == dbg.SCHEMA and b["note"] == "stopped before cx" and b["versions"]["qiskit"]
    r = dbg.reproduce(b)
    assert r["reproduced"] is True and all(c["ok"] for c in r["checks"])
    b["expected"]["probabilities"][0][1] += 0.01  # a bundle that does not match
    assert dbg.reproduce(b)["reproduced"] is False
    f = dbg.DebugSession(UNBOUND)
    assert f.run()["reason"] == "error"
    fb = json.loads(json.dumps(f.bundle()))
    assert fb["failure"]["path"] == "0"
    again = dbg.reproduce(fb)
    assert again["reproduced"] is True and again["checks"][0]["what"] == "the failure recurs"
    with pytest.raises(dbg.DebugError, match="not a debug session"):
        dbg.reproduce({"schema": "x"})


# -- through the extension host ----------------------------------------------------------------------------------------------------


def test_session_over_the_supervisor_on_the_ghz_workflow(installed: Supervisor) -> None:
    rep = call(installed, "session", {**WF, "op": "open", "seed": 2})
    d = rep["data"]
    assert d["view"]["scope"].startswith("simulator-only") and d["view"]["num_qubits"] == 4 and d["position"] == "0"
    assert any(i["name"] == "h" for i in d["instructions"]) and d["dependencies"]["layers"] >= 4
    state = d["state"]
    for _ in range(2):  # h, then cx(0,1)
        state = call(installed, "session", {"op": "over", "state": state})["data"]["state"]
    d = call(installed, "session", {"op": "over", "state": state, "qubits": "0,1"})["data"]
    assert d["steps"] == 3 and d["view"]["reduced"]["qubits"] == [0, 1]
    # a conditional breakpoint run in chunks, then a checkpoint and a restore, all stateless on the service side
    d0 = call(installed, "session", {**WF, "op": "open"})["data"]
    d1 = call(installed, "session", {"op": "add_breakpoint", "condition": "p(1111) > 0.4", "state": d0["state"]})["data"]
    run = call(installed, "session", {"op": "run", "max_steps": 25, "state": d1["state"]})["data"]
    assert run["stop"]["reason"] == "breakpoint" and run["view"]["amplitudes"][0]["prob"] == pytest.approx(0.5, abs=1e-9)
    cp = call(installed, "session", {"op": "checkpoint", "name": "ghz", "state": run["state"]})["data"]
    back = call(installed, "session", {"op": "reset", "state": cp["state"]})["data"]
    assert back["steps"] == 0
    assert call(installed, "session", {"op": "restore", "name": "ghz", "state": back["state"]})["data"]["steps"] == run["steps"]
    b = call(installed, "session", {"op": "bundle", "state": run["state"]})["data"]["bundle"]
    rr = call(installed, "reproduce", {"bundle": json.dumps(b)})
    assert rr["title"] == "Reproduced"
    hw = call(installed, "session", {"op": "hardware", "shots": 2000, "state": run["state"]})["data"]["hardware"]
    assert set(hw["counts"]) <= {"0000", "1111"} and hw["scope"].startswith("hardware-observable")
    ver = call(installed, "session", {"op": "verify", "state": run["state"]})["data"]["verify"]
    assert ver["agree"] is True
    with pytest.raises(Exception, match="no session"):
        call(installed, "session", {"op": "over"})


def test_pasted_openqasm_and_the_one_shot_commands(installed: Supervisor) -> None:
    d = call(installed, "session", {"op": "open", "qasm": CUSTOM})["data"]
    assert d["source"] == "pasted OpenQASM" and d["instructions"][0]["enterable"] is True
    into = call(installed, "session", {"op": "into", "state": d["state"]})["data"]
    assert into["position"] == "0.0" and [f["label"] for f in into["stack"]] == ["main", "bell"]
    rep = call(installed, "state", {**WF, "qubits": "0,1"})
    amps = {row[0]: row[2] for row in section(rep, "Amplitudes")["rows"]}
    assert set(amps) == {"0000", "1111"} and all(abs(a - 2**-0.5) < 1e-9 for a in amps.values())
    assert any(r[1] == pytest.approx(1, abs=1e-9) for r in section(rep, "The same state")["rows"] if r[0] == "MENOS")
    run = call(installed, "run_to", {**WF, "condition": "entropy(q0) > 0.5"})
    assert run["title"].startswith("Stopped at instruction")
    shots = call(installed, "shots", {**WF, "shots": 4000, "seed": 7})
    rows = section(shots, "Outcomes")["rows"]
    assert {r[0] for r in rows} == {"0000", "1111"} and sum(r[1] for r in rows) == 4000
    assert dict(section(shots, "Against the exact distribution")["items"])["chi-squared test passed (99%)"] is True
    cmp = call(installed, "compare", {**WF, "shots": 3000})
    assert section(cmp, "Engines")["rows"][1][1] is True
    steps = call(installed, "steps", {**WF})
    assert section(steps, "Dependencies")["rows"] and section(steps, "Instructions")["rows"]
    assert call(installed, "replay", {**WF, "seed": 3})["sections"][0]["items"][0][1] is True
    inv = call(installed, "investigate", {**WF})
    assert inv["title"] == "Investigation"
