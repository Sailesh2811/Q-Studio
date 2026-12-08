"""The extension SDK's data model: target descriptions (QTD v1) and execution graphs (QEG v1), from real data."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api import qeg, qtd
from qstudio_api.main import app

ROOT = Path(__file__).resolve().parents[2]
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
client = TestClient(app)


def wait(run_id: str, timeout: float = 120) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        rec = client.get(f"/runs/{run_id}").json()
        if rec["status"] in ("succeeded", "failed"):
            return rec
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


# -- QTD --------------------------------------------------------------------------------------------------------


def test_every_listed_target_describes_itself_validly() -> None:
    listed = client.get("/v1/targets").json()
    ids = {t["id"] for t in listed}
    assert "backend:menos" in ids
    for tid in [t["id"] for t in listed if t["id"].startswith("backend:")] + ["sdk:fake_manila"]:
        doc = client.get(f"/v1/targets/{tid}").json()
        qtd.validate(doc)
        assert doc["id"] == tid and doc["source"]["kind"] and isinstance(doc["unavailable"], list)


def test_menos_instructions_come_from_its_compile_basis_and_qiskit() -> None:
    from qstudio_exec.menos_backend import MENOS_BASIS

    doc = qtd.get("backend:menos")
    assert doc["source"]["kind"] == "menos" and doc["kind"] == "simulator" and doc["qubits"]["count"] is None
    assert [i["name"] for i in doc["instructions"]] == list(MENOS_BASIS)
    cx = next(i for i in doc["instructions"] if i["name"] == "cx")
    rz = next(i for i in doc["instructions"] if i["name"] == "rz")
    assert (cx["arity"], cx["parameters"], rz["arity"], rz["parameters"]) == (2, 0, 1, 1)
    assert doc["capabilities"]["statevector"] is True and doc["connectivity"]["all_to_all"] is True
    # MENOS itself runs only static circuits (qstudio_exec.menos_backend.unsupported); the route's Aer fallback is not MENOS.
    assert doc["capabilities"]["mid_circuit_measure"] is False and any("Aer" in n for n in doc["notes"])
    assert any("calibration" in u for u in doc["unavailable"])


def test_an_sdk_snapshot_carries_its_calibration_and_says_what_it_is() -> None:
    from qstudio_middleware.profiles import from_backend
    from qiskit_ibm_runtime.fake_provider import FakeManilaV2

    doc = qtd.get("sdk:fake_manila")
    profile = from_backend(FakeManilaV2())
    assert doc["source"] == {**doc["source"], "kind": "sdk-snapshot", "calibration_ref": profile.content_hash}
    assert doc["qubits"]["count"] == 5 and sorted(map(tuple, doc["connectivity"]["directed_edges"])) == sorted(map(tuple, profile.coupling_map))
    cx = next(i for i in doc["instructions"] if i["name"] == "cx")
    gate = next(g for g in profile.gates if g.name == "cx")
    assert {"qubits": list(gate.qubits), "duration_s": gate.duration, "error": gate.error} in cx["per_qubits"]
    assert doc["capabilities"]["available"] is False and "does not run jobs" in doc["capabilities"]["unavailable_reason"]


def test_importing_a_target_validates_and_keeps_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qtd, "_data_dir", lambda: tmp_path / "targets")
    mine = {
        "qtd": "qaulium-qtd/v1", "id": "user:x", "name": "line3", "kind": "hardware",
        "source": {"kind": "user-imported", "detail": "drawn from a paper's figure"},
        "qubits": {"count": 4}, "connectivity": {"all_to_all": False, "directed_edges": [[0, 1], [1, 2], [2, 3]]},
        "instructions": [qtd.instruction("cx"), qtd.instruction("rz"), qtd.instruction("sx"), qtd.instruction("measure")],
        "capabilities": {}, "unavailable": ["calibration: none supplied"],
    }
    assert client.post("/v1/targets", json=mine).json()["id"] == "user:line3"
    assert client.get("/v1/targets/user:line3").json()["connectivity"]["directed_edges"] == [[0, 1], [1, 2], [2, 3]]
    bad = client.post("/v1/targets", json={**mine, "name": "bad", "qubits": {"count": -1}})
    assert bad.status_code == 422 and "qubits/count" in bad.json()["detail"]["message"]
    assert client.post("/v1/targets", json={**mine, "name": "../escape"}).status_code == 422
    # A compile observed against it routes onto the line.
    obs = qeg.observe(GHZ, "user:line3")
    assert obs["stages"][0]["compiled"]["metrics"]["gate_counts"].keys() <= {"cx", "rz", "sx", "measure", "swap", "barrier"}
    # Too narrow a target is refused with the reason, not a crash.
    client.post("/v1/targets", json={**mine, "name": "line2", "qubits": {"count": 2}, "connectivity": {"all_to_all": False, "directed_edges": [[0, 1]]}})
    narrow = client.post("/v1/qeg/observe", json={"graph": GHZ, "target": "user:line2"})
    assert narrow.status_code == 422 and "greater than maximum" in narrow.json()["detail"]["message"]
    assert client.delete("/v1/targets/user:line3").json() == {"removed": "user:line3"}
    assert client.delete("/v1/targets/backend:menos").status_code == 409


# -- QEG --------------------------------------------------------------------------------------------------------


def test_a_runs_qeg_is_its_stored_record() -> None:
    started = client.post("/runs", json={"graph": GHZ, "backends": ["menos"], "use_cache": False})
    assert started.status_code == 200, started.text
    rec = wait(started.json()["run_id"])
    assert rec["status"] == "succeeded"
    doc = client.get(f"/v1/runs/{rec['id']}/qeg").json()
    qeg.validate(doc)
    st = next(s for s in doc["stages"] if s["engine"] == "quantum")
    art = next(s for s in rec["result"]["stages"] if s["id"] == st["id"])["artifact"]
    assert st["compiled"]["qasm3"] == art["qasm3"] and st["compiled"]["metrics"]["gate_counts"] == art["gate_counts"]
    passes = st["compile"]["passes"]
    assert passes and passes[-1]["gate_counts"] == art["gate_counts"]  # the last pass's circuit is the compiled one
    assert st["results"]["probabilities"] or st["results"]["outputs"]
    assert doc["run"]["status"] == "succeeded" and doc["events"]


def test_observing_a_compile_links_nodes_to_ir_operations_and_records_each_change() -> None:
    doc = client.post("/v1/qeg/observe", json={"graph": GHZ, "target": "sdk:fake_manila"}).json()
    qeg.validate(doc)
    st = doc["stages"][0]
    spans = {s["node"]: (s["first"], s["end"]) for s in st["source_spans"]}
    ops = st["ir_operations"]["ops"]
    assert set(spans) == set(st["nodes"]) and max(e for _, e in spans.values()) == len(ops)
    assert all(op["op"] == "measure" for op in ops[slice(*spans[[n for n in spans if ops[spans[n][0]]["op"] == "measure"][0]])])
    changed = [p for p in st["compile"]["passes"] if p["added"] or p["removed"]]
    assert changed and all("snapshot" in p for p in changed if p["kind"] == "transformation")
    assert set(st["compiled"]["metrics"]["gate_counts"]) <= {"cx", "rz", "sx", "x", "measure", "id", "ecr", "reset", "delay", "barrier"}
    assert any("provenance" in u for u in doc["unavailable"])


def test_observe_refuses_what_it_cannot_describe() -> None:
    r = client.post("/v1/qeg/observe", json={"graph": GHZ, "target": "nowhere:x"})
    assert r.status_code == 422
    r = client.post("/v1/qeg/observe", json={"graph": {"nodes": [{"id": "x", "type": "no.such.node"}], "edges": []}, "target": "backend:menos"})
    assert r.status_code == 422 and "does not build" in r.json()["detail"]["message"]
