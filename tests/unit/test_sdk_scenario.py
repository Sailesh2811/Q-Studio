"""Phase 2.0 M6: ``qstudio.Scenario``, the block map in ``.qgraph.yaml`` and the Code view round trip."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio import Graph, Scenario, qgraph
from qstudio.source import from_source, to_source
from qstudio_api.main import app
from qstudio_physics import load_limits
from qstudio_physics.builder import TEMPLATES

client = TestClient(app)


def channel() -> Scenario:
    s = Scenario("flow", nx=40, ny=34, length=(0.039, "m"))
    s.wall(0, 0, 39, 0).wall(0, 33, 39, 33)
    s.inlet(0, 1, 0, 32, velocity=(0.01, "m/s"), direction="+x", profile="parabolic")
    s.outlet(39, 1, 39, 32)
    s.wall(10, 15, 13, 18)
    return s.set(Re=10, reference_length=(0.032, "m"), max_steps=400, frames=4)


def test_drawing_builds_a_map_with_one_block_per_inlet_and_one_solid_key() -> None:
    s = channel()
    rec = s.record()
    assert rec["module"] == "flow" and rec["grid"] == {"nx": 40, "ny": 34, "length": {"value": 0.039, "unit": "m"}}
    legend = rec["map"]["legend"]
    assert legend["#"] == {"type": "solid"} and legend["I"]["type"] == "inlet" and legend["O"] == {"type": "outlet"}
    rows = rec["map"]["rows"]
    assert rows[0] == "#" * 40 and rows[-1] == "#" * 40  # top first
    assert rows[33 - 16][10:14] == "####" and rows[33 - 16][0] == "I" and rows[33 - 16][39] == "O"
    assert s.cell(0, 5) == legend["I"] and s.cell(5, 5) is None
    assert rec["parameters"] == {"Re": 10, "reference_length": {"value": 0.032, "unit": "m"}, "max_steps": 400, "frames": 4}
    assert s.node_type == "lbm_flow"
    # erasing a block's last cell drops its legend entry
    s.erase(10, 15, 13, 18)
    assert "#" in s.record()["map"]["legend"]
    s.outlet(39, 1, 39, 32).erase(39, 1, 39, 32)
    assert "O" not in s.record()["map"]["legend"]


def test_validation_and_a_local_run() -> None:
    s = channel()
    report = s.validate()
    assert report.valid and str(report) == "valid: every guard passed"
    assert report["fields"][0] == {"name": "ux", "unit": "m/s"}
    result = s.run()
    assert result.diagnostics["steps"] <= 400 and result.field_ref and result.field_ref["stored"]
    final = result.final()
    assert final["ux"].shape == (34, 40) and final["solid"][16, 11]
    html = result._repr_html_()
    assert "Simulation result" in html and "<svg" in html and "max_speed" in html
    # a refused scenario never runs, and says why
    s.set(Re=5000)
    bad = s.validate()
    assert not bad.valid and "reynolds_supported" in str(bad)
    with pytest.raises(ValueError, match="refused"):
        s.run()


def test_misuse_is_refused_with_the_reason() -> None:
    with pytest.raises(ValueError, match="unknown module"):
        Scenario("plasma")
    s = Scenario("flow", 16, 16)
    with pytest.raises(ValueError, match="not inside"):
        s.wall(0, 0, 16, 0)
    with pytest.raises(ValueError, match="not available in module 'flow'"):
        s.heater(0, 0, theta=1)
    with pytest.raises(TypeError, match="value, unit"):
        s.inlet(0, 1, 0, 14, velocity=0.01, direction="+x")


@pytest.mark.parametrize("tid", sorted(TEMPLATES))
def test_templates_round_trip_through_qgraph_yaml(tid: str, tmp_path: Any) -> None:
    s = Scenario.template(tid)
    rec = s.record()
    assert rec["map"] == TEMPLATES[tid]["scenario"]["map"]
    g = s.graph(f"Template {tid}")
    path = g.save(tmp_path / f"{tid}.qgraph.yaml")
    text = path.read_text()
    # the map is one row per line, top first
    for row in rec["map"]["rows"]:
        assert f"- {row}\n" in text or f"- '{row}'\n" in text
    back = Graph.load(path)
    again = Scenario.from_record(back.node("sim").params["scenario"])
    assert again.record() == rec
    assert qgraph.dumps(back.to_doc()) == text


def test_one_changed_cell_is_a_one_line_diff() -> None:
    a = channel()
    b = channel().wall(20, 3)
    ta = qgraph.dumps(a.graph().to_doc()).splitlines()
    tb = qgraph.dumps(b.graph().to_doc()).splitlines()
    assert len(ta) == len(tb)
    assert sum(x != y for x, y in zip(ta, tb, strict=True)) == 1


def test_the_code_view_round_trips_a_scenario() -> None:
    rec = channel().record()
    body = client.post("/nodes/code", json={"nodes": [{"type": "lbm_flow", "params": {"scenario": rec}}]}).json()
    source = body["sources"][0]["source"]
    lines = source.splitlines()
    assert lines[0] == "LbmFlow(" and max(len(line) for line in lines) <= 120
    assert any(line.strip() == f'"{rec["map"]["rows"][1]}",' for line in lines)  # one row per line
    back = client.post("/nodes/parse", json={"type": "lbm_flow", "source": source}).json()
    assert back == {"params": {"scenario": rec}}
    assert from_source("lbm_flow", to_source("lbm_flow", {"scenario": rec})).params == {"scenario": rec}
    # an edit in the code that breaks a guard is reported, not applied
    bad = source.replace('"Re": 10', '"Re": 5000')
    assert bad != source
    errors = client.post("/nodes/parse", json={"type": "lbm_flow", "source": bad}).json()["errors"]
    assert any("reynolds_supported" in e["message"] for e in errors)


def test_jupyter_shows_the_picture_and_the_validation() -> None:
    s = channel()
    html = s._repr_html_()
    assert "<svg" in html and "valid: every guard passed" in html and "inlet" in html
    s.set(Re=5000)
    assert "refused" in s._repr_html_()
    assert "refused: it will not run" in s.validate()._repr_html_()
    assert "Scenario('flow', nx=40, ny=34" in repr(s)


def test_estimate_from_the_sdk() -> None:
    e = channel().estimate(limits=load_limits(), battery_rate=1.0)
    assert e["kind"] == "estimate" and e["cpu_seconds"] > 0 and e["batteries"] == pytest.approx(e["cpu_seconds"])
