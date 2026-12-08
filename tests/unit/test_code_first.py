"""Code first, in sync with the canvas (Phase 1.6 M5): the qstudio library, .qgraph.yaml, the CLI, sync."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import qstudio_cli.main as cli
from conftest import ROOT
from qstudio import VQC, ClassifierToOracle, Graph, Grover, Measure, edges, qgraph
from qstudio_api.main import app

client = TestClient(app)
TEMPLATES = sorted((ROOT / "templates/workflows").glob("*.qstudio.json"))


def canvas_doc(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def same(a: dict[str, Any], b: dict[str, Any]) -> None:
    """Equal as the canvas sees it: graph and layout (savedAt is a timestamp, not content).
    Edges are a set: the file groups them by kind, and their order means nothing."""
    ga, gb = dict(a["graph"]), dict(b["graph"])
    ga["edges"], gb["edges"] = sorted(ga["edges"], key=lambda e: e["id"]), sorted(gb["edges"], key=lambda e: e["id"])
    assert ga == gb
    assert {k: (round(v["x"], 2), round(v["y"], 2)) for k, v in (a.get("layout") or {}).items()} == {
        k: (v["x"], v["y"]) for k, v in (b.get("layout") or {}).items()
    }


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.name)
def test_canvas_file_canvas_gives_the_identical_graph(path: Path) -> None:
    doc = canvas_doc(path)
    back = qgraph.loads(qgraph.dumps(doc))
    same(doc, back)
    # And the text is stable: writing what was read gives the same file.
    assert qgraph.dumps(back) == qgraph.dumps(doc)


@pytest.mark.parametrize("path", TEMPLATES[:4], ids=lambda p: p.name)
def test_file_to_ir_is_deterministic(path: Path, tmp_path: Path) -> None:
    f = tmp_path / "g.qgraph.yaml"
    f.write_text(qgraph.dumps(canvas_doc(path)))
    a, b = Graph.load(f).build(), Graph.load(f).build()
    assert a["content_hash"] == b["content_hash"] and json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    # The same IR as the canvas's own document.
    assert a["content_hash"] == Graph.from_doc(canvas_doc(path)).build()["content_hash"]


def vqc_grover() -> Graph:
    g = Graph("VQC → Grover Bridge")
    vqc = g.add(VQC(n=4, dataset={"rule": "all_ones", "bits": [0, 1]}, max_iters=150), "vqc")
    c2o = g.add(ClassifierToOracle(n=4), "c2o")
    search = g.add(Grover(n=4), "search")
    m = g.add(Measure(), "m")  # its width comes from the wire, as on the canvas
    g.connect(vqc.weights, c2o.weights)
    g.connect(*edges.invoke(c2o.oracle, search.oracle))
    g.connect(c2o.num_solutions, search.num_solutions)
    g.connect(search.out, m["in"])
    return g


def test_a_graph_written_in_python_is_the_canvas_template() -> None:
    template = Graph.from_doc(canvas_doc(ROOT / "templates/workflows/vqc-grover.qstudio.json"))
    assert vqc_grover().build()["content_hash"] == template.build()["content_hash"]


def test_python_to_yaml_to_canvas_edit_to_yaml_is_a_clean_diff(tmp_path: Path) -> None:
    f = tmp_path / "vqc_grover.qgraph.yaml"
    vqc_grover().save(f)
    before = f.read_text()
    # What the canvas sends back after a user changes one parameter and moves one block.
    doc = qgraph.loads(before)
    doc["graph"]["nodes"][0]["params"]["max_iters"] = 200
    doc["layout"] = {"vqc": {"x": 0, "y": 40}, "c2o": {"x": 300, "y": 40}, "search": {"x": 580, "y": 40}, "m": {"x": 870, "y": 60}}
    first = qgraph.dumps(doc)
    doc["layout"]["c2o"] = {"x": 310, "y": 40}  # a move afterwards touches only the layout
    second = qgraph.dumps(doc)
    changed = [line for line in difflib.unified_diff(first.splitlines(), second.splitlines(), lineterm="", n=0) if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    assert changed == ["-  c2o: [300, 40]", "+  c2o: [310, 40]"]
    edit = [line for line in difflib.unified_diff(before.splitlines(), first.splitlines(), lineterm="", n=0) if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    # The parameter is one line; the rest is the layout section appended at the end.
    assert "-      max_iters: 150" in edit and "+      max_iters: 200" in edit
    assert all(line.startswith(("-      max_iters", "+      max_iters", "+layout:", "+  ")) for line in edit), edit


def test_the_python_library_runs_and_verifies_locally() -> None:
    g = Graph("grover")
    s = g.add(Grover(n=3, marked=["101"]), "search")
    m = g.add(Measure(n=3), "m")
    g.connect(s.out, m["in"])
    assert g.validate()["ok"]
    counts = g.run(backend="menos", shots=2000, seed=5)["stages"][0]["outputs"]["m.counts"]
    assert max(counts, key=counts.get) == "101"
    oracle = Graph("oracle")
    oracle.add(ClassifierToOracle(n=2), "unused")  # not verified: no spec for it
    from qstudio import CircuitBlock

    block = oracle.add(CircuitBlock(num_qubits=2, ops=[{"op": "cz", "q": [0, 1]}]), "mark11")
    oracle.expect(block, {"kind": "truth_table", "marked": ["11"]})
    assert oracle.verify() == {"mark11": pytest.approx(oracle.verify()["mark11"])} and oracle.verify()["mark11"]["passed"]
    with pytest.raises(KeyError, match="no port"):
        s["nope"]


# -- the CLI on local files ----------------------------------------------------------------------
def write_graph(tmp_path: Path, verify: dict[str, Any] | None = None) -> Path:
    g = Graph("cli")
    block = g.add(__import__("qstudio").CircuitBlock(num_qubits=2, ops=[{"op": "cz", "q": [0, 1]}]), "oracle")
    search = g.add(Grover(n=2), "search")
    m = g.add(Measure(n=2), "m")
    g.connect(block.unitary, search.oracle)
    g.connect(search.out, m["in"])
    if verify:
        g.specs = verify
    return g.save(tmp_path / "cli.qgraph.yaml")


def test_cli_validate_build_run_verify_on_local_files(tmp_path: Path) -> None:
    run = CliRunner()
    f = write_graph(tmp_path, {"oracle": {"kind": "truth_table", "marked": ["11"]}})
    r = run.invoke(cli.app, ["validate", str(f)])
    assert r.exit_code == 0 and "valid" in r.output, r.output
    r = run.invoke(cli.app, ["build", str(f), "-o", str(tmp_path / "ir.json")])
    assert r.exit_code == 0 and "qstudio-ir/" in r.output
    r = run.invoke(cli.app, ["run", str(f), "--shots", "1000"])
    assert r.exit_code == 0 and "m.counts" in r.output and '"11": 1000' in r.output, r.output
    r = run.invoke(cli.app, ["verify", str(f)])
    assert r.exit_code == 0 and "verified  oracle" in r.output
    bad = write_graph(tmp_path, {"oracle": {"kind": "truth_table", "marked": ["01"]}})
    r = run.invoke(cli.app, ["verify", str(bad)])
    assert r.exit_code == 1 and "FAILED    oracle" in r.output
    broken = tmp_path / "broken.qgraph.yaml"
    broken.write_text("nodes:\n  a: {type: grover}\nedges:\n  dataflow: [a.out -> b.in]\n")
    r = run.invoke(cli.app, ["validate", str(broken)])
    assert r.exit_code == 1 and "unknown node 'b'" in r.output


# -- workflow documents and sync -------------------------------------------------------------------
def test_workflow_documents_detect_conflicts_and_keep_verify_specs() -> None:
    doc = qgraph.loads(qgraph.dumps(vqc_grover().to_doc()))
    doc["verify"] = {"c2o": {"kind": "truth_table", "marked": []}}
    created = client.post("/workflows", json={"doc": doc, "source": "vqc.qgraph.yaml"}).json()
    wid = created["id"]
    canvas_doc = {k: v for k, v in doc.items() if k != "verify"}  # the canvas does not send specs
    saved = client.put(f"/workflows/{wid}", json={"doc": canvas_doc, "base_version": 1}).json()
    assert saved["version"] == 2 and saved["doc"]["verify"] == doc["verify"]
    stale = client.put(f"/workflows/{wid}", json={"doc": canvas_doc, "base_version": 1})
    assert stale.status_code == 409 and stale.json()["detail"]["current"]["version"] == 2
    with client.websocket_connect(f"/workflows/{wid}/watch") as ws:
        assert ws.receive_json()["version"] == 2


def test_sync_pushes_file_edits_and_pulls_canvas_edits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_CLI_CONFIG", str(tmp_path / "cli.json"))
    monkeypatch.setattr(cli, "make_client", lambda: TestClient(app))
    cli.save({"url": "http://testserver"})
    f = tmp_path / "g.qgraph.yaml"
    vqc_grover().save(f)
    run = CliRunner()
    r = run.invoke(cli.app, ["sync", str(f), "--once"])
    assert r.exit_code == 0 and "is now workflow" in r.output, r.output
    wid = json.loads((tmp_path / ".qstudio" / "sync.json").read_text())["g.qgraph.yaml"]["workflow"]
    # The canvas edits it…
    server = client.get(f"/workflows/{wid}").json()
    edited = json.loads(json.dumps(server["doc"]))
    edited["graph"]["nodes"][0]["params"]["max_iters"] = 77
    client.put(f"/workflows/{wid}", json={"doc": edited, "base_version": server["version"]})
    r = run.invoke(cli.app, ["sync", str(f), "--once"])
    assert "pulled version 2" in r.output and "max_iters: 77" in f.read_text()
    # …then the file changes between runs: the next sync pushes it (the last synced text is remembered).
    f.write_text(f.read_text().replace("max_iters: 77", "max_iters: 88"))
    r = run.invoke(cli.app, ["sync", str(f), "--once"])
    assert "pushed" in r.output and "version 3" in r.output, r.output
    assert client.get(f"/workflows/{wid}").json()["doc"]["graph"]["nodes"][0]["params"]["max_iters"] == 88
    # Both sides changed: the canvas wins, the file edit is kept beside it.
    server = client.get(f"/workflows/{wid}").json()
    client.put(f"/workflows/{wid}", json={"doc": server["doc"] | {"name": "renamed on the canvas"}, "base_version": server["version"]})
    f.write_text(f.read_text().replace("max_iters: 88", "max_iters: 99"))
    r = run.invoke(cli.app, ["sync", str(f), "--once"])
    assert "conflict" in r.output and (tmp_path / "g.conflict.qgraph.yaml").read_text().count("max_iters: 99") == 1
    assert "max_iters: 88" in f.read_text()
