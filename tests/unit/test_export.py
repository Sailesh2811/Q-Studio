"""Acceptance criterion 10: exports to Qiskit, PennyLane, OpenQASM 3 and
Jupyter produce files that run on their own and give the platform's results."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api.main import app

client = TestClient(app)
TEMPLATES = ROOT / "templates" / "workflows"


def graph(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "tests" / "fixtures" / "graphs" / f"{name}.json").read_text())


def run(g: dict[str, Any], backend: str) -> dict[str, Any]:
    run_id = client.post("/runs", json={"graph": g, "backends": [backend]}).json()["run_id"]
    for _ in range(1200):
        rec = client.get(f"/runs/{run_id}").json()
        if rec["status"] in ("succeeded", "failed"):
            assert rec["status"] == "succeeded", rec["error"]
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def export(g: dict[str, Any], fmt: str, run_id: str | None = None) -> Any:
    return client.post("/graphs/export", json={"graph": g, "format": fmt, "name": "Test flow", "run_id": run_id})


def execute(source: str, tmp_path: Path, name: str = "export.py") -> dict[str, Any]:
    path = tmp_path / name
    path.write_text(source)
    proc = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def stage_counts(rec: dict[str, Any], stage: str) -> dict[str, int]:
    """The platform's counts for a stage's single measurement register."""
    (counts,) = [v for k, v in rec["result"]["stages"][int(stage[1:])]["outputs"].items() if k.endswith(".counts")]
    return counts


def tvd(p: dict[str, int], q: dict[str, int]) -> float:
    sp, sq = sum(p.values()), sum(q.values())
    return 0.5 * sum(abs(p.get(k, 0) / sp - q.get(k, 0) / sq) for k in set(p) | set(q))


def only_register(stage_out: dict[str, dict[str, int]]) -> dict[str, int]:
    (counts,) = stage_out.values()
    return counts


def test_qiskit_script_reproduces_the_platform_exactly(tmp_path: Path) -> None:
    g = graph("grover_builtin")
    platform = run(g, "aer_shots")
    (file,) = export(g, "qiskit").json()["files"]
    assert file["filename"] == "test-flow_qiskit.py"
    out = execute(file["content"], tmp_path)
    assert only_register(out["s0"]) == stage_counts(platform, "s0")


def test_later_stages_need_a_run_then_use_its_results(tmp_path: Path) -> None:
    g = graph("two_stage_bridge")
    res = export(g, "qiskit")
    assert res.status_code == 422 and "Run the workflow first" in res.json()["detail"]["errors"][0]["message"]
    platform = run(g, "aer_shots")
    (file,) = export(g, "qiskit", platform["id"]).json()["files"]
    out = execute(file["content"], tmp_path)
    assert only_register(out["s0"]) == stage_counts(platform, "s0")
    assert only_register(out["s1"]) == stage_counts(platform, "s1")


def test_export_rejects_a_run_of_another_graph() -> None:
    other = run(graph("grover_builtin"), "aer_shots")
    assert export(graph("two_stage_bridge"), "qiskit", other["id"]).status_code == 409


def test_pennylane_script_runs_and_matches(tmp_path: Path) -> None:
    g = graph("grover_builtin")
    platform = run(g, "pennylane_default")
    (file,) = export(g, "pennylane").json()["files"]
    out = execute(file["content"], tmp_path)
    assert tvd(only_register(out["s0"]), stage_counts(platform, "s0")) < 0.05


def test_qasm3_files_load_and_match(tmp_path: Path) -> None:
    from qiskit import qasm3, transpile
    from qiskit_aer import AerSimulator

    g = graph("two_stage_bridge")
    platform = run(g, "aer_shots")
    files = export(g, "qasm3", platform["id"]).json()["files"]
    assert [f["filename"] for f in files] == ["test-flow-s0.qasm", "test-flow-s1.qasm"]
    for f in files:
        assert "OPENQASM 3" in f["content"]
        qc = qasm3.loads(f["content"])
        sim = AerSimulator(seed_simulator=7)
        counts = sim.run(transpile(qc, sim), shots=4096).result().get_counts()
        assert tvd(counts, stage_counts(platform, f["filename"][-7:-5])) < 0.05


def test_notebook_is_valid_and_runs(tmp_path: Path) -> None:
    g = graph("grover_builtin")
    platform = run(g, "aer_shots")
    (file,) = export(g, "notebook").json()["files"]
    nb = json.loads(file["content"])
    assert nb["nbformat"] == 4 and {c["cell_type"] for c in nb["cells"]} == {"markdown", "code"}
    code = "\n\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
    out = execute(code, tmp_path, "notebook.py")
    assert only_register(out["s0"]) == stage_counts(platform, "s0")


@pytest.mark.slow
def test_trained_template_exports_its_circuit(tmp_path: Path) -> None:
    """VQC → Grover: training is not exported, its classifier oracle is."""
    g = json.loads((TEMPLATES / "vqc-grover.qstudio.json").read_text())["graph"]
    platform = run(g, "aer_shots")
    (file,) = export(g, "qiskit", platform["id"]).json()["files"]
    assert "ran in Qaulium Studio" in file["content"]
    out = execute(file["content"], tmp_path)
    (sid,) = out
    assert only_register(out[sid]) == stage_counts(platform, sid)


def test_unknown_format() -> None:
    res = export(graph("grover_builtin"), "docx")
    assert res.status_code == 422 and "Unknown format" in res.json()["detail"]["errors"][0]["message"]
