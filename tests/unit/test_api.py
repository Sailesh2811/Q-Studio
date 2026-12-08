from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app

client = TestClient(app)


def test_health_and_catalogue() -> None:
    assert client.get("/health").json()["build_factory"] == "python"
    ids = {m["id"] for m in client.get("/nodes").json()}
    assert {"grover", "circuit_block", "measure", "composite"} <= ids
    assert client.get("/ports/compat").json()["matrix"]["Counts"]["QReg"]["ok"] is False
    names = {b["name"] for b in client.get("/backends").json()}
    assert {"aer_statevector", "aer_shots", "aer_noisy"} <= names


def test_validate_reports_invalid_connection() -> None:
    graph = {
        "nodes": [{"id": "a", "type": "state_prep", "params": {"n": 2}}, {"id": "m", "type": "measure"}, {"id": "q", "type": "qft"}],
        "edges": [
            {"id": "e1", "source": "a", "sourcePort": "out", "target": "m", "targetPort": "in"},
            {"id": "e2", "source": "m", "sourcePort": "counts", "target": "q", "targetPort": "in"},
        ],
    }
    body = client.post("/graphs/validate", json={"graph": graph}).json()
    assert body["ok"] is False
    (err,) = body["errors"]
    assert err["edge"] == "e2" and "Counts is a measured classical result" in err["message"]


def test_build_and_compile(graph: Any) -> None:
    ir = client.post("/graphs/build", json={"graph": graph("two_stage_bridge")}).json()["ir"]
    assert ir["schema"] == "qstudio-ir/v0.4"
    comp = client.post("/graphs/compile", json={"graph": graph("two_stage_bridge"), "backends": ["aer_shots"]}).json()
    s0, s1 = comp["stages"]
    assert "OPENQASM 3" in s0["qasm3"] and "QuantumCircuit" in s0["python"]
    assert "upstream" in s1["note"]


def test_build_422_on_errors() -> None:
    r = client.post("/graphs/build", json={"graph": {"nodes": [{"id": "x", "type": "nope"}], "edges": []}})
    assert r.status_code == 422


@pytest.mark.slow
def test_run_and_stream_log(graph: Any) -> None:
    run_id = client.post("/runs", json={"graph": graph("two_stage_bridge"), "backends": ["aer_shots"], "no_cache": True}).json()["run_id"]
    with client.websocket_connect(f"/runs/{run_id}/log") as ws:
        events = []
        while True:
            e = ws.receive_json()
            events.append(e)
            if e["type"] == "status":
                break
    assert events[-1]["status"] == "succeeded"
    types = [e["type"] for e in events]
    assert types.index("boundary") > types.index("stage_end")  # s1's boundary after s0 finished
    for _ in range(50):
        rec = client.get(f"/runs/{run_id}").json()
        if rec["status"] == "succeeded":
            break
        time.sleep(0.05)
    assert rec["result"]["stages"][1]["artifact"]["qasm3"].startswith("OPENQASM 3")


def test_qasm_parse_endpoint() -> None:
    src = 'OPENQASM 3.0; include "stdgates.inc"; qubit[2] q; h q[0]; cx q[0], q[1];'
    body = client.post("/qasm/parse", json={"source": src}).json()
    assert body["num_qubits"] == 2 and [o["op"] for o in body["ops"]] == ["h", "cx"]
    assert client.post("/qasm/parse", json={"source": "garbage"}).status_code == 422


def test_node_code_for_one_block(graph: Any) -> None:
    body = client.post("/graphs/node-code", json={"graph": graph("grover_builtin"), "node": "search"}).json()
    (sec,) = body["sections"]
    assert not body["isolated"] and sec["num_qubits"] == 3
    assert sec["qasm3"].startswith("OPENQASM 3") and "QuantumCircuit" in sec["python"]
    assert "measure" not in sec["qasm3"]  # only this block, not the Measure after it


def test_node_code_composite_and_late_bound(graph: Any) -> None:
    comp = client.post("/graphs/node-code", json={"graph": graph("nested_composites"), "node": "diff"}).json()
    assert [s["path"] for s in comp["sections"]] == ["diff/core/blk"]
    late = client.post("/graphs/node-code", json={"graph": graph("two_stage_bridge"), "node": "bridge"}).json()
    assert "earlier stage" in late["sections"][0]["note"]
    # Grover itself still renders; its late-bound oracle is a placeholder gate.
    search = client.post("/graphs/node-code", json={"graph": graph("two_stage_bridge"), "node": "search"}).json()
    (sec,) = search["sections"]
    assert sec["placeholders"] == ["oracle"] and sec["num_qubits"] == 3 and "note_inline" in sec


def test_node_code_for_a_classical_block_shows_its_python() -> None:
    import json
    from pathlib import Path

    doc = json.loads((Path(__file__).parents[2] / "templates/workflows/mp-lid-driven-cavity.qstudio.json").read_text())
    node = next(n["id"] for n in doc["graph"]["nodes"] if n["type"] == "field_metrics")
    (sec,) = client.post("/graphs/node-code", json={"graph": doc["graph"], "node": node}).json()["sections"]
    assert "no circuit" in sec["note"] and "qasm3" not in sec
    assert sec["python"].startswith("FieldMetrics(") and "lid_driven_cavity" in sec["python"]
    assert sec["implementation"]["name"].endswith(".run_classical") and "def run_classical" in sec["implementation"]["source"]


def test_node_code_falls_back_to_isolated_block() -> None:
    g = {"nodes": [{"id": "q", "type": "qft", "params": {"n": 2}}, {"id": "bad", "type": "nope"}], "edges": []}
    body = client.post("/graphs/node-code", json={"graph": g, "node": "q"}).json()
    assert body["isolated"] and body["sections"][0]["num_qubits"] == 2
    missing = client.post("/graphs/node-code", json={"graph": g, "node": "zzz"}).json()
    assert missing["errors"][0]["code"] == "unknown_node"


def test_node_code_for_feedforward_blocks(graph: Any) -> None:
    """Regression: a Conditional reads a register another block measures; its code view crashed (500)."""
    g = graph("dynamic_feedforward")
    cond = client.post("/graphs/node-code", json={"graph": g, "node": "cond"})
    assert cond.status_code == 200
    (sec,) = cond.json()["sections"]
    assert "if (" in sec["qasm3"] and "feed-forward" in sec["note_dynamic"]
    mid = client.post("/graphs/node-code", json={"graph": g, "node": "mid"}).json()["sections"][0]
    assert "measure" in mid["qasm3"]
