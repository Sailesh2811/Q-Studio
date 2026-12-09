"""The Compiler Observatory extension (extensions/observatory, id qaulium.observatory): installs as a signed .qext, its service
runs in its own process and answers on the GHZ workflow, and its figures are checked against the compiler's own records and
against independent computation."""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Any

import pytest
from extkit import make_key

from qstudio_ext import package, trust
from qstudio_ext.service import Supervisor
from qstudio_ext.store import Activation, Store

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extensions"
FOLDER = EXT / "observatory"
EXT_ID = "qaulium.observatory"
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}}
GOOD_PASS = '''
def run(circuit):
    out = circuit.copy()
    keep = []
    for inst in out.data:
        if keep and inst.operation.name in ("h", "x", "cx") and keep[-1].operation.name == inst.operation.name and keep[-1].qubits == inst.qubits:
            keep.pop()
        else:
            keep.append(inst)
    out.data = keep
    return out
'''
BAD_PASS = '''
def run(circuit):
    out = circuit.copy()
    out.x(0)
    return out
'''


@pytest.fixture(scope="module")
def sup(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("obs")
    mp = pytest.MonkeyPatch()
    mp.setenv("HOME", str(tmp / "home"))
    mp.setenv("USERPROFILE", str(tmp / "home"))
    mp.setenv("QSTUDIO_DB", str(tmp / "runs.db"))
    mp.setenv("QSTUDIO_HOME", str(tmp / "qhome"))
    pem, key = make_key(tmp)
    trust.use_keys([key])
    store = Store(tmp / "exts")
    s = Supervisor(store)
    pkg = package.read(package.build(FOLDER, private_key_pem=pem))
    store.install(pkg, granted=pkg.manifest.permissions, activation=Activation(check=lambda i, f, m: s.activate_check(i, f, m)))
    yield s
    s.stop_all()
    trust.use_keys(None)
    mp.undo()


def call(sup: Supervisor, name: str, payload: dict[str, Any]) -> Any:
    fn = name.replace("-", "_")
    return sup.call(EXT_ID, f"observatory.main:{fn}", payload)["value"]


def section(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return next(s for s in rep["sections"] if s.get("title", "").startswith(start))


def kv(rep: dict[str, Any], start: str) -> dict[str, Any]:
    return dict(section(rep, start)["items"])


def stage0(level: int = 1, target: str = "sdk:fake_manila", snapshots: bool = True) -> dict[str, Any]:
    from qaulium_sdk import workload

    return workload.stages(WF, target, optimization_level=level, snapshots=snapshots)["stages"][0]


def test_manifest_is_clean_ui_in_sync_and_documented() -> None:
    from qstudio_ext.manifest import parse

    m = json.loads((FOLDER / "extension.json").read_text())
    files = {p.relative_to(FOLDER).as_posix() for p in FOLDER.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    parsed = parse(m, files=files)
    assert parsed.rejected == [] and parsed.warnings == []
    assert m["id"] == EXT_ID and m["version"] == "2.0.0" and m["categories"] == ["Compiler Engineering", "Quantum Development"]
    for f in ("client.js", "kit.js", "style.css"):
        assert (FOLDER / "ui" / f).read_bytes() == (EXT / "_shared" / "ui" / f).read_bytes(), f"run scripts/sync_extension_ui.py ({f})"
    assert (FOLDER / "README.md").is_file() and (FOLDER / "CHANGELOG.md").is_file()
    cat = json.loads((FOLDER / "catalog.json").read_text())
    assert {"keywords", "languages", "functionality", "features", "specs", "previews", "interop", "limitations"} <= set(cat)
    for c in m["contributes"]["commands"]:
        assert c["id"].startswith(EXT_ID + ".")


def test_pipeline_has_nine_stages_and_lists_every_recorded_pass(sup: Supervisor) -> None:
    rep = call(sup, "pipeline", {**WF, "target": "sdk:fake_manila", "level": "1"})
    st = stage0(1, snapshots=False)
    rows = section(rep, "Stage s0: every compiler pass")["rows"]
    assert [r[1] for r in rows] == [p["pass"] for p in st["passes"]]
    pl = rep["data"]["pipelines"][0]
    assert [s["id"] for s in pl["stages"]] == ["source", "ir", "high-level", "mapping", "routing", "translation", "low-level", "scheduling", "executable"]
    assert pl["stages"][-1]["out"]["stats"]["gates"] == sum(1 for i in st["compiled"].data if i.operation.name not in ("barrier", "delay", "measure", "reset"))
    # time per stage adds up to the recorded pass times
    assert sum(s["ms"] or 0 for s in pl["stages"]) == pytest.approx(sum(r[5] for r in rows), abs=0.01)
    assert len(rows) == len(pl["stages"][2]["passes"]) + sum(len(s["passes"]) for s in pl["stages"][3:8])
    assert pl["stages"][1]["present"] and "ir_ops" not in pl  # the IR stage lists the assembled operations
    assert all(s["in"] is not None for s in pl["stages"][2:3])


def test_phases_only_advance_and_every_pass_has_one() -> None:
    from qaulium_sdk import passes

    recs = stage0(3)["passes"]
    ph = passes.assign_phases(recs)
    assert len(ph) == len(recs) and ph == sorted(ph) and set(ph) <= set(range(6))


def test_mapping_provenance_accounts_for_every_compiled_instruction(sup: Supervisor) -> None:
    from qaulium_sdk import passes

    for level in (0, 1, 2, 3):
        st = stage0(level, "sdk:fake_manila")
        prov = passes.provenance(st["source"], st["compiled"], st["passes"], basis=["cx", "rz", "sx", "x", "id"], spans=st["spans"])
        attributed = sum(r["compiled_count"] for r in prov["rows"]) + sum(s["compiled_count"] for s in prov["routing_swaps"])
        assert attributed + prov["unattributed_compiled"] == prov["compiled_ops"]
        assert prov["source_ops"] == len(prov["rows"]) and prov["kept"] + prov["translated"] + prov["eliminated"] == prov["source_ops"]
    rep = call(sup, "mapping", {**WF, "target": "sdk:fake_manila", "level": "1"})
    lay = section(rep, "Stage s0: logical to physical")["rows"]
    st = stage0(1)
    assert [r[1] for r in lay] == list(passes.layout_of(st["compiled"])["initial"])[: len(lay)]


def test_swap_analysis_matches_the_compiled_circuit() -> None:
    from qiskit import QuantumCircuit

    import qaulium_sdk as sdk
    from qaulium_sdk import passes

    qc = QuantumCircuit(5, 5)
    qc.h(0)
    for i in range(1, 5):
        qc.cx(0, i)
    qc.measure(range(5), range(5))
    recs: list[dict[str, Any]] = []
    out = sdk.compiler.compile(qc, "sdk:fake_manila", optimization_level=0, snapshots=True, on_pass=recs.append)
    sa = passes.swap_analysis(recs, qc, out["circuit"], passes.provenance(qc, out["circuit"], recs, basis=["cx", "rz", "sx", "x", "id"]))
    assert sa["swaps_inserted_by_passes"] > 0  # a star on a line needs SWAPs
    assert sa["two_qubit_compiled"] == out["metrics"]["two_qubit_gates"] and sa["two_qubit_overhead"] == out["metrics"]["two_qubit_gates"] - 4
    assert sum(v for _, v in sa["per_pair"]) == sa["swaps_inserted_by_passes"]


def test_dependency_layers_equal_depth_and_groups_are_connected_components() -> None:
    from qiskit import QuantumCircuit

    from qaulium_sdk import passes

    qc = QuantumCircuit(5)
    qc.h(0)
    qc.cx(0, 1)
    qc.cx(1, 2)
    qc.h(3)
    qc.cx(3, 4)
    d = passes.dependency(qc)
    assert d["layers"] == qc.depth() == 3 and d["critical_path_length"] == 3
    assert d["independent_groups"] == [[0, 1, 2], [3, 4]] and d["max_parallelism"] == 2


def test_dependency_and_performance_commands(sup: Supervisor) -> None:
    rep = call(sup, "dependency", {**WF, "target": "sdk:fake_manila"})
    t = dict((r[0], r[1:]) for r in section(rep, "Stage s0: dependency structure")["rows"])
    src = stage0(1)["source"]
    assert t["operations"][0] == 8 and t["layers (parallel steps)"][0] == src.depth()  # GHZ(4): h, 3 cx, 4 measurements
    perf = call(sup, "performance", {**WF, "target": "sdk:fake_manila", "repeats": 2})
    items = kv(perf, "Stage s0: this configuration")
    assert items["peak Python allocations during one compile (KiB, tracemalloc)"] > 0
    lv = section(perf, "Stage s0: optimisation levels")["rows"]
    assert [r[0] for r in lv] == [0, 1, 2, 3] and all(r[5] > 0 for r in lv)
    assert any("Measured on" in s["title"] for s in perf["sections"])


def test_routing_comparison_lists_every_installed_method_and_each_is_equivalent(sup: Supervisor) -> None:
    from qaulium_sdk import passes

    rep = call(sup, "routing", {**WF, "target": "sdk:fake_manila", "level": "1"})
    rows = section(rep, "Stage s0: routing strategies")["rows"]
    names = [r[0] for r in rows]
    assert set(passes.routing_methods()) <= set(names)
    assert all(r[8] is True for r in rows if r[2] is not None)
    if passes.has_tket():
        assert any(r[1] == "pytket" for r in rows)
    lay = call(sup, "routing", {**WF, "target": "sdk:fake_manila", "axis": "layout"})
    assert {r[0] for r in section(lay, "Stage s0: layout strategies")["rows"]} >= set(passes.layout_methods())


def test_custom_pass_registers_runs_verified_persists_and_is_removed(sup: Supervisor) -> None:
    with pytest.raises(Exception, match="changed the operation"):
        call(sup, "register-pass", {"name": "bad", "code": BAD_PASS})
    with pytest.raises(Exception, match="run\\(circuit\\)"):
        call(sup, "register-pass", {"name": "nofn", "code": "x = 1"})
    rep = call(sup, "register-pass", {"name": "dedupe", "description": "cancel pairs", "code": GOOD_PASS})
    assert all(r[3] is True for r in section(rep, "Registered 'dedupe'")["rows"])
    listed = section(call(sup, "list-passes", {}), "Optimisation algorithms available")["rows"]
    assert {"dedupe", "cancel-adjacent-inverses", "merge-rotations"} <= {r[0] for r in listed}
    run = call(sup, "pass-harness", {**WF, "target": "sdk:fake_manila", "passes": "dedupe,Optimize1qGatesDecomposition"})
    assert kv(run, "Stage s0: result against the source")["same operation"] is True
    assert [r[0] for r in section(run, "Stage s0: each pass")["rows"]] == ["dedupe", "Optimize1qGatesDecomposition"]
    src = call(sup, "pass-harness", {**WF, "target": "sdk:fake_manila", "passes": "cancel-adjacent-inverses", "apply_to": "source"})
    assert kv(src, "Stage s0: equivalence")["same operation"] is True
    lab = call(sup, "lab", {**WF, "targets": "sdk:fake_manila", "levels": "1", "compilers": "qiskit"})
    assert "dedupe" in [r[0] for r in section(lab, "Optimisation algorithms")["rows"]]
    call(sup, "remove-pass", {"name": "dedupe"})
    assert "dedupe" not in {r[0] for r in section(call(sup, "list-passes", {}), "Optimisation algorithms available")["rows"]}
    with pytest.raises(Exception, match="no registered pass"):
        call(sup, "pass-harness", {**WF, "target": "sdk:fake_manila", "passes": "dedupe"})


def test_bundled_algorithms_do_what_they_say_and_keep_the_operation() -> None:
    from qiskit import QuantumCircuit

    import qaulium_sdk as sdk
    from qaulium_sdk import passes

    qc = QuantumCircuit(2)
    qc.h(0)
    qc.cx(0, 1)
    qc.cx(0, 1)
    qc.rz(0.25, 1)
    qc.rz(0.5, 1)
    qc.x(0)
    qc.x(0)
    a = passes._builtin_cancel_inverses(qc)
    assert [i.operation.name for i in a.data] == ["h", "rz", "rz"]
    b = passes._builtin_merge_rotations(a)
    assert [i.operation.name for i in b.data] == ["h", "rz"] and float(b.data[1].operation.params[0]) == pytest.approx(0.75)
    assert sdk.verify.equivalent(qc, b)["equivalent"] is True


def test_recommendations_cite_measured_evidence(sup: Supervisor) -> None:
    rep = call(sup, "recommend", {**WF, "target": "sdk:fake_manila", "level": "0"})
    rows = section(rep, "What the measurements suggest")["rows"]
    for r in rows:
        assert r[2], f"recommendation {r[0]!r} without evidence"
    # a star-shaped GHZ on a line at level 0 needs SWAPs, and the rule cites the measured count
    st = stage0(0)
    swaps = sum((p.get("added") or {}).get("swap", 0) for p in st["passes"])
    if swaps and swaps / max(1, sum(1 for i in st["source"].data if len(i.qubits) == 2)) >= 0.25:
        assert any(r[0] == "excessive SWAP insertion" and str(swaps) in r[2] for r in rows)
