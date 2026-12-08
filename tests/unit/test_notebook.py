"""The Code view (Phase 1.7): a node as its SDK call, and an edited call as params."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio.nodes import class_name
from qstudio.source import from_source, to_source
from qstudio_api.main import app
from qstudio_nodes import default_registry

client = TestClient(app)

MANIFESTS = [m for m in default_registry().manifests() if m.id != "composite"]


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda m: m.id)
def test_every_node_round_trips_through_its_call(manifest: Any) -> None:
    params = manifest.defaults()
    source = to_source(manifest.id, params)
    assert source.startswith(class_name(manifest.id) + "(")
    parsed = from_source(manifest.id, source)
    assert parsed.errors == []
    assert parsed.params == params


def test_templates_round_trip_with_their_real_params() -> None:
    seen = 0
    for path in sorted((ROOT / "templates/workflows").glob("*.qstudio.json")):
        for node in json.loads(path.read_text())["graph"]["nodes"]:
            if node["type"] == "composite":
                continue
            params = node.get("params") or {}
            body = client.post("/nodes/code", json={"nodes": [{"type": node["type"], "params": params}]}).json()
            source = body["sources"][0]["source"]
            back = client.post("/nodes/parse", json={"type": node["type"], "source": source}).json()
            assert back == {"params": params}, (path.name, node["id"], back)
            seen += 1
    assert seen > 20


def test_long_calls_wrap_one_argument_per_line() -> None:
    source = to_source("grover", {"n": 3, "marked": ["101", "011", "111", "000", "110", "001", "100", "010", "1111"]})
    assert source.splitlines()[0] == "Grover("
    assert source.splitlines()[-1] == ")"
    assert from_source("grover", source).params["n"] == 3


@pytest.mark.parametrize(
    "source, fragment",
    [
        ('__import__("os").system("touch /tmp/pwned")', "This cell is a Grover node"),
        ('Grover(n=__import__("os").getpid())', "only literal values"),
        ("Grover(n=3)\nGrover(n=4)", "exactly one call"),
        ("x = Grover(n=3)", "exactly one call"),
        ("Grover(3)", "Name each argument"),
        ("Grover(**{'n': 3})", "unpacking"),
        ("QFT(n=3)", "This cell is a Grover node"),
        ("Grover(n=3", "Syntax error"),
        ("Grover(n={1, 2})", "only literal values"),
    ],
)
def test_edited_calls_are_parsed_never_run(source: str, fragment: str, tmp_path: Any) -> None:
    body = client.post("/nodes/parse", json={"type": "grover", "source": source}).json()
    assert "params" not in body
    assert any(fragment in e["message"] for e in body["errors"]), body
    assert all(e["line"] >= 1 and e["col"] >= 1 for e in body["errors"])


def test_manifest_problems_point_at_the_argument() -> None:
    body = client.post("/nodes/parse", json={"type": "grover", "source": 'Grover(\n    n=3,\n    marked="nope",\n)'}).json()
    assert "params" not in body
    assert body["errors"][0]["line"] == 3


def test_a_width_inferred_from_a_connection_may_be_left_out() -> None:
    # Measure's width comes from what feeds it.
    body = client.post("/nodes/parse", json={"type": "measure", "source": "Measure()"}).json()
    assert body == {"params": {}}


def test_unknown_types_are_reported() -> None:
    assert "error" in client.post("/nodes/code", json={"nodes": [{"type": "nope", "params": {}}]}).json()["sources"][0]
    assert client.post("/nodes/parse", json={"type": "nope", "source": "Nope()"}).json()["errors"]


# -- run to a cell, and the stage cache (M4) -------------------------------------------------


def _template(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "templates/workflows" / f"{name}.qstudio.json").read_text())["graph"]


def _run(graph: dict[str, Any], **extra: Any) -> dict[str, Any]:
    import time

    body = client.post("/runs", json={"graph": graph, "backends": ["aer_shots"], **extra})
    assert body.status_code == 200, body.text
    run_id = body.json()["run_id"]
    end = time.time() + 120
    while time.time() < end:
        rec = client.get(f"/runs/{run_id}").json()
        if rec["status"] in ("succeeded", "failed"):
            assert rec["status"] == "succeeded", rec.get("error")
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _stage_of(rec: dict[str, Any], node: str) -> dict[str, Any]:
    return next(s for s in rec["result"]["stages"] if any(k.startswith(node + ".") for k in s["outputs"]))


def test_run_to_a_cell_runs_only_what_it_needs() -> None:
    # QAOA trains in s0; the oracle bridge "mark" runs inside Grover's stage s1.
    graph = _template("qml-qaoa-grover")
    rec = _run(graph, stop_after="agent")
    assert [s["id"] for s in rec["result"]["stages"]] == ["s0"]
    assert "agent.best" in _stage_of(rec, "agent")["outputs"]
    rec = _run(graph, stop_after="mark")
    assert [s["id"] for s in rec["result"]["stages"]] == ["s0", "s1"]


def test_the_next_cell_reuses_unchanged_stages_even_after_a_downstream_edit() -> None:
    graph = _template("qml-qaoa-grover")
    first = _run(graph, stop_after="agent")
    # Edit downstream of the trained stage: it still matches.
    edited = json.loads(json.dumps(graph))
    for n in edited["nodes"]:
        if n["id"] == "search":
            n["params"]["label"] = "edited"
    second = _run(edited, stop_after="m")
    hits = [e["stage"] for e in second["events"] if e["type"] == "cache_hit"]
    assert hits == ["s0"], hits
    assert _stage_of(second, "agent")["outputs"] == _stage_of(first, "agent")["outputs"]
    assert _stage_of(second, "agent").get("cached") is True
    assert "m.counts" in _stage_of(second, "m")["outputs"]
    assert not _stage_of(second, "m").get("cached")


def test_an_upstream_edit_misses_the_stage_cache() -> None:
    graph = _template("qml-qaoa-grover")
    _run(graph, stop_after="agent")
    edited = json.loads(json.dumps(graph))
    for n in edited["nodes"]:
        if n["id"] == "agent":
            n["params"]["p"] = 1
    rec = _run(edited, stop_after="agent")
    assert not [e for e in rec["events"] if e["type"] == "cache_hit"]


def test_unseeded_runs_are_never_served_from_the_stage_cache() -> None:
    graph = _template("qml-qaoa-grover")
    conditions = {"aer_shots": {"seed": None}}
    _run(graph, stop_after="agent", conditions=conditions)
    rec = _run(graph, stop_after="agent", conditions=conditions)
    assert not [e for e in rec["events"] if e["type"] == "cache_hit"]


def test_no_cache_recomputes_every_stage() -> None:
    graph = _template("qml-qaoa-grover")
    _run(graph, stop_after="agent")
    rec = _run(graph, stop_after="agent", no_cache=True)
    assert not [e for e in rec["events"] if e["type"] == "cache_hit"]
    assert not _stage_of(rec, "agent").get("cached")


def test_running_up_to_an_unknown_node_is_refused() -> None:
    body = client.post("/runs", json={"graph": _template("qml-qaoa-grover"), "backends": ["aer_shots"], "stop_after": "nope"})
    assert body.status_code == 422
    assert "nope" in body.text


def test_notebook_metadata_never_changes_the_ir() -> None:
    """Text cells and the view live beside the graph; even if they travel with it, the IR is the same."""
    for path in sorted((ROOT / "templates/workflows").glob("*.qstudio.json")):
        graph = json.loads(path.read_text())["graph"]
        plain = client.post("/graphs/validate", json={"graph": graph, "backends": ["aer_shots"]}).json()
        noted = client.post(
            "/graphs/validate",
            json={"graph": {**graph, "notebook": {"view": "code", "text": [{"id": "t", "after": None, "markdown": "# x"}]}}, "backends": ["aer_shots"]},
        ).json()
        assert plain.get("ir_hash") and plain["ir_hash"] == noted["ir_hash"], path.name
