"""Phase 1.8 A-M3: the artifact store. Auto-save with lineage, re-run exactly,
cached runs, incomplete runs and checkpoint resume, retention, quota, tenancy
and secret redaction."""

from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api.artifacts import Artifacts, hooks
from qstudio_api.blobs import Blobs
from qstudio_api.jobs import LocalJobs
from qstudio_api.main import app, artifacts
from qstudio_api.objects import LocalObjectStore
from qstudio_api.runs import RunService
from qstudio_api.store import SqliteStore
from qstudio_build import get_build_factory
from qstudio_exec import RunConfig

client = TestClient(app)
GROVER = json.loads((ROOT / "tests" / "fixtures" / "graphs" / "grover_builtin.json").read_text())
H2 = json.loads((ROOT / "templates/workflows/vqe-h2.qstudio.json").read_text())["graph"]


def wait(run_id: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    for _ in range(2400):
        rec = client.get(f"/runs/{run_id}", headers=headers or {}).json()
        if rec["status"] in ("succeeded", "failed", "cancelled"):
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def run(graph: dict[str, Any], seed: int = 4, workflow: str | None = None, headers: dict[str, str] | None = None, **extra: Any) -> dict[str, Any]:
    body = {"graph": graph, "backends": ["menos"], "conditions": {"menos": {"seed": seed}}, "workflow": {"id": workflow or f"wf-{time.time_ns()}", "name": "Test workflow"}, **extra}
    r = client.post("/runs", json=body, headers=headers or {})
    assert r.status_code == 200, r.text
    return wait(r.json()["run_id"], headers)


def arts(run_id: str, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
    return client.get("/v1/artifacts", params={"run_id": run_id}, headers=headers or {}).json()["items"]


def by_kind(items: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [a for a in items if a["kind"] == kind]


# -- auto-save and lineage -----------------------------------------------------------------------------


def test_a_run_saves_counts_plots_code_ir_and_a_report_with_lineage() -> None:
    rec = run(GROVER, seed=21)
    assert rec["status"] == "succeeded"
    assert any("Saved" in e.get("message", "") and "artifact" in e["message"] for e in rec["events"])
    items = arts(rec["id"])
    kinds = {a["kind"] for a in items}
    assert {"counts", "probabilities", "plot", "plot_data", "code", "ir", "report"} <= kinds
    counts = by_kind(items, "counts")[0]
    stored = json.loads(client.get(f"/v1/artifacts/{counts['id']}/content").content)
    terminal = next(t["value"] for t in rec["result"]["results"] if t["kind"] == "Counts")
    assert stored == terminal and counts["complete"] and counts["node"] == "readout"
    plot = by_kind(items, "plot")[0]
    svg = client.get(f"/v1/artifacts/{plot['id']}/content")
    root = ET.fromstring(svg.content)
    assert root.tag.endswith("svg") and svg.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in svg.headers["content-security-policy"]
    names = {a["name"] for a in by_kind(items, "code")}
    assert any("OpenQASM 3" in n for n in names) and any("Qiskit script" in n for n in names) and any("PennyLane script" in n for n in names)
    lineage = client.get(f"/v1/artifacts/{counts['id']}/lineage").json()["lineage"]
    assert lineage["run"] == rec["id"] and lineage["ir_hash"] == rec["ir_hash"] and lineage["graph_hash"] == rec["graph_hash"]
    assert lineage["node"] == "readout" and lineage["backend"] == "menos" and lineage["seeds"] == {"menos": 21}
    assert lineage["versions"]["qiskit"] and lineage["ir_schema"] == "qstudio-ir/v0.4"
    assert lineage["stage_conditions"]["s0"]["seed"] == 21 and lineage["stage_conditions"]["s0"]["shots"] > 0
    report = json.loads(client.get(f"/v1/artifacts/{by_kind(items, 'report')[0]['id']}/content").content)
    assert report["status"] == "succeeded"
    if report["stages"][0].get("menos") is not None:
        assert report["stages"][0]["menos"]["winner"]["winner"] is True
    assert any("statevector: not saved" in n for n in report["notes"])


def test_re_run_exactly_from_an_artifact_reproduces_its_bytes() -> None:
    rec = run(GROVER, seed=33)
    # Without a seed of its own, a run records the seed its backend used.
    unseeded = wait(client.post("/runs", json={"graph": GROVER, "backends": ["menos"], "no_cache": True}).json()["run_id"])
    seeds = client.get(f"/v1/artifacts/{arts(unseeded['id'])[0]['id']}/lineage").json()["lineage"]["seeds"]
    assert isinstance(seeds.get("menos"), int)
    counts = by_kind(arts(rec["id"]), "counts")[0]
    again = client.post(f"/v1/artifacts/{counts['id']}/rerun").json()
    new = wait(again["run_id"])
    assert new["rerun_of"] == rec["id"] and not new.get("cached_from")
    check = client.get(f"/v1/artifacts/{counts['id']}/reproduced", params={"run_id": new["id"]}).json()
    assert check["match"] is True and check["artifact"]["sha256"] == counts["sha256"] and check["artifact"]["id"] != counts["id"]


def test_a_cached_run_references_the_original_artifacts_and_stores_nothing() -> None:
    first = run(GROVER, seed=47)
    originals = {a["name"]: a for a in arts(first["id"])}
    before = artifacts.stored_bytes("local")
    second = run(GROVER, seed=47)
    assert second["cached_from"] == first["id"]
    copies = arts(second["id"])
    assert {a["name"] for a in copies} == set(originals)
    for c in copies:
        assert c["cached_from"] == originals[c["name"]]["id"] and c["sha256"] == originals[c["name"]]["sha256"]
    assert artifacts.stored_bytes("local") == before
    deps = client.get(f"/v1/artifacts/{originals['readout.counts counts']['id']}").json()["dependents"]
    assert any(d["relation"] == "cached_copy" for d in deps)


def test_compare_two_runs_counts() -> None:
    a = by_kind(arts(run(GROVER, seed=61)["id"]), "counts")[0]
    b = by_kind(arts(run(GROVER, seed=62)["id"]), "counts")[0]
    diff = client.get(f"/v1/artifacts/{a['id']}/compare/{b['id']}").json()
    assert diff["diff"]["type"] == "distribution" and 0 <= diff["diff"]["total_variation"] <= 1
    assert diff["identical"] is (a["sha256"] == b["sha256"])


def test_save_to_artifacts_names_tags_and_formats_a_value() -> None:
    g = json.loads(json.dumps(GROVER))
    g["nodes"].append({"id": "keep", "type": "save_artifact", "params": {"name": "search results", "tags": ["paper"], "format": "csv"}})
    g["edges"].append({"source": "readout", "sourcePort": "counts", "target": "keep", "targetPort": "value"})
    rec = run(g, seed=5)
    saved = by_kind(arts(rec["id"]), "saved")
    assert len(saved) == 1 and saved[0]["name"] == "search results" and saved[0]["format"] == "csv" and "paper" in saved[0]["tags"]
    text = client.get(f"/v1/artifacts/{saved[0]['id']}/content").text
    assert text.splitlines()[0] == "outcome,count"
    assert client.get("/v1/artifacts", params={"tag": "paper"}).json()["total"] >= 1


# -- incomplete runs and checkpoints -------------------------------------------------------------------


class CancellingJobs(LocalJobs):
    """Cancels a loop at its ``at``-th iteration (the loop asks ``paused()`` once per iteration)."""

    def __init__(self, at: int) -> None:
        super().__init__(workers=1)
        self.at, self.asked, self.armed = at, 0, True

    def paused(self, run_id: str) -> bool:
        self.asked += 1
        if self.armed and self.asked >= self.at:
            self.armed = False
            self.cancel(run_id)
        return super().paused(run_id)


def test_a_cancelled_loop_keeps_an_incomplete_checkpoint_artifact_and_resumes_from_it(tmp_path: Path) -> None:
    store = SqliteStore(str(tmp_path / "runs.db"))
    objects = LocalObjectStore(str(tmp_path / "objects"))
    runs = RunService(store, CancellingJobs(at=10), objects)
    arts_store = Artifacts(store, Blobs(objects, store), lambda org: {"max_upload": None, "storage_limit": None, "stored": 0})
    runs.on_finished, runs.on_cached = hooks(arts_store)
    graph = json.loads(json.dumps(H2))
    graph["nodes"][0]["params"].update(optimizer="spsa", max_iters=30)
    ir = get_build_factory().build(graph)
    run_id = runs.start(ir, RunConfig(backends=["menos"]), graph=graph, use_cache=False, workflow={"id": "wf-loop", "name": "H2"})
    cancelled = runs.wait(run_id)
    assert cancelled["status"] == "cancelled"
    items = arts_store.list("local", run_id=run_id)["items"]
    assert items and all(not a["complete"] for a in items)
    ckpt = next(a for a in items if a["kind"] == "checkpoint")
    report = next(a for a in items if a["kind"] == "report")
    assert json.loads(arts_store.content("local", report["id"])[1])["status"] == "cancelled"
    state = json.loads(arts_store.content("local", ckpt["id"])[1])
    assert state["stage"] == "s0" and state["state"]["it"] >= 10
    resumed = runs.wait(runs.start(ir, RunConfig(backends=["menos"]), graph=graph, use_cache=False, checkpoint={state["stage"]: state["state"]}))
    assert resumed["status"] == "succeeded"
    first = next(e for e in resumed["events"] if e["type"] == "iteration")
    assert first["i"] == state["state"]["it"] + 1  # continued from the checkpoint, not from scratch
    done = arts_store.list("local", run_id=resumed["id"])["items"]
    assert done and all(a["complete"] for a in done) and not any(a["kind"] == "checkpoint" for a in done)


def test_a_failed_run_keeps_what_finished_marked_incomplete(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.csv as pacsv

    from qstudio_api.main import datasets

    path = tmp_path / "holes.csv"
    # Every other value missing: the training split surely has some.
    pacsv.write_csv(pa.table({"a": [None if i % 2 else float(i) for i in range(20)], "b": [float(i * i) for i in range(20)], "y": ["p", "q"] * 10}), path)
    ds = datasets.ingest("local", "local", path, path.name, name=f"holes-{time.time_ns()}")["dataset"]["id"]
    g = {
        "schema": "qstudio-graph/v0.3",
        "name": "fails",
        "nodes": [
            {"id": "d", "type": "dataset", "params": {"dataset_id": ds, "version": 1, "label": "y", "split": {"train": 0.6, "val": 0.2, "test": 0.2, "stratify": False, "seed": 0}}},
            {"id": "p", "type": "pca", "params": {"n_components": 1}},
        ],
        "edges": [{"source": "d", "sourcePort": "data", "target": "p", "targetPort": "data"}],
    }
    rec = run(g)
    assert rec["status"] == "failed" and "Impute" in rec["error"]
    items = arts(rec["id"])
    assert items and not any(a["complete"] for a in items)
    assert any(a["node"] == "d" and a["port"] == "info" for a in items)  # the Dataset stage finished
    lineage = client.get(f"/v1/artifacts/{items[0]['id']}/lineage").json()["lineage"]
    assert lineage["datasets"][0]["dataset_id"] == ds and lineage["datasets"][0]["sha256"]


# -- deleting, retention, quota -------------------------------------------------------------------------


def test_delete_shows_dependents_first_and_frees_unused_bytes() -> None:
    rec = run(GROVER, seed=71)
    model = by_kind(arts(rec["id"]), "ir")[0]
    artifacts.add_ref("local", model["id"], "deployment", "dep-123", "deploys")
    r = client.delete(f"/v1/artifacts/{model['id']}")
    assert r.status_code == 409 and r.json()["detail"]["dependents"][0]["ref_id"] == "dep-123"
    gone = client.delete(f"/v1/artifacts/{model['id']}", params={"confirm": True}).json()
    assert gone["deleted"] == [model["id"]]
    assert client.get(f"/v1/artifacts/{model['id']}").status_code == 404


def test_retention_keeps_the_last_n_versions_and_never_what_is_depended_on() -> None:
    wf = f"wf-ret-{time.time_ns()}"
    first = run(GROVER, seed=81, workflow=wf)
    protected = by_kind(arts(first["id"]), "report")[0]
    artifacts.add_ref("local", protected["id"], "deployment", "dep-keep", "deploys")
    r = client.put("/v1/retention", json={"mode": "keep_last", "n": 1, "workflow_id": wf})
    assert r.status_code == 200 and r.json()["policy"] == {"mode": "keep_last", "n": 1, "scope": "workflow"}
    second = run(GROVER, seed=82, workflow=wf)
    left = arts(first["id"])
    assert [a["id"] for a in left] == [protected["id"]]  # everything else of the older run went
    assert arts(second["id"])  # the newest version stays
    report = client.post("/v1/retention/enforce", params={"workflow_id": wf}).json()
    assert any(k["id"] == protected["id"] and "dep-keep" in k["reason"] for k in report["kept"])
    # Expiry by age; the workspace default stays keep_all for other workflows.
    newest = {a["id"] for a in arts(second["id"])}
    client.put("/v1/retention", json={"mode": "expire_days", "days": 1, "workflow_id": wf})
    assert not artifacts.enforce("local", wf)["deleted"]  # nothing is a day old yet
    expired = artifacts.enforce("local", wf, now=time.time() + 2 * 86400)
    assert set(expired["deleted"]) == newest and [k["id"] for k in expired["kept"]] == [protected["id"]]
    assert client.get("/v1/retention").json()["mode"] == "keep_all"


def test_storage_limit_skips_artifacts_but_not_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(artifacts, "limits", lambda org: {"max_upload": None, "storage_limit": 10, "stored": 9})
    rec = run(GROVER, seed=91)
    assert rec["status"] == "succeeded" and not arts(rec["id"])
    assert any(e["type"] == "warning" and "storage limit" in e["message"] for e in rec["events"])


def test_secret_values_never_reach_an_artifact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(artifacts, "secrets", lambda org: ["hunter2-SECRET-value"])
    body = {"graph": GROVER, "backends": ["menos"], "conditions": {"menos": {"seed": 93}}, "workflow": {"id": "wf-secret", "name": "uses hunter2-SECRET-value"}}
    rec = wait(client.post("/runs", json=body).json()["run_id"])
    report = by_kind(arts(rec["id"]), "report")[0]
    text = client.get(f"/v1/artifacts/{report['id']}/content").text
    assert "hunter2-SECRET-value" not in text and "[redacted secret]" in text and "redacted" in report["tags"]


# -- tenancy -----------------------------------------------------------------------------------------------


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login(email: str) -> dict[str, str]:
        body = client.post("/auth/dev/login", json={"email": email}).json()
        return {"Authorization": f"Bearer {body['token']}"}

    return login


def test_one_org_cannot_reach_anothers_artifacts(dev: Any) -> None:
    a, b = dev(f"art-a-{time.time_ns()}@example.com"), dev(f"art-b-{time.time_ns()}@example.com")
    rec = run(GROVER, seed=97, headers=a)
    item = arts(rec["id"], a)[0]
    for path in (f"/v1/artifacts/{item['id']}", f"/v1/artifacts/{item['id']}/content", f"/v1/artifacts/{item['id']}/download", f"/v1/artifacts/{item['id']}/lineage", f"/v1/artifacts/{item['id']}/compare/{item['id']}"):
        assert client.get(path, headers=b).status_code == 404, path
    assert client.post(f"/v1/artifacts/{item['id']}/rerun", headers=b).status_code == 404
    assert client.delete(f"/v1/artifacts/{item['id']}", params={"confirm": True}, headers=b).status_code == 404
    assert client.get("/v1/artifacts", params={"run_id": rec["id"]}, headers=b).json()["total"] == 0
    link = client.get(f"/v1/artifacts/{item['id']}/download", headers=a).json()
    assert client.get(link["url"]).status_code == 200  # the signed link itself is the grant
    assert client.get(link["url"][:-3] + "abc").status_code == 404


def test_artifact_bytes_count_towards_storage_once() -> None:
    from qstudio_api.main import batteries

    before_b, before_a = batteries.stored_bytes("local"), artifacts.stored_bytes("local")
    rec = run(GROVER, seed=101)
    items = arts(rec["id"])
    new_blobs = artifacts.stored_bytes("local") - before_a
    assert 0 < new_blobs <= sum(a["bytes"] for a in items)  # a blob shared with an older run is not counted again
    assert batteries.stored_bytes("local") - before_b == new_blobs + rec["result_bytes"]


def test_artifacts_can_be_renamed_tagged_pinned_starred_and_zipped() -> None:
    """Phase 1.9 M4: what a user sets never changes the recorded artifact."""
    import io
    import zipfile

    from fastapi.testclient import TestClient

    from qstudio_api.main import app, runs

    c = TestClient(app)
    graph = {"schema": "qstudio-graph/v0.3", "name": "z", "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["10"]}}, {"id": "m", "type": "measure"}], "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}]}
    run_id = c.post("/runs", json={"graph": graph, "no_cache": True}).json()["run_id"]
    assert runs.wait(run_id, 60)["status"] == "succeeded"
    items = c.get("/v1/artifacts", params={"run_id": run_id}).json()["items"]
    counts = next(a for a in items if a["kind"] == "counts")
    r = c.patch(f"/v1/artifacts/{counts['id']}", json={"name": "My counts", "tags": ["keep", "paper"], "pinned": True, "starred": True})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["display_name"] == "My counts" and a["name"] == counts["name"] and a["user_tags"] == ["keep", "paper"] and a["pinned"] and a["starred"]
    assert a["sha256"] == counts["sha256"]
    # Search finds it by its given name and tags; filters by starred.
    assert [x["id"] for x in c.get("/v1/artifacts", params={"q": "my counts"}).json()["items"]] == [counts["id"]]
    assert counts["id"] in [x["id"] for x in c.get("/v1/artifacts", params={"tag": "paper"}).json()["items"]]
    assert all(x["starred"] for x in c.get("/v1/artifacts", params={"starred": True}).json()["items"])
    assert c.patch(f"/v1/artifacts/{counts['id']}", json={"tags": ["x" * 41]}).status_code == 422
    # A zip of several, with a manifest of checksums.
    ids = [x["id"] for x in items[:3]]
    z = c.post("/v1/artifacts/zip", json={"ids": ids})
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        manifest = __import__("json").loads(zf.read("manifest.json"))
        assert [m["id"] for m in manifest] == ids
        assert len(zf.namelist()) == len(ids) + 1
    assert c.post("/v1/artifacts/zip", json={"ids": []}).status_code == 422


def test_load_params_feeds_saved_trained_parameters_into_a_graph() -> None:
    """Phase 1.9 M4: dragging a parameters artifact onto the canvas makes a Load parameters node."""
    import json as _json

    from fastapi.testclient import TestClient

    from qstudio_api.artifacts.service import NewArtifact, RunContext
    from qstudio_api.main import app, artifacts, runs

    c = TestClient(app)
    ctx = RunContext(run_id="r-params", org_id="local", user_id="local", workflow_id=None, workflow_name=None, ir_hash=None, lineage={"run": "r-params"})
    value = {"values": [0.1, 0.2, 0.3], "accuracy": 0.9}
    saved = artifacts.save(ctx, [NewArtifact("params", "trained", _json.dumps(value).encode(), "json", "application/json", node="vqc", port="weights")])["saved"][0]
    graph = {"schema": "qstudio-graph/v0.3", "name": "p", "nodes": [{"id": "p", "type": "load_params", "params": {"artifact_id": saved["id"]}}, {"id": "out", "type": "result", "params": {}}], "edges": [{"id": "e", "source": "p", "sourcePort": "params", "target": "out", "targetPort": "in"}]}
    run_id = c.post("/runs", json={"graph": graph, "no_cache": True}).json()["run_id"]
    rec = runs.wait(run_id, 60)
    assert rec["status"] == "succeeded", rec.get("error")
    outs = {k: v for st in rec["result"]["stages"] for k, v in st["outputs"].items()}
    assert outs["p.params"] == value
    # Pointing it at a non-parameters artifact is a build error that says why.
    other = artifacts.save(ctx, [NewArtifact("values", "x", b"{}", "json", "application/json")])["saved"][0]
    graph["nodes"][0]["params"]["artifact_id"] = other["id"]
    r = c.post("/graphs/validate", json={"graph": graph, "backends": ["menos"]}).json()
    assert any("not trained parameters" in e["message"] for e in r["errors"])
